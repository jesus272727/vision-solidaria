"""Comandos de voz: escucha el micrófono (Vosk, sin internet) y controla los módulos.

Cada módulo corre como proceso aparte en su propio venv. Todo se confirma
en voz alta con Piper.

Uso:
    .venv_voz/bin/python modulos/comandos_voz/comandos_voz.py [--camara 0] [--solo-escuchar]

Di "ayuda" para oír los comandos. Ctrl+C para salir.
"""

import argparse
import json
import os
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

RUTA_SCRIPT = Path(__file__).resolve().parent
RUTA_MODULOS = RUTA_SCRIPT.parent
RUTA_PROYECTO = RUTA_MODULOS.parent
CARPETA_MODELO = RUTA_SCRIPT / "modelo"

# Permite importar modulos/comun aunque se ejecute como script.
sys.path.insert(0, str(RUTA_MODULOS))

from comun import camaras, documentos  # noqa: E402
from comun.documentos import normalizar  # noqa: E402
from comun.voz import Hablante  # noqa: E402

# ---------- Comandos ----------

# acción -> frases que la activan. Frases de 2+ palabras = menos falsos positivos.
COMANDOS = {
    "objetos": ["detectar objetos", "buscar objetos"],
    "texto": ["detectar texto", "buscar texto"],
    "capturar": ["capturar documento", "tomar foto"],
    "leer": [
        "leer documento", "leer el documento",
        "escuchar documento", "reproducir documento",
    ],
    "leer_ultimo": ["leer último documento", "leer el último documento"],
    "documentos": ["qué documentos hay", "mis documentos"],
    "nombrar": ["poner nombre", "cambiar nombre"],
    "callar": ["silencio", "cállate"],
    "detener": ["detener módulo", "detener todo"],
    "ayuda": ["ayuda", "lista de comandos"],
    "salir": ["salir del programa", "cerrar programa"],
}

FRASES = {f: accion for accion, frases in COMANDOS.items() for f in frases}

TEXTO_AYUDA = (
    "Puedes decir: detectar objetos. Detectar texto. Capturar documento. "
    "Leer documento. Leer último documento. Qué documentos hay. "
    "Poner nombre. Silencio. Detener módulo. Salir del programa."
)

# Durante una pregunta siempre se puede cancelar o usar estos comandos.
FRASES_CANCELAR = ["cancelar"]
ACCIONES_QUE_INTERRUMPEN = ("callar", "detener", "salir")
FRASES_INTERRUPCION = FRASES_CANCELAR + [
    f for f, a in FRASES.items() if a in ACCIONES_QUE_INTERRUMPEN
]

# Solo "sí" (sin "si"): si están las dos, Vosk divide la confianza y nunca pasa el umbral.
FRASES_SI = ["sí"]
FRASES_NO = ["no"]
FRASES_ULTIMO = ["el último", "último"]

SIN_NOMBRE = (
    "El documento queda sin nombre. "
    "Puedes ponérselo después diciendo: poner nombre."
)

FRECUENCIA = 16000
TAM_BLOQUE = 4000  # 0,125 s de audio (16 bits mono)
CONFIANZA_MINIMA = 0.75
ESPERA_RESPUESTA = 20  # segundos que espera una respuesta tras preguntar
MAX_PALABRAS_NOMBRE = 8
MAX_NOMBRES_EN_LISTA = 10

LIBRE = "libre"  # pregunta que acepta cualquier frase (dictado)

MARCA_GUARDADO = "@@DOCUMENTO_GUARDADO"  # la imprime detector_texto.py
MARCA_OBJETO = "@@OBJETO"  # la imprime detector.py: "@@OBJETO silla a la izquierda"


# ---------- Reconocimiento ----------

