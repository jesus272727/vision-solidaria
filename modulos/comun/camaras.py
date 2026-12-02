"""Elegir y abrir la cámara (la usan todos los módulos).

- ordenar_camaras(): de mejor a peor (más píxeles, luego más fps; a igual
  calidad, primero la USB). Las infrarrojas se ignoran.
- abrir_camara(indice=None): abre la pedida o la mejor que dé imagen.
- LectorCamara: lee la cámara en un hilo y entrega siempre el cuadro más nuevo.

Usa v4l2-ctl si está instalado; si no, prueba resoluciones con OpenCV.
La variable de entorno CAMARA=<número> fuerza una cámara.
"""

import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

FPS_MINIMO = 15

# Desde aquí la calidad es buena; con menos se usa igual pero se avisa.
PIXELES_BUENOS = 1280 * 720

# Formatos de las cámaras infrarrojas (solo gris).
FORMATOS_INFRARROJOS = {"GREY", "Y8", "Y10", "Y12", "Y16", "Y10B"}

# Resoluciones que se prueban con OpenCV cuando no hay v4l2-ctl.
RESOLUCIONES_PRUEBA = [
    (3840, 2160), (2560, 1440), (1920, 1080), (1280, 720), (640, 480),
]


@dataclass
class Camara:
    indice: int
    nombre: str
    ancho: int
    alto: int
    fps: float
    formato: str  # "MJPG", "YUYV", ...
    externa: bool = True

    @property
    def pixeles(self):
        return self.ancho * self.alto

    @property
    def buena_calidad(self):
        return self.pixeles >= PIXELES_BUENOS

    def __str__(self):
        return (
            f"cámara {self.indice} ({self.nombre}): "
            f"{self.ancho}x{self.alto} {self.formato} a {self.fps:g} fps"
            + (" [USB]" if self.externa else " [integrada de la laptop]")
        )


def _indices_video():

    indices = []

    for ruta in Path("/dev").glob("video*"):
        coincide = re.fullmatch(r"video(\d+)", ruta.name)
        if coincide:
            indices.append(int(coincide.group(1)))

    return sorted(indices)


def _nombre(indice):

    try:
        texto = Path(f"/sys/class/video4linux/video{indice}/name").read_text()
        return texto.strip()
    except OSError:
        return f"video{indice}"


def _es_externa(indice):
    """True si está en un USB removible (webcam). Si no se sabe, cuenta como externa."""

    try:
        interfaz = Path(f"/sys/class/video4linux/video{indice}/device").resolve()
        valor = (interfaz.parent / "removable").read_text().strip()
    except OSError:
        return True

    return valor != "fixed"


def _modos_v4l2(indice):
    """[(formato, ancho, alto, fps)] de /dev/videoN; vacía si no captura video."""

    salida = subprocess.run(
        ["v4l2-ctl", "-d", f"/dev/video{indice}", "--list-formats-ext"],
        capture_output=True, text=True, check=False, timeout=5,
    ).stdout

    modos = []
    formato = ancho = alto = None

    for linea in salida.splitlines():

        f = re.search(r"\[\d+\]: '(\w+)'", linea)
        if f:
            formato = f.group(1)
            continue

        t = re.search(r"Size: \w+ (\d+)x(\d+)", linea)
        if t:
            ancho, alto = int(t.group(1)), int(t.group(2))
            continue

        i = re.search(r"\(([\d.]+) fps\)", linea)
        if i and formato and ancho:
            modos.append((formato, ancho, alto, float(i.group(1))))

    return modos


def _mejor_modo(modos):

    modos = [m for m in modos if m[0] not in FORMATOS_INFRARROJOS]

    if not modos:
        return None

    fluidos = [m for m in modos if m[3] >= FPS_MINIMO] or modos

    # Más píxeles; luego más fps; luego preferir MJPG (más fps por USB).
    return max(fluidos, key=lambda m: (m[1] * m[2], m[3], m[0] == "MJPG"))


def _probar_opencv(indice):
    """
    Sin v4l2-ctl: abre la cámara y le pide resoluciones de mayor a menor.
    """

    import cv2

    cap = cv2.VideoCapture(indice, cv2.CAP_V4L2)

    try:
        if not cap.isOpened():
            return None

        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))

        for ancho, alto in RESOLUCIONES_PRUEBA:

            cap.set(cv2.CAP_PROP_FRAME_WIDTH, ancho)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, alto)

            if (int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) == ancho
                    and int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) == alto):
                ok, _ = cap.read()
                if ok:
                    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
                    return ("MJPG", ancho, alto, fps)

        ok, frame = cap.read()
        if ok:
            alto, ancho = frame.shape[:2]
            return ("MJPG", ancho, alto, cap.get(cv2.CAP_PROP_FPS) or 30.0)

        return None

    finally:
        cap.release()


def listar_camaras():

    con_v4l2 = shutil.which("v4l2-ctl") is not None
    camaras = []

    for indice in _indices_video():

        try:
            modo = (
                _mejor_modo(_modos_v4l2(indice)) if con_v4l2
                else _probar_opencv(indice)
            )
        except (OSError, subprocess.SubprocessError):
            modo = None

        if modo is None:
            continue

        formato, ancho, alto, fps = modo
        camaras.append(
            Camara(indice, _nombre(indice), ancho, alto, fps, formato,
                   _es_externa(indice))
        )

    return camaras


