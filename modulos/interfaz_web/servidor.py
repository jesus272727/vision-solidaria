"""Interfaz web de Visión Solidaria.

Uso:
    .venv_ocr/bin/python modulos/interfaz_web/servidor.py
y abrir http://127.0.0.1:8000

- Al entrar a Detector, Texto o Modo guía se lanza el trabajador de esa
  pantalla en su venv. Solo uno a la vez (usa la cámara y la GPU).
- El video se ve en /video.mjpg y los avisos llegan por /api/eventos.
- La voz es Piper (/api/decir) o el lector de pantalla, según Configuración.
- Al salir de la pantalla el trabajador se cierra y libera la cámara.
- Tecla V: comandos de voz (trabajador_voz.py con Vosk).

Solo se abre desde esta computadora; con --host 0.0.0.0 se abre a la red local.
"""

import argparse
import asyncio
import html
import json
import logging
import re
import sys
from collections import deque
from pathlib import Path

from aiohttp import web

RUTA_WEB = Path(__file__).resolve().parent
RUTA_MODULOS = RUTA_WEB.parent
RUTA_PROYECTO = RUTA_MODULOS.parent
sys.path.insert(0, str(RUTA_MODULOS))

from comun import canal_web, documentos  # noqa: E402
from comun.texto_ocr import limpiar_para_voz  # noqa: E402

MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre")

MAX_PALABRAS_NOMBRE = 8

log = logging.getLogger("interfaz_web")

PLANTILLAS = RUTA_WEB / "plantillas"
ESTATICOS = RUTA_WEB / "estaticos"

# Módulo -> (venv, script)
COMANDOS = {
    "objetos": (".venv", RUTA_WEB / "trabajador_objetos.py"),
    "texto": (".venv_ocr", RUTA_WEB / "trabajador_texto.py"),
    "guia": (".venv", RUTA_WEB / "trabajador_guia.py"),
}

ORDENES_PERMITIDAS = {
    "capturar", "pausar", "reanudar",
    "describir", "guiar", "no_guiar", "donde",   # modo guía
    "cancelar_ir",                               # modo guía: deja de ir
}

# "Llévame a...": ir:<objeto> (minúsculas y espacios, hasta 30 caracteres).
ORDEN_IR = re.compile(r"ir:(?=.{1,30}$)[a-záéíóúüñ]+(?: [a-záéíóúüñ]+)*")


def orden_valida(orden):

    if not isinstance(orden, str):
        return False

    return orden in ORDENES_PERMITIDAS or ORDEN_IR.fullmatch(orden) is not None

# Comandos de voz: proceso aparte con .venv_voz (Vosk).
COMANDO_VOZ = (".venv_voz", RUTA_WEB / "trabajador_voz.py")

# Segundos sin escuchar después de que la voz termina (eco de las bocinas).
SEGUNDOS_ECO = 1.5

# Segundos de espera antes de cerrar el módulo (por si se recarga la página).
SEGUNDOS_GRACIA = 5.0

# Segundos que tiene un módulo para cerrarse solo antes de matarlo.
SEGUNDOS_CIERRE = 6.0

# Lista blanca de pantallas: clave -> (título, plantilla, icono, módulo)
VISTAS = {
    "ini": ("Inicio", "inicio.html", "home", None),
    "det": ("Detector de objetos", "detector.html", "tgt", "objetos"),
    "txt": ("Texto", "texto.html", "txt", "texto"),
    "cfg": ("Configuración", "configuracion.html", "gear", None),
    "doc": ("Mis documentos", "documentos.html", "list", None),
    "gui": ("Modo guía", "guia.html", "nav", "guia"),
}
VISTA_POR_DEFECTO = "ini"

CABECERAS_SEGURIDAD = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:"
    ),
}


# ---------- Módulos (procesos aparte) ----------

