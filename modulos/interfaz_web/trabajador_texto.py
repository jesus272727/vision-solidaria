"""Lector de texto para la página web (lo lanza servidor.py con .venv_ocr).

Usa detector_texto.py, pero manda el video y el texto al servidor (canal_web.py).

Órdenes por stdin: capturar, salir.
"""

import sys
from pathlib import Path

RUTA_MODULOS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RUTA_MODULOS))
sys.path.insert(0, str(RUTA_MODULOS / "deteccion_texto"))

from comun import canal_web  # noqa: E402

# Antes de importar cv2 y paddle.
canal = canal_web.abrir()

import html  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import threading  # noqa: E402

import cv2  # noqa: E402

import detector_texto as dt  # noqa: E402

ANCHO_VIDEO = 960
CALIDAD_JPEG = 70


# Lo que se diría por la bocina va a la página.
def hablar(texto):

    print(f"[VOZ] {texto}")
    canal.decir(texto)


dt.hablar = hablar
dt.callar = lambda: None


def para_mostrar(texto):
    """Texto para la página, sin Markdown ni HTML (en MySQL se guarda tal cual)."""

    texto = re.sub(r"<br\s*/?>", "\n", texto, flags=re.IGNORECASE)
    texto = re.sub(r"<[^>]+>", " ", texto)
    texto = html.unescape(texto)
    texto = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", texto)
    texto = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", texto)
    texto = re.sub(r"^\s*#{1,6}\s*", "", texto, flags=re.MULTILINE)
    texto = re.sub(r"(\*\*|__|`)", "", texto)
    texto = re.sub(r"[ \t]+\n", "\n", texto)
    texto = re.sub(r"\n{3,}", "\n\n", texto)

    return texto.strip()


def a_jpeg(frame):

    escala = min(1.0, ANCHO_VIDEO / frame.shape[1])

    if escala < 1.0:
        frame = cv2.resize(frame, None, fx=escala, fy=escala,
                           interpolation=cv2.INTER_AREA)

    correcto, jpeg = cv2.imencode(
        ".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, CALIDAD_JPEG]
    )

    return jpeg.tobytes() if correcto else None


def main():

    canal.estado("Cargando el lector de texto…")

    try:
        ocr_vivo = dt.OCRTiempoReal()

    except Exception as error:
        canal.estado(f"No se pudo cargar el lector: {error}", error=True)
        canal.decir("No se pudo cargar el lector de texto.")
        raise

    cap = dt.abrir_camara()

    if cap is None:
        canal.estado(
            "No se encontró ninguna cámara que dé imagen.", error=True
        )
        canal.decir(
            "No encontré ninguna cámara. Revisa que no la esté usando "
            "otro programa."
        )
        ocr_vivo.detener()
        return

    # PP-StructureV3 se carga aparte para que el video salga antes.
    pp = {}
    pp_listo = threading.Event()

    def cargar_pp():
        try:
            pp["modelo"] = dt.crear_pp_structure()
        except Exception as error:
            pp["error"] = error
            print(f"No se pudo cargar PP-StructureV3: {error}")
        finally:
            pp_listo.set()

    threading.Thread(target=cargar_pp, daemon=True).start()

    analizando = threading.Event()

    def analizar(imagen):

        try:
            if not pp_listo.is_set():
                canal.estado("Preparando el lector de documentos…",
                             activo=True)
                pp_listo.wait()

            if "modelo" not in pp:
                canal.decir("El lector de documentos no está disponible.")
                canal.evento("texto", texto="", id=None, error=True)
                return

            canal.estado("Analizando el documento…", activo=True)
            resultado = dt.capturar_documento(imagen, pp["modelo"], ocr_vivo)

            if resultado is None:
                canal.evento("texto", texto="", id=None, error=True)
            else:
                canal.evento(
                    "texto",
                    texto=para_mostrar(resultado["texto"]),
                    id=resultado["id"],
                    confianza=round(resultado["confianza"] * 100),
                )

        finally:
            analizando.clear()
            canal.estado("Cámara activa", activo=True)

    canal.estado("Cámara activa", activo=True)
    contador = 0

    try:

        while True:

            orden = canal.siguiente_orden()

            if orden == "salir":
                break

            ret, frame = cap.read()

            if not ret:
                canal.estado("Se perdió la imagen de la cámara.", error=True)
                canal.decir("Se perdió la imagen de la cámara.")
                break

            contador += 1

            if orden == "capturar":

                if analizando.is_set():
                    canal.decir("Todavía estoy leyendo el documento.")

                else:
                    hablar("Capturando documento.")
                    imagen = dt.mejor_frame(cap, frame)
                    analizando.set()
                    threading.Thread(
                        target=analizar, args=(imagen,), daemon=True
                    ).start()

            if analizando.is_set():

                mostrado = dt.dibujar_textos(frame, [{
                    "texto": "Analizando documento...", "x": 30, "y": 70,
                }])

            else:

                if contador % dt.CADA_N_FRAMES == 0:
                    ocr_vivo.enviar_frame(frame)

                mostrado = dt.dibujar_textos(
                    frame, ocr_vivo.obtener_resultados()
                )

            jpeg = a_jpeg(mostrado)

            if jpeg is not None:
                canal.imagen(jpeg)

    finally:
        ocr_vivo.detener()
        cap.release()


if __name__ == "__main__":

    # detector_texto guarda las fotos en "capturas/" junto a él.
    os.chdir(RUTA_MODULOS / "deteccion_texto")

    codigo = 0

    try:
        main()
    except KeyboardInterrupt:
        pass
    except BaseException:
        import traceback
        traceback.print_exc()
        codigo = 1

    # Paddle a veces se cuelga al cerrar y deja la cámara ocupada.
    sys.stderr.flush()
    os._exit(codigo)
