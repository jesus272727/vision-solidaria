"""Modo guía, fase 4: peligros que el "Detente" no avisa bien.

    "Cuidado. Escalón hacia abajo a un metro al frente."
    "Cuidado. Escalón hacia arriba a un metro."
    "Cuidado. Algo a la altura de tu cabeza a un metro. Agáchate o rodéalo."

Solo numpy sobre el mapa de profundidad y la recta del piso (~2 ms por cuadro).

- Escalones: en cada tira de la imagen se sigue el nivel del suelo; un salto
  hacia abajo (≥ 9 cm) es bajada, uno hacia arriba (7-27 cm) con superficie
  plana es subida. Tiene que cruzar el camino.
- Cabeza: algo entre 1.40 y 1.85 m de alto, cerca, con nada debajo.
- DetectorPeligros: cada peligro debe verse varios cuadros; se dice una vez.

Desde dónde ve el piso la cámara a 1.3 m (python modulos/guia/peligros.py):
    inclinación   piso desde   cabeza desde
        0°          4.0 m         1.2 m
       10°          2.4 m         2.8 m
       20°          1.7 m       no se ve
Lo mejor es inclinarla entre 10° y 15°.

No detecta rampas, cables, ramas delgadas ni vidrio.

Todos los umbrales se ajustan con variables GUIA_* (ver Configuración).
"""

import math
import os
import sys
import time
from collections import deque
from dataclasses import dataclass, replace
from statistics import median

import cv2
import numpy as np

if __name__ == "__main__":
    # Para correrlo suelto: python modulos/guia/peligros.py
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from guia import avisos
from guia.camino import Piso


# ---------- Configuración ----------

def _numero(nombre, defecto):

    return float(os.getenv(nombre, str(defecto)))


# Altura de la cámara (al pecho), en metros.
ALTURA_CAMARA = _numero("GUIA_ALTURA_CAMARA", 1.3)

# Ángulo horizontal de la cámara (igual que camino.py).
ANGULO_VISTA = _numero("GUIA_ANGULO", 60)

# Inclinación fija para cuando no se ve piso (None = no buscar nada).
INCLINACION = os.getenv("GUIA_INCLINACION")
INCLINACION = float(INCLINACION) if INCLINACION else None

# Segundos que se sigue usando el último piso bueno.
PISO_MEMORIA = _numero("GUIA_PISO_MEMORIA", 3.0)

# Inclinación máxima creíble; más es un piso mal ajustado.
INCLINACION_MAXIMA = 60.0
INCLINACION_MINIMA = -15.0

# Parámetros para reajustar el piso justo delante de los pies (afinar_piso).
PISO_DESDE = 0.30
PISO_CENTRO = 0.25
PISO_TOLERANCIA = 0.015
FILAS_PISO = 12

# Filas seguidas fuera de la recta para dar por terminado el piso.
PISO_FALLOS = 3

# Usar una columna de cada tantas (más rápido).
PISO_SALTO = 4

# La altura de cámara calculada debe estar en este rango; si no, no es piso (mesa, cama).
ALTURA_CREIBLE = (0.7, 1.5)

# Cambio máximo de esa altura entre cuadros; si es mayor, usar el último piso bueno.
CAMBIO_ALTURA = 0.2

# Valor para los puntos sin medida (ahí no hay piso).
SIN_MEDIDA = 50.0

# Escalones

# Tiras (columnas) en que se parte la imagen.
TIRAS = 24

# Analizar el suelo hasta esta distancia (m).
ALCANCE_SUELO = 4.5

# Medio ancho del camino (m).
MEDIO_CORREDOR = 0.4

# Largo de cada tramo que se compara (m de piso).
TRAMO = 0.10

# Filas mínimas y máximas de un tramo.
FILAS_TRAMO = (3, 40)

# Separación entre el tramo de antes y el de después (crece con la distancia).
SEPARACION = (0.05, 0.04)

# El tramo de antes es piso si está a menos de esto del piso ajustado...
TOLERANCIA_PISO = 0.15

# ...y es plano (diferencia máxima entre tramos, m).
TOLERANCIA_PLANO = 0.025

# Una huella debe avanzar al menos esto (una pared no avanza).
AVANCE_HUELLA = 0.08

# Más alto que esto es un obstáculo; lo de atrás no se revisa.
ALTO_OBSTACULO = 0.40

