"""Voz con Piper para todos los módulos.

    hablante.hablar("texto")                 # se encola
    hablante.hablar("texto", velocidad=1.3)  # esa frase más rápido
    hablante.callar()                        # corta y vacía la cola

Se genera frase por frase para que empiece a sonar enseguida.
"""

import os
import queue
import shutil
import subprocess
import threading
from pathlib import Path

RUTA_MODULOS = Path(__file__).resolve().parents[1]
CARPETA_VOCES = RUTA_MODULOS / "salida_voz" / "voces"
VOZ_POR_DEFECTO = "es_MX-claude-high"
HILOS_VOZ = 2


def nombre_voz():
    # Se lee al llamar, no al importar, para respetar el .env.
    return os.getenv("VOZ_MODELO", VOZ_POR_DEFECTO)


def cargar_voz(nombre=None):
    """Carga una voz de Piper. FileNotFoundError si no está descargada."""

    from piper import PiperVoice

    nombre = nombre or nombre_voz()
    modelo = CARPETA_VOCES / f"{nombre}.onnx"

    if not modelo.exists():
        raise FileNotFoundError(
            f"No se encontró la voz {modelo}.\n"
            f"Descárgala con:\n"
            f"  python -m piper.download_voices {nombre} "
            f"--data-dir {CARPETA_VOCES}"
        )

    voz = PiperVoice.load(str(modelo))

    # Solo 2 hilos y sin "spin": casi igual de rápido y no traba la cámara ni el navegador.
    import onnxruntime

    opciones = onnxruntime.SessionOptions()
    opciones.intra_op_num_threads = HILOS_VOZ
    opciones.inter_op_num_threads = 1
    opciones.add_session_config_entry("session.intra_op.allow_spinning", "0")

    voz.session = onnxruntime.InferenceSession(
        str(modelo), sess_options=opciones,
        providers=["CPUExecutionProvider"],
    )

    return voz


def config_velocidad(velocidad=1.0):
    """
    velocidad > 1 habla más rápido, < 1 más lento.
    """

    from piper import SynthesisConfig

    return SynthesisConfig(length_scale=1.0 / velocidad)


def comando_reproductor_raw(frecuencia):
    """Comando que reproduce PCM 16 bits mono desde stdin."""

    if shutil.which("aplay"):
        return ["aplay", "-q", "-t", "raw", "-f", "S16_LE",
                "-c", "1", "-r", str(frecuencia), "-"]

    if shutil.which("paplay"):
        return ["paplay", "--raw", "--format=s16le",
                "--channels=1", f"--rate={frecuencia}"]

    return None


class Hablante:
    """Controla la voz en su propio hilo. Si falta Piper, solo imprime."""

    def __init__(self, velocidad=1.0):

        self.velocidad = velocidad
        self._cola = queue.Queue()

        # Cada callar() sube la generación y descarta lo encolado antes.
        self._generacion = 0
        self._lock = threading.Lock()
        self._proceso = None

        threading.Thread(target=self._trabajar, daemon=True).start()


    def hablar(self, texto, velocidad=None):
        """velocidad: solo para esta frase."""

        print(f"[VOZ] {texto}")

        with self._lock:
            self._cola.put((self._generacion, texto, velocidad))

    def esta_hablando(self):

        # Lo que está en cola más lo que se está leyendo.
        return self._cola.unfinished_tasks > 0

    def callar(self):

        with self._lock:

            self._generacion += 1

            while True:
                try:
                    self._cola.get_nowait()
                    self._cola.task_done()
                except queue.Empty:
                    break

            proceso = self._proceso

        if proceso is not None and proceso.poll() is None:
            proceso.kill()


    def _trabajar(self):

        try:
            voz = cargar_voz()
            configs = {}
            comando = comando_reproductor_raw(voz.config.sample_rate)

            if comando is None:
                raise RuntimeError("no hay aplay ni paplay")

        except Exception as error:
            print(f"[VOZ] Desactivada: {error}")
            voz = None

        while True:

            generacion, texto, velocidad = self._cola.get()

            try:
                if voz is not None and generacion == self._generacion:
                    velocidad = velocidad or self.velocidad
                    if velocidad not in configs:
                        configs[velocidad] = config_velocidad(velocidad)
                    self._decir(voz, configs[velocidad], comando,
                                generacion, texto)

            except Exception as error:
                print(f"[VOZ] Error al hablar: {error}")

            finally:
                self._cola.task_done()

    def _decir(self, voz, config, comando, generacion, texto):

        with self._lock:

            if generacion != self._generacion:
                return

            self._proceso = subprocess.Popen(
                comando,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            proceso = self._proceso

        try:
            for trozo in voz.synthesize(texto, syn_config=config):

                if generacion != self._generacion:
                    break

                proceso.stdin.write(trozo.audio_int16_bytes)
                proceso.stdin.flush()

        except (BrokenPipeError, OSError):
            pass  # callar() cerró el reproductor

        finally:
            try:
                proceso.stdin.close()
            except OSError:
                pass

            proceso.wait()

            with self._lock:
                if self._proceso is proceso:
                    self._proceso = None
