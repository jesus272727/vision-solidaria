"""Detector de texto: OCR en vivo y captura de documentos con PP-StructureV3.

El documento se guarda en MySQL (tabla `textos`) y se avisa en voz alta.

Variables de entorno:
    DB_HOST, DB_PORT, DB_USER, DB_PASSWORD, DB_NAME
    CAMARA, ESCALA_OCR, MEJORAR_DOCUMENTO, TABLAS, VOZ_MODELO

Teclas: ESPACIO = capturar | S = callar | ESC = salir

Con --control-stdin recibe órdenes por stdin (capturar, callar, salir)
e imprime "@@DOCUMENTO_GUARDADO <id>" al guardar.
"""

import json
import os
import queue
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import cv2
import mysql.connector
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from paddleocr import PaddleOCR, PPStructureV3

# Código compartido (modulos/comun): corrección del OCR y voz con Piper.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from comun.texto_ocr import corregir_texto_ocr  # noqa: E402
from comun.voz import Hablante  # noqa: E402
from comun import camaras  # noqa: E402

# Ruta del .env (se puede cambiar con ENV_PATH).
RUTA_SCRIPT = Path(__file__).resolve().parent
RUTA_ENV = RUTA_SCRIPT / ".env"

try:
    from dotenv import load_dotenv
    load_dotenv(RUTA_ENV)
except ImportError:
    pass

# ---------- Configuración ----------

# Cámara: la mejor disponible, o CAMARA=<número>.

CONFIANZA_MINIMA = 0.70

# El OCR en vivo usa una imagen reducida (igual de rápido con cualquier cámara).
# La captura del documento usa la imagen completa.
ESCALA_OCR = float(os.getenv("ESCALA_OCR", "0.6"))
ANCHO_REFERENCIA = 1280

# Mandar un frame al OCR cada N frames.
CADA_N_FRAMES = 3

# Después de estos segundos un resultado del OCR en vivo ya es viejo.
CADUCIDAD_RESULTADOS = 2.0

# Nitidez mínima (varianza del Laplaciano).
UMBRAL_NITIDEZ = 60.0

# Al capturar se leen N frames y se usa el más nítido.
FRAMES_CAPTURA = 8

# ---------- OCR de documentos ----------

# Mejora de imagen opcional (MEJORAR_DOCUMENTO=1).
MEJORAR_DOCUMENTO = os.getenv("MEJORAR_DOCUMENTO", "0") == "1"
ESCALA_DOCUMENTO_OCR = 1.0  # solo se usa si MEJORAR_DOCUMENTO está activo

# Reconocimiento de tablas (más lento). Actívalo con TABLAS=1.
USAR_TABLAS = os.getenv("TABLAS", "0") == "1"

CARPETA_CAPTURAS = Path("capturas")


# ---------- MySQL ----------

DB_CONFIG = {
    "host": os.getenv("DB_HOST", "127.0.0.1"),
    "port": int(os.getenv("DB_PORT", "3306")),
    "user": os.getenv("DB_USER", "jesus"),
    "password": os.getenv("DB_PASSWORD", ""),
    "database": os.getenv("DB_NAME", "vision_solidaria"),
    "charset": "utf8mb4",
    "connection_timeout": 5,
}


# ---------- Fuentes ----------

RUTAS_FUENTES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/arial.ttf",
]


# ---------- Voz (Piper) ----------

try:
    _hablante = Hablante()

except Exception as error:
    print(f"[VOZ] Desactivada: {error}")
    _hablante = None


def hablar(texto):
    """
    Imprime y pone el texto en la cola de voz.
    """

    if _hablante is None:
        print(f"[VOZ] {texto}")
        return

    _hablante.hablar(texto)


def callar():
    """
    Vacía la cola y corta lo que se esté leyendo.
    """

    if _hablante is not None:
        _hablante.callar()


# ---------- Texto con acentos ----------

def cargar_fuente(tamano=22):

    for ruta in RUTAS_FUENTES:

        if Path(ruta).exists():
            return ImageFont.truetype(ruta, tamano)

    return ImageFont.load_default()


FUENTE = cargar_fuente()


