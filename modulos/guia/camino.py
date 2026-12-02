"""Modo guía, fase 2: por dónde caminar.

Con el mapa de profundidad decide una instrucción corta:
    "Camino libre al frente, unos cuatro metros. Avanza."
    "Da un paso a la izquierda."
    "Gira un poco a la derecha."
    "No hay paso libre. Gira despacio para buscar otro camino."

Pasos:
1. Busca el piso (ajustar_piso) para saber la altura de cada punto.
2. Obstáculo = lo que no es piso ni techo (o un hueco).
3. Divide la vista en FRANJAS y mide lo libre en cada una.
4. Elige seguir derecho o el paso libre más cercano al centro (decidir).
5. GuiaCamino evita que la instrucción parpadee o se repita de más.

No ve escalones ni cosas muy bajas (eso es de peligros.py).

Variables de entorno: GUIA_LIBRE (2.0 m), GUIA_CONFIRMAR (5 s), GUIA_ANGULO (60°).
"""

import os
import time
from collections import deque
from dataclasses import dataclass

import numpy as np

from guia import avisos


# ---------- Configuración ----------

# Columnas en que se divide la vista.
FRANJAS = 15

# Franjas que ocupa una persona al pasar.
PASO = 5

# Ángulo horizontal de la cámara (grados). 60 es lo normal en una webcam.
ANGULO_VISTA = float(os.getenv("GUIA_ANGULO", "60"))

# Con al menos estos metros libres al frente se dice "avanza".
LIBRE = float(os.getenv("GUIA_LIBRE", "2.0"))

# Margen para no parpadear entre "avanza" y otra instrucción.
HOLGURA = 0.3

# Metros que debe ganar un paso lateral para que valga la pena.
GANANCIA = 0.75

# "Da un paso" si el obstáculo está a menos de esto y un paso lo libra; si no, "gira".
PASO_LATERAL_HASTA = 2.0
METROS_DE_UN_PASO = 0.9

# Hasta estos grados de desvío es "gira un poco"; más es "gira".
GRADOS_POCO = 15.0

# Franjas de la orilla para ver hacia qué lado hay más espacio.
FRANJAS_ORILLA = 2

# Alcance máximo medido (más lejos se dice "más de ...").
ALCANCE = 8.0

# Segundos entre confirmaciones de la misma instrucción.
CONFIRMAR = float(os.getenv("GUIA_CONFIRMAR", "5"))

# Cuadros seguidos que tiene que mantenerse una instrucción nueva.
CUADROS_ESTABLE = 5

# Segundos mínimos entre dos instrucciones dichas.
PAUSA_INSTRUCCION = 1.5

# Mediana de estas medidas por franja.
MEDIDAS_FRANJA = 5

# Piso

# El piso se busca de aquí hacia abajo (fracción del alto).
PISO_DESDE = 0.45

# Lo que esté a menos de esto sobre el piso cuenta como piso (~20 cm con la cámara al pecho).
MARGEN_PISO = 0.15

# Lo que esté más abajo que el piso no es camino (hueco).
MARGEN_HUECO = 0.25

# Lo que esté más arriba de esto no estorba (techo, lámparas).
ARRIBA_CUERPO = 0.4

# Fracción mínima de filas en la recta para creer que hay piso.
FILAS_PISO_MINIMAS = 0.15

# Tolerancia de cada fila respecto a la recta del piso.
TOLERANCIA_PISO = 0.05

# Horizonte máximo del piso; más arriba ya es una pared de frente.
HORIZONTE_ARRIBA = 1.0

# Sin piso visible: usar la imagen de aquí hacia abajo.
SIN_PISO_DESDE = 0.20

# Percentil de los puntos que estorban = lo más cercano de la franja.
PERCENTIL_FRANJA = 5

# Fracción mínima de puntos que estorban (menos es ruido).
PUNTOS_MINIMOS = 0.02


# ---------- Piso ----------

@dataclass
class Piso:
    """Recta del piso: 1/distancia = pendiente * (fila - horizonte)."""

    pendiente: float
    horizonte: float     # fila de la imagen donde el piso se va al fondo
    filas: float         # fracción de las filas de abajo que la cumplen

    def altura(self, metros):
        """Altura de cada punto: 1 = piso, 0 = cámara, negativo = más arriba."""

        alto = metros.shape[0]
        fila = np.arange(alto, dtype=np.float32)[:, None]

        return metros * (self.pendiente * (fila - self.horizonte))