BAJADA_MIN = _numero("GUIA_BAJADA_MIN", 0.09)
BAJADA_DISTANCIA = _numero("GUIA_BAJADA_DISTANCIA", 3.0)
BAJADA_ANCHO = _numero("GUIA_BAJADA_ANCHO", 0.5)
BAJADA_CUADROS = int(_numero("GUIA_BAJADA_CUADROS", 3))

# Con una caída mayor ya no se dice "escalón".
BAJADA_GRANDE = 0.35

SUBIDA_MIN = _numero("GUIA_SUBIDA_MIN", 0.07)
SUBIDA_MAX = _numero("GUIA_SUBIDA_MAX", 0.27)
SUBIDA_DISTANCIA = _numero("GUIA_SUBIDA_DISTANCIA", 2.5)
SUBIDA_ANCHO = _numero("GUIA_SUBIDA_ANCHO", 0.8)
SUBIDA_CUADROS = int(_numero("GUIA_SUBIDA_CUADROS", 4))

# Escalera: medio metro después, el suelo subió otro escalón.
ESCALERA_ADELANTE = 0.5
ESCALERA_VECES = (1.7, 6.0)

# Tolerancia de distancia entre tiras del mismo escalón.
MISMO_BORDE = (0.15, 0.20)

# Cabeza

CABEZA_BAJO = _numero("GUIA_CABEZA_BAJO", 1.40)
CABEZA_ALTO = _numero("GUIA_CABEZA_ALTO", 1.85)
CABEZA_DISTANCIA = _numero("GUIA_CABEZA_DISTANCIA", 2.5)
CABEZA_AREA = _numero("GUIA_CABEZA_AREA", 0.02)
CABEZA_CUADROS = int(_numero("GUIA_CABEZA_CUADROS", 4))

# Medio ancho revisado a la altura de la cabeza (m).
MEDIO_CABEZA = 0.35

# Buscar un poco más lejos de lo que se avisa (para ir contando cuadros).
CABEZA_VER = CABEZA_DISTANCIA + 0.5

# Grosor del obstáculo que se mide (m).
CABEZA_FONDO = 0.4

# "Debajo libre": casi nada entre estas alturas detrás del obstáculo.
DEBAJO = (0.35, 1.25)
DEBAJO_FONDO = 0.6
DEBAJO_AREA = (0.03, 0.3)

# Para la cabeza el mapa se reduce a la mitad.
REDUCCION_CABEZA = 2

# Avisos

# Segundos mínimos entre dos avisos de peligro.
PAUSA = _numero("GUIA_PELIGROS_PAUSA", 2.0)

# Segundos para repetir si se perdió de vista y volvió.
REPETIR = _numero("GUIA_PELIGROS_REPETIR", 8.0)

# Segundos sin verse para rearmar el aviso.
SEGUNDOS_LIBRE = 1.5

# Segundos que un peligro sigue vigente aunque falle unos cuadros.
MANTENER = 0.6

# Repetir si ya está a esta fracción de la distancia avisada (con pausa más corta).
ACERCARSE = 0.6
PAUSA_CERCA = 1.0

# Medidas que se promedian (mediana) por peligro.
MEDIDAS = 5

# Si la distancia brinca más que esto, es otra cosa: volver a contar.
OTRO = (0.6, 0.4)

BAJADA = "bajada"
SUBIDA = "subida"
CABEZA = "cabeza"

# De más a menos importante.
TIPOS = (BAJADA, SUBIDA, CABEZA)


# ---------- Peligro ----------

@dataclass(frozen=True)
class Peligro:

    tipo: str               # BAJADA, SUBIDA o CABEZA
    metros: float           # hacia el frente, sobre el piso
    tamano: float           # metros que baja o sube; en CABEZA, su altura
    x1: float = 0.0  # dónde está en la imagen (0..1),
    y1: float = 0.0         # para dibujarlo
    x2: float = 1.0
    y2: float = 1.0
    escalera: bool = False  # SUBIDA con más escalones detrás

    def frase(self):
        """
        Lo que se dice (urgente).
        """

        distancia = avisos.frase_distancia(self.metros)

        if self.tipo == BAJADA:

            if self.tamano >= BAJADA_GRANDE:
                return ("Cuidado. Bajada o escalera hacia abajo "
                        f"{distancia} al frente.")

            return f"Cuidado. Escalón hacia abajo {distancia} al frente."

        if self.tipo == SUBIDA:
            cosa = "Escalera" if self.escalera else "Escalón"
            return f"Cuidado. {cosa} hacia arriba {distancia}."

        return (f"Cuidado. Algo a la altura de tu cabeza {distancia}. "
                "Agáchate o rodéalo.")

    def corta(self):
        """
        Para la pantalla: "ESCALON BAJA 1.5 m".
        """

        nombre = {BAJADA: "BAJADA", SUBIDA: "ESCALON SUBE",
                  CABEZA: "CABEZA"}[self.tipo]

        return f"{nombre} {avisos.distancia_corta(self.metros)}"