def dibujar_textos(frame, items):
    """Copia del frame con los textos dibujados."""

    if not items:
        return frame

    imagen = Image.fromarray(
        cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    )

    dibujo = ImageDraw.Draw(imagen)

    for item in items:

        x = int(item["x"])
        y = max(int(item["y"]) - 28, 5)

        caja = dibujo.textbbox((x, y), item["texto"], font=FUENTE)

        dibujo.rectangle(caja, fill=(0, 0, 0))

        dibujo.text((x, y), item["texto"], font=FUENTE, fill=(0, 255, 0))

    return cv2.cvtColor(np.array(imagen), cv2.COLOR_RGB2BGR)


# ---------- Leer resultados de Paddle ----------

def a_dict(resultado):
    """
    Convierte un resultado de Paddle a dict/lista cuando es posible.
    """

    if hasattr(resultado, "json"):

        datos = resultado.json

        if isinstance(datos, str):

            try:
                datos = json.loads(datos)

            except (TypeError, ValueError):
                pass

        return datos

    return resultado


def buscar_valor(objeto, clave):
    """
    Busca recursivamente una clave y devuelve su valor.
    """

    if isinstance(objeto, dict):

        if clave in objeto:
            return objeto[clave]

        for valor in objeto.values():

            encontrado = buscar_valor(valor, clave)

            if encontrado is not None:
                return encontrado

    elif isinstance(objeto, (list, tuple)):

        for elemento in objeto:

            encontrado = buscar_valor(elemento, clave)

            if encontrado is not None:
                return encontrado

    return None


def buscar_datos_ocr(objeto):
    """
    Busca el diccionario que contiene rec_texts.
    """

    if isinstance(objeto, dict):

        if "rec_texts" in objeto:
            return objeto

        for valor in objeto.values():

            encontrado = buscar_datos_ocr(valor)

            if encontrado is not None:
                return encontrado

    elif isinstance(objeto, (list, tuple)):

        for elemento in objeto:

            encontrado = buscar_datos_ocr(elemento)

            if encontrado is not None:
                return encontrado

    return None


def extraer_textos(resultado):
    """
    Extrae texto, confianza, posición X y posición Y.
    """

    datos = buscar_datos_ocr(resultado)

    if datos is None:
        return []

    textos = datos.get("rec_texts", [])
    confianzas = datos.get("rec_scores", [])
    cajas = datos.get("rec_boxes", [])

    resultados = []

    for i, texto in enumerate(textos):

        texto = str(texto).strip() if texto else ""

        if not texto:
            continue

        confianza = 0.0

        if i < len(confianzas):

            try:
                confianza = float(confianzas[i])

            except (TypeError, ValueError):
                confianza = 0.0

        x = 0.0
        y = 0.0

        if i < len(cajas):

            try:

                caja = cajas[i]

                if len(caja) >= 4:
                    x = float(caja[0])
                    y = float(caja[1])

            except (TypeError, ValueError):
                pass

        resultados.append({
            "texto": texto,
            "confianza": confianza,
            "x": x,
            "y": y,
        })

    return resultados


# ---------- OCR en vivo ----------

