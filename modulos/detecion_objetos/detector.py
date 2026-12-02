"""Detector de objetos con YOLOE-26X (vocabulario abierto) + seguimiento BoT-SORT.

- Solo muestra objetos confirmados en varios frames.
- Dice dónde está cada uno: izquierda / centro / derecha.
- No repite: cada objeto se dice una vez por lugar. Se vuelve a decir si
  cambia de lugar, si desapareció OBJETOS_OLVIDAR segundos (30) o si la
  cámara apunta a otro lado.
- Imprime "@@OBJETO <frase>" para que los comandos de voz lo digan.
- Usa GPU si hay (FP16) y la mejor cámara (o --camara / CAMARA).
"""

import argparse
import logging
import os
import sys
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path

import cv2
import torch
from ultralytics import YOLOE

# Código compartido (modulos/comun): elección de la cámara.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from comun import camaras  # noqa: E402


log = logging.getLogger("vision_solidaria")


# ---------- Configuración ----------

@dataclass
class Config:
    confianza_deteccion: float = 0.15
    iou_nms: float = 0.70
    max_detecciones: int = 100
    tamano_imagen: int = 960
    tracker: str = "botsort.yaml"

    # Confirmación
    frames_confirmacion: int = 5
    confianza_minima: float = 0.45
    confianza_frame_minima: float = 0.25
    frames_validos_minimos: int = 4

    # Mantener objeto confirmado
    confianza_mantener: float = 0.30

    # Limpiar objetos que desaparecen
    frames_max_ausente: int = 30


# ---------- Clases: prompt de YOLOE -> nombre en pantalla ----------

CLASES = {

    # ---------- Personas ----------

    "person": "persona",

    # ---------- Muebles ----------

    "table": "mesa",
    "dining table": "mesa",
    "desk": "escritorio",
    "office chair": "silla",
    "chair": "silla",
    "sofa": "sofa",
    "couch": "sofa",
    "bench": "banca",

    # ---------- Computación ----------

    "computer": "computadora",
    "desktop computer": "computadora",
    "laptop computer": "laptop",
    "computer monitor": "monitor",
    "monitor": "monitor",
    "computer keyboard": "teclado",
    "keyboard": "teclado",
    "computer mouse": "mouse",
    "mouse": "mouse",
    "printer": "impresora",

    # ---------- Teléfonos y electrónica ----------

    "smartphone": "telefono",
    "cell phone": "telefono",
    "mobile phone": "telefono",
    "tablet": "tableta",
    "remote control": "control remoto",
    "television": "television",
    "tv": "television",
    "headphones": "audifonos",
    "earphones": "audifonos",
    "watch": "reloj",
    "smartwatch": "reloj inteligente",
    "camera": "camara",

    # ---------- Útiles y objetos de oficina ----------

    "book": "libro",
    "notebook": "cuaderno",
    "paper": "papel",
    "pencil": "lapiz",
    "pen": "pluma",
    "scissors": "tijeras",
    "backpack": "mochila",
    "handbag": "bolsa",
    "briefcase": "maletin",

    # ---------- Cocina ----------

    "bottle": "botella",
    "plastic bottle": "botella",
    "water bottle": "botella de agua",
    "glass": "vaso",
    "cup": "taza",
    "mug": "taza",
    "plate": "plato",
    "bowl": "tazon",
    "fork": "tenedor",
    "spoon": "cuchara",
    "knife": "cuchillo",
    "wine glass": "copa",

    # ---------- Contenedores ----------

    "box": "caja",
    "cardboard box": "caja de carton",
    "trash can": "bote de basura",
    "wastebasket": "papelera",
    "basket": "canasta",

    # ---------- Casa ----------

    "door": "puerta",
    "door handle": "manija",  # para "llévame a la puerta"
    "doorknob": "manija",
    "window": "ventana",
    "lamp": "lampara",
    "fan": "ventilador",
    "pillow": "almohada",
    "blanket": "cobija",
    "curtain": "cortina",
    "mirror": "espejo",

    # ---------- Transporte ----------

    "car": "automovil",
    "automobile": "automovil",
    "vehicle": "vehiculo",
    "bicycle": "bicicleta",
    "motorcycle": "motocicleta",
    "bus": "autobus",
    "truck": "camioneta",
    "suitcase": "maleta",

}


