"""Modo guía para la página web (lo lanza servidor.py con .venv).

Junta el detector de objetos (YOLOE) y la profundidad en el mismo cuadro:
- Fase 1: dice cada objeto con su distancia ("silla a un metro al frente")
  y "Detente" si hay algo cerca al frente.
- Fase 2: por dónde caminar (camino.py), si la guía está encendida.
- Fase 3: "llévame a..." un objeto (destino.py).
- Fase 4: escalones y cosas a la altura de la cabeza (peligros.py).

Es un apoyo: NO reemplaza al bastón ni al perro guía.

Órdenes por stdin: pausar, reanudar, describir, guiar, no_guiar, donde,
ir:<objeto>, cancelar_ir, salir.

Variables de entorno: GUIA_CADA (medir cada N cuadros), GUIA_HILOS (2).
"""

import sys
from pathlib import Path

RUTA_MODULOS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RUTA_MODULOS))
sys.path.insert(0, str(RUTA_MODULOS / "detecion_objetos"))

from comun import canal_web  # noqa: E402

# Antes de importar cv2 y torch.
canal = canal_web.abrir()

import logging  # noqa: E402
import os  # noqa: E402
import time  # noqa: E402
from collections import deque  # noqa: E402
from statistics import median  # noqa: E402

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from comun import camaras  # noqa: E402
import detector  # noqa: E402
from guia import avisos, camino, destino, peligros  # noqa: E402
from guia.profundidad import (  # noqa: E402
    EstimadorProfundidad, factor_lateral, sin_imagen,
)

log = logging.getLogger("vision_solidaria")

# Todo se trabaja a este ancho (el que usa YOLOE; más rápido y es el video de la página).
ANCHO_TRABAJO = 960
CALIDAD_JPEG = 70

# Cada cuánto se manda la lista de objetos aunque no haya cambiado.
CADA_LISTA_SEGUNDOS = 1.0

# Medir la profundidad cada N cuadros (~6 ms en una RTX 4060, así que en todos).
CADA_PROFUNDIDAD = max(1, int(os.getenv("GUIA_CADA", "1")))

# Corredor por donde se camina: tercio central, sin la parte de arriba.
CORREDOR_X = (0.35, 0.65)
CORREDOR_Y = (0.20, 1.00)

# Mediana de estas últimas medidas del corredor.
MEDIDAS_CORREDOR = 3

# Nombrar el objeto en el "Detente" si está a menos de esto de lo más cercano.
HOLGURA_OBJETO = 0.4

# Segundos sin repetir un objeto que ya se nombró en un "Detente".
SEGUNDOS_YA_DICHO = 6.0

# Hilos de CPU para torch: más no acelera y calienta la laptop.
HILOS_CPU = max(1, int(os.getenv("GUIA_HILOS", "2")))

# Cuadros sin imagen para avisar, y con imagen para volver a medir.
CUADROS_SIN_IMAGEN = 8

AVISO_SIN_IMAGEN = (
    "No veo nada: la cámara está tapada o hay muy poca luz. "
    "No puedo avisarte de obstáculos."
)

# Cada cuánto se escriben los cuadros por segundo en la terminal.
CADA_FPS_SEGUNDOS = 5.0

ROJO = (0, 0, 255)
BLANCO = (255, 255, 255)
GRIS = (200, 200, 200)
VERDE = (80, 200, 60)
AMARILLO = (0, 200, 255)
NEGRO = (0, 0, 0)

# Metros libres con los que la barra de una franja se llena.
BARRA_METROS = 5.0

# OpenCV no dibuja acentos.
SIN_ACENTOS = str.maketrans("áéíóúñÁÉÍÓÚÑ", "aeiounAEIOUN")

# Un color por tipo de objeto.
COLORES = [
    "#22c55e", "#2563eb", "#f97316", "#9333ea",
    "#e11d48", "#0891b2", "#ca8a04", "#db2777",
]
_color_de = {}