class Gestor:
    """Lleva el módulo de cámara activo, sus páginas y la última imagen."""

    def __init__(self):

        self.actual = None        # "objetos" | "texto" | "guia" | None
        self.proceso = None
        self._lector = None
        self._lock = asyncio.Lock()

        self.jpeg = None
        self._nuevo_cuadro = asyncio.Event()

        # módulo -> colas de las páginas conectadas
        self.clientes = {nombre: set() for nombre in COMANDOS}

        # módulo -> último estado y última lista (para páginas que llegan)
        self.ultimo = {nombre: {} for nombre in COMANDOS}

        self._cierre = None
        self._id_aviso = 0


    def difundir(self, modulo, datos):

        if datos.get("tipo") in ("estado", "objetos", "destinos"):
            self.ultimo[modulo][datos["tipo"]] = datos

        for cola in self.clientes[modulo]:
            cola.put_nowait(datos)

    async def usar(self, modulo):

        async with self._lock:

            if self.actual == modulo and self.proceso is not None \
                    and self.proceso.returncode is None:
                return

            if self.actual is not None and self.actual != modulo:
                anterior = self.actual
                await self._detener()
                self.difundir(anterior, {
                    "tipo": "estado", "error": True, "activo": False,
                    "texto": "La cámara la está usando otra pantalla.",
                })

            await self._lanzar(modulo)

    async def _lanzar(self, modulo):

        entorno, script = COMANDOS[modulo]
        python = RUTA_PROYECTO / entorno / "bin" / "python"

        log.info("Iniciando el módulo de %s (%s)", modulo, entorno)

        self.ultimo[modulo] = {}
        self.jpeg = None
        self.actual = modulo
        self.proceso = await asyncio.create_subprocess_exec(
            str(python), "-u", str(script),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            cwd=str(RUTA_PROYECTO),
        )
        self._lector = asyncio.create_task(self._leer(self.proceso, modulo))

        self.difundir(modulo, {
            "tipo": "estado", "texto": "Iniciando…", "activo": False,
            "error": False,
        })

    async def _leer(self, proceso, modulo):

        salida = proceso.stdout

        try:
            while True:

                cabecera = await salida.readexactly(canal_web.CABECERA.size)
                tipo, largo = canal_web.leer_paquete(cabecera)
                datos = await salida.readexactly(largo)

                if tipo == canal_web.TIPO_IMAGEN:
                    self.jpeg = datos
                    evento, self._nuevo_cuadro = (
                        self._nuevo_cuadro, asyncio.Event()
                    )
                    evento.set()

                elif tipo == canal_web.TIPO_EVENTO:
                    mensaje = json.loads(datos)

                    if mensaje.get("tipo") == "decir":
                        self._id_aviso += 1
                        mensaje["id"] = f"a{self._id_aviso}"

                    self.difundir(modulo, mensaje)

        except asyncio.IncompleteReadError:
            pass  # el módulo terminó

        codigo = await proceso.wait()
        log.info("El módulo de %s terminó (código %s)", modulo, codigo)

        if self.proceso is proceso:

            self.proceso = None
            self.actual = None

            estado = self.ultimo[modulo].get("estado", {})

            if not estado.get("error"):
                self.difundir(modulo, {
                    "tipo": "estado", "error": True, "activo": False,
                    "texto": "El módulo se cerró. Vuelve a entrar a esta "
                             "pantalla para iniciarlo.",
                })

    async def _detener(self):

        proceso, lector = self.proceso, self._lector
        self.proceso = None
        self.actual = None
        self.jpeg = None

        if proceso is None:
            return

        log.info("Cerrando el módulo…")

        try:
            proceso.stdin.write(b"salir\n")
            await proceso.stdin.drain()
            proceso.stdin.close()
        except (BrokenPipeError, ConnectionResetError):
            pass

        try:
            await asyncio.wait_for(proceso.wait(), SEGUNDOS_CIERRE)
        except asyncio.TimeoutError:
            log.warning("El módulo no se cerró a tiempo: se termina.")
            proceso.kill()
            await proceso.wait()

        if lector is not None:
            await lector

    async def detener(self):

        async with self._lock:
            await self._detener()


    async def ordenar(self, orden):

        proceso = self.proceso

        if proceso is None or proceso.returncode is not None:
            return False

        try:
            proceso.stdin.write(f"{orden}\n".encode())
            await proceso.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            return False

        return True

    async def siguiente_cuadro(self, espera=1.0):

        evento = self._nuevo_cuadro

        try:
            await asyncio.wait_for(evento.wait(), espera)
        except asyncio.TimeoutError:
            return None

        return self.jpeg


    def entra(self, modulo, cola):

        self.clientes[modulo].add(cola)

        if self._cierre is not None:
            self._cierre.cancel()
            self._cierre = None

    def sale(self, modulo, cola):

        self.clientes[modulo].discard(cola)

        if not any(self.clientes.values()) and self._cierre is None:
            self._cierre = asyncio.create_task(self._cerrar_sin_clientes())

    async def _cerrar_sin_clientes(self):

        try:
            await asyncio.sleep(SEGUNDOS_GRACIA)
        except asyncio.CancelledError:
            return

        self._cierre = None

        if not any(self.clientes.values()):
            log.info("No hay pantallas abiertas.")
            await self.detener()