# ---------- Colores ----------

VERDE = (0, 255, 0)
NEGRO = (0, 0, 0)


# ---------- Estructura de detección ----------

@dataclass
class Deteccion:
    track_id: int
    clase: str
    nombre: str
    caja: tuple
    confirmado: bool
    promedio: float
    frames: int
    posicion: str


# ---------- Detector ----------

class DetectorObjetos:

    def __init__(
        self,
        ruta_modelo=None,
        config=None,
        on_confirmado=None
    ):

        self.cfg = config or Config()
        self.on_confirmado = on_confirmado

        # ---------- Modelo ----------

        if ruta_modelo is None:

            ruta_modelo = (
                Path(__file__).resolve().parents[2]
                / "modelos"
                / "yoloe-26x-seg.pt"
            )

        self.ruta_modelo = Path(ruta_modelo)

        if not self.ruta_modelo.exists():

            raise FileNotFoundError(
                f"No se encontró el modelo: "
                f"{self.ruta_modelo}"
            )

        # ---------- GPU / CPU ----------

        if torch.cuda.is_available():

            self.device = 0
            self.half = True

            nombre_dispositivo = (
                torch.cuda.get_device_name(0)
            )

        else:

            self.device = "cpu"
            self.half = False

            nombre_dispositivo = (
                "CPU (sin CUDA)"
            )

            log.warning(
                "CUDA no disponible: se usará CPU."
            )

        # ---------- Cargar modelo ----------

        log.info(
            "Cargando YOLOE-26X desde %s ...",
            self.ruta_modelo
        )

        self.modelo = YOLOE(
            str(self.ruta_modelo)
        )

        # ---------- Prompts ----------

        self.prompts = list(
            CLASES.keys()
        )

        try:

            self.modelo.set_classes(
                self.prompts
            )

        except TypeError:

            self.modelo.set_classes(
                self.prompts,
                self.modelo.get_text_pe(
                    self.prompts
                )
            )

        # ---------- Historial ----------

        n = self.cfg.frames_confirmacion

        self.historial = defaultdict(
            lambda: deque(maxlen=n)
        )

        self.confirmados = {}

        self.anunciados = set()

        self.ultima_vez = {}

        self.n_frame = 0

        # ---------- Información ----------

        log.info(
            "Detector listo | dispositivo: %s | "
            "imgsz: %d | tracker: %s",
            nombre_dispositivo,
            self.cfg.tamano_imagen,
            self.cfg.tracker
        )

        log.info(
            "Clases cargadas: %d",
            len(self.prompts)
        )

        log.info(
            "Confirmación: %d frames | "
            "promedio >= %.0f%%",
            n,
            self.cfg.confianza_minima * 100
        )

    # ---------- Detección + tracking ----------

    def detectar_y_seguir(self, frame):

        resultados = self.modelo.track(

            source=frame,

            conf=self.cfg.confianza_deteccion,

            iou=self.cfg.iou_nms,

            imgsz=self.cfg.tamano_imagen,

            device=self.device,

            half=self.half,

            persist=True,

            tracker=self.cfg.tracker,

            max_det=self.cfg.max_detecciones,

            agnostic_nms=False,

            verbose=False,
        )

        return resultados[0]

    # ---------- Procesar ----------

    def procesar(self, resultados):

        self.n_frame += 1

        detecciones = []

        cajas = resultados.boxes

        if (
            cajas is not None
            and len(cajas) > 0
            and cajas.is_track
        ):

            ancho = resultados.orig_shape[1]

            xyxy = (
                cajas.xyxy
                .cpu()
                .numpy()
                .astype(int)
            )

            clases = (
                cajas.cls
                .cpu()
                .numpy()
                .astype(int)
            )

            confs = (
                cajas.conf
                .cpu()
                .numpy()
            )

            ids = (
                cajas.id
                .cpu()
                .numpy()
                .astype(int)
            )

            # ---------- Cada objeto ----------

            for (
                caja,
                cls_id,
                conf,
                track_id
            ) in zip(
                xyxy,
                clases,
                confs,
                ids
            ):

                track_id = int(
                    track_id
                )

                clase = resultados.names.get(
                    int(cls_id),
                    "unknown"
                )

                self.ultima_vez[
                    track_id
                ] = self.n_frame

                # ---------- Verificar ----------

                confirmado, promedio = (
                    self._verificar(
                        track_id,
                        clase,
                        float(conf)
                    )
                )

                x1, y1, x2, y2 = (
                    int(v)
                    for v in caja
                )

                det = Deteccion(

                    track_id=track_id,

                    clase=clase,

                    nombre=CLASES.get(
                        clase,
                        clase
                    ),

                    caja=(
                        x1,
                        y1,
                        x2,
                        y2
                    ),

                    confirmado=confirmado,

                    promedio=promedio,

                    frames=len(
                        self.historial[
                            track_id
                        ]
                    ),

                    posicion=self._posicion(
                        (x1 + x2) / 2,
                        ancho
                    ),
                )

                detecciones.append(
                    det
                )

                # ---------- Avisar una sola vez ----------

                if (
                    confirmado
                    and track_id
                    not in self.anunciados
                ):

                    self.anunciados.add(
                        track_id
                    )

                    if self.on_confirmado:

                        self.on_confirmado(
                            det
                        )

        # ---------- Limpiar ----------

        self._limpiar()

        return detecciones

    # ---------- Posición ----------

    @staticmethod
    def _posicion(
        centro_x,
        ancho
    ):

        if centro_x < ancho / 3:
            return "izquierda"

        if centro_x > ancho * 2 / 3:
            return "derecha"

        return "centro"

    # ---------- Confirmar objeto ----------

    def _verificar(
        self,
        track_id,
        clase,
        confianza
    ):

        historial = (
            self.historial[track_id]
        )

        # ---------- Si cambió de clase ----------

        if (
            historial
            and historial[-1][0]
            != clase
        ):

            historial.clear()

            self.confirmados.pop(
                track_id,
                None
            )

            self.anunciados.discard(
                track_id
            )

        # ---------- Guardar ----------

        historial.append(
            (
                clase,
                confianza
            )
        )

        promedio = (
            sum(
                c
                for _, c
                in historial
            )
            / len(historial)
        )

        # ---------- Ya confirmado ----------

        if (
            self.confirmados.get(
                track_id
            )
            == clase
        ):

            if (
                promedio
                >= self.cfg.confianza_mantener
            ):

                return True, promedio

            self.confirmados.pop(
                track_id,
                None
            )

            return False, promedio

        # ---------- Nueva confirmación ----------

        if (

            len(historial)
            == historial.maxlen

            and sum(
                c
                >= self.cfg.confianza_frame_minima

                for _, c
                in historial
            )
            >= self.cfg.frames_validos_minimos

            and promedio
            >= self.cfg.confianza_minima

        ):

            self.confirmados[
                track_id
            ] = clase

            return True, promedio

        return False, promedio

    # ---------- Limpiar ----------

    def _limpiar(self):

        caducados = [

            tid

            for tid, frame
            in self.ultima_vez.items()

            if (
                self.n_frame
                - frame
                >= self.cfg.frames_max_ausente
            )
        ]

        for tid in caducados:

            self.ultima_vez.pop(
                tid,
                None
            )

            self.historial.pop(
                tid,
                None
            )

            self.confirmados.pop(
                tid,
                None
            )

            self.anunciados.discard(
                tid
            )

    # ---------- Etiqueta ----------

    @staticmethod
    def _etiqueta(
        frame,
        lineas,
        x,
        y,
        color
    ):

        fuente = (
            cv2.FONT_HERSHEY_SIMPLEX
        )

        escala = 0.6
        grosor = 2
        alto_linea = 24

        arriba = max(
            y
            - alto_linea * len(lineas)
            - 4,
            0
        )

        for i, linea in enumerate(
            lineas
        ):

            (
                (ancho_txt, _),
                _
            ) = cv2.getTextSize(
                linea,
                fuente,
                escala,
                grosor
            )

            y_sup = (
                arriba
                + i * alto_linea
            )

            y_inf = (
                y_sup
                + alto_linea
            )

            cv2.rectangle(
                frame,

                (
                    x,
                    y_sup
                ),

                (
                    x + ancho_txt + 8,
                    y_inf
                ),

                NEGRO,

                cv2.FILLED
            )

            cv2.putText(

                frame,

                linea,

                (
                    x + 4,
                    y_inf - 7
                ),

                fuente,

                escala,

                color,

                grosor,

                cv2.LINE_AA
            )

    # ---------- Dibujar ----------

    def dibujar(
        self,
        frame,
        detecciones
    ):

        for d in detecciones:

            # ---------- Solo objetos confirmados ----------

            if not d.confirmado:
                continue

            x1, y1, x2, y2 = (
                d.caja
            )

            color = VERDE
            grosor = 3

            lineas = [

                (
                    f"CONFIRMADO: "
                    f"{d.nombre} "
                    f"{d.promedio * 100:.0f}%"
                ),

                (
                    f"ID {d.track_id} | "
                    f"{d.posicion}"
                ),
            ]

            # ---------- Cuadro ----------

            cv2.rectangle(

                frame,

                (x1, y1),

                (x2, y2),

                color,

                grosor
            )

            # ---------- Texto ----------

            self._etiqueta(

                frame,

                lineas,

                x1,

                y1,

                color
            )

        return frame


