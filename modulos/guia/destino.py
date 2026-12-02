"""Modo guía, fase 3: "llévame a..." (ir hasta un objeto que se ve).

Recibe en cada cuadro lo que el detector ve del destino y devuelve qué decir:
    Buscar   "No veo la puerta. Gira despacio para buscarla."
    Dirigir  "La puerta está a tu derecha, a tres metros. Gira un poco a la derecha."
    Rodear   "Hay algo en el camino. Da un paso a la izquierda."
    Llegar   "Detente. Llegaste a la puerta."
    Manija   "La manija está a tu derecha, a la altura de la cintura."

Solo lleva a objetos que se ven desde donde está la persona (no hay mapa).

Variables de entorno: GUIA_LLEGADA (0.8 m), GUIA_ALTURA_CAMARA (1.3 m),
GUIA_BUSCAR_SEGUNDOS (45), GUIA_ANGULO (60°).
"""

import math
import os
import time
import unicodedata
from dataclasses import dataclass
from statistics import median

from guia import avisos, camino


# ---------- Configuración ----------

ANGULO_VISTA = camino.ANGULO_VISTA

# A menos de esto se dice "Llegaste".
LLEGADA = float(os.getenv("GUIA_LLEGADA", "0.8"))

# Altura de la cámara (al pecho), en metros.
ALTURA_CAMARA = float(os.getenv("GUIA_ALTURA_CAMARA", "1.3"))

# Segundos buscando el destino antes de rendirse.
BUSCAR_MAXIMO = float(os.getenv("GUIA_BUSCAR_SEGUNDOS", "45"))

# Cada cuánto se repite "sigo sin ver…" mientras se busca.
BUSCAR_REPETIR = 7.0

# Grados que cuentan como "al frente" y holgura para no parpadear.
CENTRADO = 8.0
HOLGURA_ANGULO = 4.0

# Hasta estos grados es "gira un poco"; más es "gira".
GRADOS_POCO = 18.0
HOLGURA_POCO = 2.0

# Cuadros para aceptar una instrucción nueva (menos para pasar de girar a avanzar).
CUADROS_ESTABLE = 4
CUADROS_CENTRAR = 2

# Segundos mínimos entre dos frases y segundos para confirmar la misma.
PAUSA = 2.0
CONFIRMAR = 5.0

# Por debajo de esto ya se avanza despacio ("Ya casi").
CERCA = 1.5

# Cuadros seguidos a menos de LLEGADA para dar por llegado.
CUADROS_LLEGADA = 3

# Segundos sin ver el destino antes de buscarlo otra vez.
PERDIDA = 2.5

# Igual, pero si se perdió estando cerca y de frente (de cerca el detector ya no lo ve).
PERDIDA_CERCA = 8.0

# Metros a acercarse para reiniciar esa espera.
AVANCE_CERCA = 0.05

# Para reconocer el mismo objeto si cambia de número: diferencia máxima de lugar y distancia.
ANCHO_PARECIDO = 0.25
FRACCION_PARECIDO = 0.30
METROS_PARECIDO = 0.5

# Algo estorba si está este tanto antes que el destino.
MARGEN_DESTINO = 0.6

# Lo cercano al frente ES el destino si no está más cerca que él por más de esto.
HOLGURA_DESTINO = 0.3

# Ancho del corredor (fracción de la imagen).
CORREDOR_X = (0.35, 0.65)

# Tras un rodeo: segundos avanzando antes de volver a apuntar al destino.
SEGUNDOS_RODEO = 5.0

# Tras llegar: segundos en que lo de enfrente se sigue tomando como el destino.
SEGUNDOS_TRAS_LLEGAR = 8.0

# Manija

# Qué destino tiene manija y cómo se llama la manija en el detector.
CON_MANIJA = "puerta"
MANIJA = "manija"

# Margen extra alrededor de la puerta para buscar la manija.
MARGEN_MANIJA = 0.15

# Veces que tiene que verse la manija para creerla.
VECES_MANIJA = 2

# Segundos que se espera a ver la manija después de llegar.
ESPERA_MANIJA = 2.5

# Vista hace menos de esto = "la estoy viendo"; hasta RECUERDO_MANIJA = "la vi".
MANIJA_RECIENTE = 1.5
RECUERDO_MANIJA = 10.0

