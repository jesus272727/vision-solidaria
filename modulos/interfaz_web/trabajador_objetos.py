"""Detector de objetos para la página web (lo lanza servidor.py con .venv).

Usa detector.py, pero manda el video y los avisos al servidor (canal_web.py).

Órdenes por stdin: pausar, reanudar, capturar, salir.
OBJETOS_HILOS = hilos de CPU para torch (2).
"""

import sys
from pathlib import Path

RUTA_MODULOS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RUTA_MODULOS))
sys.path.insert(0, str(RUTA_MODULOS / "detecion_objetos"))

from comun import canal_web  # noqa: E402

# Antes de importar cv2 y torch.
canal = canal_web.abrir()

import logging  # noqa: E402
import os  # noqa: E402
import time  # noqa: E402
from datetime import datetime  # noqa: E402

import cv2  # noqa: E402

from comun import camaras  # noqa: E402
import detector  # noqa: E402

log = logging.getLogger("vision_solidaria")

# Todo se trabaja a este ancho (el que usa YOLOE). Las capturas van a tamaño completo.
ANCHO_TRABAJO = 960
CALIDAD_JPEG = 70

# Hilos de CPU para torch: más no acelera y calienta la laptop.
HILOS_CPU = max(1, int(os.getenv("OBJETOS_HILOS", "2")))

# Cada cuánto se manda la lista de objetos aunque no haya cambiado.
CADA_LISTA_SEGUNDOS = 1.0

CARPETA_CAPTURAS = RUTA_MODULOS / "detecion_objetos" / "capturas"

# Un color por tipo de objeto.
COLORES = [
    "#22c55e", "#2563eb", "#f97316", "#9333ea",
    "#e11d48", "#0891b2", "#ca8a04", "#db2777",
]
_color_de = {}


def color(nombre):

    if nombre not in _color_de:
        _color_de[nombre] = COLORES[len(_color_de) % len(COLORES)]

    return _color_de[nombre]


def bgr(hexadecimal):

    r, g, b = (int(hexadecimal[i:i + 2], 16) for i in (1, 3, 5))

    return (b, g, r)


def nombre_bonito(nombre):
    """"telefono" -> "teléfono"."""

    return detector.PRONUNCIACION.get(nombre, nombre)


def lugar(posicion):

    return "al centro" if posicion == "centro" else f"a la {posicion}"


def frase(det):

    return f"{nombre_bonito(det.nombre)} {lugar(det.posicion)}"


# Los avisos del Anunciador van a la página.
def anunciar(det):

    print(f"[AVISO] {frase(det)}")
    canal.decir(frase(det))


detector.anunciar = anunciar


# ---------- Dibujo ----------

def dibujar(frame, confirmados, escala=1.0):
    """escala: cuántas veces más grande es el cuadro donde se dibuja."""

    letra = 0.6 * escala
    grosor = max(2, round(2 * escala))
    margen = round(5 * escala)

    for d in confirmados:

        x1, y1, x2, y2 = (round(v * escala) for v in d.caja)
        c = bgr(color(d.nombre))
        texto = f"{d.nombre} {d.promedio * 100:.0f}%"

        cv2.rectangle(frame, (x1, y1), (x2, y2), c, grosor)

        (ancho, alto), _ = cv2.getTextSize(
            texto, cv2.FONT_HERSHEY_SIMPLEX, letra, grosor
        )
        arriba = max(y1 - alto - 2 * margen, 0)

        cv2.rectangle(
            frame, (x1, arriba),
            (x1 + ancho + 2 * margen, arriba + alto + 2 * margen),
            c, cv2.FILLED
        )
        cv2.putText(
            frame, texto, (x1 + margen, arriba + alto + margen),
            cv2.FONT_HERSHEY_SIMPLEX, letra, (255, 255, 255), grosor,
            cv2.LINE_AA
        )

    return frame


def a_jpeg(frame):

    correcto, jpeg = cv2.imencode(
        ".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, CALIDAD_JPEG]
    )

    return jpeg.tobytes() if correcto else None


# ---------- Lista de objetos ----------