# ---------- Comandos de voz ----------

class Escucha:
    """Comandos de voz (trabajador_voz.py), se encienden con V.

    Siguen al cambiar de pantalla. Cada comando va solo a la última página
    abierta, para que no se ejecute una vez por pestaña.
    """

    def __init__(self, voz):

        self.voz = voz
        self.querido = False      # el usuario los encendió
        self.proceso = None
        self._lock = asyncio.Lock()
        self.clientes = []        # colas de las páginas, la última al final
        self.estado = {"tipo": "escucha", "activo": False, "error": False,
                       "encendido": False, "texto": "Apagados"}
        self._cierre = None
        self._vigia = None
        self._mudo = None


    def _difundir(self, datos):

        for cola in self.clientes:
            cola.put_nowait(datos)

    def _poner_estado(self, **datos):

        self.estado = {"tipo": "escucha", "encendido": self.querido,
                       "activo": False, "error": False, **datos}
        self._difundir(self.estado)

    async def encender(self, si):

        async with self._lock:

            self.querido = si

            if si:
                await self._lanzar()
            else:
                await self._detener()
                self._poner_estado(texto="Apagados")

    async def _lanzar(self):

        if self.proceso is not None and self.proceso.returncode is None:
            self._difundir(self.estado)
            return

        entorno, script = COMANDO_VOZ
        python = RUTA_PROYECTO / entorno / "bin" / "python"

        log.info("Iniciando los comandos de voz (%s)", entorno)

        self._poner_estado(texto="Iniciando…")
        self._mudo = None
        self.proceso = await asyncio.create_subprocess_exec(
            str(python), "-u", str(script),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            cwd=str(RUTA_PROYECTO),
        )
        asyncio.create_task(self._leer(self.proceso))

        if self._vigia is None:
            self._vigia = asyncio.create_task(self._vigilar_voz())

    async def _leer(self, proceso):

        salida = proceso.stdout

        try:
            while True:

                cabecera = await salida.readexactly(canal_web.CABECERA.size)
                tipo, largo = canal_web.leer_paquete(cabecera)
                datos = await salida.readexactly(largo)

                if tipo != canal_web.TIPO_EVENTO:
                    continue

                mensaje = json.loads(datos)

                if mensaje.get("tipo") == "estado":
                    self._poner_estado(
                        texto=mensaje.get("texto", ""),
                        activo=bool(mensaje.get("activo")),
                        error=bool(mensaje.get("error")),
                    )

                elif mensaje.get("tipo") in ("comando", "respuesta",
                                             "no_entendi") and self.clientes:
                    self.clientes[-1].put_nowait(mensaje)

        except asyncio.IncompleteReadError:
            pass  # el proceso terminó

        codigo = await proceso.wait()
        log.info("Los comandos de voz terminaron (código %s)", codigo)

        if self.proceso is proceso:

            self.proceso = None

            if not self.estado.get("error"):
                self._poner_estado(texto="Se cerraron los comandos de voz.",
                                   error=True)

    async def _ordenar(self, orden):

        proceso = self.proceso

        if proceso is None or proceso.returncode is not None:
            return

        try:
            proceso.stdin.write(f"{orden}\n".encode())
            await proceso.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            pass

    async def _detener(self):

        proceso, self.proceso = self.proceso, None

        if proceso is None or proceso.returncode is not None:
            return

        log.info("Cerrando los comandos de voz…")

        await self._ordenar_a(proceso, "salir")

        try:
            await asyncio.wait_for(proceso.wait(), SEGUNDOS_CIERRE)
        except asyncio.TimeoutError:
            proceso.kill()
            await proceso.wait()

    @staticmethod
    async def _ordenar_a(proceso, orden):

        try:
            proceso.stdin.write(f"{orden}\n".encode())
            await proceso.stdin.drain()
            proceso.stdin.close()
        except (BrokenPipeError, ConnectionResetError):
            pass

    async def detener(self):

        async with self._lock:
            await self._detener()


    def callar_microfono(self, larga=False, interrumpir=True):
        """La voz va a hablar: escuchar solo "silencio" para no oírse a sí misma."""

        if larga:
            nuevo = "largo"
        elif interrumpir or not self._mudo:
            nuevo = "corto"
        else:
            nuevo = self._mudo

        if nuevo != self._mudo:
            self._mudo = nuevo
            asyncio.ensure_future(self._ordenar(
                "mudo largo" if nuevo == "largo" else "mudo"
            ))

    async def _vigilar_voz(self):
        """Al terminar de hablar, volver a escuchar los comandos."""

        terminado = None

        while True:

            await asyncio.sleep(0.1)

            if self.voz.esta_hablando():
                terminado = None
                if not self._mudo:
                    self.callar_microfono()
                continue

            if not self._mudo:
                continue

            ahora = asyncio.get_running_loop().time()
            terminado = terminado or ahora

            if ahora - terminado >= SEGUNDOS_ECO:
                self._mudo = None
                terminado = None
                await self._ordenar("oye")


    async def poner_modo(self, modo, frases=None):
        """Qué se espera oír: "comandos", "libre" (dictado) o "frases" (lista corta)."""

        if modo == "frases":
            await self._ordenar("modo frases "
                                + json.dumps(frases, ensure_ascii=False))
        else:
            await self._ordenar(f"modo {modo}")

    async def entra(self, cola):

        # Página nueva: la pregunta anterior ya no cuenta.
        await self.poner_modo("comandos")

        self.clientes.append(cola)

        if self._cierre is not None:
            self._cierre.cancel()
            self._cierre = None

        cola.put_nowait(self.estado)

        if self.querido:
            async with self._lock:
                await self._lanzar()

    def sale(self, cola):

        if cola in self.clientes:
            self.clientes.remove(cola)

        if not self.clientes and self._cierre is None:
            self._cierre = asyncio.create_task(self._cerrar_sin_clientes())

    async def _cerrar_sin_clientes(self):

        try:
            await asyncio.sleep(SEGUNDOS_GRACIA)
        except asyncio.CancelledError:
            return

        self._cierre = None

        if not self.clientes:
            await self.detener()