# ---------- Aviso ----------

# Marca que leen los comandos de voz.
MARCA_OBJETO = "@@OBJETO"

# Segundos fuera de vista para volver a decirlo en el mismo lugar.
OLVIDAR_SEGUNDOS = float(os.getenv("OBJETOS_OLVIDAR", "30"))

# Segundos en un lugar antes de decirlo (evita brincar entre zonas).
ESTABLE_SEGUNDOS = 0.7

# Si se pierde menos que esto, cuenta como que siguió ahí.
HUECO_SEGUNDOS = 2.0

# Cuánto debe girar la cámara (fracción de la imagen) para que sea otra vista.
GIRO_VISTA_NUEVA = float(os.getenv("OBJETOS_GIRO", "0.25"))

# Pantalla sin acentos (OpenCV no los dibuja); voz con acentos.
PRONUNCIACION = {
    "audifonos": "audífonos",
    "autobus": "autobús",
    "automovil": "automóvil",
    "caja de carton": "caja de cartón",
    "camara": "cámara",
    "lampara": "lámpara",
    "lapiz": "lápiz",
    "maletin": "maletín",
    "sofa": "sofá",
    "tazon": "tazón",
    "telefono": "teléfono",
    "television": "televisión",
    "vehiculo": "vehículo",
}