def color(nombre):

    if nombre not in _color_de:
        _color_de[nombre] = COLORES[len(_color_de) % len(COLORES)]

    return _color_de[nombre]


def bgr(hexadecimal):

    r, g, b = (int(hexadecimal[i:i + 2], 16) for i in (1, 3, 5))

    return (b, g, r)


def nombre_bonito(nombre):
    """"telefono" -> "teléfono"."""

    return detector.PRONUNCIACION.get(nombre, nombre)


def frase(det):

    return avisos.frase_objeto(
        nombre_bonito(det.nombre), det.distancia, det.posicion
    )


# ---------- Avisos de objetos ----------

acercamiento = avisos.Acercamiento()

# "Llévame a…": la guía hacia un objeto.
destino_guia = destino.GuiaDestino()

# Objetos a los que se puede pedir ir.
NOMBRES_DESTINO = set(detector.CLASES.values())

# (nombre, lugar) -> momento en que se dijo dentro de un "Detente"
_dicho_en_alto = {}


def anunciar(det):
    """Manda a la página los avisos del Anunciador, con distancia."""

    ahora = time.monotonic()
    clave = (det.nombre, det.posicion)

    acercamiento.anunciado(det.nombre, det.posicion, det.distancia, ahora)

    # Recién dicho en un "Detente": no repetir.
    if ahora - _dicho_en_alto.get(clave, -1e9) < SEGUNDOS_YA_DICHO:
        return

    # Es el destino (o su manija): lo dice la guía de destino.
    if destino_guia.calla(det.nombre, ahora):
        return

    print(f"[AVISO] {frase(det)}")
    canal.decir(frase(det))


detector.anunciar = anunciar


def avisar_acercamientos(confirmados):
    """Repite un objeto cuando está bastante más cerca."""

    vistos = set()

    for det in confirmados:

        clave = (det.nombre, det.posicion)

        if clave in vistos:
            continue

        vistos.add(clave)

        if acercamiento.toca(det.nombre, det.posicion, det.distancia):
            anunciar(det)


# ---------- Distancias ----------

def mascaras_por_id(resultados, ids, forma):
    """{track_id: silueta} al tamaño del mapa de profundidad (sin el relleno de YOLOE)."""

    mascaras = resultados.masks
    cajas = resultados.boxes

    if mascaras is None or cajas is None or cajas.id is None or not ids:
        return {}

    import torch
    import torch.nn.functional as F

    datos = mascaras.data
    alto_m, ancho_m = datos.shape[1:]
    alto_0, ancho_0 = resultados.orig_shape

    escala = min(alto_m / alto_0, ancho_m / ancho_0)
    relleno_x = (ancho_m - ancho_0 * escala) / 2
    relleno_y = (alto_m - alto_0 * escala) / 2

    arriba = int(round(relleno_y - 0.1))
    izquierda = int(round(relleno_x - 0.1))
    abajo = alto_m - int(round(relleno_y + 0.1))
    derecha = ancho_m - int(round(relleno_x + 0.1))

    seguimiento = cajas.id.int().tolist()
    filas = [i for i, tid in enumerate(seguimiento) if tid in ids]

    if not filas:
        return {}

    elegidas = datos[
        torch.as_tensor(filas, device=datos.device)
    ][:, arriba:abajo, izquierda:derecha]

    chicas = F.interpolate(
        elegidas[None].float(), size=forma, mode="nearest"
    )[0]
    chicas = (chicas > 0.5).to(torch.uint8).cpu().numpy()

    return {seguimiento[fila]: chicas[n] for n, fila in enumerate(filas)}


def en_corredor(det, ancho):
    """¿La caja toca el corredor?"""

    x1, _, x2, _ = det.caja

    return x2 > ancho * CORREDOR_X[0] and x1 < ancho * CORREDOR_X[1]


def objeto_del_obstaculo(confirmados, corredor, ancho):
    """El objeto reconocido que estorba en el corredor, o None."""

    for det in confirmados:  # de más cerca a más lejos

        if (en_corredor(det, ancho)
                and det.distancia <= corredor + HOLGURA_OBJETO):
            return det

    return None


