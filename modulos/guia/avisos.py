"""Modo guía: qué se dice y cuándo (solo lógica, sin modelos).

- frase_objeto("silla", 1.4, "centro") -> "silla a un metro y medio al frente"
- Suavizador: mediana de las últimas distancias de cada objeto.
- AvisoObstaculo: el "Detente" cuando hay algo cerca al frente.
- Acercamiento: repetir un objeto cuando se acercó bastante.

GUIA_DISTANCIA_ALTO = metros para decir "Detente" (1.2).
"""

import os
import time
from collections import deque
from statistics import median


# ---------- Configuración ----------

# A menos de esto en el corredor se dice "Detente".
DISTANCIA_ALTO = float(os.getenv("GUIA_DISTANCIA_ALTO", "1.2"))

# A menos de esto se dice "muy cerca" en lugar de la distancia.
MUY_CERCA = 0.5

# Hasta aquí se redondea a medio metro; más lejos, a metros enteros.
MEDIOS_HASTA = 3.0

# Más lejos no se dice el número (ya no es fiable).
LEJOS = 10

NUMEROS = [
    "cero", "un", "dos", "tres", "cuatro", "cinco", "seis", "siete",
    "ocho", "nueve", "diez",
]

LUGARES = {
    "centro": "al frente",
    "izquierda": "a tu izquierda",
    "derecha": "a tu derecha",
}


# ---------- Frases ----------

def redondear(metros):
    """Distancia como se dice: 0 = muy cerca; de medio en medio hasta 3 m, luego enteros."""

    if metros < MUY_CERCA:
        return 0.0

    if metros < MEDIOS_HASTA:
        return max(0.5, int(metros * 2 + 0.5) / 2)

    return float(int(metros + 0.5))


def frase_distancia(metros):
    """1.4 -> "a un metro y medio"; 0.3 -> "muy cerca"."""

    valor = redondear(metros)

    if valor == 0:
        return "muy cerca"

    if valor > LEJOS:
        return f"a más de {NUMEROS[LEJOS]} metros"

    enteros = int(valor)
    medio = valor - enteros >= 0.5

    if enteros == 0:
        return "a medio metro"

    texto = f"a {NUMEROS[enteros]} " + ("metro" if enteros == 1 else "metros")

    return texto + " y medio" if medio else texto


def frase_lugar(posicion):

    return LUGARES.get(posicion, "al frente")


def frase_objeto(nombre, metros, posicion):
    """
    "silla a un metro al frente", "puerta a tres metros a tu izquierda".
    """

    return f"{nombre} {frase_distancia(metros)} {frase_lugar(posicion)}"


def distancia_corta(metros):
    """
    Para la pantalla: "1.5 m", "<0.5 m", ">10 m".
    """

    valor = redondear(metros)

    if valor == 0:
        return f"<{MUY_CERCA:g} m"

    if valor > LEJOS:
        return f">{LEJOS} m"

    return f"{valor:g} m"


def enumerar(partes):
    """
    ["a", "b", "c"] -> "a, b y c"
    """

    if len(partes) <= 1:
        return "".join(partes)

    return ", ".join(partes[:-1]) + " y " + partes[-1]


# ---------- Distancia estable de cada objeto ----------

class Suavizador:
    """Mediana de las últimas medidas de cada objeto (un cuadro malo no cambia nada)."""

    def __init__(self, medidas=5, cuadros_olvidar=60):

        self.medidas = medidas
        self.cuadros_olvidar = cuadros_olvidar
        self._historial = {}   # id -> deque de metros
        self._visto = {}       # id -> número de cuadro
        self._cuadro = 0

    def cuadro_nuevo(self):

        self._cuadro += 1

        viejos = [
            clave for clave, cuadro in self._visto.items()
            if self._cuadro - cuadro > self.cuadros_olvidar
        ]

        for clave in viejos:
            self._visto.pop(clave, None)
            self._historial.pop(clave, None)

    def poner(self, clave, metros):

        historial = self._historial.get(clave)

        if historial is None:
            historial = self._historial[clave] = deque(maxlen=self.medidas)

        historial.append(metros)
        self._visto[clave] = self._cuadro

        return median(historial)


# ---------- Aviso de obstáculo cercano ("Detente") ----------

