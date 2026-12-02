"""Compara modelos de profundidad: tiempo por cuadro y error contra distancias medidas.

Con la cámara frente a una pared:
    .venv/bin/python pruebas/comparar_profundidad.py [--modelos modelo1 modelo2]

Escribe la distancia real (1, 2, 3...). Enter vacío termina.
"""

import argparse
import logging
import sys
import time
from pathlib import Path
from statistics import mean, median

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "modulos"))

import cv2  # noqa: E402
import torch  # noqa: E402

from comun import camaras  # noqa: E402
from guia.profundidad import (  # noqa: E402
    ALTO_ZONAS, MODELO_DA, ZONAS, EstimadorProfundidad, sin_imagen,
)

CUADROS = 20


def sincronizar():
    if torch.cuda.is_available():
        torch.cuda.synchronize()


def medir(estimadores, camara):
    """{nombre: {"cal", "crudo", "ms"}} con los mismos cuadros para todos."""

    datos = {n: {"cal": {z: [] for z in ZONAS},
                 "crudo": {z: [] for z in ZONAS}, "ms": []}
             for n in estimadores}

    for i in range(CUADROS + 10):
        correcto, frame = camara.read()
        if not correcto:
            return None
        if i < 10:
            continue
        if sin_imagen(frame):
            print("  La cámara está tapada o a oscuras.")
            return None

        for nombre, (cal, crudo) in estimadores.items():
            sincronizar()
            inicio = time.perf_counter()
            mapa = cal.medir(frame)
            sincronizar()
            datos[nombre]["ms"].append((time.perf_counter() - inicio) * 1000)

            mapa_crudo = crudo.medir(frame) if crudo is not cal else mapa
            for z, x in ZONAS.items():
                datos[nombre]["cal"][z].append(
                    mapa.distancia_franja(x, ALTO_ZONAS, 50))
                datos[nombre]["crudo"][z].append(
                    mapa_crudo.distancia_franja(x, ALTO_ZONAS, 50))

    return {n: {"cal": {z: median(v) for z, v in d["cal"].items()},
                "crudo": {z: median(v) for z, v in d["crudo"].items()},
                "ms": median(d["ms"])}
            for n, d in datos.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[2])
    parser.add_argument("--modelos", nargs="+",
                        default=[MODELO_DA, "yolo26s-depth"])
    parser.add_argument("--camara", type=int, default=None)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    estimadores = {}
    for modelo in args.modelos:
        nombre = Path(modelo).name
        cal = EstimadorProfundidad(modelo=modelo)
        # Sin calibrar, para ver el error "de fábrica".
        crudo = EstimadorProfundidad(modelo=modelo, calibrar=False)
        estimadores[nombre] = (cal, crudo)

    camara, info = camaras.abrir_camara(args.camara, cv2.CAP_V4L2)
    if camara is None:
        print("No se encontró ninguna cámara. Cierra el modo guía si está "
              "abierto.")
        return
    print(f"Usando la {info}")

    errores = {n: {"cal": [], "crudo": []} for n in estimadores}
    tiempos = {n: [] for n in estimadores}

    try:
        while True:
            texto = input("\nDistancia real a la pared en metros "
                          "(Enter para terminar): ").strip()
            if not texto:
                break
            try:
                real = float(texto.replace(",", "."))
            except ValueError:
                print("  Escribe un número, por ejemplo 1.5")
                continue

            print("  Midiendo... no muevas la cámara.")
            resultado = medir(estimadores, camara)
            if resultado is None:
                continue

            for nombre, r in resultado.items():
                tiempos[nombre].append(r["ms"])
                for tipo in ("cal", "crudo"):
                    for z in ZONAS:
                        errores[nombre][tipo].append(
                            abs(r[tipo][z] - real) / real * 100)
                print(f"  {nombre:45s} {r['ms']:6.1f} ms | calibrado: "
                      + ", ".join(f"{z} {m:.2f}" for z, m in r["cal"].items())
                      + " | sin calibrar centro "
                      + f"{r['crudo']['centro']:.2f} m")
    finally:
        camara.release()

    if not any(tiempos.values()):
        return

    print("\nRESUMEN (error promedio de las 3 zonas, en %)")
    print(f"  {'modelo':45s} {'tiempo':>8} {'calibrado':>10} {'sin cal.':>9}")
    for nombre in estimadores:
        print(f"  {nombre:45s} {mean(tiempos[nombre]):6.1f} ms "
              f"{mean(errores[nombre]['cal']):9.1f}% "
              f"{mean(errores[nombre]['crudo']):8.1f}%")
    print("\nPara medir bien, calibra cada modelo antes:\n"
          "  .venv/bin/python modulos/guia/profundidad.py --calibrar "
          "--modelo yolo26s-depth")


if __name__ == "__main__":
    main()