# ---------- Destino ("llévame a...") ----------

def decir_destino(aviso):
    """Dice un aviso de destino y lo manda a la página."""

    if aviso is None:
        return

    print(f"[DESTINO] {aviso.frase}")
    canal.decir(aviso.frase, urgente=aviso.urgente)

    datos = destino_guia.resumen()
    datos["estado"] = aviso.estado
    datos["frase"] = aviso.frase

    if aviso.objeto is not None:
        datos["objeto"] = aviso.objeto

    if aviso.manija is not None:
        datos["manija"] = aviso.manija

    canal.evento("destino", **datos)


def ver_manijas(detecciones, mapa, piso, alto):
    """Manijas visibles (confirmadas o no), con distancia y altura si hay piso."""

    manijas = []
    filas, columnas = mapa.metros.shape

    for d in detecciones:

        if d.nombre != destino.MANIJA:
            continue

        if not d.confirmado:
            d.distancia = mapa.distancia_caja(d.caja)

        d.altura = None

        if piso is not None:

            x = (d.caja[0] + d.caja[2]) / 2 / mapa.ancho_frame
            fila = (d.caja[1] + d.caja[3]) / 2 / alto * filas

            # 1 = en el piso, 0 = a la altura de la cámara.
            relativa = (d.distancia / factor_lateral(x)
                        * piso.pendiente * (fila - piso.horizonte))
            altura = destino.ALTURA_CAMARA * (1 - relativa)

            if 0.2 <= altura <= 2.0:
                d.altura = altura

        manijas.append(d)

    return manijas


def dibujar_destino(frame):
    """Marco blanco en el destino y, arriba, qué se está haciendo."""

    caja = destino_guia.caja

    if caja is not None:
        x1, y1, x2, y2 = caja
        cv2.rectangle(frame, (x1 - 3, y1 - 3), (x2 + 3, y2 + 3), BLANCO, 4)

    texto = f"Destino: {destino_guia.nombre} - {destino_guia.texto}"
    etiqueta(frame, texto.translate(SIN_ACENTOS).replace("…", "..."),
             8, 34, (150, 60, 20), escala=0.7)

    return frame


# ---------- Dibujo ----------

def etiqueta(frame, texto, x, y, fondo, escala=0.6):

    (ancho, alto), _ = cv2.getTextSize(
        texto, cv2.FONT_HERSHEY_SIMPLEX, escala, 2
    )
    arriba = max(y - alto - 12, 0)

    cv2.rectangle(
        frame, (x, arriba), (x + ancho + 10, arriba + alto + 12),
        fondo, cv2.FILLED
    )
    cv2.putText(
        frame, texto, (x + 5, arriba + alto + 5),
        cv2.FONT_HERSHEY_SIMPLEX, escala, BLANCO, 2, cv2.LINE_AA
    )


