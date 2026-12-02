"""Comandos de voz para la página web (lo lanza servidor.py con .venv_voz).

Escucha con Vosk y solo avisa al servidor qué oyó; la página lo ejecuta
igual que con la tecla.

Modos: comandos (normal), frases (lista corta de respuestas), libre (dictado).
Mientras habla el asistente solo escucha "silencio" / "cállate".

Órdenes por stdin: mudo, mudo largo, oye, modo comandos|libre|frases [json], salir.
Avisos: comando {accion, texto}, respuesta {texto, confianza}, no_entendi {}.
"""

import difflib
import json
import sys
import time
from pathlib import Path

RUTA_MODULOS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RUTA_MODULOS))
sys.path.insert(0, str(RUTA_MODULOS / "comandos_voz"))

from comun import canal_web  # noqa: E402

# Antes de importar Vosk.
canal = canal_web.abrir()

import comandos_voz as cv  # noqa: E402

# acción (la que entiende app.js) -> frases
COMANDOS_WEB = {
    "inicio": ["ir al inicio", "volver al inicio", "inicio"],
    "objetos": [
        "detectar objetos", "buscar objetos", "detector de objetos",
        "abrir detector de objetos",
    ],
    "texto": [
        "detectar texto", "buscar texto", "lector de texto",
        "detector de texto", "abrir detector de texto", "abrir lector de texto",
    ],
    "configuracion": ["abrir configuración", "configuración"],
    "documentos": ["mis documentos", "abrir documentos"],
    "guia": ["modo guía", "abrir modo guía", "activar modo guía"],
    "guiar": ["guíame", "guiar camino", "activar guía de camino"],
    "no_guiar": [
        "dejar de guiar", "ya no me guíes", "desactivar guía de camino",
    ],
    "donde": ["por dónde voy", "por dónde camino", "hacia dónde voy"],
    "describir": [
        "qué hay al frente", "qué hay enfrente", "qué hay adelante",
        "describir",
    ],
    "lista_documentos": ["qué documentos hay", "cuáles documentos hay"],
    "buscar_documento": [
        "buscar documento", "buscar un documento", "busca un documento",
    ],
    "capturar": [
        "capturar", "tomar foto", "capturar imagen",
        "capturar documento", "capturar texto",
    ],
    "pausar": ["pausar detección", "pausar guía", "pausar"],
    "reanudar": ["reanudar detección", "reanudar guía", "reanudar"],
    "leer": ["leer texto", "leer en voz alta"],
    "leer_documento": [
        "leer documento", "leer el documento", "escuchar documento",
    ],
    "leer_ultimo": ["leer último documento", "leer el último documento"],
    "nombrar": ["poner nombre", "cambiar nombre"],
    "ir": ["llévame", "llévame a un objeto", "ir a un objeto"],
    "cancelar_ir": ["cancelar destino", "dejar de buscar", "ya no me lleves"],
    "callar": ["silencio", "cállate"],
    "ayuda": ["ayuda", "lista de comandos"],
    "desactivar": [
        "desactivar comandos", "apagar comandos", "desactivar voz",
    ],
}

FRASES = {f: a for a, frases in COMANDOS_WEB.items() for f in frases}
FRASES_CALLAR = COMANDOS_WEB["callar"]

# Siempre se pueden decir durante una pregunta.
FRASES_PREGUNTA = ["cancelar"] + FRASES_CALLAR

# Más exigente mientras habla el asistente (oye su propia voz). 0.9 perdía "cállate" reales.
CONFIANZA_CALLAR = 0.75

# Confianza mínima según cómo se encontró la frase.
CONFIANZA_EXACTA = 0.6       # se oyó justo la frase (de una palabra)
CONFIANZA_EXACTA_VARIAS = 0.5  # se oyó justo la frase, de 2+ palabras
                               # (con audífonos Bluetooth llegaba con 0.51)
CONFIANZA_DENTRO = 0.7       # la frase (2+ palabras) vino con palabras de más
CONFIANZA_DENTRO_UNA = 0.85  # igual, pero frase de una sola palabra
CONFIANZA_PARECIDA = 0.65    # se oyó algo muy parecido a la frase
PARECIDO_MINIMO = 0.86       # difflib: 1 = idéntica


def palabras_de(resultado):
    """[(palabra, confianza)] sin "[unk]" ni palabras repetidas seguidas."""

    palabras = []

    for p in resultado.get("result", []):

        palabra = p.get("word", "")
        confianza = p.get("conf", 0.0)

        if not palabra or palabra == "[unk]":
            continue

        if palabras and palabras[-1][0] == palabra:
            palabras[-1] = (palabra, max(confianza, palabras[-1][1]))
            continue

        palabras.append((palabra, confianza))

    return palabras


