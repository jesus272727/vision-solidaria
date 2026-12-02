"""Comunicación entre la página web (servidor.py) y los trabajadores de cámara.

  módulo -> servidor: stdout, paquetes de 1 byte tipo + 4 bytes largo + datos
                      (F = imagen JPEG, J = evento JSON)
  servidor -> módulo: stdin, una orden por línea (capturar, pausar, salir...)

abrir() manda los print() a stderr, así que debe llamarse ANTES de importar
cv2, torch o paddle.
"""

import json
import os
import queue
import struct
import sys
import threading

TIPO_IMAGEN = b"F"
TIPO_EVENTO = b"J"
CABECERA = struct.Struct(">cI")


class Canal:

    def __init__(self):

        # Copia de la salida estándar original, solo para los paquetes.
        self._salida = os.fdopen(os.dup(1), "wb", buffering=0)

        # Todo lo demás que se imprima va a la salida de errores.
        os.dup2(2, 1)
        sys.stdout = sys.stderr

        self._lock = threading.Lock()
        self.ordenes = queue.Queue()
        self.cerrado = False

        threading.Thread(target=self._leer_ordenes, daemon=True).start()


    def _enviar(self, tipo, datos):

        if self.cerrado:
            return

        try:
            with self._lock:
                self._salida.write(CABECERA.pack(tipo, len(datos)) + datos)

        except (BrokenPipeError, OSError):
            # El servidor ya no existe: el bucle del módulo debe terminar.
            self.cerrado = True
            self.ordenes.put("salir")

    def imagen(self, jpeg):

        self._enviar(TIPO_IMAGEN, bytes(jpeg))

    def evento(self, tipo, **datos):

        datos["tipo"] = tipo
        self._enviar(
            TIPO_EVENTO, json.dumps(datos, ensure_ascii=False).encode()
        )

    def estado(self, texto, activo=False, error=False, pausado=False):
        """Estado que muestra la página. activo = hay video; pausado = sin detectar."""

        self.evento("estado", texto=texto, activo=activo, error=error,
                    pausado=pausado)

    def decir(self, texto, urgente=False):
        """Frase para leer en voz alta. urgente=True corta lo que se esté diciendo."""

        if urgente:
            self.evento("decir", texto=texto, urgente=True)
        else:
            self.evento("decir", texto=texto)


    def _leer_ordenes(self):

        for linea in sys.stdin:

            orden = linea.strip()

            if orden:
                self.ordenes.put(orden)

        # Se cerró la entrada: el servidor ya no existe.
        self.ordenes.put("salir")

    def siguiente_orden(self):

        try:
            return self.ordenes.get_nowait()
        except queue.Empty:
            return None


def abrir():

    return Canal()


def leer_paquete(datos):
    """(tipo, largo) de una cabecera."""

    return CABECERA.unpack(datos)
