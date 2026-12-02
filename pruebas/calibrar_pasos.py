"""Calibración por pasos de YOLO26 Depth.
  calibrar_pasos.py medir <metros>   toma un punto y lo guarda en puntos.json
  calibrar_pasos.py guardar          ajusta las rectas y escribe la calibración
  calibrar_pasos.py borrar           empieza de cero
"""
import json
import logging
import sys
from pathlib import Path

RAIZ = Path("/home/jesus/proyectoIA")
sys.path.insert(0, str(RAIZ / "modulos"))
import cv2  # noqa: E402
from comun import camaras  # noqa: E402
from guia.profundidad import (  # noqa: E402
    DISTANCIA_MINIMA, SEPARACION_MINIMA, ZONAS, EstimadorProfundidad,
    ajustar_recta, medir_zonas,
)

MODELO = "yolo26s-depth"
PUNTOS = RAIZ / "pruebas" / "puntos_calibracion.json"
logging.basicConfig(level=logging.WARNING)


def cargar():
    return json.loads(PUNTOS.read_text()) if PUNTOS.exists() else []


accion = sys.argv[1]
if accion == "borrar":
    PUNTOS.unlink(missing_ok=True)
    print("Puntos borrados.")
elif accion == "medir":
    real = float(sys.argv[2].replace(",", "."))
    est = EstimadorProfundidad(modelo=MODELO, calibrar=False)
    cam, info = camaras.abrir_camara(None, cv2.CAP_V4L2)
    if cam is None:
        sys.exit("No hay cámara (¿está abierto el modo guía?).")
    print("Usando la", info)
    try:
        med = medir_zonas(est, cam)
    finally:
        cam.release()
    if med is None:
        sys.exit("No se pudo medir (cámara tapada u oscura).")
    puntos = cargar()
    puntos.append({"real": real, "modelo": {z: round(m, 3) for z, m in med.items()}})
    PUNTOS.write_text(json.dumps(puntos, indent=2))
    v = list(med.values())
    print(f"Real {real} m -> modelo: " + ", ".join(f"{z} {m:.2f}" for z, m in med.items()))
    if max(v) > 1.6 * min(v):
        print("AVISO: las zonas miden muy distinto; ¿la pared llena toda la imagen?")
elif accion == "guardar":
    puntos = cargar()
    reales = [p["real"] for p in puntos]
    if len(puntos) < 2 or max(reales) - min(reales) < SEPARACION_MINIMA:
        sys.exit(f"Faltan puntos: mínimo 2, separados {SEPARACION_MINIMA} m.")
    rectas = {z: ajustar_recta([(p["modelo"][z], p["real"]) for p in puntos]) for z in ZONAS}
    for z, (a, b) in rectas.items():
        print(f"{z}: a={a:.3f} b={b:.3f} | " + ", ".join(
            f"{p['real']}→{max(a * p['modelo'][z] + b, DISTANCIA_MINIMA):.2f}" for p in puntos))
    if any(a <= 0 for a, _ in rectas.values()):
        sys.exit("Alguna zona no tiene sentido (a <= 0). No se guardó.")
    from guia.profundidad import archivo_calibracion
    destino = archivo_calibracion(MODELO)
    destino.write_text(json.dumps({
        "zonas": {z: {"a": round(a, 4), "b": round(b, 4)} for z, (a, b) in rectas.items()},
        "puntos": puntos,
        "modelo_profundidad": MODELO,
    }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("Guardada en", destino)