def buscar_frase(palabras, frases, exacta=CONFIANZA_EXACTA):
    """(frase, confianza) de lo que se dijo, o (None, confianza).

    1. Exacta. 2. Dentro de lo oído ("eh pausar guía"). 3. Muy parecida.
    """

    if not palabras:
        return None, 0.0

    texto = " ".join(p for p, _ in palabras)
    confianza = min(c for _, c in palabras)

    # 1. Exacta
    if texto in frases:
        if len(palabras) > 1:
            exacta = min(exacta, CONFIANZA_EXACTA_VARIAS)
        return (texto, confianza) if confianza >= exacta else (None, confianza)

    # 2. Dentro
    encontradas = {}
    solo = [p for p, _ in palabras]

    for frase in frases:
        partes = frase.split()
        n = len(partes)
        umbral = CONFIANZA_DENTRO if n > 1 else CONFIANZA_DENTRO_UNA

        for i in range(len(solo) - n + 1):
            if solo[i:i + n] == partes:
                c = min(c for _, c in palabras[i:i + n])
                if c >= umbral and c > encontradas.get(frase, -1):
                    encontradas[frase] = c

    if encontradas:
        # La frase más larga; si hay de acciones distintas, es ambiguo.
        mejor = max(encontradas, key=lambda f: (len(f.split()), encontradas[f]))
        acciones = {FRASES.get(f, f) for f in encontradas if f not in mejor}
        acciones.discard(FRASES.get(mejor, mejor))
        if not acciones:
            return mejor, encontradas[mejor]
        return None, confianza

    # 3. Parecida (solo frases largas, para no confundir palabras cortas).
    if len(texto) >= 8 and confianza >= CONFIANZA_PARECIDA:
        parecidas = sorted(
            ((difflib.SequenceMatcher(None, texto, f).ratio(), f)
             for f in frases),
            reverse=True,
        )
        (r1, f1), (r2, f2) = parecidas[0], (parecidas[1] if len(parecidas) > 1 else (0, ""))
        if r1 >= PARECIDO_MINIMO and (
                r1 - r2 >= 0.05 or FRASES.get(f1, f1) == FRASES.get(f2, f2)):
            return f1, confianza

    return None, confianza


def crear(modelo, frases=None):
    """
    frases=None: dictado libre (sin gramática).
    """

    from vosk import KaldiRecognizer

    if frases is None:
        reconocedor = KaldiRecognizer(modelo, cv.FRECUENCIA)
    else:
        gramatica = json.dumps(sorted(set(frases)) + ["[unk]"],
                               ensure_ascii=False)
        reconocedor = KaldiRecognizer(modelo, cv.FRECUENCIA, gramatica)

    reconocedor.SetWords(True)

    return reconocedor


class Oido:
    """Reconocedor según el modo, más el de "solo callar"."""

    def __init__(self, modelo):

        self.modelo = modelo
        self.comandos = crear(modelo, FRASES)
        self.solo_callar = crear(modelo, FRASES_CALLAR)
        self._libre = None
        self.modo = "comandos"
        self.normal = self.comandos
        self.mudo = None          # None | "corto" | "largo"
        self.respuestas = set()   # respuestas válidas en modo "frases"

    @property
    def actual(self):

        return self.solo_callar if self.mudo else self.normal

    def callar(self, mudo):
        """mudo: None (escucha), "corto" o "largo" (solo "silencio")."""

        if mudo != self.mudo:
            self.mudo = mudo
            self.actual.Reset()

    def poner_modo(self, texto):
        """
        texto: "comandos", "libre" o 'frases ["sí", "no"]'.
        """

        modo, _, resto = texto.partition(" ")

        if modo == "comandos":
            self.normal = self.comandos

        elif modo == "libre":
            self._libre = self._libre or crear(self.modelo)
            self.normal = self._libre

        elif modo == "frases":
            try:
                frases = [f for f in json.loads(resto) if isinstance(f, str)]
            except json.JSONDecodeError:
                return
            # También comandos, para salir de la pregunta diciendo otra cosa.
            self.respuestas = set(frases) | set(FRASES_PREGUNTA)
            self.normal = crear(self.modelo,
                                frases + FRASES_PREGUNTA + list(FRASES))

        else:
            return

        self.modo = modo
        self.normal.Reset()
        print(f"Comandos de voz: ahora se espera {modo}")