# ---------- Voz ----------

class Voz:
    """Voz Piper. Si una frase llega dos veces (varias pestañas), se dice una vez."""

    def __init__(self):

        self.hablante = None
        self._dichos = deque(maxlen=300)
        self.al_hablar = None  # lo pone Escucha: calla el micrófono

        try:
            from comun.voz import Hablante
            self.hablante = Hablante()
        except Exception as error:
            log.warning("Voz Piper desactivada: %s", error)

    def decir(self, texto, velocidad, interrumpir, id_aviso, larga=False):

        if self.hablante is None:
            return False

        if id_aviso:
            if id_aviso in self._dichos:
                return True
            self._dichos.append(id_aviso)

        texto = limpiar_para_voz(texto)

        if not texto:
            return True

        if self.al_hablar is not None:
            self.al_hablar(larga, interrumpir)

        if interrumpir:
            self.hablante.callar()

        self.hablante.hablar(texto, velocidad=velocidad)

        return True

    def esta_hablando(self):

        return self.hablante is not None and self.hablante.esta_hablando()

    def callar(self):

        if self.hablante is not None:
            self.hablante.callar()


# ---------- Páginas ----------

def esc(texto):

    return html.escape(texto, quote=True)


def leer_plantilla(nombre):

    return (PLANTILLAS / nombre).read_text(encoding="utf-8")


def version(ruta):
    """Fecha del archivo, para que el navegador no use una copia vieja."""

    return int((ESTATICOS / ruta).stat().st_mtime)