class OCRTiempoReal:

    def __init__(self):

        print("Iniciando OCR de tiempo real...")

        self.ocr = PaddleOCR(
            lang="es",
            device="gpu",
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
        )

        print("OCR de tiempo real iniciado.")

        # Mientras este lock esté tomado, el OCR en vivo no trabaja.
        self.lock_inferencia = threading.Lock()

        self._lock_datos = threading.Lock()

        self._frame = None
        self._resultados = []
        self._t_resultados = 0.0

        self._activo = True

        self._hilo = threading.Thread(target=self._bucle, daemon=True)
        self._hilo.start()

    def enviar_frame(self, frame):
        """
        Envía una copia reducida del frame al hilo del OCR.
        """

        escala = min(1.0, ESCALA_OCR * ANCHO_REFERENCIA / frame.shape[1])
        pequeno = cv2.resize(frame, None, fx=escala, fy=escala)

        with self._lock_datos:
            self._frame = (pequeno, escala)

    def obtener_resultados(self):

        with self._lock_datos:

            if time.time() - self._t_resultados > CADUCIDAD_RESULTADOS:
                return []

            return list(self._resultados)

    def limpiar(self):
        """Borra el frame pendiente y los resultados (antes y después de una captura)."""

        with self._lock_datos:

            self._frame = None
            self._resultados = []
            self._t_resultados = 0.0

    def detener(self):
        """Pide al hilo que termine y lo espera un poco."""

        self._activo = False

        if self._hilo is not None:
            self._hilo.join(timeout=5)

    def _bucle(self):

        while self._activo:

            with self._lock_datos:
                hay_frame = self._frame is not None

            if not hay_frame:

                time.sleep(0.01)

                continue

            try:

                with self.lock_inferencia:

                    # Tomar el frame después del lock para no procesar uno viejo.
                    with self._lock_datos:

                        frame = self._frame
                        self._frame = None

                    if frame is None:
                        continue

                    frame, escala = frame
                    salida = self.ocr.predict(frame)

                    encontrados = []

                    for res in salida:

                        encontrados.extend(
                            extraer_textos(a_dict(res))
                        )

                factor = 1.0 / escala

                validos = []

                for e in encontrados:

                    if e["confianza"] < CONFIANZA_MINIMA:
                        continue

                    e["x"] *= factor
                    e["y"] *= factor

                    validos.append(e)

                with self._lock_datos:

                    self._resultados = validos
                    self._t_resultados = time.time()

            except Exception as error:

                print(f"Error en OCR en tiempo real: {error}")

                time.sleep(0.5)


# ---------- OCR de documento ----------

def ordenar_textos_por_lectura(items, tolerancia=15):
    """Ordena los textos en líneas, de arriba a abajo y de izquierda a derecha.
    Respaldo para cuando no hay Markdown.
    """

    if not items:
        return []

    por_y = sorted(items, key=lambda i: float(i.get("y", 0)))

    lineas = []

    for item in por_y:

        y = float(item.get("y", 0))

        if lineas and abs(y - lineas[-1]["y"]) <= tolerancia:

            lineas[-1]["items"].append(item)

            # y promedio de la línea
            n = len(lineas[-1]["items"])
            lineas[-1]["y"] += (y - lineas[-1]["y"]) / n

        else:
            lineas.append({"y": y, "items": [item]})

    ordenados = []

    for linea in lineas:

        linea["items"].sort(key=lambda i: float(i.get("x", 0)))

        ordenados.extend(linea["items"])

    return ordenados


def limpiar_markdown(texto):
    """Quita las imágenes que PP-StructureV3 mete en el Markdown."""

    # Imagen dentro de un div centrado
    texto = re.sub(
        r"<div[^>]*>\s*<img[^>]*>\s*</div>",
        "",
        texto,
        flags=re.IGNORECASE | re.DOTALL
    )

    # Etiquetas <img> sueltas
    texto = re.sub(r"<img[^>]*>", "", texto, flags=re.IGNORECASE | re.DOTALL)

    # Imágenes en sintaxis Markdown: ![texto](ruta)
    texto = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", texto)

    # Contenedores div que hayan quedado vacíos
    texto = re.sub(r"</?div[^>]*>", "", texto, flags=re.IGNORECASE)

    # Saltos de línea sobrantes
    texto = re.sub(r"\n{3,}", "\n\n", texto)

    return texto.strip()


def extraer_texto_documento(resultado):
    """(texto, confianzas). Usa el Markdown; si no hay, el OCR general ordenado."""

    texto = ""

    # Markdown

    try:

        markdown = getattr(resultado, "markdown", None)

        if isinstance(markdown, dict):

            texto = str(markdown.get("markdown_texts", "")).strip()

        elif isinstance(markdown, str):

            texto = markdown.strip()

    except Exception:
        pass

    # Quita las etiquetas de imagen que agrega PP-StructureV3
    texto = limpiar_markdown(texto)

    # OCR general

    datos = a_dict(resultado)

    ocr_general = buscar_valor(datos, "overall_ocr_res")

    base = ocr_general if ocr_general is not None else datos

    items = extraer_textos(base)

    confianzas = [item["confianza"] for item in items]

    # Respaldo

    if not texto:

        texto = "\n".join(
            item["texto"]
            for item in ordenar_textos_por_lectura(items)
        )

    return texto, confianzas