class AvisoObstaculo:
    """Decide cuándo decir "Detente". Recibe la distancia de lo más cercano al frente.

    - Avisa si hay algo cerca varios cuadros seguidos.
    - No repite mientras siga ahí, salvo que se acerque más.
    - Se rearma cuando el camino queda libre o la cámara gira.
    """

    # Metros de más que tiene que alejarse para contar como "libre".
    HOLGURA = 0.3

    # Cuadros seguidos con algo cerca para avisar.
    CUADROS_SEGUIDOS = 3

    # Segundos con el corredor libre para rearmar el aviso.
    SEGUNDOS_LIBRE = 1.0

    # Segundos mínimos entre dos avisos.
    PAUSA = 2.5

    # Segundos mínimos para repetir el aviso porque la cámara giró.
    PAUSA_VISTA = 6.0

    # Para repetir por acercamiento, debe estar bien dentro del siguiente escalón.
    MARGEN_ESCALON = 0.1

    def __init__(self, distancia=DISTANCIA_ALTO):

        self.distancia = distancia
        self.activo = False        # ya se avisó y el obstáculo sigue ahí
        self.texto = None          # el último aviso, mientras siga activo
        self._nivel = None         # distancia redondeada que se avisó
        self._seguidos = 0
        self._libre_desde = None
        self._ultimo = None        # momento del último aviso
        self._otra_vista = False   # la cámara giró después del aviso

    def reiniciar(self):
        """
        Como al empezar: lo que haya cerca se avisa de nuevo.
        """

        self.activo = False
        self.texto = None
        self._nivel = None
        self._seguidos = 0
        self._libre_desde = None
        self._otra_vista = False

    def vista_nueva(self):
        """La cámara apunta a otro lado: lo de ahí es otro obstáculo."""

        self._otra_vista = True

    def actualizar(self, metros, nombre=None, ahora=None):
        """metros: lo más cercano al frente; nombre: qué es (si se sabe). Devuelve la frase o None."""

        if ahora is None:
            ahora = time.monotonic()

        limite = self.distancia + (self.HOLGURA if self.activo else 0.0)

        # Camino libre
        if metros >= limite:

            self._seguidos = 0

            if self.activo:

                if self._libre_desde is None:
                    self._libre_desde = ahora

                if ahora - self._libre_desde >= self.SEGUNDOS_LIBRE:
                    self.reiniciar()

            return None

        # Hay algo cerca
        self._libre_desde = None
        self._seguidos += 1

        if self._seguidos < self.CUADROS_SEGUIDOS:
            return None

        if self._ultimo is not None and ahora - self._ultimo < self.PAUSA:
            return None

        nivel = redondear(metros)

        if self.activo:

            # ¿Se acercó un escalón completo?
            techo = nivel + (0.25 if nivel else MUY_CERCA)
            se_acerco = (nivel < self._nivel
                         and metros <= techo - self.MARGEN_ESCALON)

            otra_vista = (self._otra_vista
                          and ahora - self._ultimo >= self.PAUSA_VISTA)

            if not (se_acerco or otra_vista):
                return None

        self.activo = True
        self._otra_vista = False
        self._nivel = nivel
        self._ultimo = ahora
        self.texto = self.frase(metros, nombre)

        return self.texto

    @staticmethod
    def frase(metros, nombre=None):

        if nombre:
            objeto = nombre[0].upper() + nombre[1:]
            return f"Detente. {objeto} {frase_distancia(metros)} al frente."

        return f"Detente. Hay algo {frase_distancia(metros)} al frente."


# ---------- Objeto ya dicho que se acerca ----------

class Acercamiento:
    """Avisa de nuevo cuando un objeto ya dicho está bastante más cerca.
    Si se aleja, la referencia se mueve con él sin decir nada.
    """

    # Tiene que acercarse esta fracción de la distancia anunciada...
    FRACCION = 0.35

    # ...y al menos estos metros.
    METROS = 0.75

    # Cuadros seguidos más cerca (un cuadro malo no cuenta).
    CUADROS_SEGUIDOS = 4

    # Segundos mínimos entre dos avisos del mismo objeto.
    PAUSA = 3.0

    def __init__(self):

        # (nombre, lugar) -> [metros de referencia, momento, seguidos]
        self._dichos = {}

    def olvidar(self):

        self._dichos.clear()

    def anunciado(self, nombre, lugar, metros, ahora=None):
        """
        Se acaba de decir este objeto a esta distancia.
        """

        if ahora is None:
            ahora = time.monotonic()

        self._dichos[(nombre, lugar)] = [metros, ahora, 0]

    def toca(self, nombre, lugar, metros, ahora=None):
        """True si hay que volver a decirlo (anunciado() lo marca como dicho)."""

        if ahora is None:
            ahora = time.monotonic()

        dicho = self._dichos.get((nombre, lugar))

        if dicho is None:
            return False

        referencia, momento, _ = dicho

        if metros > referencia:
            dicho[0] = metros
            dicho[2] = 0
            return False

        bajo = max(self.METROS, referencia * self.FRACCION)

        if (referencia - metros < bajo
                or redondear(metros) >= redondear(referencia)):
            dicho[2] = 0
            return False

        dicho[2] += 1

        return (dicho[2] >= self.CUADROS_SEGUIDOS
                and ahora - momento >= self.PAUSA)