def pagina(vista):

    titulo, plantilla, _, _ = VISTAS[vista]

    menu = "".join(
        f'<a href="/?vista={clave}"'
        + (' class="on" aria-current="page"' if clave == vista else "")
        + f'><svg class="i" aria-hidden="true"><use href="#{icono}"/></svg>'
        f"{esc(nombre)}</a>"
        for clave, (nombre, _, icono, _) in VISTAS.items()
    )

    return f"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Visión Solidaria – {esc(titulo)}</title>
<link rel="icon" href="data:,">
<link rel="stylesheet" href="/assets/css/styles.css?v={version("css/styles.css")}"></head><body>
<a class="salto" href="#contenido">Saltar al contenido</a>
<div id="anuncio" class="sr" role="status" aria-live="polite"></div>
<div id="alerta" class="sr" role="alert" aria-live="assertive"></div>
{leer_plantilla("iconos.html")}
<div class="wrap">
  <div class="top solo">
    <div class="app">
      <div class="bar">
        <div class="brand"><svg class="i" aria-hidden="true" style="width:52px;height:52px"><use href="#eye"/></svg><div><b>Visión Solidaria</b><small>Asistente Inteligente de Accesibilidad Mediante IA</small></div></div>
        <nav aria-label="Menú principal">{menu}</nav>
        <button type="button" class="mic" id="btn-voz" aria-pressed="false" title="Comandos de voz (tecla V)"><svg class="i" aria-hidden="true"><use href="#mic"/></svg><span id="voz-texto">Comandos de voz</span><kbd>V</kbd></button>
      </div>
      <main class="body" id="contenido" tabindex="-1">
        <h1 class="sr">{esc(titulo)} – Visión Solidaria</h1>
        {leer_plantilla(plantilla)}
      </main>
    </div>
  </div>