def atender(oido, resultado):
    """Decide qué hacer con lo que se oyó y avisa al servidor."""

    palabras = palabras_de(resultado)
    if not palabras:
        return

    texto = " ".join(p for p, _ in palabras)

    # Mientras habla el asistente solo se escucha "silencio" / "cállate".
    if oido.mudo:
        frase, confianza = buscar_frase(palabras, FRASES_CALLAR,
                                        exacta=CONFIANZA_CALLAR)
        if frase:
            print(f"COMANDO DE VOZ: {frase} (mientras hablaba)  "
                  f"[confianza {confianza:.2f}]")
            canal.evento("comando", accion="callar", texto=frase)
        else:
            print(f"(voz ignorada mientras hablaba) {texto}  "
                  f"[confianza {confianza:.2f}]")
        return

    if oido.modo == "comandos":

        frase, confianza = buscar_frase(palabras, FRASES)

        if frase is None:
            print(f"(voz ignorada) {texto}  [confianza {confianza:.2f}]")
            return

        accion = FRASES[frase]
        extra = "" if frase == texto else f" (oí: {texto})"
        print(f"COMANDO DE VOZ: {frase} -> {accion}{extra}  "
              f"[confianza {confianza:.2f}]")
        canal.evento("comando", accion=accion, texto=frase)
        return

    confianza = min(c for _, c in palabras)

    # Con lista: primero las respuestas válidas.
    if oido.modo == "frases":
        respuesta, conf_r = buscar_frase(palabras, oido.respuestas)
        if respuesta:
            print(f"RESPUESTA DE VOZ: {respuesta}  [confianza {conf_r:.2f}]")
            canal.evento("respuesta", texto=respuesta,
                         confianza=round(conf_r, 2))
            return

    # Un comando durante una pregunta la cancela.
    frase, conf_c = buscar_frase(palabras, FRASES)
    if frase and FRASES[frase] != "callar" and not (
            oido.modo == "frases" and frase in oido.respuestas):
        accion = FRASES[frase]
        print(f"COMANDO DE VOZ (durante pregunta): {frase} -> {accion}  "
              f"[confianza {conf_c:.2f}]")
        canal.evento("comando", accion=accion, texto=frase)
        return

    if oido.modo == "frases":
        print(f"(respuesta poco segura) {texto}  [confianza {confianza:.2f}]")
        canal.evento("no_entendi")
        return

    # Dictado libre: la página pide confirmar con sí / no.
    print(f"RESPUESTA DE VOZ: {texto}  [confianza {confianza:.2f}]")
    canal.evento("respuesta", texto=texto, confianza=round(confianza, 2))


SEGUNDOS_REVISAR_MICROFONO = 2.0


def cambiar_microfono(oido, microfono, nuevo):
    """Cambia al micrófono "nuevo" (None = el del sistema)."""

    microfono.terminate()
    try:
        microfono.wait(timeout=2)
    except Exception:
        microfono.kill()

    print(f"Comandos de voz: cambio al micrófono "
          f"{nuevo or 'predeterminado del sistema'}")

    # Lo pendiente era del micrófono anterior.
    oido.actual.Reset()

    return nuevo, cv.abrir_microfono(nuevo)


def main():

    canal.estado("Cargando el reconocimiento de voz…")

    try:
        from vosk import Model, SetLogLevel

        SetLogLevel(-1)

        if not (cv.CARPETA_MODELO / "am").is_dir():
            raise FileNotFoundError(
                f"no está el modelo de Vosk en {cv.CARPETA_MODELO}"
            )

        oido = Oido(Model(str(cv.CARPETA_MODELO)))

        nombre_microfono = cv.elegir_microfono()
        microfono = cv.abrir_microfono(nombre_microfono)
        revisado = time.monotonic()

    except Exception as error:
        print(f"ERROR (comandos de voz): {error}")
        canal.estado("No pude usar el micrófono.", error=True)
        return 1

    print(f"Comandos de voz: micrófono "
          f"{nombre_microfono or 'predeterminado del sistema'}")

    canal.estado("Escuchando", activo=True)

    try:
        while True:

            orden = canal.siguiente_orden()

            while orden is not None:

                if orden == "salir":
                    return 0

                if orden == "oye":
                    oido.callar(None)

                elif orden in ("mudo", "mudo largo"):
                    oido.callar("largo" if orden == "mudo largo" else "corto")

                elif orden.startswith("modo "):
                    oido.poner_modo(orden[len("modo "):])

                orden = canal.siguiente_orden()

            # Si se conectan/desconectan audífonos Bluetooth, cambiar de micrófono solo.
            if time.monotonic() - revisado >= SEGUNDOS_REVISAR_MICROFONO:
                revisado = time.monotonic()
                nuevo = cv.elegir_microfono()
                if nuevo != nombre_microfono:
                    nombre_microfono, microfono = cambiar_microfono(
                        oido, microfono, nuevo)

            datos = microfono.stdout.read(cv.TAM_BLOQUE)

            if not datos:
                # Desapareció el micrófono: usar el que haya.
                time.sleep(0.5)
                nuevo = cv.elegir_microfono()
                nombre_microfono, microfono = cambiar_microfono(
                    oido, microfono, nuevo)
                datos = microfono.stdout.read(cv.TAM_BLOQUE)

                if not datos:
                    canal.estado("Se perdió el micrófono.", error=True)
                    return 1

            reconocedor = oido.actual

            if reconocedor.AcceptWaveform(datos):
                atender(oido, json.loads(reconocedor.Result()))

    finally:
        microfono.terminate()


if __name__ == "__main__":
    sys.exit(main())