def ajustar_piso(metros):
    """Busca el piso en el mapa de profundidad. Piso o None."""

    # Ignorar las 2 últimas filas (ahí el modelo falla más).
    alto = metros.shape[0] - 2
    desde = int(alto * PISO_DESDE)
    filas = np.arange(desde, alto, dtype=np.float32)
    n = len(filas)

    if n < 24:
        return None

    # En cada fila el piso es lo más lejano.
    inverso = 1.0 / np.maximum(metros[desde:alto], 0.05)
    perfil = np.percentile(inverso, 15, axis=1).astype(np.float32)

    # Probar rectas entre pares de filas; gana la que explica más filas.
    muestra = np.arange(0, n, max(1, n // 40))
    i, j = np.meshgrid(muestra, muestra, indexing="ij")
    pares = (j - i) >= max(4, n // 10)
    i, j = i[pares], j[pares]

    pendiente = (perfil[j] - perfil[i]) / (filas[j] - filas[i])
    corte = perfil[i] - pendiente * filas[i]

    with np.errstate(divide="ignore", invalid="ignore"):
        horizonte = -corte / pendiente

    # Pendiente positiva y horizonte razonable (si no, es una pared).
    sirve = (pendiente > 0) & (horizonte >= -HORIZONTE_ARRIBA * alto) \
        & (horizonte < filas[i])

    if not sirve.any():
        return None

    pendiente, corte = pendiente[sirve], corte[sirve]

    esperado = pendiente[:, None] * filas[None, :] + corte[:, None]
    dentro = np.abs(perfil[None, :] - esperado) \
        <= TOLERANCIA_PISO * esperado + 0.004

    # Contar las filas seguidas desde abajo que cumplen la recta.
    cuentas = np.cumprod(dentro[:, ::-1], axis=1).sum(axis=1)
    mejor = int(cuentas.argmax())

    if cuentas[mejor] < max(12, n * FILAS_PISO_MINIMAS):
        return None

    # Ajuste fino con las filas de ese tramo.
    elegidas = np.zeros(n, dtype=bool)
    elegidas[n - int(cuentas[mejor]):] = True
    pendiente, corte = np.polyfit(filas[elegidas], perfil[elegidas], 1)

    if pendiente <= 0:
        return None

    horizonte = -corte / pendiente

    if not (-HORIZONTE_ARRIBA * alto <= horizonte
            < float(filas[elegidas][0])):
        return None

    return Piso(float(pendiente), float(horizonte),
                float(cuentas[mejor]) / n)


# ---------- Distancia libre de cada franja ----------

def estorba(metros, piso):
    """True donde algo estorba (ni piso ni techo)."""

    if piso is None:

        mascara = np.zeros(metros.shape, dtype=bool)
        mascara[int(metros.shape[0] * SIN_PISO_DESDE):] = True

        return mascara

    altura = piso.altura(metros)

    # Más abajo que el piso tampoco es camino (hueco o piso mal ajustado).
    return ((altura < 1.0 - MARGEN_PISO) & (altura > -ARRIBA_CUERPO)) \
        | (altura > 1.0 + MARGEN_HUECO)


def medir_franjas(metros, piso=None, franjas=FRANJAS):
    """Metros libres de cada franja (izq. a der.), o ALCANCE si no hay nada."""

    _, ancho = metros.shape
    mascara = estorba(metros, piso)
    bordes = np.linspace(0, ancho, franjas + 1).astype(int)
    libres = np.full(franjas, ALCANCE, dtype=np.float32)

    for i in range(franjas):

        zona = metros[:, bordes[i]:bordes[i + 1]]
        puntos = zona[mascara[:, bordes[i]:bordes[i + 1]]]

        if puntos.size >= zona.size * PUNTOS_MINIMOS:
            libres[i] = min(
                ALCANCE, float(np.percentile(puntos, PERCENTIL_FRANJA))
            )

    return libres


class Franjas:
    """Mediana de las últimas medidas por franja."""

    def __init__(self, medidas=MEDIDAS_FRANJA):

        self._historial = deque(maxlen=medidas)

    def olvidar(self):

        self._historial.clear()

    def poner(self, libres):

        self._historial.append(np.asarray(libres, dtype=np.float32))

        return np.median(np.stack(self._historial), axis=0)


# ---------- Instrucciones ----------

AVANZAR = "avanzar"        # frente libre
DESPACIO = "despacio"      # frente corto, pero no hay mejor paso
PASO_LADO = "paso"         # da un paso a un lado
GIRA_POCO = "gira_poco"    # gira un poco
GIRA = "gira"              # gira
SIN_PASO = "sin_paso"      # no hay por dónde

LADOS = {-1: "izquierda", 1: "derecha"}

# Se agregan al "Detente" para decir qué hacer.
SALIDAS_ALTO = (PASO_LADO, GIRA_POCO, GIRA, SIN_PASO)


@dataclass(frozen=True)
class Instruccion:

    tipo: str
    lado: int = 0            # -1 izquierda, 1 derecha, 0 ninguno
    frente: float = 0.0      # metros libres al frente
    libre: float = 0.0       # metros libres hacia donde se manda
    centro: int = 0          # franja central del paso elegido

    @property
    def clave(self):
        """Lo que distingue una instrucción de otra (sin contar la distancia)."""

        return (self.tipo, self.lado)


    def corta(self):
        """
        Lo que se dice al cambiar de instrucción.
        """

        lado = LADOS.get(self.lado, "")

        if self.tipo == AVANZAR:
            return f"Camino libre al frente, {unos_metros(self.frente)}. Avanza."

        if self.tipo == DESPACIO:
            return ("Avanza despacio. Hay algo "
                    f"{avisos.frase_distancia(self.frente)}.")

        if self.tipo == PASO_LADO:
            return f"Da un paso a la {lado}."

        if self.tipo == GIRA_POCO:
            return f"Gira un poco a la {lado}."

        if self.tipo == GIRA:
            return f"Gira a la {lado}."

        return "No hay paso libre. Gira despacio para buscar otro camino."

    def confirmar(self):
        """
        Lo que se dice cada cierto tiempo si no ha cambiado.
        """

        if self.tipo == AVANZAR:
            return "Sigue avanzando."

        if self.tipo == DESPACIO:
            return "Sigue despacio."

        if self.tipo == SIN_PASO:
            return "Sigue sin haber paso. Gira despacio."

        return self.corta()

    def completa(self):
        """
        Respuesta a "¿por dónde voy?".
        """

        if self.tipo in (AVANZAR, DESPACIO, SIN_PASO):
            return self.corta()

        return (f"Frente bloqueado {avisos.frase_distancia(self.frente)}. "
                + self.corta())

    def flecha(self):
        """
        Para la pantalla: hacia dónde apunta la flecha.
        """

        if self.tipo in (AVANZAR, DESPACIO):
            return "frente"

        if self.tipo == SIN_PASO:
            return "alto"

        return LADOS[self.lado]


def unos_metros(metros):
    """
    4.3 -> "unos cuatro metros"; 9 -> "más de siete metros".
    """

    if metros >= ALCANCE - 0.5:
        return f"más de {avisos.NUMEROS[int(ALCANCE) - 1]} metros"

    enteros = max(1, int(metros + 0.5))

    if enteros == 1:
        return "un metro"

    return f"unos {avisos.NUMEROS[min(enteros, avisos.LEJOS)]} metros"


def con_obstaculo(libres, metros, ancho=PASO):
    """Recorta el frente a `metros` cuando el "Detente" está activo."""

    libres = np.array(libres, dtype=np.float32)
    centro = len(libres) // 2
    medio = ancho // 2
    frente = slice(centro - medio, centro + medio + 1)
    libres[frente] = np.minimum(libres[frente], metros)

    return libres


def pasos(libres, ancho=PASO):
    """{franja central: metros libres} de cada paso de `ancho` franjas."""

    medio = ancho // 2

    return {
        centro: float(min(libres[centro - medio:centro + medio + 1]))
        for centro in range(medio, len(libres) - medio)
    }


def decidir(libres, actual=None, detener=avisos.DISTANCIA_ALTO):
    """La instrucción que toca. `actual` da holgura; `detener` = distancia mínima al frente."""

    por_paso = pasos(libres)
    centro = len(libres) // 2
    frente = por_paso[centro]

    avanzando = actual is not None and actual.tipo == AVANZAR
    minimo = LIBRE - HOLGURA if avanzando else LIBRE

    # 1. Derecho, si se puede.
    if frente >= minimo:
        return Instruccion(AVANZAR, 0, frente, frente, centro)

    # 2. El mejor paso lateral: libre, que gane bastante y lo más al centro.
    lado_antes = actual.lado if actual is not None else 0
    mejor = None

    for c, metros in por_paso.items():

        if c == centro or metros < LIBRE or metros < frente + GANANCIA:
            continue

        desvio = abs(c - centro)
        lado = -1 if c < centro else 1
        orden = (desvio, -round(metros * 2), 0 if lado == lado_antes else 1)

        if mejor is None or orden < mejor[0]:
            mejor = (orden, c, metros, lado, desvio)

    if mejor is not None:

        _, c, metros, lado, desvio = mejor
        parte = desvio / len(libres)   # fracción del ancho de la vista

        # Metros a moverse de lado para librar el obstáculo.
        de_lado = frente * 2 * np.tan(np.radians(ANGULO_VISTA) / 2) * parte

        if frente <= PASO_LATERAL_HASTA and de_lado <= METROS_DE_UN_PASO:
            tipo = PASO_LADO
        elif parte * ANGULO_VISTA <= GRADOS_POCO:
            tipo = GIRA_POCO
        else:
            tipo = GIRA

        return Instruccion(tipo, lado, frente, metros, c)

    # 3. Ningún paso cabe: girar hacia la orilla con más espacio.
    izquierda = float(min(libres[:FRANJAS_ORILLA]))
    derecha = float(min(libres[-FRANJAS_ORILLA:]))
    abierta = max(izquierda, derecha)

    if (abierta >= LIBRE and abierta >= frente + GANANCIA
            and abs(izquierda - derecha) >= GANANCIA):

        lado = -1 if izquierda > derecha else 1
        orilla = FRANJAS_ORILLA // 2 if lado < 0 \
            else len(libres) - 1 - FRANJAS_ORILLA // 2

        return Instruccion(GIRA, lado, frente, abierta, orilla)

    # 4. No hay mejor paso: seguir despacio si todavía hay espacio.
    if frente >= detener:
        return Instruccion(DESPACIO, 0, frente, frente, centro)

    return Instruccion(SIN_PASO, 0, frente, frente, centro)


# ---------- Guía (qué se dice y cuándo) ----------

class GuiaCamino:
    """Recibe las distancias por franja y devuelve la frase a decir, o None.

    La instrucción cambia solo tras CUADROS_ESTABLE cuadros y se confirma cada
    `confirmar` segundos. Apagada sigue calculando pero no habla.
    """

    def __init__(self, confirmar=CONFIRMAR, estable=CUADROS_ESTABLE,
                 pausa=PAUSA_INSTRUCCION):

        self.confirmar = confirmar
        self.estable = estable
        self.pausa = pausa

        self.activa = False
        self.actual = None  # instrucción vigente
        self._dicha = None        # clave de la última que se dijo
        self._seguidos = 0
        self._ultimo = None       # momento de la última frase

    def olvidar(self):
        """La vista cambió del todo: empezar de nuevo."""

        self.actual = None
        self._dicha = None
        self._seguidos = 0

    def encender(self, ahora=None):
        """Enciende la guía y devuelve qué decir."""

        if ahora is None:
            ahora = time.monotonic()

        self.activa = True

        if self.actual is None:
            self._dicha = None
            return "Guía de camino activada."

        self._dicha = self.actual.clave
        self._ultimo = ahora

        return "Guía de camino activada. " + self.actual.completa()

    def apagar(self):

        self.activa = False
        self._dicha = None

        return "Guía de camino desactivada."

    def repetir_pronto(self, ahora=None):
        """Tras un "Detente", repetir la instrucción pronto."""

        if ahora is None:
            ahora = time.monotonic()

        self._dicha = None
        self._ultimo = ahora

    def ya_dicha(self, instruccion, ahora=None):
        """Ya se dijo junto con el "Detente": no repetirla."""

        if ahora is None:
            ahora = time.monotonic()

        self._dicha = instruccion.clave
        self._ultimo = ahora

    def actualizar(self, libres, ahora=None):
        """libres: metros por franja. Devuelve la frase o None."""

        if ahora is None:
            ahora = time.monotonic()

        nueva = decidir(libres, self.actual)

        # ---------- ¿Cambia la instrucción vigente? ----------
        if self.actual is None:
            self.actual = nueva

        elif nueva.clave == self.actual.clave:
            # La misma, con las distancias al día.
            self.actual = nueva
            self._seguidos = 0

        else:
            # Cuadros seguidos en que ya no toca la vigente; luego entra la más nueva.
            self._seguidos += 1

            if self._seguidos >= self.estable:
                self.actual = nueva
                self._seguidos = 0

        if not self.activa:
            return None

        # ---------- ¿Qué se dice? ----------
        reciente = (self._ultimo is not None
                    and ahora - self._ultimo < self.pausa)

        if self.actual.clave != self._dicha:

            if reciente:
                return None

            if (self.actual.tipo == AVANZAR and self._dicha is not None
                    and self._dicha[0] != AVANZAR):
                texto = "Bien, avanza."
            else:
                texto = self.actual.corta()

            self._dicha = self.actual.clave
            self._ultimo = ahora

            return texto

        if self._ultimo is None or ahora - self._ultimo >= self.confirmar:
            self._ultimo = ahora
            return self.actual.confirmar()

        return None