def anunciar(det):

    lugar = (
        "al centro"
        if det.posicion == "centro"
        else f"a la {det.posicion}"
    )

    print(f"[AVISO] {det.nombre} {lugar}")

    nombre = PRONUNCIACION.get(det.nombre, det.nombre)
    print(f"{MARCA_OBJETO} {nombre} {lugar}", flush=True)


class Anunciador:
    """Decide qué decir, por (nombre, lugar) y no por id de seguimiento.

    Se dice cuando aparece en un lugar y se mantiene ESTABLE_SEGUNDOS, si:
    nunca se dijo ahí, lleva OLVIDAR_SEGUNDOS sin verse, o se movió y regresó.
    """

    def __init__(self, olvidar=OLVIDAR_SEGUNDOS, estable=ESTABLE_SEGUNDOS,
                 hueco=HUECO_SEGUNDOS):

        self.olvidar = olvidar
        self.estable = estable
        self.hueco = hueco

        # (nombre, lugar) -> datos de lo que se ve ahí
        self.lugares = {}

        # nombre -> (momento, lugar) del último anuncio de ese objeto
        self.ultimo_anuncio = {}

    def actualizar(self, detecciones, ahora=None):

        if ahora is None:
            ahora = time.monotonic()

        vistos = {}

        for det in detecciones:
            if det.confirmado:
                vistos.setdefault((det.nombre, det.posicion), det)

        for clave, det in vistos.items():

            nombre, lugar = clave
            info = self.lugares.get(clave)

            # ¿Nueva aparición en este lugar?
            if info is None or ahora - info["visto"] > self.hueco:

                anterior = None if info is None else info["visto"]
                info = {
                    "desde": ahora,
                    "visto": ahora,
                    "visto_antes": anterior,
                    "pendiente": True,
                }
                self.lugares[clave] = info

            info["visto"] = ahora

            if info["pendiente"] and ahora - info["desde"] >= self.estable:

                info["pendiente"] = False

                if self._toca_anunciar(nombre, lugar, info["visto_antes"],
                                       ahora):
                    self.ultimo_anuncio[nombre] = (ahora, lugar)
                    anunciar(det)

    def vista_nueva(self):
        """La cámara apunta a otro lado: olvidar lo dicho."""

        self.lugares.clear()
        self.ultimo_anuncio.clear()

    def _toca_anunciar(self, nombre, lugar, visto_antes, ahora):

        # Primera vez en este lugar, u olvidado.
        if visto_antes is None or ahora - visto_antes > self.olvidar:
            return True

        # Se dijo en otro lugar después: se movió y regresó.
        anuncio = self.ultimo_anuncio.get(nombre)

        return (
            anuncio is not None
            and anuncio[1] != lugar
            and anuncio[0] > visto_antes
        )