class Oido:
    """Reconocedor de Vosk: comandos, lista corta de respuestas o dictado libre."""

    def __init__(self):

        from vosk import Model, SetLogLevel

        SetLogLevel(-1)

        if not (CARPETA_MODELO / "am").is_dir():
            raise FileNotFoundError(
                f"No se encontró el modelo de Vosk en {CARPETA_MODELO}.\n"
                "Descarga vosk-model-small-es-0.42 de "
                "https://alphacephei.com/vosk/models y descomprímelo ahí."
            )

        self.modelo = Model(str(CARPETA_MODELO))
        self._comandos = self._crear(sorted(FRASES))
        self._libre = None
        self._clave = None
        self.actual = self._comandos

    def _crear(self, frases=None):

        from vosk import KaldiRecognizer

        if frases is None:
            reconocedor = KaldiRecognizer(self.modelo, FRECUENCIA)
        else:
            gramatica = json.dumps(
                sorted(set(frases)) + ["[unk]"], ensure_ascii=False
            )
            reconocedor = KaldiRecognizer(self.modelo, FRECUENCIA, gramatica)

        reconocedor.SetWords(True)

        return reconocedor

    def usar(self, frases):
        """frases: None = comandos, LIBRE = dictado, tupla = respuestas válidas."""

        if frases == self._clave:
            return

        self._clave = frases

        if frases is None:
            self.actual = self._comandos
        elif frases == LIBRE:
            self._libre = self._libre or self._crear()
            self.actual = self._libre
        else:
            self.actual = self._crear(frases)

        self.actual.Reset()


def leer_resultado(resultado):
    """(texto, confianza) de un resultado de Vosk; confianza = la de la palabra más dudosa."""

    texto = resultado.get("text", "").strip()
    palabras = resultado.get("result", [])
    confianza = min((p.get("conf", 0.0) for p in palabras), default=0.0)

    return texto, confianza


def interpretar(resultado, umbral=CONFIANZA_MINIMA):
    """(acción o None, texto, confianza). Exige la frase exacta y buena confianza."""

    texto, confianza = leer_resultado(resultado)
    accion = FRASES.get(texto)

    if accion is None or confianza < umbral:
        return None, texto, confianza

    return accion, texto, confianza


def elegir_microfono():
    """Usa el micrófono de audífonos Bluetooth si hay; si no, el del sistema."""

    salida = subprocess.run(
        ["pactl", "list", "short", "sources"],
        capture_output=True, text=True, check=False,
    ).stdout

    for linea in salida.splitlines():

        campos = linea.split()

        if len(campos) > 1 and campos[1].startswith("bluez_input."):
            return campos[1]

    return None


def abrir_microfono(dispositivo=None):
    """
    Graba audio crudo con parecord y lo entrega por stdout.
    """

    if shutil.which("parecord") is None:
        raise RuntimeError("no está instalado parecord (pulseaudio-utils)")

    comando = [
        "parecord", "--raw", "--format=s16le", "--channels=1",
        f"--rate={FRECUENCIA}", "--latency-msec=100",
    ]

    if dispositivo:
        comando.append(f"--device={dispositivo}")

    return subprocess.Popen(comando, stdout=subprocess.PIPE)


# ---------- Preguntas ----------

class Pregunta:
    """Pregunta en voz alta que espera respuesta (frases, responder, al_vencer, al_cancelar)."""

    def __init__(self, frases, responder, al_vencer, al_cancelar):

        self.frases = frases
        self.responder = responder
        self.al_vencer = al_vencer
        self.al_cancelar = al_cancelar
        self.limite = time.monotonic() + ESPERA_RESPUESTA


# ---------- Control de los módulos ----------

def comando_modulo(entorno, script, *argumentos):

    return (
        [str(RUTA_PROYECTO / entorno / "bin" / "python"), "-u", str(script)]
        + list(argumentos)
    )