def _calidad(camara):

    fluida = camara.fps >= FPS_MINIMO

    return (fluida, camara.pixeles, camara.fps, camara.externa)


def ordenar_camaras(camaras=None):
    """Todas las cámaras, de mejor a peor."""

    if camaras is None:
        camaras = listar_camaras()

    return sorted(camaras, key=_calidad, reverse=True)


def elegir_camara():
    """La mejor cámara, o None si no hay."""

    camaras = ordenar_camaras()

    return camaras[0] if camaras else None


def indice_pedido(indice=None):
    """Índice pedido (argumento o CAMARA), o None para elegir solo."""

    if indice is not None:
        return indice

    valor = os.getenv("CAMARA", "").strip().lower()

    if valor in ("", "auto"):
        return None

    return int(valor)


def abrir_camara(indice=None, backend=None):
    """Abre la cámara en su mejor modo. Devuelve (cap, Camara) o (None, None)."""

    indice = indice_pedido(indice)

    if indice is not None:
        camara = next(
            (c for c in listar_camaras() if c.indice == indice),
            Camara(indice, _nombre(indice), 1280, 720, 30.0, "MJPG"),
        )
        return _abrir(camara, backend)

    for camara in ordenar_camaras():

        cap, abierta = _abrir(camara, backend)

        if cap is not None:

            if not abierta.buena_calidad:
                print(
                    f"AVISO: no hay una cámara de buena calidad; se usa la "
                    f"que hay ({abierta.ancho}x{abierta.alto})."
                )

            return cap, abierta

        print(f"AVISO: la {camara} no da imagen; se prueba otra.")

    return None, None


def _abrir(camara, backend=None):
    """Abre una cámara y comprueba que dé imagen. (cap, Camara) o (None, None)."""

    import cv2

    if backend is None:
        backend = cv2.CAP_V4L2

    cap = cv2.VideoCapture(camara.indice, backend)

    if not cap.isOpened():
        cap = cv2.VideoCapture(camara.indice)

    if not cap.isOpened():
        return None, None

    # Formato antes que resolución: en YUYV muchas no dan 1080p.
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*camara.formato))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, camara.ancho)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, camara.alto)
    cap.set(cv2.CAP_PROP_FPS, camara.fps)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

    # Lo que de verdad aceptó la cámara.
    camara.ancho = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    camara.alto = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    camara.fps = cap.get(cv2.CAP_PROP_FPS) or camara.fps

    # Si otro programa la usa, abre pero no da imagen. Se reintenta unos cuadros.
    for _ in range(10):
        correcto, _cuadro = cap.read()
        if correcto:
            return cap, camara

    cap.release()

    return None, None


def crear_ventana(nombre, ancho, alto, ancho_maximo=1280):
    """Ventana que quepa en la pantalla (solo cambia cómo se ve, no el análisis)."""

    import cv2

    escala = min(1.0, ancho_maximo / ancho)

    cv2.namedWindow(nombre, cv2.WINDOW_NORMAL | cv2.WINDOW_KEEPRATIO)
    cv2.resizeWindow(nombre, int(ancho * escala), int(alto * escala))


if __name__ == "__main__":

    lista = listar_camaras()

    if not lista:
        print("No se encontró ninguna cámara.")

    for c in lista:
        print(c)

    mejor = elegir_camara()
    if mejor:
        print(f"\nSe usará la {mejor}"
              + ("" if mejor.buena_calidad else " (calidad baja)"))
    else:
        print("\nNo se encontró ninguna cámara.")


# ---------- Lectura en un hilo ----------

def reducir(frame, ancho):
    """Reduce el cuadro al ancho pedido."""

    import cv2

    escala = ancho / frame.shape[1]

    if escala >= 1.0:
        return frame

    return cv2.resize(frame, None, fx=escala, fy=escala,
                      interpolation=cv2.INTER_LINEAR)


class LectorCamara:
    """Lee la cámara en otro hilo y guarda el cuadro más nuevo, reducido a `ancho`.

    Así el procesamiento no espera a la cámara ni pierde velocidad.
    El cuadro completo queda en `original` para guardar capturas.
    """

    def __init__(self, camara, ancho=None):

        self.camara = camara
        self.ancho = ancho
        self.original = None
        self._cuadro = None
        self._completo = None
        self._numero = 0
        self._entregado = 0
        self._fallo = False
        self._seguir = True
        self._aviso = threading.Condition()
        self._hilo = threading.Thread(target=self._leer, daemon=True)
        self._hilo.start()

    def _leer(self):

        while self._seguir:

            correcto, frame = self.camara.read()
            chico = None

            if correcto:
                chico = frame if self.ancho is None \
                    else reducir(frame, self.ancho)

            with self._aviso:

                if correcto:
                    self._cuadro = chico
                    self._completo = frame
                    self._numero += 1
                else:
                    self._fallo = True

                self._aviso.notify_all()

            if not correcto:
                return

    def leer(self, espera=5.0):
        """El siguiente cuadro nuevo, o None si se perdió la cámara."""

        with self._aviso:

            self._aviso.wait_for(
                lambda: self._numero != self._entregado or self._fallo,
                timeout=espera,
            )

            if self._numero == self._entregado:
                return None

            self._entregado = self._numero
            self.original = self._completo

            return self._cuadro

    def cerrar(self):

        self._seguir = False
        self._hilo.join(timeout=2.0)
        self.camara.release()