# Altura sobre el piso (metros) -> cómo se dice.
ALTURAS = [
    (0.60, "de las rodillas"),
    (0.90, "de la cadera"),
    (1.15, "de la cintura"),
    (1.40, "del pecho"),
    (1.60, "de los hombros"),
]
ALTURA_ARRIBA = "de la cabeza"

# Estados (los mismos que usa la página).
BUSCANDO = "buscando"
DIRIGIENDO = "dirigiendo"
LLEGO = "llego"
CANCELADO = "cancelado"
NO_ENCONTRADO = "no_encontrado"
DESCONOCIDO = "desconocido"

LADOS = camino.LADOS


# ---------- Nombres ----------

FEMENINOS = {
    "persona", "mesa", "silla", "banca", "computadora", "laptop",
    "impresora", "tableta", "television", "camara", "pluma", "mochila",
    "bolsa", "botella", "taza", "cuchara", "copa", "caja", "papelera",
    "canasta", "puerta", "ventana", "lampara", "almohada", "cobija",
    "cortina", "bicicleta", "motocicleta", "camioneta", "maleta", "manija",
}
PLURALES = {"audifonos": "los", "tijeras": "las"}


def sin_acentos(texto):
    """
    "Sofá " -> "sofa" (la ñ se queda).
    """

    texto = " ".join(texto.lower().split()).replace("ñ", "\0")
    texto = "".join(
        c for c in unicodedata.normalize("NFD", texto)
        if unicodedata.category(c) != "Mn"
    )

    return texto.replace("\0", "ñ")


def resolver(texto, nombres):
    """"la puerta" / "sofá" / "sillas" -> nombre del detector, o None si no se conoce."""

    pedido = sin_acentos(texto)
    conocidos = {sin_acentos(nombre): nombre for nombre in nombres}

    for articulo in ("el ", "la ", "los ", "las ", "un ", "una ", "al "):
        if pedido.startswith(articulo):
            pedido = pedido[len(articulo):]
            break

    for intento in (pedido, pedido.rstrip("s"), pedido[:-2]):
        if intento and intento in conocidos:
            return conocidos[intento]

    return None


def articulo(nombre):
    """
    "puerta" -> "la"; "monitor" -> "el"; "audífonos" -> "los".
    """

    primera = sin_acentos(nombre).split(" ")[0]

    if primera in PLURALES:
        return PLURALES[primera]

    return "la" if primera in FEMENINOS else "el"


def con_articulo(nombre):

    return f"{articulo(nombre)} {nombre}"


def hacia(nombre):
    """
    "a la puerta", "al monitor".
    """

    el = articulo(nombre)

    return f"al {nombre}" if el == "el" else f"a {el} {nombre}"


def _mayuscula(texto):

    return texto[0].upper() + texto[1:]


# ---------- Geometría ----------

def angulo_horizontal(x, angulo=ANGULO_VISTA):
    """Grados a la derecha (negativo = izquierda). x: 0 a 1."""

    tangente = (2 * x - 1) * math.tan(math.radians(angulo / 2))

    return math.degrees(math.atan(tangente))


def altura_por_angulo(x, y, distancia, ancho, alto,
                      altura_camara=ALTURA_CAMARA, angulo=ANGULO_VISTA):
    """Altura sobre el piso (m) de un punto, con la cámara derecha a `altura_camara`.
    x, y de 0 a 1; distancia en metros; ancho, alto en píxeles.
    """

    media = math.tan(math.radians(angulo / 2))
    de_lado = (2 * x - 1) * media
    abajo = (2 * y - 1) * media * alto / ancho

    # Distancia "hacia el frente".
    frente = distancia / math.sqrt(1 + de_lado * de_lado)

    return altura_camara - frente * abajo


def frase_altura(metros):
    """
    1.0 -> "a la altura de la cintura".
    """

    for hasta, parte in ALTURAS:
        if metros < hasta:
            return f"a la altura {parte}"

    return f"a la altura {ALTURA_ARRIBA}"


def _centro(caja):

    return (caja[0] + caja[2]) / 2, (caja[1] + caja[3]) / 2


# ---------- Lo que se devuelve ----------