</div>
<script src="/assets/js/app.js?v={version("js/app.js")}"></script>
</body></html>"""


async def ver_pagina(request):

    vista = request.query.get("vista", VISTA_POR_DEFECTO)

    if vista not in VISTAS:
        vista = VISTA_POR_DEFECTO

    return web.Response(text=pagina(vista), content_type="text/html")


# ---------- API ----------

async def eventos(request):
    """Eventos para la página (SSE): comandos de voz y, con ?modulo=, los del módulo."""

    modulo = request.query.get("modulo")

    if modulo is not None and modulo not in COMANDOS:
        raise web.HTTPBadRequest(text="Módulo desconocido")

    gestor = request.app["gestor"]
    escucha = request.app["escucha"]

    respuesta = web.StreamResponse(headers={
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache",
    })
    await respuesta.prepare(request)

    cola = asyncio.Queue()

    if modulo is not None:
        gestor.entra(modulo, cola)

    try:
        await escucha.entra(cola)

        if modulo is not None:
            await gestor.usar(modulo)

            for datos in list(gestor.ultimo[modulo].values()):
                cola.put_nowait(datos)

        while True:

            try:
                datos = await asyncio.wait_for(cola.get(), 15)
                linea = json.dumps(datos, ensure_ascii=False)
                await respuesta.write(f"data: {linea}\n\n".encode())

            except asyncio.TimeoutError:
                # Mantiene viva la conexión.
                await respuesta.write(b": sigo aqui\n\n")

    except (ConnectionResetError, asyncio.CancelledError):
        pass

    finally:
        escucha.sale(cola)

        if modulo is not None:
            gestor.sale(modulo, cola)

    return respuesta


async def video(request):
    """Video del módulo activo en MJPEG."""

    gestor = request.app["gestor"]
    limite = b"cuadro"

    respuesta = web.StreamResponse(headers={
        "Content-Type": f"multipart/x-mixed-replace; boundary={limite.decode()}",
        "Cache-Control": "no-cache",
    })
    await respuesta.prepare(request)

    try:
        while True:

            jpeg = await gestor.siguiente_cuadro()

            if jpeg is None:
                continue

            await respuesta.write(
                b"--" + limite + b"\r\nContent-Type: image/jpeg\r\n"
                + f"Content-Length: {len(jpeg)}\r\n\r\n".encode()
                + jpeg + b"\r\n"
            )

    except (ConnectionResetError, asyncio.CancelledError):
        pass

    return respuesta


async def leer_json(request):

    try:
        datos = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise web.HTTPBadRequest(text="JSON inválido")

    if not isinstance(datos, dict):
        raise web.HTTPBadRequest(text="JSON inválido")

    return datos


async def api_orden(request):

    orden = (await leer_json(request)).get("orden")

    if not orden_valida(orden):
        raise web.HTTPBadRequest(text="Orden desconocida")

    hecho = await request.app["gestor"].ordenar(orden)

    return web.json_response({"ok": hecho}, status=200 if hecho else 409)


async def api_decir(request):

    datos = await leer_json(request)
    texto = datos.get("texto")

    if not isinstance(texto, str) or not texto.strip() or len(texto) > 100_000:
        raise web.HTTPBadRequest(text="Texto inválido")

    try:
        velocidad = min(2.0, max(0.5, float(datos.get("velocidad") or 1)))
    except (TypeError, ValueError):
        velocidad = 1.0

    id_aviso = datos.get("id")
    id_aviso = id_aviso if isinstance(id_aviso, str) else None

    hecho = request.app["voz"].decir(
        texto, velocidad, bool(datos.get("interrumpir", True)), id_aviso,
        larga=bool(datos.get("larga")),
    )

    # 503: la página usa la voz del navegador.
    return web.json_response({"ok": hecho}, status=200 if hecho else 503)


async def api_callar(request):

    request.app["voz"].callar()

    return web.json_response({"ok": True})


async def api_escuchar(request):
    """Enciende o apaga los comandos de voz: {"activar": true | false}."""

    activar = (await leer_json(request)).get("activar")

    if not isinstance(activar, bool):
        raise web.HTTPBadRequest(text="Se espera activar: true o false")

    await request.app["escucha"].encender(activar)

    return web.json_response({"ok": True})


async def api_escuchar_modo(request):
    """Qué esperan oír los comandos de voz: {"modo": ..., "frases": [...]}."""

    datos = await leer_json(request)
    modo = datos.get("modo")
    frases = None

    if modo not in ("comandos", "libre", "frases"):
        raise web.HTTPBadRequest(text="Modo desconocido")

    if modo == "frases":

        frases = datos.get("frases")

        if (not isinstance(frases, list) or not 0 < len(frases) <= 1000
                or not all(isinstance(f, str) and 0 < len(f) <= 150
                           for f in frases)):
            raise web.HTTPBadRequest(text="Frases inválidas")

        # Vosk solo entiende minúsculas y sin signos raros.
        frases = sorted({" ".join(f.lower().split()) for f in frases} - {""})

    await request.app["escucha"].poner_modo(modo, frases)

    return web.json_response({"ok": True})


# ---------- Documentos (MySQL) ----------

def fecha_legible(fecha):

    return f"{fecha.day} de {MESES[fecha.month - 1]} de {fecha.year}"


async def base_datos(funcion, *argumentos):
    """Las consultas a MySQL van en otro hilo. Si fallan, 503."""

    try:
        return await asyncio.to_thread(funcion, *argumentos)
    except documentos.Error as error:
        log.warning("MySQL: %s", error)
        raise web.HTTPServiceUnavailable(
            text=json.dumps({"error": "base de datos"}),
            content_type="application/json",
        )


def id_de(request):

    try:
        return int(request.match_info["id"])
    except ValueError:
        raise web.HTTPBadRequest(text="Número de documento inválido")


async def api_documentos(request):

    filas = await base_datos(documentos.listar, 100)

    return web.json_response({"documentos": [
        {"id": i, "nombre": n, "fecha": fecha_legible(f)}
        for i, n, f in filas
    ]})


MAX_RESULTADOS = 5


async def api_buscar(request):
    """
    /api/buscar?q=cuento -> hasta MAX_RESULTADOS documentos (y si hay más).
    """

    consulta = request.query.get("q", "")[:200]
    filas = await base_datos(documentos.buscar, consulta, MAX_RESULTADOS + 1)

    return web.json_response({
        "consulta": " ".join(documentos.palabras_busqueda(consulta)),
        "mas": len(filas) > MAX_RESULTADOS,
        "documentos": [
            {"id": i, "nombre": n, "fecha": fecha_legible(f), "en_nombre": e}
            for i, n, f, e in filas[:MAX_RESULTADOS]
        ],
    })


async def api_documento(request):

    clave = request.match_info["id"]

    if clave == "ultimo":
        fila = await base_datos(documentos.obtener_ultimo)
    else:
        fila = await base_datos(documentos.obtener, id_de(request))

    if fila is None:
        raise web.HTTPNotFound(text="No existe ese documento")

    id_texto, fecha, texto, nombre = fila

    return web.json_response({
        "id": id_texto, "nombre": (nombre or "").strip() or None,
        "fecha": fecha_legible(fecha), "texto": texto,
    })


async def api_nombre(request):

    id_texto = id_de(request)
    nombre = (await leer_json(request)).get("nombre")

    if not isinstance(nombre, str):
        raise web.HTTPBadRequest(text="Falta el nombre")

    nombre = " ".join(nombre.split()[:MAX_PALABRAS_NOMBRE])
    nombre = nombre[:documentos.LARGO_NOMBRE].strip()

    if not nombre:
        raise web.HTTPBadRequest(text="Falta el nombre")

    if await base_datos(documentos.obtener, id_texto) is None:
        raise web.HTTPNotFound(text="No existe ese documento")

    otro = await base_datos(documentos.buscar_por_nombre, nombre)

    if otro is not None and otro != id_texto:
        return web.json_response(
            {"error": "repetido", "nombre": nombre}, status=409
        )

    # Mismo nombre: MySQL dice 0 filas cambiadas, pero no es error.
    await base_datos(documentos.poner_nombre, id_texto, nombre)

    return web.json_response({"ok": True, "nombre": nombre})


# ---------- Seguridad ----------

@web.middleware
async def seguridad(request, handler):

    # Solo se aceptan órdenes de nuestras páginas (JSON y mismo origen).
    if request.method == "POST":

        origen = request.headers.get("Origin")

        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType(text="Se espera JSON")

        if origen and origen != f"{request.scheme}://{request.host}":
            raise web.HTTPForbidden(text="Origen no permitido")

    return await handler(request)


async def poner_cabeceras(request, respuesta):

    respuesta.headers.update(CABECERAS_SEGURIDAD)


# ---------- Main ----------

def crear_app():

    app = web.Application(middlewares=[seguridad])
    app.on_response_prepare.append(poner_cabeceras)
    app["gestor"] = Gestor()
    app["voz"] = Voz()
    app["escucha"] = Escucha(app["voz"])
    app["voz"].al_hablar = app["escucha"].callar_microfono

    app.router.add_get("/", ver_pagina)
    app.router.add_get("/api/eventos", eventos)
    app.router.add_get("/video.mjpg", video)
    app.router.add_post("/api/orden", api_orden)
    app.router.add_post("/api/decir", api_decir)
    app.router.add_post("/api/callar", api_callar)
    app.router.add_post("/api/escuchar", api_escuchar)
    app.router.add_post("/api/escuchar/modo", api_escuchar_modo)
    app.router.add_get("/api/documentos", api_documentos)
    app.router.add_get("/api/buscar", api_buscar)
    app.router.add_get("/api/documentos/{id}", api_documento)
    app.router.add_post("/api/documentos/{id}/nombre", api_nombre)

    async def al_iniciar(app):
        # Agrega la columna `nombre` a la tabla si todavía no existe.
        try:
            await asyncio.to_thread(documentos.asegurar_columna_nombre)
        except documentos.Error as error:
            log.warning("No se pudo preparar la tabla de documentos: %s",
                        error)

    app.on_startup.append(al_iniciar)
    app.router.add_static("/assets/", ESTATICOS)

    async def al_cerrar(app):
        await app["escucha"].detener()
        await app["gestor"].detener()

    app.on_shutdown.append(al_cerrar)

    return app


def main():

    parser = argparse.ArgumentParser(description="Visión Solidaria - web")
    parser.add_argument("--host", default="127.0.0.1",
                        help="0.0.0.0 para abrirla a la red local.")
    parser.add_argument("--puerto", type=int, default=8000)
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)

    print(f"\nVisión Solidaria: abre http://{args.host}:{args.puerto}\n")

    web.run_app(crear_app(), host=args.host, port=args.puerto,
                print=None, shutdown_timeout=SEGUNDOS_CIERRE + 2)


if __name__ == "__main__":
    main()