class Controlador:
    """Un solo módulo de cámara activo, la lectura en voz alta y la pregunta en curso."""

    def __init__(self, hablante, camara=None, umbral=CONFIANZA_MINIMA):

        self.hablante = hablante
        self.camara = camara
        self.umbral = umbral
        self.activo = None    # "objetos" | "texto" | None
        self.proceso = None
        self.lector = None
        # Lectura pendiente para cuando termine el aviso (None = ninguna).
        self.lector_pendiente = None
        self.pregunta = None
        self.guardados = queue.Queue()  # ids que avisa detector_texto.py
        self.objetos = queue.Queue()  # frases que avisa detector.py
        self.terminar = False


    def ejecutar(self, accion):

        getattr(self, f"_accion_{accion}")()

    def frases_esperadas(self):
        """None = comandos; si hay pregunta, sus respuestas."""

        if self.pregunta is None:
            return None

        if self.pregunta.frases == LIBRE:
            return LIBRE

        return tuple(self.pregunta.frases) + tuple(FRASES_INTERRUPCION)

    def revisar(self):
        """Se llama ~8 veces por segundo."""

        # ¿Se cerró solo el módulo? (p. ej. no abrió la cámara)
        if self.proceso is not None and self.proceso.poll() is not None:

            nombre = self._nombre_activo()
            self.proceso = None
            self.activo = None
            self.hablante.hablar(f"Se cerró la {nombre}.")

        self._decir_objetos()

        ocupado = self.hablante.esta_hablando() or self._lector_activo()

        # Leer hasta que acabe el aviso, para no encimar voces.
        if self.lector_pendiente is not None and not self.hablante.esta_hablando():

            argumentos, self.lector_pendiente = self.lector_pendiente, None
            self.lector = self._lanzar(
                comando_modulo(
                    ".venv_voz",
                    RUTA_MODULOS / "salida_voz" / "salida_voz.py",
                    *argumentos,
                ),
                RUTA_MODULOS / "salida_voz",
            )
            ocupado = True

        # El tiempo para responder cuenta desde que se terminó de hablar.
        if self.pregunta is not None:

            if ocupado:
                self.pregunta.limite = time.monotonic() + ESPERA_RESPUESTA

            elif time.monotonic() > self.pregunta.limite:
                pregunta, self.pregunta = self.pregunta, None
                print("(sin respuesta)")
                pregunta.al_vencer()

        # Documento recién capturado: preguntar su nombre.
        if self.pregunta is None and not ocupado:

            try:
                id_texto = self.guardados.get_nowait()
            except queue.Empty:
                return

            self._preguntar_nombre(id_texto)

    def responder(self, texto, confianza):
        """
        Recibe lo que se dijo mientras había una pregunta en curso.
        """

        pregunta = self.pregunta

        if not texto or "[unk]" in texto:
            if texto:
                print(f"(no entendí) {texto}")
            return

        # Con lista: misma confianza que los comandos. Dictado: se confirma con sí/no.
        if pregunta.frases != LIBRE and confianza < self.umbral:
            print(f"(poco seguro) {texto}  [confianza {confianza:.2f}]")
            self.hablante.hablar("No te entendí. Repite, por favor.")
            return

        print(f"RESPUESTA: {texto}  [confianza {confianza:.2f}]")

        self.pregunta = None

        if texto in FRASES_CANCELAR:
            self.hablante.hablar(pregunta.al_cancelar)
            return

        accion = FRASES.get(texto)

        if accion in ACCIONES_QUE_INTERRUMPEN:
            self.ejecutar(accion)
            return

        pregunta.responder(texto)

    def cerrar(self):

        self.pregunta = None
        self._parar_lector()
        self._parar_modulo()

    # ---------- Acciones ----------

    def _accion_objetos(self):

        argumentos = []

        if self.camara is not None:
            argumentos = ["--camara", str(self.camara)]

        self._iniciar(
            "objetos",
            comando_modulo(
                ".venv",
                RUTA_MODULOS / "detecion_objetos" / "detector.py",
                *argumentos,
            ),
        )

    def _accion_texto(self):

        self._iniciar(
            "texto",
            comando_modulo(
                ".venv_ocr",
                RUTA_MODULOS / "deteccion_texto" / "detector_texto.py",
                "--control-stdin",
            ),
        )

    def _accion_capturar(self):

        if self.activo != "texto":
            self.hablante.hablar("Primero di: detectar texto.")
            return

        self._enviar_orden("capturar")

    def _accion_leer(self):
        """
        Pregunta qué documento leer, de entre los que tienen nombre.
        """

        self._parar_lector()

        lista = self._consultar(documentos.listar_con_nombre)

        if lista is None:
            return

        if not lista:
            self._leer(None, "No hay documentos con nombre. "
                             "Leyendo el último documento.")
            return

        por_nombre = {normalizar(n): (i, n) for i, n, _ in lista}

        def responder(texto):

            if texto in FRASES_ULTIMO:
                self._leer(None, "Leyendo el último documento.")

            elif FRASES.get(texto) == "documentos":
                self._accion_documentos()
                self._accion_leer()

            elif normalizar(texto) in por_nombre:
                id_texto, nombre = por_nombre[normalizar(texto)]
                self._leer(id_texto, f"Leyendo {nombre}.")

        self._preguntar(
            "¿Cuál documento? Di su nombre, o di: el último.",
            [n for _, n, _ in lista] + FRASES_ULTIMO + COMANDOS["documentos"],
            responder,
        )

    def _accion_leer_ultimo(self):

        self._parar_lector()
        self._leer(None, "Leyendo el último documento.")

    def _accion_documentos(self):

        lista = self._consultar(documentos.listar_con_nombre)
        sin_nombre = self._consultar(documentos.contar_sin_nombre)

        if lista is None or sin_nombre is None:
            return

        partes = []

        if not lista:
            partes.append("No tienes documentos con nombre.")

        else:
            nombres = [n for _, n, _ in lista[:MAX_NOMBRES_EN_LISTA]]

            if len(lista) == 1:
                partes.append(f"Tienes un documento: {nombres[0]}.")
            elif len(lista) <= MAX_NOMBRES_EN_LISTA:
                partes.append(
                    f"Tienes {len(lista)} documentos: "
                    + ", ".join(nombres[:-1]) + " y " + nombres[-1] + "."
                )
            else:
                partes.append(
                    f"Tienes {len(lista)} documentos. Los más recientes son: "
                    + ", ".join(nombres) + "."
                )

        if sin_nombre == 1:
            partes.append("Hay uno sin nombre.")
        elif sin_nombre > 1:
            partes.append(f"Hay {sin_nombre} sin nombre.")

        self.hablante.hablar(" ".join(partes))

    def _accion_nombrar(self):

        fila = self._consultar(documentos.obtener_ultimo)

        if fila is None:
            if self._ultimo_error is None:  # el error ya se dijo
                self.hablante.hablar("No hay documentos guardados.")
            return

        id_texto, _, _, nombre = fila

        if nombre:
            texto = (f"El último documento se llama {nombre}. "
                     "¿Qué nombre nuevo le pongo?")
        else:
            texto = "¿Qué nombre le pongo al último documento?"

        self._preguntar_nombre(id_texto, texto, nombre)

    def _accion_callar(self):

        self.pregunta = None
        self.hablante.callar()
        self._parar_lector()

        if self.activo == "texto":
            self._enviar_orden("callar")

    def _accion_detener(self):

        if (self.activo is None and not self._lector_activo()
                and self.pregunta is None):
            self.hablante.hablar("No hay nada en marcha.")
            return

        self.cerrar()
        self.hablante.hablar("Detenido.")

    def _accion_ayuda(self):

        self.hablante.hablar(TEXTO_AYUDA)

    def _accion_salir(self):

        self.cerrar()
        self.hablante.hablar("Hasta luego.")
        self.terminar = True

    # ---------- Nombre de los documentos ----------

    def _preguntar_nombre(self, id_texto,
                          texto="¿Qué nombre le pongo al documento?",
                          nombre_actual=None):

        if nombre_actual:
            sin_cambio = f"El documento sigue llamándose {nombre_actual}."
        else:
            sin_cambio = SIN_NOMBRE

        def responder(nombre):

            nombre = " ".join(nombre.split()[:MAX_PALABRAS_NOMBRE])
            otro = self._consultar(documentos.buscar_por_nombre, nombre)

            if self._ultimo_error is not None:
                return

            if otro is not None and otro != id_texto:
                self._preguntar_nombre(
                    id_texto,
                    f"Ya hay un documento llamado {nombre}. Di otro nombre.",
                    nombre_actual,
                )
                return

            self._confirmar_nombre(id_texto, nombre, nombre_actual)

        self._preguntar(
            texto, LIBRE, responder,
            al_vencer=lambda: self.hablante.hablar(
                "No escuché un nombre. " + sin_cambio
            ),
            al_cancelar="Cancelado. " + sin_cambio,
        )

    def _confirmar_nombre(self, id_texto, nombre, nombre_actual=None):

        sin_cambio = (
            f"El documento sigue llamándose {nombre_actual}."
            if nombre_actual else SIN_NOMBRE
        )

        def responder(respuesta):

            if respuesta in FRASES_NO:
                self._preguntar_nombre(
                    id_texto, "Bien. Dime otro nombre.", nombre_actual
                )
                return

            if self._consultar(documentos.poner_nombre, id_texto, nombre):
                self.hablante.hablar(f"Listo. Se guardó como {nombre}.")

        self._preguntar(
            f"¿Lo guardo como {nombre}? Di sí o no.",
            FRASES_SI + FRASES_NO,
            responder,
            al_vencer=lambda: self.hablante.hablar(
                "No escuché respuesta. " + sin_cambio
            ),
            al_cancelar="Cancelado. " + sin_cambio,
        )

    # ---------- Auxiliares ----------

    def _preguntar(self, texto, frases, responder, al_vencer=None,
                   al_cancelar="Cancelado."):

        if al_vencer is None:
            al_vencer = lambda: self.hablante.hablar(  # noqa: E731
                "No escuché respuesta."
            )

        self.hablante.hablar(texto)
        self.pregunta = Pregunta(frases, responder, al_vencer, al_cancelar)

    def _consultar(self, funcion, *argumentos):
        """Llama a comun/documentos; si MySQL falla lo dice y devuelve None."""

        self._ultimo_error = None

        try:
            return funcion(*argumentos)

        except documentos.Error as error:
            print(f"ERROR DE MYSQL: {error}")
            self._ultimo_error = error
            self.hablante.hablar("No pude usar la base de datos.")
            return None

    _ultimo_error = None

    def _leer(self, id_texto, aviso):
        """Dice el aviso; revisar() lanza la lectura al terminar."""

        self.hablante.hablar(aviso)
        self.lector_pendiente = (
            [] if id_texto is None else ["--id", str(id_texto)]
        )

    def _nombre_activo(self):

        return {
            "objetos": "detección de objetos",
            "texto": "detección de texto",
        }[self.activo]

    def _lector_activo(self):

        return self.lector_pendiente is not None or (
            self.lector is not None and self.lector.poll() is None
        )

    def _iniciar(self, modulo, comando):

        # Si la cámara ya la usa el mismo módulo, no se reinicia.
        if self.activo == modulo and self.proceso.poll() is None:
            self.hablante.hablar("Ya está activa.")
            return

        self._parar_modulo()  # la cámara solo la puede usar uno

        # Usa la mejor cámara; si no hay, avisa antes de cargar el módulo.
        if self.camara is None and camaras.elegir_camara() is None:
            self.hablante.hablar(
                "No encontré ninguna cámara. "
                "Conecta una y vuelve a intentarlo."
            )
            return

        self.activo = modulo
        self.hablante.hablar(
            f"Iniciando {self._nombre_activo()}. Espera un momento."
        )

        es_texto = modulo == "texto"

        # Leer la salida de los detectores (documentos guardados / objetos vistos).
        self.proceso = self._lanzar(
            comando, Path(comando[2]).parent,
            entrada=es_texto, salida=True,
        )

        threading.Thread(
            target=self._leer_salida, args=(self.proceso,), daemon=True
        ).start()

    def _decir_objetos(self):
        """Dice los objetos avisados; se descartan si se está leyendo o preguntando."""

        frases = []

        while True:
            try:
                frases.append(self.objetos.get_nowait())
            except queue.Empty:
                break

        if not frases or self.pregunta is not None or self._lector_activo():
            return

        for frase in frases:
            self.hablante.hablar(frase)

    def _leer_salida(self, proceso):
        """Reenvía la salida de los detectores y toma sus avisos."""

        for linea in proceso.stdout:

            if linea.startswith(MARCA_OBJETO):
                frase = linea[len(MARCA_OBJETO):].strip()
                if frase:
                    self.objetos.put(frase)
                continue

            if linea.startswith(MARCA_GUARDADO):

                try:
                    self.guardados.put(int(linea.split()[1]))
                except (IndexError, ValueError):
                    pass

                continue

            sys.stdout.write(linea)
            sys.stdout.flush()

    def _lanzar(self, comando, carpeta, entrada=False, salida=False):
        """Grupo de procesos propio para poder cerrar también sus hijos."""

        entorno = dict(os.environ)

        if self.camara is not None:
            entorno["CAMARA"] = str(self.camara)

        return subprocess.Popen(
            comando,
            cwd=carpeta,
            env=entorno,
            stdin=subprocess.PIPE if entrada else subprocess.DEVNULL,
            stdout=subprocess.PIPE if salida else None,
            start_new_session=True,
            text=True,
        )

    def _enviar_orden(self, orden):

        try:
            self.proceso.stdin.write(orden + "\n")
            self.proceso.stdin.flush()
            return True
        except (BrokenPipeError, OSError, ValueError):
            return False

    def _parar_modulo(self):

        proceso, self.proceso = self.proceso, None
        self.activo = None
        self.objetos = queue.Queue()  # avisos viejos: ya no se dicen

        if proceso is None or proceso.poll() is not None:
            return

        # Pedirle salir primero para que libere la cámara.
        if proceso.stdin is not None:

            try:
                proceso.stdin.write("salir\n")
                proceso.stdin.flush()
                proceso.wait(timeout=8)
                return
            except (BrokenPipeError, OSError, ValueError,
                    subprocess.TimeoutExpired):
                pass

        self._matar_grupo(proceso)

    def _parar_lector(self):

        self.lector_pendiente = None
        proceso, self.lector = self.lector, None

        if proceso is not None and proceso.poll() is None:
            self._matar_grupo(proceso)

    @staticmethod
    def _matar_grupo(proceso):

        try:
            os.killpg(proceso.pid, signal.SIGTERM)
            proceso.wait(timeout=3)
        except subprocess.TimeoutExpired:
            os.killpg(proceso.pid, signal.SIGKILL)
            proceso.wait()
        except ProcessLookupError:
            pass