def dibujar_camino(frame, libres, instruccion):
    """Franjas con su distancia libre (verde/amarillo/rojo), el paso elegido y la flecha."""

    alto, ancho = frame.shape[:2]
    n = len(libres)
    base = alto - 1
    maximo = int(alto * 0.22)

    for i, metros in enumerate(libres):

        x1 = int(ancho * i / n)
        x2 = int(ancho * (i + 1) / n)
        largo = max(6, int(maximo * min(metros, BARRA_METROS)
                           / BARRA_METROS))

        if metros < avisos.DISTANCIA_ALTO:
            tono = ROJO
        elif metros < camino.LIBRE:
            tono = AMARILLO
        else:
            tono = VERDE

        cv2.rectangle(frame, (x1 + 1, base - largo), (x2 - 1, base),
                      tono, cv2.FILLED)

    # El paso elegido: marco blanco sobre sus franjas.
    medio = camino.PASO // 2
    x1 = int(ancho * (instruccion.centro - medio) / n)
    x2 = int(ancho * (instruccion.centro + medio + 1) / n)
    cv2.rectangle(frame, (x1, base - maximo - 4), (x2, base), BLANCO, 2)

    # La flecha, arriba al centro.
    cx, cy = ancho // 2, int(alto * 0.16)
    flecha = instruccion.flecha()
    tono = ROJO if flecha == "alto" else VERDE

    if flecha == "alto":
        cv2.circle(frame, (cx, cy), 34, NEGRO, cv2.FILLED)
        cv2.circle(frame, (cx, cy), 30, ROJO, cv2.FILLED)
        cv2.line(frame, (cx - 16, cy), (cx + 16, cy), BLANCO, 8)

    else:

        if flecha == "frente":
            inicio, fin = (cx, cy + 34), (cx, cy - 34)
        elif flecha == "izquierda":
            inicio, fin = (cx + 44, cy), (cx - 44, cy)
        else:
            inicio, fin = (cx - 44, cy), (cx + 44, cy)

        cv2.arrowedLine(frame, inicio, fin, NEGRO, 14, cv2.LINE_AA,
                        tipLength=0.45)
        cv2.arrowedLine(frame, inicio, fin, tono, 8, cv2.LINE_AA,
                        tipLength=0.45)

    texto = texto_pantalla(instruccion).translate(SIN_ACENTOS)
    (largo, _), _ = cv2.getTextSize(texto, cv2.FONT_HERSHEY_SIMPLEX, 0.7, 2)
    etiqueta(frame, texto, max(0, cx - largo // 2 - 5), cy + 80,
             ROJO if flecha == "alto" else (40, 110, 30), escala=0.7)

    return frame


def texto_pantalla(instruccion):
    """La instrucción para la página y el video."""

    if instruccion.tipo == camino.AVANZAR:
        return f"Avanza: {camino.unos_metros(instruccion.frente)} libres"

    if instruccion.tipo == camino.SIN_PASO:
        return "No hay paso libre"

    return instruccion.corta().rstrip(".")


def estado_camino(guia, pausado=False):
    """
    Lo que la página muestra de la guía de camino.
    """

    if not guia.activa:
        return {"activa": False}

    if pausado:
        return {"activa": True, "texto": "En pausa", "flecha": "alto"}

    if guia.actual is None:
        return {"activa": True, "texto": "Buscando el camino…",
                "flecha": "frente"}

    return {
        "activa": True,
        "texto": texto_pantalla(guia.actual),
        "flecha": guia.actual.flecha(),
    }


def dibujar(frame, confirmados, corredor, alto_activo, subir=0):
    """subir: píxeles que se sube el letrero de abajo (para no tapar las barras)."""

    alto, ancho = frame.shape[:2]

    # El corredor: dos líneas, rojas si hay algo cerca.
    tono = ROJO if alto_activo else GRIS
    grosor = 4 if alto_activo else 1

    for fraccion in CORREDOR_X:
        x = int(ancho * fraccion)
        cv2.line(frame, (x, int(alto * CORREDOR_Y[0])), (x, alto - 1),
                 tono, grosor)

    # De lejos a cerca (lo cercano queda encima).
    for d in reversed(confirmados):

        x1, y1, x2, y2 = d.caja
        c = bgr(color(d.nombre))

        cv2.rectangle(frame, (x1, y1), (x2, y2), c, 2)
        etiqueta(
            frame, f"{d.nombre} {avisos.distancia_corta(d.distancia)}",
            x1, y1, c
        )

    if corredor is not None:

        texto = f"Al frente: {corredor:.1f} m"

        if alto_activo:
            texto = "DETENTE - " + texto

        etiqueta(
            frame, texto, int(ancho * CORREDOR_X[0]) + 8, alto - 12 - subir,
            ROJO if alto_activo else (60, 60, 60), escala=0.7
        )

    return frame


# Metros antes de una bajada en que el camino deja de estar libre.
MARGEN_BAJADA = 0.5


def cortar_en_bajada(libres, bajada):
    """Con una bajada al frente no hay camino libre después de ella en ningún lado."""

    # El camino libre termina medio metro antes del escalón.
    hasta = max(bajada.metros - MARGEN_BAJADA, 0.3)

    return np.minimum(np.array(libres, dtype=np.float32), hasta)


def dibujar_peligros(frame, vigentes):
    """Recuadro naranja en cada peligro confirmado."""

    alto, ancho = frame.shape[:2]

    for p in vigentes:
        x1, y1 = int(p.x1 * ancho), int(p.y1 * alto)
        x2, y2 = int(p.x2 * ancho), int(p.y2 * alto)
        cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 140, 255), 4)
        etiqueta(frame, p.corta().translate(SIN_ACENTOS), x1 + 4,
                 max(y1 - 8, 24), (0, 100, 200), escala=0.7)

    return frame