@dataclass(frozen=True)
class Aviso:

    frase: str
    urgente: bool = False
    estado: str = ""
    manija: dict = None     # solo en el aviso de la manija
    objeto: str = None      # solo si se pidió algo que no se conoce


@dataclass(frozen=True)
class Paso:
    """
    Una instrucción hacia el destino.
    """

    clave: tuple      # lo que la distingue de otra al hablar
    frase: str        # lo que se dice al cambiar
    confirmar: str    # lo que se dice si sigue igual
    flecha: str       # para la pantalla
    orden: str = ""   # solo qué hacer, cuando ya se dijo dónde está

    @property
    def breve(self):

        return self.orden or self.frase

    @property
    def avanza(self):

        return self.clave[0] in ("avanza", "cerca")

    @property
    def gira(self):

        return self.clave[0] in ("gira", "gira_poco")


# ---------- Guía hacia un destino ----------

class GuiaDestino:
    """iniciar("puerta") y luego actualizar(...) en cada cuadro. Devuelven un Aviso o None.

    Los objetos necesitan .caja, .distancia y .track_id; las manijas .caja,
    .distancia y .altura (si se pudo medir).
    """

    def __init__(self, llegada=LLEGADA, altura_camara=ALTURA_CAMARA,
                 buscar_maximo=BUSCAR_MAXIMO):

        self.llegada = llegada
        self.altura_camara = altura_camara
        self.buscar_maximo = buscar_maximo

        self.estado = None        # BUSCANDO, DIRIGIENDO, LLEGO… o None
        self.clave = None         # nombre del detector ("sofa")
        self.nombre = None        # como se dice ("sofá")
        self.texto = ""           # para la pantalla
        self.flecha = None
        self.distancia = None     # metros al destino (última medida)
        self._fin = None          # momento en que terminó
        self._esperando_manija = False

        self._limpiar()

    def _limpiar(self):

        # Seguimiento del objeto
        self._id = None
        self._x = None            # centro, fracción del ancho
        self._caja = None
        self._ancho = None
        self._angulo = 0.0
        self._t_visto = None
        self._visto_ahora = False
        self._de_cerca = False    # no se ve, pero está cerca y al frente
        self._referencia = 0.0    # distancia desde la que se mide el avance

        # Búsqueda
        self._t_buscar = None
        self._t_dicho_buscar = None
        self._ya_visto = False

        # Instrucciones
        self._zona = None         # "centro", "poco", "gira"
        self._paso = None         # Paso vigente
        self._dicha = None        # clave de la última que se dijo
        self._seguidos = 0
        self._ultimo = None       # momento de la última frase
        self._t_bloqueo = None    # última vez que el camino estuvo tapado
        self._salida = None       # camino.Instruccion del rodeo vigente
        self._cerca = 0           # cuadros seguidos a menos de LLEGADA

        # Manija: [(momento, grados, altura, lugar en la puerta 0..1)]
        self._manijas = []
        self._t_llegada = None

    # ---------- Estado ----------

    @property
    def activa(self):

        return self.estado in (BUSCANDO, DIRIGIENDO) \
            or self._esperando_manija

    def calla(self, nombre, ahora=None):
        """¿No anunciar este objeto como aviso normal? (el destino y su manija los dice esta guía)"""

        if self.clave is None:
            return False

        if nombre != self.clave and not (nombre == MANIJA
                                         and self.clave == CON_MANIJA):
            return False

        return self.activa or self._recien_llego(ahora)

    def _recien_llego(self, ahora=None):

        if ahora is None:
            ahora = time.monotonic()

        return (self.estado == LLEGO and self._fin is not None
                and ahora - self._fin < SEGUNDOS_TRAS_LLEGAR)

    def es_el_obstaculo(self, corredor, ahora=None):
        """¿Lo cercano al frente es el destino? Entonces no se dice "Detente"."""

        if ahora is None:
            ahora = time.monotonic()

        if self._esperando_manija or self._recien_llego(ahora):
            return True

        if (self.estado != DIRIGIENDO or corredor is None
                or self._caja is None or self.distancia is None):
            return False

        # Tan cerca que ya no se ve: es lo de enfrente.
        if self._de_cerca:
            return corredor <= self.distancia + HOLGURA_DESTINO

        # Se ve (o se acaba de ver) y su caja toca el corredor.
        if ahora - self._t_visto > PERDIDA:
            return False

        x1, _, x2, _ = self._caja

        if not (x2 > self._ancho * CORREDOR_X[0]
                and x1 < self._ancho * CORREDOR_X[1]):
            return False

        return corredor >= self.distancia - HOLGURA_DESTINO

    @property
    def caja(self):
        """Caja del destino si se ve (para dibujarla)."""

        if self.estado == DIRIGIENDO and self._visto_ahora:
            return self._caja

        return None

    def resumen(self):
        """Lo que la página muestra del destino."""

        if self.estado is None:
            return {"activo": False}

        return {
            "activo": self.activa,
            "estado": self.estado,
            "objeto": self.nombre,
            "texto": self.texto,
            "flecha": self.flecha,
            "distancia": (avisos.distancia_corta(self.distancia)
                          if self.distancia is not None
                          and self.estado in (DIRIGIENDO, LLEGO) else None),
        }

    # ---------- Órdenes ----------

    def desconocido(self, pedido):
        """
        Se pidió algo que el detector no reconoce.
        """

        if self.activa:
            # Lo que se estaba haciendo sigue.
            return Aviso(f"No conozco el objeto {pedido}.", True,
                         DESCONOCIDO, objeto=pedido)

        self.estado = DESCONOCIDO
        self.clave = None
        self.nombre = pedido
        self.texto = f"No conozco: {pedido}"
        self.flecha = None
        self.distancia = None

        return Aviso(
            f"No conozco el objeto {pedido}. Pide otro, por ejemplo "
            "puerta o silla.", True, DESCONOCIDO, objeto=pedido
        )

    def iniciar(self, clave, nombre=None, ahora=None):
        """Empieza a guiar hacia `clave`. nombre = cómo se dice en voz alta."""

        if ahora is None:
            ahora = time.monotonic()

        self._limpiar()
        self.clave = clave
        self.nombre = nombre or clave
        self.estado = BUSCANDO
        self.distancia = None
        self.flecha = "buscar"
        self.texto = f"Buscando {con_articulo(self.nombre)}…"
        self._fin = None
        self._esperando_manija = False
        self._t_buscar = ahora

        # Lo primero que se diga lo decide actualizar() en el siguiente cuadro.
        return Aviso(f"Busco {con_articulo(self.nombre)}.", True, BUSCANDO)

    def cancelar(self, ahora=None):
        """Deja de guiar. Aviso, o None si no había destino."""

        if not self.activa:
            return None

        if ahora is None:
            ahora = time.monotonic()

        # Ya se había llegado (solo faltaba la manija): sigue "llegó".
        if self._esperando_manija:
            self._esperando_manija = False
            return None

        return self._terminar(
            CANCELADO, f"Dejo de guiarte {hacia(self.nombre)}.", ahora,
            texto="Cancelado",
        )

    def _terminar(self, estado, frase, ahora, texto, urgente=True):

        self.estado = estado
        self.texto = texto
        self.flecha = "alto" if estado == LLEGO else None
        self._fin = ahora
        self._esperando_manija = False

        return Aviso(frase, urgente, estado)

    def repetir(self):
        """Respuesta a "¿por dónde voy?", o None si no hay destino."""

        if not self.activa:
            return None

        el = con_articulo(self.nombre)

        if self._esperando_manija:
            return f"Llegaste {hacia(self.nombre)}. Busco la manija."

        if self.estado == BUSCANDO or self._paso is None:
            return f"No veo {el}. Gira despacio para buscarla." \
                if articulo(self.nombre) == "la" \
                else f"No veo {el}. Gira despacio para buscarlo."

        return (f"{_mayuscula(el)} está {self._lugar()}, "
                f"{avisos.frase_distancia(self.distancia)}. "
                f"{self._paso.breve}")

    def alto_dicho(self, salida=None, ahora=None):
        """Se acaba de decir "Detente": no hablar encima ni repetir la salida."""

        if not self.activa:
            return

        if ahora is None:
            ahora = time.monotonic()

        self._ultimo = ahora

        if self.estado != DIRIGIENDO:
            return

        self._t_bloqueo = ahora

        if salida is not None:
            paso = self._paso_rodeo(salida)
            self._salida = salida
            self._paso = paso
            self._dicha = paso.clave
            self._seguidos = 0
            self._pantalla(paso)

    # ---------- Cada cuadro ----------

    def actualizar(self, candidatos, ancho, alto, libres=None,
                   corredor=None, alto_activo=False, manijas=(),
                   ahora=None):
        """candidatos:  lo que el detector ve con el nombre del destino.
        ancho, alto: tamaño de la imagen.
        libres:      metros libres por franja (para rodear).
        corredor:    metros a lo más cercano al frente.
        alto_activo: hay un "Detente" que NO es el destino.
        manijas:     manijas visibles (solo para puertas).
        """

        if not self.activa:
            return None

        if ahora is None:
            ahora = time.monotonic()

        objeto = self._elegir(candidatos, ancho, ahora)
        self._visto_ahora = objeto is not None

        if objeto is not None:
            self._ver(objeto, ancho, ahora)

        if self.clave == CON_MANIJA:
            self._ver_manijas(manijas, ancho, alto, ahora)

        if self._esperando_manija:
            return self._decir_manija(ahora)

        if self.estado == BUSCANDO:

            if objeto is None:
                return self._buscar(ahora)

            self.estado = DIRIGIENDO

        # Dirigiendo
        de_frente = (self._visto_ahora
                     and self.es_el_obstaculo(corredor, ahora))

        if objeto is None:
            return self._sin_verlo(corredor, ahora)

        # ¿Llegó? Si es lo de enfrente, cuenta su parte más cercana.
        cerca = min(self.distancia, corredor) if de_frente \
            else self.distancia

        self._cerca = self._cerca + 1 if cerca <= self.llegada else 0

        if self._cerca >= CUADROS_LLEGADA:
            return self._llegar(ahora)

        return self._dirigir(libres, alto_activo and not de_frente, ahora)

    # ---------- Seguir al mismo objeto ----------

    def _elegir(self, candidatos, ancho, ahora):

        candidatos = list(candidatos)

        if not candidatos:
            return None

        # Aún no se sigue ninguno: el más cercano.
        if self._id is None or self.estado == BUSCANDO:
            return min(candidatos, key=lambda c: c.distancia)

        for candidato in candidatos:
            if candidato.track_id == self._id:
                return candidato

        # Le cambió el número: el más parecido en lugar y distancia.
        def diferencia(candidato):

            x = _centro(candidato.caja)[0] / ancho
            metros = max(METROS_PARECIDO, FRACCION_PARECIDO * self.distancia)

            return max(abs(x - self._x) / ANCHO_PARECIDO,
                       abs(candidato.distancia - self.distancia) / metros)

        mejor = min(candidatos, key=diferencia)

        return mejor if diferencia(mejor) <= 1.0 else None

    def _ver(self, objeto, ancho, ahora):

        self._id = objeto.track_id
        self._caja = tuple(objeto.caja)
        self._ancho = ancho
        self._x = _centro(objeto.caja)[0] / ancho
        self._angulo = angulo_horizontal(self._x)
        self._t_visto = ahora
        self._de_cerca = False
        self.distancia = float(objeto.distancia)

    # ---------- Buscar ----------

    def _girar_a_buscar(self):

        return "Gira despacio para buscarla." \
            if articulo(self.nombre) == "la" \
            else "Gira despacio para buscarlo."

    def _buscar(self, ahora):

        el = con_articulo(self.nombre)

        if ahora - self._t_buscar >= self.buscar_maximo:
            return self._terminar(
                NO_ENCONTRADO,
                f"No encontré {el}. Dejo de buscar. Puedes pedírmelo "
                "otra vez desde otro lugar.",
                ahora, texto=f"No encontré {el}",
            )

        if self._t_dicho_buscar is None:
            self._t_dicho_buscar = ahora
            self._ultimo = ahora
            return Aviso(f"No veo {el}. {self._girar_a_buscar()}",
                         False, BUSCANDO)

        if ahora - self._t_dicho_buscar >= BUSCAR_REPETIR:
            self._t_dicho_buscar = ahora
            self._ultimo = ahora
            return Aviso(f"Todavía no veo {el}. Sigue girando despacio.",
                         False, BUSCANDO)

        return None

    def _sin_verlo(self, corredor, ahora):
        """Dirigiendo, pero en este cuadro no se ve."""

        # De muy cerca deja de verse: si iba de frente y sigue habiendo algo ahí,
        # es él. Seguir con la distancia del corredor.
        if (self._zona == "centro" and self.distancia <= CERCA
                and corredor is not None
                and corredor <= self.distancia + HOLGURA_DESTINO
                and ahora - self._t_visto < PERDIDA_CERCA):

            # Mientras se acerque, no corre la espera.
            if not self._de_cerca:
                self._referencia = self.distancia

            if corredor < self._referencia - AVANCE_CERCA:
                self._referencia = corredor
                self._t_visto = ahora

            self._de_cerca = True
            self.distancia = min(self.distancia, corredor)
            self._cerca = self._cerca + 1 if corredor <= self.llegada else 0

            if self._cerca >= CUADROS_LLEGADA:
                return self._llegar(ahora)

            if self._ultimo is None or ahora - self._ultimo >= CONFIRMAR:

                inicio = "Sigue despacio." if self._dicha == ("cerca",) \
                    else "Ya casi. Avanza despacio."
                self._dicha = ("cerca",)
                self._ultimo = ahora

                return Aviso(
                    f"{inicio} {_mayuscula(con_articulo(self.nombre))} "
                    f"está {avisos.frase_distancia(self.distancia)}.",
                    False, DIRIGIENDO,
                )

            return None

        self._de_cerca = False

        if ahora - self._t_visto < PERDIDA:
            return None

        # Se perdió: buscar otra vez hacia donde estaba.
        el = con_articulo(self.nombre)
        lado = LADOS[-1 if self._angulo < 0 else 1]

        if abs(self._angulo) <= CENTRADO:
            pista = self._girar_a_buscar()
        else:
            pista = (f"Estaba a tu {lado}. Gira despacio a la {lado}.")

        self._limpiar()
        self.estado = BUSCANDO
        self.flecha = "buscar"
        self.texto = f"Buscando {el}…"
        self._t_buscar = ahora
        self._t_dicho_buscar = ahora
        self._ultimo = ahora

        return Aviso(f"Perdí de vista {el}. {pista}", False, BUSCANDO)

    # ---------- Dirigir ----------

    def _lugar(self):

        if abs(self._angulo) <= CENTRADO:
            return "al frente"

        return f"a tu {LADOS[-1 if self._angulo < 0 else 1]}"

    def _zona_nueva(self):
        """Zona según el ángulo, con holgura respecto a la anterior."""

        grados = abs(self._angulo)
        centro = CENTRADO + (HOLGURA_ANGULO if self._zona == "centro" else 0)

        if grados <= centro:
            return "centro"

        poco = GRADOS_POCO + (HOLGURA_POCO if self._zona == "poco"
                              else -HOLGURA_POCO if self._zona == "gira"
                              else 0)

        return "poco" if grados <= poco else "gira"

    def _paso_rodeo(self, salida):
        """Instrucción de camino.decidir convertida en paso hacia el destino."""

        if salida.tipo == camino.SIN_PASO:
            return Paso(
                ("sin_paso",),
                f"No hay paso libre hacia {con_articulo(self.nombre)}. "
                "Gira despacio para buscar otro camino.",
                "Sigue sin haber paso. Gira despacio.", "alto",
            )

        if salida.tipo == camino.DESPACIO:
            return Paso(("despacio",), salida.corta(), salida.confirmar(),
                        "frente")

        return Paso(
            ("rodeo", salida.tipo, salida.lado),
            f"Hay algo en el camino. {salida.corta()}", salida.corta(),
            LADOS[salida.lado],
        )

    def _paso_nuevo(self, libres, alto_activo, ahora):
        """Instrucción que toca en este cuadro."""

        el = _mayuscula(con_articulo(self.nombre))
        metros = avisos.frase_distancia(self.distancia)
        centrado = self._zona == "centro"

        # ¿Algo estorba? (si el destino está de frente o tras un rodeo)
        en_rodeo = (self._t_bloqueo is not None
                    and ahora - self._t_bloqueo < SEGUNDOS_RODEO)

        if libres is not None and (centrado or en_rodeo):

            frente = camino.pasos(libres)[len(libres) // 2]
            avanzando = self._paso is not None and self._paso.avanza
            limite = camino.LIBRE - (camino.HOLGURA if avanzando else 0.0)

            if centrado:
                limite = min(limite, self.distancia - MARGEN_DESTINO)

            if alto_activo or frente < limite:

                if centrado or alto_activo:
                    self._t_bloqueo = ahora

                salida = camino.decidir(libres, self._salida)

                if salida.tipo != camino.AVANZAR:
                    self._salida = salida
                    return self._paso_rodeo(salida)

            elif not centrado:
                # Ya se libró: avanzar y luego volver a apuntar al destino.
                self._salida = None
                return Paso(("libre",), "Camino libre. Avanza dos pasos.",
                            "Avanza dos pasos.", "frente")

        self._salida = None

        # Hacia el destino
        if centrado:

            if self.distancia <= CERCA:
                return Paso(
                    ("cerca",),
                    f"Ya casi. {el} está {metros}. Avanza despacio.",
                    f"Sigue despacio. {el} está {metros}.", "frente",
                    "Ya casi. Avanza despacio.",
                )

            return Paso(("avanza",), "Avanza.",
                        f"Sigue avanzando. {el} está {metros}.", "frente")

        lado = -1 if self._angulo < 0 else 1
        nombre = LADOS[lado]

        if self._zona == "poco":
            return Paso(("gira_poco", lado), f"Gira un poco a la {nombre}.",
                        f"Gira un poco más a la {nombre}.", nombre)

        return Paso(("gira", lado), f"Gira a la {nombre}.",
                    f"Sigue girando a la {nombre}.", nombre)

    def _pantalla(self, paso):

        self.flecha = paso.flecha
        self.texto = paso.breve.rstrip(".")

    def _dirigir(self, libres, alto_activo, ahora):

        self._zona = self._zona_nueva()
        nuevo = self._paso_nuevo(libres, alto_activo, ahora)

        # ¿Cambia la instrucción vigente?
        if self._paso is None or nuevo.clave == self._paso.clave:
            self._paso = nuevo
            self._seguidos = 0

        else:
            self._seguidos += 1
            hacen_falta = CUADROS_CENTRAR \
                if self._paso.gira and nuevo.avanza else CUADROS_ESTABLE

            if self._seguidos >= hacen_falta:
                self._paso = nuevo
                self._seguidos = 0

        paso = self._paso
        self._pantalla(paso)

        # ¿Qué se dice?
        el = con_articulo(self.nombre)
        metros = avisos.frase_distancia(self.distancia)

        # Primera vez que se ve: dónde está y qué hacer.
        if not self._ya_visto:

            self._ya_visto = True
            self._dicha = paso.clave
            self._ultimo = ahora

            inicio = f"Ya veo {el}: está" if self._t_dicho_buscar \
                else f"{_mayuscula(el)} está"

            return Aviso(f"{inicio} {self._lugar()}, {metros}. {paso.breve}",
                         False, DIRIGIENDO)

        reciente = (self._ultimo is not None
                    and ahora - self._ultimo < PAUSA)

        if paso.clave != self._dicha:

            # Quedó de frente tras girar: decirlo ya para que deje de girar.
            de_girar = (paso.avanza and self._dicha is not None
                        and self._dicha[0] in ("gira", "gira_poco"))

            if reciente and not de_girar:
                return None

            if paso.clave == ("avanza",) and self._dicha is not None:
                frase = "Bien, avanza."
            elif paso.clave == ("cerca",) and de_girar:
                frase = "Bien. " + paso.frase
            else:
                frase = paso.frase

            self._dicha = paso.clave
            self._ultimo = ahora

            return Aviso(frase, de_girar, DIRIGIENDO)

        if self._ultimo is None or ahora - self._ultimo >= CONFIRMAR:
            self._ultimo = ahora
            return Aviso(paso.confirmar, False, DIRIGIENDO)

        return None

    # ---------- Llegar ----------

    def _llegar(self, ahora):

        aviso = self._terminar(
            LLEGO, f"Detente. Llegaste {hacia(self.nombre)}.", ahora,
            texto=f"Llegaste {hacia(self.nombre)}",
        )

        if self.clave == CON_MANIJA:
            self._esperando_manija = True
            self._t_llegada = ahora

        return aviso

    # ---------- Manija ----------

    def _ver_manijas(self, manijas, ancho, alto, ahora):
        """Guarda dónde se ve la manija de la puerta destino."""

        self._manijas = [m for m in self._manijas
                         if ahora - m[0] <= RECUERDO_MANIJA]

        if not manijas:
            return

        # Caja de la puerta, agrandada.
        puerta = None

        if self._caja is not None and ahora - self._t_visto <= PERDIDA:
            x1, y1, x2, y2 = self._caja
            mx = (x2 - x1) * MARGEN_MANIJA
            my = (y2 - y1) * MARGEN_MANIJA
            puerta = (x1 - mx, y1 - my, x2 + mx, y2 + my)

        elif not self._esperando_manija:
            # Sin puerta a la vista y sin haber llegado: no se sabe de cuál es.
            return

        mejor = None

        for manija in manijas:

            cx, cy = _centro(manija.caja)

            if puerta is not None and not (puerta[0] <= cx <= puerta[2]
                                           and puerta[1] <= cy <= puerta[3]):
                continue

            # De varias, la más cercana.
            if mejor is None or manija.distancia < mejor.distancia:
                mejor = manija

        if mejor is None:
            return

        cx, cy = _centro(mejor.caja)
        altura = getattr(mejor, "altura", None)

        if altura is None:
            altura = altura_por_angulo(
                cx / ancho, cy / alto, mejor.distancia, ancho, alto,
                self.altura_camara,
            )

        en_puerta = None

        if puerta is not None:
            x1, _, x2, _ = self._caja
            en_puerta = (cx - x1) / max(1.0, x2 - x1)

        self._manijas.append(
            (ahora, angulo_horizontal(cx / ancho), float(altura), en_puerta)
        )

    def _decir_manija(self, ahora):
        """
        Ya se llegó a la puerta: dónde está la manija.
        """

        recientes = [m for m in self._manijas
                     if ahora - m[0] <= MANIJA_RECIENTE]

        # La está viendo: lado respecto a la persona.
        if len(recientes) >= VECES_MANIJA:

            grados = median(m[1] for m in recientes)
            altura = median(m[2] for m in recientes)

            if abs(grados) <= CENTRADO:
                lado, donde = "centro", "al centro, frente a ti"
            else:
                lado = LADOS[-1 if grados < 0 else 1]
                donde = f"a tu {lado}"

            return self._aviso_manija(
                f"La manija está {donde}, más o menos "
                f"{frase_altura(altura)}. Estira la mano.",
                True, lado, altura, ahora,
            )

        if ahora - self._t_llegada < ESPERA_MANIJA:
            return None

        # La vio al acercarse: lado dentro de la puerta.
        vistas = [m for m in self._manijas if m[3] is not None]

        if len(vistas) >= VECES_MANIJA:

            en_puerta = median(m[3] for m in vistas)
            altura = median(m[2] for m in vistas)

            if en_puerta < 0.35:
                lado, donde = "izquierda", "del lado izquierdo de la puerta"
            elif en_puerta > 0.65:
                lado, donde = "derecha", "del lado derecho de la puerta"
            else:
                lado, donde = "centro", "al centro de la puerta"

            return self._aviso_manija(
                f"Vi la manija {donde}, más o menos "
                f"{frase_altura(altura)}. Estira la mano.",
                True, lado, altura, ahora,
            )

        return self._aviso_manija(
            "No veo la manija. Suele estar a la altura de la cintura, en "
            "una orilla de la puerta. Búscala con la mano.",
            False, None, None, ahora,
        )

    def _aviso_manija(self, frase, vista, lado, altura, ahora):

        self._esperando_manija = False
        self._fin = ahora

        manija = {"vista": vista}

        if vista:
            manija["lado"] = lado
            manija["altura"] = frase_altura(altura)
            manija["metros"] = round(altura, 2)

        return Aviso(frase, False, LLEGO, manija)