# ---------- Bucle de escucha ----------

def escuchar(oido, microfono, hablante, controlador, umbral,
             solo_escuchar=False):

    descartando = False

    while not controlador.terminar:

        datos = microfono.stdout.read(TAM_BLOQUE)

        if not datos:
            print("ERROR: se perdió el micrófono.")
            return 1

        controlador.revisar()
        oido.usar(controlador.frases_esperadas())

        # Leer el audio para no acumularlo, sin reconocerlo.
        if hablante.esta_hablando():
            descartando = True
            continue

        if descartando:
            descartando = False
            oido.actual.Reset()

        if not oido.actual.AcceptWaveform(datos):
            continue

        resultado = json.loads(oido.actual.Result())

        if controlador.pregunta is not None:
            texto, confianza = leer_resultado(resultado)
            controlador.responder(texto, confianza)
            continue

        accion, texto, confianza = interpretar(resultado, umbral)

        if not texto:
            continue

        if accion is None:
            print(f"(ignorado) {texto}  [confianza {confianza:.2f}]")
            continue

        print(f"COMANDO: {texto} -> {accion}  [confianza {confianza:.2f}]")

        if not solo_escuchar:
            controlador.ejecutar(accion)

    return 0


# ---------- Main ----------

def main():

    parser = argparse.ArgumentParser(
        description="Visión Solidaria - Comandos de voz"
    )
    parser.add_argument(
        "--camara", type=int, default=None,
        help="Índice de la cámara para los módulos (por defecto, la de mayor calidad).",
    )
    parser.add_argument(
        "--microfono", default=None,
        help=(
            "Nombre del micrófono en PulseAudio "
            "(por defecto, el de los audífonos Bluetooth o el del sistema)."
        ),
    )
    parser.add_argument(
        "--confianza", type=float, default=CONFIANZA_MINIMA,
        help=f"Confianza mínima de 0 a 1 (por defecto {CONFIANZA_MINIMA}).",
    )
    parser.add_argument(
        "--solo-escuchar", action="store_true",
        help="Muestra lo reconocido sin ejecutar nada (para probar el micrófono).",
    )
    args = parser.parse_args()

    if not 0.0 <= args.confianza <= 1.0:
        parser.error("--confianza debe estar entre 0 y 1")

    try:
        oido = Oido()
        nombre_microfono = args.microfono or elegir_microfono()
        microfono = abrir_microfono(nombre_microfono)
    except (FileNotFoundError, RuntimeError) as error:
        print(f"ERROR: {error}")
        return 1

    # Agrega la columna `nombre` a la tabla si todavía no existe.
    try:
        documentos.asegurar_columna_nombre()
    except documentos.Error as error:
        print(f"AVISO: no se pudo preparar la tabla de documentos: {error}")

    hablante = Hablante()
    controlador = Controlador(hablante, args.camara, args.confianza)

    print("=" * 70)
    print("VISION SOLIDARIA - COMANDOS DE VOZ   (Ctrl+C para salir)")
    print("=" * 70)
    print(f"Micrófono: {nombre_microfono or 'el predeterminado del sistema'}")

    if not args.solo_escuchar:
        hablante.hablar("Comandos de voz listos. Di ayuda para oír las opciones.")

    codigo = 0

    try:
        codigo = escuchar(
            oido, microfono, hablante, controlador,
            args.confianza, args.solo_escuchar,
        )

        # Deja terminar la despedida antes de cerrar.
        while hablante.esta_hablando():
            microfono.stdout.read(TAM_BLOQUE)

    except KeyboardInterrupt:
        print("\nSaliendo...")

    finally:
        controlador.cerrar()
        microfono.terminate()

    return codigo


if __name__ == "__main__":
    sys.exit(main())