class MovimientoCamara:
    """Detecta cuando la cámara apunta a otro lado.

    Compara cada cuadro con una imagen de referencia: mide cuánto se desplazó
    toda la imagen (correlación de fase) o si dejó de parecerse varios cuadros.
    Si alguien se mueve frente a la cámara quieta, no cuenta.
    """

    TAMANO = (160, 90)
    RESPUESTA_MINIMA = 0.15  # confianza mínima de la medida del giro
    PARECIDO_MINIMO = 0.35  # correlación con la vista de referencia
    CUADROS_DISTINTOS = 8  # seguidos, para el giro grande o brusco

    def __init__(self, giro=GIRO_VISTA_NUEVA):

        self.giro = giro
        self.referencia = None
        self.distintos = 0
        self.ventana = cv2.createHanningWindow(self.TAMANO, cv2.CV_32F)

    def _preparar(self, frame):

        gris = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        chico = cv2.resize(gris, self.TAMANO, interpolation=cv2.INTER_AREA)

        return cv2.GaussianBlur(chico, (5, 5), 0).astype("float32")

    def medir(self, frame):
        """(desplazamiento, confianza, parecido) respecto a la referencia."""

        actual = self._preparar(frame)

        if self.referencia is None:
            self.referencia = actual
            return actual, 0.0, 1.0, 1.0

        # Copias: phaseCorrelate modifica las imágenes que recibe.
        (dx, dy), respuesta = cv2.phaseCorrelate(
            self.referencia.copy(), actual.copy(), self.ventana
        )

        ancho, alto = self.TAMANO
        giro = max(abs(dx) / ancho, abs(dy) / alto)

        parecido = float(cv2.matchTemplate(
            actual, self.referencia, cv2.TM_CCOEFF_NORMED
        )[0][0])

        return actual, giro, respuesta, parecido

    def actualizar(self, frame):
        """True cuando la cámara ya apunta a otro lado."""

        actual, giro, respuesta, parecido = self.medir(frame)

        girado = respuesta > self.RESPUESTA_MINIMA and giro > self.giro

        self.distintos = (
            self.distintos + 1 if parecido < self.PARECIDO_MINIMO else 0
        )

        if girado or self.distintos >= self.CUADROS_DISTINTOS:
            self.referencia = actual
            self.distintos = 0
            return True

        return False


# ---------- Main ----------