def a_jpeg(frame):

    correcto, jpeg = cv2.imencode(
        ".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, CALIDAD_JPEG]
    )

    return jpeg.tobytes() if correcto else None


# ---------- Lista de objetos ----------

def lista(confirmados):
    """Un renglón por objeto y lugar (el más cercano), de cerca a lejos."""

    filas = []
    vistos = set()

    # Ordenar por la distancia redondeada (para que no brinquen de renglón).
    orden = sorted(
        confirmados,
        key=lambda d: (avisos.redondear(d.distancia), d.nombre, d.posicion),
    )

    for d in orden:

        clave = (d.nombre, d.posicion)

        if clave in vistos:
            continue

        vistos.add(clave)
        filas.append({
            "nombre": nombre_bonito(d.nombre),
            "lugar": avisos.frase_lugar(d.posicion),
            "distancia": avisos.distancia_corta(d.distancia),
            "frase": frase(d),
            "color": color(d.nombre),
        })

    return filas


def describir(filas, corredor, objeto_cerca):
    """
    Todo lo que hay al frente, de más cerca a más lejos.
    """

    partes = []

    # Algo cerca en el corredor que no es un objeto reconocido.
    if (corredor is not None and corredor < avisos.DISTANCIA_ALTO
            and objeto_cerca is None):
        partes.append(
            f"Hay algo {avisos.frase_distancia(corredor)} al frente."
        )

    if filas:
        partes.append(
            "Veo " + avisos.enumerar([f["frase"] for f in filas]) + "."
        )

    elif corredor is None:
        partes.append("Todavía no veo nada.")

    else:
        partes.append("No reconozco ningún objeto.")

        if corredor >= avisos.DISTANCIA_ALTO:
            partes.append(
                "Lo más cercano al frente está "
                f"{avisos.frase_distancia(corredor)}."
            )

    return " ".join(partes)


# ---------- Main ----------