# ---------- MySQL ----------

def guardar_documento_mysql(texto, confianza):

    if not texto:

        print("No hay texto para guardar.")

        return None

    conexion = None
    cursor = None

    try:

        conexion = mysql.connector.connect(**DB_CONFIG)

        cursor = conexion.cursor()

        cursor.execute(
            """
            INSERT INTO textos
            (texto, confianza)
            VALUES (%s, %s)
            """,
            (texto, confianza),
        )

        conexion.commit()

        id_generado = cursor.lastrowid

        print()
        print("=" * 70)
        print("DOCUMENTO GUARDADO EN MYSQL")
        print("=" * 70)
        print(f"Confianza promedio: {confianza:.2f}")
        print(f"ID generado: {id_generado}")
        print("=" * 70)

        return id_generado

    except mysql.connector.Error as error:

        print()
        print("ERROR AL GUARDAR EN MYSQL:")
        print(error)

        return None

    finally:

        if cursor is not None:
            cursor.close()

        if conexion is not None and conexion.is_connected():
            conexion.close()


# ---------- Nitidez ----------

def calcular_nitidez(imagen):

    gris = cv2.cvtColor(imagen, cv2.COLOR_BGR2GRAY)

    return cv2.Laplacian(gris, cv2.CV_64F).var()


def mejor_frame(cap, frame_actual, cantidad=FRAMES_CAPTURA):
    """Lee varios frames y devuelve el más nítido."""

    mejor = frame_actual
    mejor_valor = calcular_nitidez(frame_actual)

    for _ in range(cantidad - 1):

        ret, frame = cap.read()

        if not ret:
            continue

        valor = calcular_nitidez(frame)

        if valor > mejor_valor:

            mejor = frame
            mejor_valor = valor

    return mejor


# ---------- Mejorar imagen (opcional) ----------

def preparar_imagen_documento(imagen):
    """Copia mejorada si MEJORAR_DOCUMENTO=1 (CLAHE en la luminosidad, conserva el color)."""

    if not MEJORAR_DOCUMENTO:
        return imagen

    mejorada = imagen

    if ESCALA_DOCUMENTO_OCR != 1.0:

        mejorada = cv2.resize(
            imagen,
            None,
            fx=ESCALA_DOCUMENTO_OCR,
            fy=ESCALA_DOCUMENTO_OCR,
            interpolation=cv2.INTER_CUBIC
        )

    lab = cv2.cvtColor(mejorada, cv2.COLOR_BGR2LAB)

    l, a, b = cv2.split(lab)

    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))

    l = clahe.apply(l)

    return cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)


# ---------- Capturar documento (en un hilo) ----------