# ---------- Geometría ----------

@dataclass
class Geometria:
    """Convierte (fila, columna, metros) en metros al frente, de lado y de alto."""

    piso: Piso
    alto: int
    ancho: int
    focal: float         # en puntos del mapa
    inclinacion: float   # radianes hacia abajo
    altura_medida: float # altura de la cámara según el mapa (metros)

    def filas(self, filas):
        """Por fila: (factor de altura, factor de avance).
        altura = ALTURA_CAMARA * (1 - metros * f_altura); frente = metros * f_avance
        """

        filas = np.asarray(filas, dtype=np.float32)
        y = (filas - (self.alto - 1) / 2) / self.focal

        altura = self.piso.pendiente * (filas - self.piso.horizonte)
        avance = math.cos(self.inclinacion) - y * math.sin(self.inclinacion)

        return altura.astype(np.float32), avance.astype(np.float32)

    def columnas(self, columnas):
        """Por columna: metros de lado = metros * factor."""

        columnas = np.asarray(columnas, dtype=np.float32)

        return (columnas - (self.ancho - 1) / 2) / self.focal


def focal(ancho):

    return ancho / 2 / math.tan(math.radians(ANGULO_VISTA) / 2)


def geometria(piso, forma):
    """Geometria de este piso, o None. forma = (alto, ancho) del mapa."""

    if piso is None or piso.pendiente <= 0:
        return None

    alto, ancho = forma[:2]
    f = focal(ancho)
    inclinacion = math.atan(((alto - 1) / 2 - piso.horizonte) / f)

    if not (INCLINACION_MINIMA <= math.degrees(inclinacion)
            <= INCLINACION_MAXIMA):
        return None

    altura = math.cos(inclinacion) / (f * piso.pendiente)

    if not (ALTURA_CREIBLE[0] <= altura / ALTURA_CAMARA <= ALTURA_CREIBLE[1]):
        return None

    return Geometria(piso, alto, ancho, f, inclinacion, altura)


def limpiar(metros):
    """Mapa sin ruido (mediana 5x5) ni valores imposibles."""

    metros = np.nan_to_num(metros, nan=SIN_MEDIDA, posinf=SIN_MEDIDA,
                           neginf=SIN_MEDIDA)
    metros = np.where(metros > 0, metros, SIN_MEDIDA).astype(np.float32)

    return cv2.medianBlur(np.minimum(metros, SIN_MEDIDA), 5)