def main():

    parser = argparse.ArgumentParser(
        description=(
            "Visión Solidaria - "
            "Detector YOLOE-26X"
        )
    )

    parser.add_argument(
        "--camara",
        type=int,
        default=None,
        help=(
            "Índice de la cámara "
            "(por defecto, la de mayor calidad)."
        )
    )

    parser.add_argument(
        "--backend",
        choices=[
            "v4l2",
            "auto"
        ],
        default="v4l2",
        help=(
            "Backend de OpenCV."
        )
    )

    parser.add_argument(
        "--modelo",
        type=str,
        default=None,
        help=(
            "Ruta al modelo .pt."
        )
    )

    parser.add_argument(
        "--imgsz",
        type=int,
        default=None,
        help=(
            "Tamaño de inferencia."
        )
    )

    args = parser.parse_args()

    # ---------- Logging ----------

    logging.basicConfig(

        level=logging.INFO,

        format=(
            "%(asctime)s "
            "[%(levelname)s] "
            "%(message)s"
        ),

        datefmt="%H:%M:%S"
    )

    # ---------- Config ----------

    config = Config()

    if args.imgsz:

        config.tamano_imagen = (
            args.imgsz
        )

    # ---------- Detector ----------

    detector = DetectorObjetos(

        ruta_modelo=args.modelo,

        config=config,

        on_confirmado=None,  # los avisos los decide Anunciador
    )

    # ---------- Cámara ----------

    backend = (

        cv2.CAP_V4L2

        if args.backend == "v4l2"

        else cv2.CAP_ANY
    )

    camara, info_camara = camaras.abrir_camara(
        args.camara,
        backend
    )

    if camara is None:

        if args.camara is None:
            log.error(
                "No se encontró ninguna cámara que dé imagen "
                "(ni USB ni la de la laptop)."
            )
        else:
            log.error("No se pudo abrir la cámara %d.", args.camara)

        return

    log.info("Usando la %s", info_camara)

    camaras.crear_ventana(
        "Vision Solidaria - YOLOE-26X",
        info_camara.ancho,
        info_camara.alto
    )

    anunciador = Anunciador()
    movimiento = MovimientoCamara()

    ancho = int(
        camara.get(
            cv2.CAP_PROP_FRAME_WIDTH
        )
    )

    alto = int(
        camara.get(
            cv2.CAP_PROP_FRAME_HEIGHT
        )
    )

    log.info(
        "Cámara iniciada: "
        "%dx%d. Presiona Q para salir.",
        ancho,
        alto
    )

    # ---------- FPS ----------

    fps = 0.0

    t_anterior = (
        time.perf_counter()
    )

    # ---------- Bucle ----------

    try:

        while True:

            correcto, frame = (
                camara.read()
            )

            if not correcto:

                log.error(
                    "No se pudo "
                    "leer la cámara."
                )

                break

            # ---------- Detectar ----------

            resultados = (
                detector.detectar_y_seguir(
                    frame
                )
            )

            # ---------- Procesar ----------

            detecciones = (
                detector.procesar(
                    resultados
                )
            )

            if movimiento.actualizar(frame):
                log.info("La cámara apunta a otro lado.")
                anunciador.vista_nueva()

            anunciador.actualizar(
                detecciones
            )

            # ---------- Dibujar solo confirmados ----------

            frame = (
                detector.dibujar(
                    frame,
                    detecciones
                )
            )

            # ---------- FPS ----------

            t_actual = (
                time.perf_counter()
            )

            fps_instantaneo = (
                1.0
                / max(
                    t_actual
                    - t_anterior,
                    1e-6
                )
            )

            if fps == 0:

                fps = (
                    fps_instantaneo
                )

            else:

                fps = (
                    0.9 * fps
                    + 0.1
                    * fps_instantaneo
                )

            t_anterior = (
                t_actual
            )

            # ---------- Mostrar FPS ----------

            cv2.putText(

                frame,

                f"FPS: {fps:.1f}",

                (10, 25),

                cv2.FONT_HERSHEY_SIMPLEX,

                0.7,

                VERDE,

                2,

                cv2.LINE_AA
            )

            # ---------- Ventana ----------

            cv2.imshow(

                "Vision Solidaria - "
                "YOLOE-26X",

                frame
            )

            # ---------- Salir ----------

            if (
                cv2.waitKey(1) & 0xFF
                == ord("q")
            ):

                break

    finally:

        camara.release()

        cv2.destroyAllWindows()


# ---------- Ejecutar ----------

if __name__ == "__main__":
    main()