def capturar_documento(imagen, pp_structure, ocr_vivo):
    """Lee el documento y lo guarda. {"texto", "confianza", "id"} o None si no hay texto."""

    print()
    print("=" * 70)
    print("FOTOGRAFÍA CAPTURADA")
    print("=" * 70)

    # Guardar original

    CARPETA_CAPTURAS.mkdir(exist_ok=True)

    ruta = CARPETA_CAPTURAS / f"documento_{datetime.now():%Y%m%d_%H%M%S}.jpg"

    cv2.imwrite(str(ruta), imagen)

    print(f"Imagen guardada en: {ruta}")

    # Calidad

    nitidez = calcular_nitidez(imagen)

    print(f"Nitidez: {nitidez:.0f}")

    if nitidez < UMBRAL_NITIDEZ:

        print(
            f"AVISO: la imagen parece borrosa (nitidez {nitidez:.0f})."
        )

        hablar(
            "La imagen parece borrosa. "
            "Intenta de nuevo si no se lee bien."
        )

    print("Analizando documento con PP-StructureV3...")
    print("Esto puede tardar unos segundos.")
    print()

    try:

        textos_documento = []
        confianzas_documento = []

        imagen_ocr = preparar_imagen_documento(imagen)

        # Pausar el OCR en vivo

        with ocr_vivo.lock_inferencia:

            # Descarta el frame pendiente.
            ocr_vivo.limpiar()

            resultados = pp_structure.predict(imagen_ocr)

            for resultado in resultados:

                texto, confianzas = extraer_texto_documento(resultado)

                if texto:

                    textos_documento.append(texto)
                    confianzas_documento.extend(confianzas)

            # Descarta resultados viejos antes de soltar el lock.
            ocr_vivo.limpiar()

        # Separar palabras y puntuación pegadas por el OCR.
        texto_final = corregir_texto_ocr(
            "\n".join(textos_documento).strip()
        )

        if not texto_final:

            print("No se encontró texto en el documento.")

            hablar("No se encontró texto en el documento.")

            return None

        if confianzas_documento:

            confianza_promedio = (
                sum(confianzas_documento) / len(confianzas_documento)
            )

        else:

            confianza_promedio = 0.0

        # Mostrar

        print()
        print("=" * 70)
        print("TEXTO EXTRAÍDO DEL DOCUMENTO")
        print("=" * 70)
        print(texto_final)
        print("=" * 70)

        # Guardar

        id_generado = guardar_documento_mysql(
            texto_final,
            confianza_promedio
        )

        # Solo avisar; el documento se lee cuando lo pidan.

        if id_generado is not None:

            hablar("Documento guardado.")

            if CONTROL_STDIN:
                avisar_documento_guardado(id_generado)

        else:

            hablar(
                "Se leyó el documento, pero no se pudo guardar "
                "en la base de datos."
            )

        return {
            "texto": texto_final,
            "confianza": confianza_promedio,
            "id": id_generado,
        }

    except Exception as error:

        print()
        print("=" * 70)
        print("ERROR AL ANALIZAR EL DOCUMENTO")
        print("=" * 70)
        print(error)
        print("=" * 70)

        hablar("Ocurrió un error al analizar el documento.")

        ocr_vivo.limpiar()

        return None


def avisar_documento_guardado(id_generado):
    """Avisa a los comandos de voz, después de terminar de hablar."""

    while _hablante is not None and _hablante.esta_hablando():
        time.sleep(0.2)

    print(f"{MARCA_GUARDADO} {id_generado}", flush=True)


# ---------- PP-StructureV3 ----------

def crear_pp_structure():
    """Crea PP-StructureV3 sin los módulos que no hacen falta.
    Si un parámetro no existe en esta versión, se reintenta sin él.
    """

    opciones = {
        "lang": "es",
        "device": "gpu:0",

        # Corrección del documento
        "use_doc_orientation_classify": True,
        "use_doc_unwarping": True,
        "use_textline_orientation": True,

        # Módulos que no se necesitan para leer texto
        "use_formula_recognition": False,
        "use_seal_recognition": False,
        "use_chart_recognition": False,
        "use_table_recognition": USAR_TABLAS,
    }

    while True:

        try:

            return PPStructureV3(**opciones)

        except (TypeError, ValueError) as error:

            texto_error = str(error)

            quitado = False

            for clave in list(opciones):

                if clave in texto_error and clave.startswith("use_"):

                    print(f"Parámetro no soportado, se omite: {clave}")

                    opciones.pop(clave)

                    quitado = True

                    break

            if not quitado:
                raise


# ---------- Cámara ----------

def abrir_camara():

    cap, camara = camaras.abrir_camara()

    if cap is not None:
        print(f"Usando la {camara}")

    return cap


# ---------- Main ----------

# ---------- Órdenes por stdin ----------

TECLA_POR_ORDEN = {"capturar": 32, "callar": ord("s"), "salir": 27}

CONTROL_STDIN = "--control-stdin" in sys.argv
MARCA_GUARDADO = "@@DOCUMENTO_GUARDADO"

_ordenes = queue.Queue()


def leer_ordenes():

    for linea in sys.stdin:

        tecla = TECLA_POR_ORDEN.get(linea.strip())

        if tecla is not None:
            _ordenes.put(tecla)

    # Se cerró stdin: ya no hay quién nos controle.
    _ordenes.put(TECLA_POR_ORDEN["salir"])


