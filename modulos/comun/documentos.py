"""Documentos guardados en MySQL (tabla `textos`): nombrar, listar, buscar y obtener.

Configuración: variables de entorno o el .env (ENV_PATH, salida_voz/.env o deteccion_texto/.env).
"""

import os
import unicodedata
from pathlib import Path

import mysql.connector

RUTA_MODULOS = Path(__file__).resolve().parents[1]

CANDIDATOS_ENV = [
    Path(os.environ["ENV_PATH"]) if os.getenv("ENV_PATH") else None,
    RUTA_MODULOS / "salida_voz" / ".env",
    RUTA_MODULOS / "deteccion_texto" / ".env",
]

try:
    from dotenv import load_dotenv

    for _candidato in CANDIDATOS_ENV:
        if _candidato is not None and _candidato.exists():
            load_dotenv(_candidato)
            break

except ImportError:
    pass

DB_CONFIG = {
    "host": os.getenv("DB_HOST", "127.0.0.1"),
    "port": int(os.getenv("DB_PORT", "3306")),
    "user": os.getenv("DB_USER", "jesus"),
    "password": os.getenv("DB_PASSWORD", ""),
    "database": os.getenv("DB_NAME", "vision_solidaria"),
    "charset": "utf8mb4",
    "connection_timeout": 5,
}

LARGO_NOMBRE = 150

Error = mysql.connector.Error


def normalizar(texto):
    """
    Minúsculas, sin acentos ni espacios repetidos: "El  Recibo" -> "el recibo".
    """

    sin_acentos = "".join(
        c for c in unicodedata.normalize("NFD", texto or "")
        if unicodedata.category(c) != "Mn"
    )

    return " ".join(sin_acentos.lower().split())


def _consultar(sql, parametros=(), escribir=False):

    conexion = mysql.connector.connect(**DB_CONFIG)

    try:
        cursor = conexion.cursor()
        cursor.execute(sql, parametros)

        if escribir:
            conexion.commit()
            filas = cursor.rowcount
        else:
            filas = cursor.fetchall()

        cursor.close()
        return filas

    finally:
        conexion.close()


def asegurar_columna_nombre():

    existe = _consultar(
        """
        SELECT 1 FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'textos'
          AND COLUMN_NAME = 'nombre'
        """,
        (DB_CONFIG["database"],),
    )

    if not existe:
        _consultar(
            f"ALTER TABLE textos ADD COLUMN nombre VARCHAR({LARGO_NOMBRE}) "
            "NULL AFTER fecha",
            escribir=True,
        )


def poner_nombre(id_texto, nombre):

    return _consultar(
        "UPDATE textos SET nombre = %s WHERE id = %s",
        (nombre[:LARGO_NOMBRE], id_texto),
        escribir=True,
    ) > 0


def listar_con_nombre(limite=50):
    """
    [(id, nombre, fecha), ...] sin nombres repetidos (gana el más reciente).
    """

    filas = _consultar(
        """
        SELECT id, nombre, fecha FROM textos
        WHERE nombre IS NOT NULL AND nombre <> ''
        ORDER BY id DESC
        """
    )

    vistos = set()
    resultado = []

    for id_texto, nombre, fecha in filas:

        clave = normalizar(nombre)

        if clave not in vistos:
            vistos.add(clave)
            resultado.append((id_texto, nombre, fecha))

    return resultado[:limite]


def buscar_por_nombre(nombre):

    clave = normalizar(nombre)

    for id_texto, otro, _ in listar_con_nombre(limite=10_000):
        if normalizar(otro) == clave:
            return id_texto

    return None


def contar_sin_nombre():

    return _consultar(
        "SELECT COUNT(*) FROM textos WHERE nombre IS NULL OR nombre = ''"
    )[0][0]


def obtener(id_texto):

    filas = _consultar(
        "SELECT id, fecha, texto, nombre FROM textos WHERE id = %s",
        (id_texto,),
    )

    return filas[0] if filas else None


def obtener_ultimo():

    filas = _consultar(
        "SELECT id, fecha, texto, nombre FROM textos ORDER BY id DESC LIMIT 1"
    )

    return filas[0] if filas else None


# Palabras que no sirven para buscar ("el cuento de la casa" -> cuento casa).
PALABRAS_VACIAS = {
    "el", "la", "los", "las", "un", "una", "unos", "unas", "de", "del",
    "al", "a", "en", "y", "o", "con", "por", "para", "que", "documento",
    "documentos", "busca", "buscar", "se", "llama",
}


def palabras_busqueda(consulta):

    return [
        p for p in normalizar(consulta).split()
        if p not in PALABRAS_VACIAS and len(p) >= 2
    ][:6]


def buscar(consulta, limite=5):
    """Documentos con todas las palabras en el nombre o texto (primero por nombre, luego recientes)."""

    palabras = palabras_busqueda(consulta)

    if not palabras:
        return []

    # La intercalación de la tabla (ai_ci) ignora acentos y mayúsculas.
    patrones = [
        "%" + p.replace("\\", "").replace("%", "").replace("_", "") + "%"
        for p in palabras
    ]
    puntos = " + ".join("(COALESCE(nombre, '') LIKE %s)" for _ in patrones)
    condiciones = " AND ".join(
        "(COALESCE(nombre, '') LIKE %s OR texto LIKE %s)" for _ in patrones
    )

    filas = _consultar(
        f"""
        SELECT id, nombre, fecha, {puntos} AS en_nombre FROM textos
        WHERE {condiciones}
        ORDER BY en_nombre DESC, id DESC
        LIMIT %s
        """,
        tuple(patrones)
        + tuple(x for p in patrones for x in (p, p))
        + (int(limite),),
    )

    return [
        (id_texto, (nombre or "").strip() or None, fecha, bool(puntos_nombre))
        for id_texto, nombre, fecha, puntos_nombre in filas
    ]


def listar(limite=100):
    """[(id, nombre o None, fecha)] de todos, del más reciente al más viejo."""

    filas = _consultar(
        "SELECT id, nombre, fecha FROM textos ORDER BY id DESC LIMIT %s",
        (int(limite),),
    )

    return [
        (id_texto, (nombre or "").strip() or None, fecha)
        for id_texto, nombre, fecha in filas
    ]