def afinar_piso(metros, piso=None):
    """Reajusta el piso solo frente a los pies, con poca tolerancia.

    ajustar_piso tolera 5 % y un escalón de 15 cm le tuerce la recta. Aquí se
    sube desde abajo mientras las filas sigan en la recta. Si no sale, devuelve el piso dado.
    """

    alto, ancho = metros.shape
    abajo = alto - 2
    arriba = int(alto * PISO_DESDE)
    n = abajo - arriba

    if n < 2 * FILAS_PISO:
        return piso

    medio = int(ancho * PISO_CENTRO / 2)
    centro = metros[arriba:abajo,
                    ancho // 2 - medio:ancho // 2 + medio:PISO_SALTO]

    # De abajo hacia arriba.
    y = 1.0 / np.maximum(np.median(centro, axis=1)[::-1], 0.05)
    x = np.arange(abajo - 1, arriba - 1, -1, dtype=np.float64)

    # Recta por mínimos cuadrados de las primeras m filas.
    m = np.arange(1, n + 1, dtype=np.float64)
    sx, sy = np.cumsum(x), np.cumsum(y)
    sxx, sxy = np.cumsum(x * x), np.cumsum(x * y)

    with np.errstate(divide="ignore", invalid="ignore"):
        pendientes = (m * sxy - sx * sy) / (m * sxx - sx * sx)
        cortes = (sy - pendientes * sx) / m

    pendientes, cortes = pendientes.tolist(), cortes.tolist()
    xs, ys = x.tolist(), y.tolist()

    tramo = FILAS_PISO
    fallos = 0

    for i in range(FILAS_PISO, n):

        pendiente = pendientes[tramo - 1]

        if not pendiente > 0:
            break

        esperado = pendiente * xs[i] + cortes[tramo - 1]

        if abs(ys[i] - esperado) <= PISO_TOLERANCIA * esperado + 0.001:
            tramo = i + 1
            fallos = 0
            continue

        fallos += 1

        if fallos >= PISO_FALLOS:
            break

    # Las últimas filas del tramo pueden ser ya del escalón.
    tramo -= min(3, tramo // 10)
    pendiente, corte = pendientes[tramo - 1], cortes[tramo - 1]

    if not pendiente > 0:
        return piso

    horizonte = -corte / pendiente

    if not (-alto <= horizonte < xs[tramo - 1]):
        return piso

    # ¿De veras siguen la recta? (si lo de abajo no era piso, no)
    esperado = pendiente * x[:tramo] + corte
    dentro = np.abs(y[:tramo] - esperado) \
        <= PISO_TOLERANCIA * esperado + 0.001

    if dentro.mean() < 0.8:
        return piso

    return Piso(float(pendiente), float(horizonte), tramo / n)


def piso_supuesto(forma, inclinacion, altura=ALTURA_CAMARA):
    """Piso supuesto con la cámara inclinada `inclinacion` grados (cuando no se ve piso)."""

    alto, ancho = forma[:2]
    f = focal(ancho)
    angulo = math.radians(inclinacion)

    return Piso(math.cos(angulo) / (f * altura),
                (alto - 1) / 2 - f * math.tan(angulo), 0.0)


def alcances(inclinacion, forma=(294, 518), altura=ALTURA_CAMARA,
             cabeza=1.7):
    """Hasta dónde se ve con esa inclinación: {"piso_desde", "piso_hasta", "cabeza_desde"}."""

    alto, ancho = forma[:2]
    medio = math.atan((alto - 1) / 2 / focal(ancho))
    angulo = math.radians(inclinacion)

    abajo = angulo + medio     # ángulo bajo el horizonte, orilla de abajo
    arriba = medio - angulo    # ángulo sobre el horizonte, orilla de arriba

    piso_desde = altura / math.tan(abajo) if abajo > 0 else None
    piso_hasta = altura / math.tan(-arriba) if arriba < 0 else math.inf
    cabeza_desde = (cabeza - altura) / math.tan(arriba) if arriba > 0 \
        else None

    return {"piso_desde": piso_desde, "piso_hasta": piso_hasta,
            "cabeza_desde": cabeza_desde}


# ---------- Escalones (bajadas y subidas) ----------

def _primero(marcas):
    """
    Índice del primer True de cada columna (y si hay alguno).
    """

    return marcas.argmax(axis=0), marcas.any(axis=0)


def _media(suma, desde, hasta):
    """Media de las filas [desde, hasta) con suma acumulada."""

    if desde.ndim == 1:
        return (suma[hasta] - suma[desde]) / (hasta - desde)[:, None]

    return (np.take_along_axis(suma, hasta, 0)
            - np.take_along_axis(suma, desde, 0)) / (hasta - desde)


def _corredor(marcas, metros_tira, fondo_tira, lado, parte):
    """Junta las tiras que vieron lo mismo. (metros, tiras) o None si no cruza `parte` del camino."""

    centro = marcas & (np.abs(fondo_tira * lado) <= MEDIO_CORREDOR)

    if centro.sum() < 2:
        return None

    metros = float(np.median(metros_tira[centro]))
    fondo = float(np.median(fondo_tira[centro]))

    corredor = np.abs(fondo * lado) <= MEDIO_CORREDOR
    iguales = corredor & marcas & (
        np.abs(metros_tira - metros)
        <= MISMO_BORDE[0] + MISMO_BORDE[1] * metros
    )

    if iguales.sum() < max(2, math.ceil(parte * corredor.sum())):
        return None

    return float(np.median(metros_tira[iguales])), iguales


def buscar_escalones(metros, geo):
    """(bajada, subida) vistas en este cuadro: Peligro o None cada una."""

    alto, ancho = metros.shape

    # Filas del suelo, de los pies al fondo (sin las 2 últimas)
    filas = np.arange(alto - 3, -1, -1)
    f_altura, f_avance = geo.filas(filas)

    # Metros al frente del piso esperado en cada fila.
    avance_piso = f_avance / np.maximum(f_altura, 1e-9)

    sirven = (filas - geo.piso.horizonte >= 3) & (avance_piso <= ALCANCE_SUELO)
    n = int(np.cumprod(sirven).sum())

    if n < 6 * FILAS_TRAMO[0]:
        return None, None

    filas, f_altura, f_avance = filas[:n], f_altura[:n], f_avance[:n]
    avance_piso = avance_piso[:n]

    # Perfil de cada tira
    ancho_tira = ancho // TIRAS
    orilla = (ancho - ancho_tira * TIRAS) // 2
    recorte = metros[filas[-1]:filas[0] + 1,
                     orilla:orilla + ancho_tira * TIRAS][::-1]

    fondo = recorte.reshape(n, TIRAS, ancho_tira).mean(axis=2)

    # Altura sobre el piso y metros al frente de cada fila de cada tira.
    nivel = ALTURA_CAMARA * (1.0 - fondo * f_altura[:, None])
    nivel = np.clip(nivel, -1.0, 1.0)
    avance = fondo * f_avance[:, None]
    avance_seguido = np.maximum.accumulate(avance, axis=0)

    columnas = orilla + (np.arange(TIRAS) + 0.5) * ancho_tira - 0.5
    lado = geo.columnas(columnas)

    # Tramos: filas que abarca TRAMO metros de piso desde cada fila.
    indice = np.arange(n)
    largo = np.searchsorted(avance_piso, avance_piso + TRAMO) - indice
    largo = np.clip(largo, *FILAS_TRAMO)

    suma = np.zeros((n + 1, TIRAS), dtype=np.float64)
    np.cumsum(nivel, axis=0, out=suma[1:])

    # Después: dos tramos seguidos desde j (si no caben, no se busca).
    completo = indice + 2 * largo <= n
    desde = np.where(completo, indice, 0)
    hasta1 = np.where(completo, indice + largo, 1)
    hasta2 = np.where(completo, indice + 2 * largo, 2)

    despues1 = _media(suma, desde, hasta1)
    despues2 = _media(suma, hasta1, hasta2)

    # La fila misma (3 filas, menos ruido).
    aqui = _media(suma, indice, np.minimum(indice + 3, n))

    # Antes: el tramo que termina SEPARACION metros antes (deja fuera el frente del escalón).
    separacion = SEPARACION[0] + SEPARACION[1] * avance
    fin = np.empty((n, TIRAS), dtype=np.int64)

    for t in range(TIRAS):
        fin[:, t] = np.searchsorted(
            avance_seguido[:, t], avance[:, t] - separacion[:, t],
            side="right",
        )

    # fin es exclusivo y nunca pasa de j.
    fin = np.minimum(fin, indice[:, None])
    largo_antes = largo[np.maximum(fin - 1, 0)]
    inicio1 = fin - largo_antes
    inicio2 = inicio1 - largo_antes

    hay_antes = inicio1 >= 0
    hay_antes2 = inicio2 >= 0

    antes1 = _media(suma, np.maximum(inicio1, 0), np.maximum(fin, 1))
    antes2 = _media(suma, np.maximum(inicio2, 0), np.maximum(inicio1, 1))

    es_piso = hay_antes & (np.abs(antes1) <= TOLERANCIA_PISO)
    plano_antes = hay_antes2 & (np.abs(antes1 - antes2) <= TOLERANCIA_PLANO)

    salto = despues1 - antes1
    completo = completo[:, None]

    # Bajada: cae de golpe y sigue abajo (en la orilla basta un tramo de piso antes).
    baja = (
        es_piso & (plano_antes | ~hay_antes2) & completo
        & (salto <= -BAJADA_MIN)
        & (despues2 - antes1 <= -0.7 * BAJADA_MIN)
        & (aqui - antes1 <= -0.5 * BAJADA_MIN)
    )

    # Subida: sube de golpe a una huella plana que avanza.
    avanza = avance_seguido[hasta2 - 1] - avance_seguido
    sube = (
        es_piso & plano_antes & completo
        & (salto >= SUBIDA_MIN) & (salto <= SUBIDA_MAX)
        & (np.abs(despues2 - despues1) <= TOLERANCIA_PLANO)
        & (avanza >= AVANCE_HUELLA)
    )

    # Obstáculo: algo alto; lo de atrás no se mira.
    tapa = (aqui >= ALTO_OBSTACULO) & (despues1 >= ALTO_OBSTACULO)

    # Dos filas seguidas (una sola es ruido).
    baja[:-1] &= baja[1:]
    sube[:-1] &= sube[1:]

    fila_baja, hay_baja = _primero(baja)
    fila_sube, hay_sube = _primero(sube)
    fila_tapa, hay_tapa = _primero(tapa)

    fila_baja = np.where(hay_baja, fila_baja, n)
    fila_sube = np.where(hay_sube, fila_sube, n)
    fila_tapa = np.where(hay_tapa, fila_tapa, n)

    # En cada tira cuenta solo lo primero que se encuentra.
    hay_baja &= (fila_baja < fila_sube) & (fila_baja < fila_tapa)
    hay_sube &= (fila_sube < fila_baja) & (fila_sube < fila_tapa)

    tiras = np.arange(TIRAS)
    resultado = []

    for tipo, hay, fila, parte in (
        (BAJADA, hay_baja, fila_baja, BAJADA_ANCHO),
        (SUBIDA, hay_sube, fila_sube, SUBIDA_ANCHO),
    ):

        if not hay.any():
            resultado.append(None)
            continue

        j = np.minimum(fila, n - 1)

        if tipo == BAJADA:
            # El borde: lo último del piso de arriba que se ve.
            borde = np.maximum(j - 1, 0)
        else:
            # El frente del escalón.
            borde = j

        metros_tira = avance_seguido[borde, tiras]
        fondo_tira = fondo[borde, tiras]

        junto = _corredor(hay, metros_tira, fondo_tira, lado, parte)

        if junto is None:
            resultado.append(None)
            continue

        distancia, iguales = junto
        cuales = tiras[iguales]
        filas_tira = j[iguales]

        # Cuánto baja o sube: lo mayor de los dos tramos de después.
        cambio = np.stack([salto[filas_tira, cuales],
                           (despues2 - antes1)[filas_tira, cuales]])
        tamano = float(np.median(np.abs(cambio).max(axis=0)))

        escalera = False

        if tipo == SUBIDA:
            escalera = _es_escalera(
                nivel, avance_seguido, antes1, filas_tira, cuales,
                metros_tira[iguales], tamano,
            )

        fila_imagen = float(np.median(filas[borde[iguales]]))
        alto_marca = 0.03

        resultado.append(Peligro(
            tipo, distancia, tamano,
            x1=float(orilla + cuales.min() * ancho_tira) / ancho,
            y1=max(0.0, fila_imagen / alto - alto_marca),
            x2=float(orilla + (cuales.max() + 1) * ancho_tira) / ancho,
            y2=min(1.0, fila_imagen / alto + alto_marca),
            escalera=escalera,
        ))

    return resultado[0], resultado[1]


def _es_escalera(nivel, avance_seguido, antes1, filas_tira, cuales,
                 metros_tira, tamano):
    """
    True si, medio metro después del primer escalón, el suelo ya subió
    otro escalón o más (en la mayoría de las tiras).
    """

    n = nivel.shape[0]
    votos = 0

    for fila, tira, metros in zip(filas_tira, cuales, metros_tira):

        k = int(np.searchsorted(avance_seguido[:, tira],
                                metros + ESCALERA_ADELANTE))

        if k >= n:
            continue

        sube = float(np.median(nivel[k:k + 3, tira])) - antes1[fila, tira]

        if ESCALERA_VECES[0] * tamano <= sube <= ESCALERA_VECES[1] * tamano:
            votos += 1

    return votos * 2 > len(cuales)


# ---------- Obstáculo a la altura de la cabeza ----------

def buscar_cabeza(metros, geo):
    """
    Devuelve un Peligro (CABEZA) o None, tal como se ve en este cuadro.
    """

    paso = REDUCCION_CABEZA
    fondo = metros[::paso, ::paso]
    alto, ancho = fondo.shape

    f_altura, f_avance = geo.filas(np.arange(alto) * paso)
    lado = geo.columnas(np.arange(ancho) * paso)

    altura = ALTURA_CAMARA * (1.0 - fondo * f_altura[:, None])
    avance = fondo * f_avance[:, None]

    with np.errstate(invalid="ignore"):
        corredor = (
            (np.abs(fondo * lado[None, :]) <= MEDIO_CABEZA)
            & (avance <= CABEZA_VER + DEBAJO_FONDO) & (avance >= 0.3)
        )
        cabeza = corredor & (avance <= CABEZA_VER) \
            & (altura >= CABEZA_BAJO) & (altura <= CABEZA_ALTO)

    if int(cabeza.sum()) < 12:
        return None

    # Metros cuadrados que abarca cada punto del mapa.
    area = np.square(fondo * (paso / geo.focal))

    cerca = float(np.percentile(avance[cabeza], 20))
    capa = cabeza & (avance <= cerca + CABEZA_FONDO)
    area_capa = float(area[capa].sum())

    if area_capa < CABEZA_AREA:
        return None

    # ¿Debajo libre? Si no, es pared, persona o mueble alto.
    debajo = corredor & (altura >= DEBAJO[0]) & (altura <= DEBAJO[1]) \
        & (avance <= cerca + DEBAJO_FONDO)
    area_debajo = float(area[debajo].sum())

    if area_debajo > max(DEBAJO_AREA[0], DEBAJO_AREA[1] * area_capa):
        return None

    filas, columnas = np.nonzero(capa)

    return Peligro(
        CABEZA, cerca, float(np.median(altura[capa])),
        x1=float(columnas.min()) / ancho,
        y1=float(filas.min()) / alto,
        x2=float(columnas.max() + 1) / ancho,
        y2=float(filas.max() + 1) / alto,
    )


# ---------- Avisos (qué se dice y cuándo) ----------

class _Seguimiento:
    """Un tipo de peligro a lo largo de los cuadros: si está confirmado y si toca avisarlo."""

    def __init__(self, tipo, cuadros, alcance):

        self.tipo = tipo
        self.cuadros = max(1, cuadros)
        self.alcance = alcance

        self.peligro = None       # el último visto, con la distancia estable
        self.confirmado = False
        self._cuenta = 0
        self._distancias = deque(maxlen=MEDIDAS)
        self._visto = None        # momento en que se vio por última vez
        self._avisado = False     # ya se dijo y sigue ahí
        self._metros_aviso = None # a qué distancia se dijo
        self._ultimo = None       # momento del último aviso

    def olvidar(self):

        self.peligro = None
        self.confirmado = False
        self._cuenta = 0
        self._distancias.clear()
        self._visto = None
        self._avisado = False

    def poner(self, peligro, ahora):
        """peligro: lo visto en este cuadro, o None."""

        if peligro is not None:

            if self._distancias:

                estable = median(self._distancias)

                if abs(peligro.metros - estable) > max(
                        OTRO[0], OTRO[1] * estable):
                    # Es otra cosa: se empieza a contar de nuevo.
                    self._distancias.clear()
                    self._cuenta = 0
                    self.confirmado = False

            self._distancias.append(peligro.metros)
            self._cuenta = min(self._cuenta + 1, self.cuadros + 1)
            self._visto = ahora
            self.peligro = replace(peligro, metros=median(self._distancias))

        else:
            # Un cuadro sin verlo solo descuenta.
            self._cuenta = max(self._cuenta - 1, 0)

        if self._cuenta >= self.cuadros:
            self.confirmado = True

        elif (self.confirmado and self._cuenta == 0
                and ahora - self._visto > MANTENER):
            self.confirmado = False
            self._distancias.clear()

        if (self._avisado and not self.confirmado
                and ahora - self._visto >= SEGUNDOS_LIBRE):
            # Dejó de verse: si vuelve, se avisa otra vez.
            self._avisado = False

    def toca(self, ahora):
        """Pausa necesaria para decirlo ahora, o None si no toca."""

        # Solo lo visto en este cuadro (lo que salió de la imagen ya es viejo).
        if (not self.confirmado or self._visto != ahora
                or self.peligro.metros > self.alcance):
            return None

        metros = self.peligro.metros

        if self._ultimo is None:
            return PAUSA

        mas_cerca = (
            metros <= ACERCARSE * self._metros_aviso
            and avisos.redondear(metros)
            < avisos.redondear(self._metros_aviso)
        )

        if mas_cerca:
            return PAUSA_CERCA

        # Sigue ahí: no se repite. Se perdió y volvió: no enseguida.
        if self._avisado or ahora - self._ultimo < REPETIR:
            return None

        return PAUSA

    def dicho(self, ahora):

        self._avisado = True
        self._metros_aviso = self.peligro.metros
        self._ultimo = ahora


class DetectorPeligros:
    """Devuelve la frase urgente (o None) y los peligros vigentes.

        piso = camino.ajustar_piso(mapa.metros)
        frase, peligros = detector.actualizar(mapa.metros, piso)

    Se avisa una vez; se repite si se acerca o si volvió tras perderse.
    Prioridad: bajada, subida, cabeza.
    """

    def __init__(self, pausa=PAUSA):

        self.pausa = pausa

        self._seguimientos = {
            BAJADA: _Seguimiento(BAJADA, BAJADA_CUADROS, BAJADA_DISTANCIA),
            SUBIDA: _Seguimiento(SUBIDA, SUBIDA_CUADROS, SUBIDA_DISTANCIA),
            CABEZA: _Seguimiento(CABEZA, CABEZA_CUADROS, CABEZA_DISTANCIA),
        }

        self._ultimo = None        # momento del último aviso
        self._piso = None          # último piso bueno
        self._piso_visto = None
        self._altura = None        # altura de la cámara según ese piso

        # Para depurar y la pantalla: inclinación (grados) y altura de la cámara.
        self.inclinacion = None
        self.altura_medida = None

    def olvidar(self):
        """La vista cambió del todo: empezar de nuevo (sin borrar el último aviso)."""

        for seguimiento in self._seguimientos.values():
            seguimiento.olvidar()

        self._piso = None

    def vigentes(self):
        """Peligros confirmados, del más al menos importante."""

        return [s.peligro for s in self._seguimientos.values()
                if s.confirmado]

    def peligro(self, tipo):
        """
        El peligro confirmado de ese tipo, o None.
        """

        seguimiento = self._seguimientos[tipo]

        return seguimiento.peligro if seguimiento.confirmado else None

    def _geometria(self, limpio, piso, ahora):
        """Geometría de este cuadro, del último piso bueno o de la inclinación fija."""

        forma = limpio.shape

        piso = afinar_piso(limpio, piso)
        geo = geometria(piso, forma)

        reciente = (self._piso is not None
                    and ahora - self._piso_visto <= PISO_MEMORIA)

        if geo is not None and reciente and abs(
                geo.altura_medida / self._altura - 1.0) > CAMBIO_ALTURA:
            # La altura cambió de golpe: no es el piso.
            geo = None

        if geo is not None:
            self._altura = geo.altura_medida if not reciente \
                else 0.9 * self._altura + 0.1 * geo.altura_medida
            self._piso, self._piso_visto = piso, ahora
            return geo

        if reciente:
            return geometria(self._piso, forma)

        if INCLINACION is not None:
            return geometria(piso_supuesto(forma, INCLINACION), forma)

        return None

    def actualizar(self, metros, piso, ahora=None):
        """metros: mapa de profundidad; piso: ajustar_piso o None.
        Devuelve (frase urgente o None, peligros vigentes).
        """

        if ahora is None:
            ahora = time.monotonic()

        limpio = limpiar(metros)
        geo = self._geometria(limpio, piso, ahora)

        if geo is None:
            vistos = {}
            self.inclinacion = self.altura_medida = None

        else:
            bajada, subida = buscar_escalones(limpio, geo)
            vistos = {BAJADA: bajada, SUBIDA: subida,
                      CABEZA: buscar_cabeza(metros, geo)}
            self.inclinacion = math.degrees(geo.inclinacion)
            self.altura_medida = geo.altura_medida

        frase = None

        for tipo in TIPOS:

            seguimiento = self._seguimientos[tipo]
            seguimiento.poner(vistos.get(tipo), ahora)

            pausa = seguimiento.toca(ahora)

            if frase is not None or pausa is None:
                continue

            pausa = min(pausa, self.pausa)

            if self._ultimo is not None and ahora - self._ultimo < pausa:
                continue

            frase = seguimiento.peligro.frase()
            seguimiento.dicho(ahora)
            self._ultimo = ahora

        return frase, self.vigentes()


# ---------- Hasta dónde se ve (python modulos/guia/peligros.py) ----------

def main():

    def texto(metros):

        if metros is None:
            return "no se ve"

        return "hasta el fondo" if math.isinf(metros) else f"{metros:.1f} m"

    print(f"Cámara a {ALTURA_CAMARA:g} m, {ANGULO_VISTA:g}° de ancho.")

    for nombre, forma in (("16:9", (294, 518)), ("4:3", (392, 518))):

        print(f"\nImagen {nombre}")
        print(f"  {'inclinación':>12} {'piso desde':>11} {'piso hasta':>15} "
              f"{'cabeza (1.7 m) desde':>21}")

        for grados in (0, 5, 10, 15, 20, 25, 30, 40):
            a = alcances(grados, forma)
            print(f"  {grados:>11}° {texto(a['piso_desde']):>11} "
                  f"{texto(a['piso_hasta']):>15} "
                  f"{texto(a['cabeza_desde']):>21}")


if __name__ == "__main__":
    main()