def siguiente_tecla():
    """Tecla pulsada o, si no hay, la siguiente orden recibida."""

    tecla = cv2.waitKey(1) & 0xFF

    if tecla != 255:
        return tecla

    try:
        return _ordenes.get_nowait()
    except queue.Empty:
        return 255


def main():

    if CONTROL_STDIN:
        threading.Thread(target=leer_ordenes, daemon=True).start()

    print()
    print("=" * 70)
    print("VISION SOLIDARIA - DETECCIÓN DE TEXTO")
    print("=" * 70)
    print()
    print("ESPACIO -> Capturar documento")
    print("S       -> Callar la voz")
    print("ESC     -> Salir")
    print()

    if not DB_CONFIG["password"]:

        print(
            "AVISO: DB_PASSWORD no está definida. "
            "Define las variables de entorno o un archivo .env."
        )
        print()

    # OCR en vivo

    ocr_vivo = OCRTiempoReal()

    # PP-StructureV3

    print()
    print("Iniciando PP-StructureV3 para documentos...")
    print("Este modelo solamente se utilizará al presionar ESPACIO.")

    pp_structure = crear_pp_structure()

    print("PP-StructureV3 iniciado correctamente.")
    print()

    # Cámara

    cap = abrir_camara()

    if cap is None:

        print(
            "ERROR: No se encontró ninguna cámara que dé imagen "
            "(ni USB ni la de la laptop). Revisa que no la esté usando "
            "otro programa."
        )

        return

    ancho = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    alto = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    print(f"Resolución real: {ancho}x{alto}")

    camaras.crear_ventana("Vision Solidaria - Texto", ancho, alto)
    print()

    contador = 0

    analizando = threading.Event()

    def tarea_analisis(imagen):

        try:

            capturar_documento(imagen, pp_structure, ocr_vivo)

        finally:

            analizando.clear()

    hilo_analisis = None
    estaba_analizando = False

    try:

        while True:

            ret, frame = cap.read()

            if not ret:

                print("No se pudo obtener imagen.")

                break

            contador += 1

            if analizando.is_set():

                # La ventana sigue viva mientras se analiza.
                estaba_analizando = True

                mostrado = dibujar_textos(
                    frame,
                    [{
                        "texto": "Analizando documento...",
                        "x": 30,
                        "y": 70,
                    }]
                )

            else:

                if estaba_analizando:

                    estaba_analizando = False

                    ocr_vivo.limpiar()

                    print()
                    print("Volviendo al análisis en tiempo real...")

                if contador % CADA_N_FRAMES == 0:

                    ocr_vivo.enviar_frame(frame)

                mostrado = dibujar_textos(
                    frame,
                    ocr_vivo.obtener_resultados()
                )

            cv2.imshow("Vision Solidaria - Texto", mostrado)

            tecla = siguiente_tecla()

            # ESC

            if tecla == 27:

                break

            # S: callar

            elif tecla in (ord("s"), ord("S")):

                callar()

            # ESPACIO: capturar

            elif tecla == 32 and not analizando.is_set():

                print()
                print("Capturando documento...")

                callar()

                hablar("Capturando documento")

                # Se elige el frame más nítido de varios.
                imagen = mejor_frame(cap, frame)

                analizando.set()

                hilo_analisis = threading.Thread(
                    target=tarea_analisis,
                    args=(imagen,),
                    daemon=True
                )

                hilo_analisis.start()

    finally:

        ocr_vivo.detener()

        cap.release()

        cv2.destroyAllWindows()

    print()
    print("Programa finalizado.")


def salir_sin_colgarse(codigo=0):
    """Salir sin el cierre normal: si no, Paddle a veces se cuelga y deja la cámara ocupada."""

    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(codigo)


# ---------- Ejecutar ----------

if __name__ == "__main__":

    codigo = 0

    try:
        main()
    except KeyboardInterrupt:
        print("\nPrograma finalizado.")
    except BaseException:
        import traceback
        traceback.print_exc()
        codigo = 1

    salir_sin_colgarse(codigo)