def lista(confirmados):
    """Un renglón por objeto y lugar, con la confianza más alta."""

    filas = {}

    for d in confirmados:

        clave = (d.nombre, d.posicion)
        actual = filas.get(clave)

        if actual is None or d.promedio > actual.promedio:
            filas[clave] = d

    orden = {"izquierda": 0, "centro": 1, "derecha": 2}

    return [
        {
            "nombre": nombre_bonito(d.nombre),
            "lugar": lugar(d.posicion),
            "confianza": round(d.promedio * 100),
            "color": color(d.nombre),
        }
        for d in sorted(filas.values(),
                        key=lambda d: (orden.get(d.posicion, 1), d.nombre))
    ]


def describir(filas):

    if not filas:
        return "No veo ningún objeto."

    partes = [f"{f['nombre']} {f['lugar']}" for f in filas]

    return "Veo " + ", ".join(partes) + "."


def guardar_captura(frame):

    CARPETA_CAPTURAS.mkdir(exist_ok=True)

    ruta = CARPETA_CAPTURAS / f"objetos_{datetime.now():%Y%m%d_%H%M%S}.jpg"
    cv2.imwrite(str(ruta), frame)

    return ruta


# ---------- Main ----------

def main():

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    canal.estado("Cargando el detector de objetos…")

    try:
        import torch
        torch.set_num_threads(HILOS_CPU)

        modelo = detector.DetectorObjetos()

    except Exception as error:
        log.exception("No se pudo cargar el detector")
        canal.estado(f"No se pudo cargar el detector: {error}", error=True)
        canal.decir("No se pudo cargar el detector de objetos.")
        return

    camara, info = camaras.abrir_camara(None, cv2.CAP_V4L2)

    if camara is None:
        canal.estado(
            "No se encontró ninguna cámara que dé imagen.", error=True
        )
        canal.decir(
            "No encontré ninguna cámara. Revisa que no la esté usando "
            "otro programa."
        )
        return

    log.info("Usando la %s", info)

    lector = camaras.LectorCamara(camara, ANCHO_TRABAJO)

    anunciador = detector.Anunciador()
    movimiento = detector.MovimientoCamara()

    pausado = False
    filas = []
    confirmados = []
    ultima_lista = None
    t_lista = 0.0

    canal.estado("Detección activa", activo=True)

    try:

        while True:

            orden = canal.siguiente_orden()

            if orden == "salir":
                break

            frame = lector.leer()

            if frame is None:
                canal.estado("Se perdió la imagen de la cámara.", error=True)
                canal.decir("Se perdió la imagen de la cámara.")
                break

            if orden == "pausar" and not pausado:
                pausado = True
                filas = []
                confirmados = []
                canal.estado("Detección en pausa", activo=True, pausado=True)
                canal.decir("Detección en pausa.")

            elif orden == "reanudar" and pausado:
                pausado = False
                # Al volver se dice de nuevo lo que haya enfrente.
                anunciador.vista_nueva()
                canal.estado("Detección activa", activo=True)
                canal.decir("Detección activa.")

            if not pausado:

                detecciones = modelo.procesar(
                    modelo.detectar_y_seguir(frame)
                )

                if movimiento.actualizar(frame):
                    log.info("La cámara apunta a otro lado.")
                    anunciador.vista_nueva()

                anunciador.actualizar(detecciones)

                confirmados = [d for d in detecciones if d.confirmado]
                filas = lista(confirmados)
                frame = dibujar(frame, confirmados)

            if orden == "capturar":
                # Cuadro completo, no el reducido.
                completo = lector.original.copy()
                ruta = guardar_captura(dibujar(
                    completo, confirmados,
                    completo.shape[1] / frame.shape[1],
                ))
                log.info("Imagen guardada en %s", ruta)
                canal.evento("captura", archivo=ruta.name)
                canal.decir("Imagen guardada. " + describir(filas))

            ahora = time.monotonic()

            if filas != ultima_lista or ahora - t_lista > CADA_LISTA_SEGUNDOS:
                canal.evento("objetos", lista=filas)
                ultima_lista = filas
                t_lista = ahora

            jpeg = a_jpeg(frame)

            if jpeg is not None:
                canal.imagen(jpeg)

    finally:
        lector.cerrar()


if __name__ == "__main__":

    codigo = 0

    try:
        main()
    except KeyboardInterrupt:
        pass
    except BaseException:
        import traceback
        traceback.print_exc()
        codigo = 1

    # Salir sin el cierre normal, para no dejar la cámara ocupada.
    sys.stderr.flush()
    os._exit(codigo)