def main():

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    canal.estado("Cargando el modo guía…")

    try:
        import torch
        torch.set_num_threads(HILOS_CPU)

        modelo = detector.DetectorObjetos()
        profundidad = EstimadorProfundidad()

    except Exception as error:
        log.exception("No se pudo cargar el modo guía")
        canal.estado(f"No se pudo cargar el modo guía: {error}", error=True)
        canal.decir("No se pudo cargar el modo guía.")
        return

    camara, info = camaras.abrir_camara(None, cv2.CAP_V4L2)

    if camara is None:
        canal.estado(
            "No se encontró ninguna cámara que dé imagen.", error=True
        )
        canal.decir(
            "No encontré ninguna cámara. Revisa que no la esté usando "
            "otro programa."
        )
        return

    log.info("Usando la %s", info)

    lector = camaras.LectorCamara(camara, ANCHO_TRABAJO)

    anunciador = detector.Anunciador()
    movimiento = detector.MovimientoCamara()
    suavizador = avisos.Suavizador()
    obstaculo = avisos.AvisoObstaculo()
    guia = camino.GuiaCamino()
    franjas = camino.Franjas()

    # Fase 4: escalones y cosas a la altura de la cabeza.
    riesgos = peligros.DetectorPeligros()

    pausado = False
    filas = []
    alerta = None
    corredor = None
    objeto_cerca = None
    mapa = None
    medidas_corredor = deque(maxlen=MEDIDAS_CORREDOR)
    a_oscuras = False
    cuenta_oscuras = 0

    ultima_lista = None
    t_lista = 0.0
    n_cuadro = 0
    cuadros_fps = 0
    ms_modelos = 0.0
    t_fps = time.monotonic()

    canal.estado("Modo guía activo", activo=True)
    canal.decir("Modo guía activo. Es un apoyo, no reemplaza al bastón.")

    # Objetos para "llévame a..." (lista de la página y pregunta por voz).
    canal.evento("destinos", lista=sorted(
        {nombre_bonito(n) for n in detector.CLASES.values()}
    ))

    try:

        while True:

            orden = canal.siguiente_orden()

            if orden == "salir":
                break

            frame = lector.leer()

            if frame is None:
                canal.estado("Se perdió la imagen de la cámara.", error=True)
                canal.decir("Se perdió la imagen de la cámara.")
                break

            if orden == "pausar" and not pausado:
                pausado = True
                filas = []
                alerta = None
                corredor = None
                objeto_cerca = None
                guia.olvidar()
                franjas.olvidar()
                riesgos.olvidar()
                canal.estado("Modo guía en pausa", activo=True, pausado=True)
                canal.decir("Modo guía en pausa.")
                decir_destino(destino_guia.cancelar())

            elif orden == "reanudar" and pausado:
                pausado = False
                # Al volver se dice de nuevo lo que haya enfrente.
                anunciador.vista_nueva()
                acercamiento.olvidar()
                obstaculo.reiniciar()
                medidas_corredor.clear()
                a_oscuras = False
                cuenta_oscuras = 0
                canal.estado("Modo guía activo", activo=True)
                canal.decir("Modo guía activo.")

            # ¿Se ve algo? A oscuras el modelo inventa distancias: no medir y avisar una vez.
            oscuro = False

            if not pausado:

                oscuro = sin_imagen(frame)

                if oscuro != a_oscuras:
                    cuenta_oscuras += 1
                else:
                    cuenta_oscuras = 0

                if cuenta_oscuras >= CUADROS_SIN_IMAGEN:

                    a_oscuras = not a_oscuras
                    cuenta_oscuras = 0

                    if a_oscuras:
                        filas = []
                        corredor = None
                        objeto_cerca = None
                        guia.olvidar()
                        franjas.olvidar()
                        riesgos.olvidar()
                        alerta = AVISO_SIN_IMAGEN
                        medidas_corredor.clear()
                        canal.decir(AVISO_SIN_IMAGEN, urgente=True)
                        decir_destino(destino_guia.cancelar())
                    else:
                        alerta = None
                        anunciador.vista_nueva()
                        acercamiento.olvidar()
                        obstaculo.reiniciar()
                        canal.decir("Ya veo de nuevo.")

            # Un cuadro negro no se mide.
            if not pausado and not a_oscuras and not oscuro:

                n_cuadro += 1
                alto, ancho = frame.shape[:2]

                t_0 = time.perf_counter()

                resultados = modelo.detectar_y_seguir(frame)
                detecciones = modelo.procesar(resultados)

                if mapa is None or n_cuadro % CADA_PROFUNDIDAD == 0:
                    mapa = profundidad.medir(frame)

                ms_modelos += (time.perf_counter() - t_0) * 1000

                # Distancia de cada objeto
                confirmados = [d for d in detecciones if d.confirmado]

                siluetas = mascaras_por_id(
                    resultados, {d.track_id for d in confirmados},
                    mapa.metros.shape,
                )

                suavizador.cuadro_nuevo()

                for d in confirmados:
                    d.distancia = suavizador.poner(
                        d.track_id,
                        mapa.distancia_caja(d.caja, siluetas.get(d.track_id)),
                    )

                confirmados.sort(key=lambda d: d.distancia)

                # Obstáculo en el corredor
                medidas_corredor.append(
                    mapa.distancia_franja(CORREDOR_X, CORREDOR_Y)
                )
                corredor = median(medidas_corredor)
                objeto_cerca = objeto_del_obstaculo(
                    confirmados, corredor, ancho
                )

                # Franjas libres (antes del "Detente", para decir por dónde pasar)
                piso = camino.ajustar_piso(mapa.metros)
                libres = franjas.poner(camino.medir_franjas(
                    mapa.metros, piso
                ))

                # Peligros (fase 4)
                frase_peligro, peligros_vigentes = riesgos.actualizar(
                    mapa.metros, piso
                )

                # Con una bajada al frente nunca decir "Camino libre".
                bajada = riesgos.peligro(peligros.BAJADA)

                if bajada is not None:
                    libres = cortar_en_bajada(libres, bajada)

                if movimiento.actualizar(frame):
                    log.info("La cámara apunta a otro lado.")
                    anunciador.vista_nueva()
                    acercamiento.olvidar()
                    obstaculo.vista_nueva()

                aviso = obstaculo.actualizar(
                    corredor,
                    nombre_bonito(objeto_cerca.nombre)
                    if objeto_cerca else None,
                )

                # Lo cercano es el destino: no "Detente", seguir hasta llegar.
                es_destino = destino_guia.es_el_obstaculo(corredor)

                if aviso and es_destino:
                    aviso = None

                if aviso:

                    # Además del "Detente", decir por dónde seguir.
                    salida = camino.decidir(
                        camino.con_obstaculo(libres, corredor)
                    )

                    if salida.tipo in camino.SALIDAS_ALTO:
                        aviso = f"{aviso} {salida.corta()}"
                        guia.ya_dicha(salida)
                        destino_guia.alto_dicho(salida)
                    else:
                        # Después del "Detente" se repite por dónde ir.
                        guia.repetir_pronto()
                        destino_guia.alto_dicho()

                    print(f"[ALTO] {aviso} ({corredor:.2f} m)")
                    canal.decir(aviso, urgente=True)

                    if objeto_cerca is not None:
                        ahora = time.monotonic()
                        _dicho_en_alto[
                            (objeto_cerca.nombre, objeto_cerca.posicion)
                        ] = ahora
                        acercamiento.anunciado(
                            objeto_cerca.nombre, objeto_cerca.posicion,
                            objeto_cerca.distancia, ahora,
                        )

                # Escalón o cabeza: urgente (después del "Detente" si hubo uno).
                if frase_peligro:
                    print(f"[PELIGRO] {frase_peligro}")
                    canal.decir(frase_peligro, urgente=not aviso)

                alto_activo = obstaculo.activo and not es_destino
                alerta = obstaculo.texto if alto_activo else None

                if alerta is None and peligros_vigentes:
                    alerta = peligros_vigentes[0].frase()

                # Avisos de objetos (de cerca a lejos)
                anunciador.actualizar(confirmados)
                avisar_acercamientos(confirmados)

                # Por dónde ir (con "Detente" activo, el frente no está libre)
                if alto_activo:
                    libres = camino.con_obstaculo(libres, corredor)

                instruccion = guia.actualizar(libres)

                if destino_guia.activa:

                    # Con destino, la guía de camino no habla.
                    con_manija = destino_guia.clave == destino.CON_MANIJA

                    decir_destino(destino_guia.actualizar(
                        [d for d in confirmados
                         if d.nombre == destino_guia.clave],
                        ancho, alto, libres=libres, corredor=corredor,
                        alto_activo=alto_activo,
                        manijas=ver_manijas(detecciones, mapa, piso, alto)
                        if con_manija else (),
                    ))

                    # Se dejó de ir: la guía de camino vuelve a hablar.
                    if (not destino_guia.activa
                            and destino_guia.estado != destino.LLEGO):
                        guia.repetir_pronto()

                elif instruccion:
                    print(f"[CAMINO] {instruccion}")
                    canal.decir(instruccion)

                filas = lista(confirmados)
                con_camino = guia.activa and guia.actual is not None
                frame = dibujar(
                    frame, confirmados, corredor, obstaculo.activo,
                    subir=int(alto * 0.22) + 8 if con_camino else 0,
                )

                if con_camino:
                    frame = dibujar_camino(frame, libres, guia.actual)

                if destino_guia.activa:
                    frame = dibujar_destino(frame)

                frame = dibujar_peligros(frame, peligros_vigentes)

                cuadros_fps += 1

            if orden == "describir":

                if pausado:
                    canal.decir(
                        "El modo guía está en pausa. Presiona D para "
                        "reanudarlo.", urgente=True
                    )
                elif a_oscuras:
                    canal.decir(AVISO_SIN_IMAGEN, urgente=True)
                else:
                    texto = describir(filas, corredor, objeto_cerca)
                    print(f"[DESCRIBIR] {texto}")
                    canal.decir(texto, urgente=True)

            # Guía de camino: encender, apagar, preguntar
            if orden == "guiar" and not guia.activa:
                texto = guia.encender()
                print(f"[CAMINO] {texto}")
                canal.decir(texto, urgente=True)

            elif orden == "no_guiar" and guia.activa:
                canal.decir(guia.apagar(), urgente=True)

            elif orden == "donde":

                if pausado:
                    texto = ("El modo guía está en pausa. Presiona D para "
                             "reanudarlo.")
                elif a_oscuras:
                    texto = AVISO_SIN_IMAGEN
                elif destino_guia.activa:
                    texto = destino_guia.repetir()
                elif guia.actual is None:
                    texto = "Todavía no veo el camino."
                else:
                    texto = guia.actual.completa()

                print(f"[CAMINO] {texto}")
                canal.decir(texto, urgente=True)

            # Destino: ir a un objeto, cancelar
            if orden and orden.startswith("ir:"):

                pedido = orden[3:].strip()
                clave = destino.resolver(pedido, NOMBRES_DESTINO)

                if clave is None:
                    decir_destino(destino_guia.desconocido(pedido))

                elif pausado:
                    canal.decir(
                        "El modo guía está en pausa. Presiona D para "
                        "reanudarlo.", urgente=True
                    )

                elif a_oscuras:
                    canal.decir(AVISO_SIN_IMAGEN, urgente=True)

                else:
                    decir_destino(
                        destino_guia.iniciar(clave, nombre_bonito(clave))
                    )

            elif orden == "cancelar_ir":

                cancelado = destino_guia.cancelar()

                if cancelado is None:
                    canal.decir("No te estoy guiando a ningún objeto.",
                                urgente=True)
                else:
                    decir_destino(cancelado)
                    guia.repetir_pronto()

            ahora = time.monotonic()
            ruta = estado_camino(guia, pausado)
            hacia = destino_guia.resumen()

            if ((filas, alerta, ruta, hacia) != ultima_lista
                    or ahora - t_lista > CADA_LISTA_SEGUNDOS):
                canal.evento("objetos", lista=filas, alerta=alerta,
                             camino=ruta, destino=hacia)
                ultima_lista = (filas, alerta, ruta, hacia)
                t_lista = ahora

            if ahora - t_fps >= CADA_FPS_SEGUNDOS:

                if cuadros_fps:
                    log.info(
                        "%.1f cuadros por segundo (detector y profundidad: "
                        "%.0f ms por cuadro) | al frente: %s",
                        cuadros_fps / (ahora - t_fps),
                        ms_modelos / cuadros_fps,
                        "-" if corredor is None else f"{corredor:.2f} m",
                    )

                cuadros_fps = 0
                ms_modelos = 0.0
                t_fps = ahora

            jpeg = a_jpeg(frame)

            if jpeg is not None:
                canal.imagen(jpeg)

    finally:
        lector.cerrar()


if __name__ == "__main__":

    codigo = 0

    try:
        main()
    except KeyboardInterrupt:
        pass
    except BaseException:
        import traceback
        traceback.print_exc()
        codigo = 1

    # Salir sin el cierre normal, para no dejar la cámara ocupada.
    sys.stderr.flush()
    os._exit(codigo)
