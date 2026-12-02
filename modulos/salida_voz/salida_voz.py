"""Lee en voz alta (Piper) un documento guardado en MySQL.

Lee el más reciente o el de --id. Limpia Markdown/HTML, guarda el audio en
audios/ y lo reproduce (si ya existe, no lo vuelve a generar).

Uso:
    .venv_voz/bin/python modulos/salida_voz/salida_voz.py [--id 29] [--velocidad 1.2] [--regenerar]

Variables de entorno: DB_HOST, DB_PORT, DB_USER, DB_PASSWORD, DB_NAME, VOZ_MODELO, ENV_PATH.
"""

import argparse
import shutil
import subprocess
import sys
import wave
from pathlib import Path


# ---------- Rutas ----------

RUTA_SCRIPT = Path(__file__).resolve().parent
CARPETA_AUDIOS = RUTA_SCRIPT / "audios"

# Permite importar modulos/comun aunque se ejecute como script.
sys.path.insert(0, str(RUTA_SCRIPT.parent))

from comun.texto_ocr import limpiar_para_voz  # noqa: E402
from comun.voz import cargar_voz, config_velocidad, nombre_voz  # noqa: E402
from comun import documentos  # noqa: E402  (también carga el .env)


# ---------- Audio ----------

def ruta_audio(id_texto, voz, velocidad):
    """Nombre con voz y velocidad: audios/texto_29_es_MX-claude-high_v1.0.wav"""

    return CARPETA_AUDIOS / f"texto_{id_texto}_{voz}_v{velocidad:.1f}.wav"


def generar_audio(voz, texto, destino, velocidad=1.0):
    """
    Convierte el texto a un archivo WAV.
    """

    destino.parent.mkdir(parents=True, exist_ok=True)

    # Escribir a un temporal para no dejar audios a medias.
    temporal = destino.with_suffix(".tmp.wav")

    with wave.open(str(temporal), "wb") as archivo_wav:
        voz.synthesize_wav(
            texto, archivo_wav, syn_config=config_velocidad(velocidad)
        )

    temporal.replace(destino)


def reproducir(ruta):
    """Reproduce el WAV con el reproductor disponible."""

    for reproductor in ("paplay", "aplay", "ffplay"):

        if shutil.which(reproductor):

            comando = [reproductor, str(ruta)]

            if reproductor == "aplay":
                comando.insert(1, "-q")
            elif reproductor == "ffplay":
                comando[1:1] = ["-nodisp", "-autoexit", "-loglevel", "quiet"]

            subprocess.run(comando, check=False)
            return True

    print("No hay reproductor de audio (paplay / aplay / ffplay).")
    return False


# ---------- Main ----------

def main():

    parser = argparse.ArgumentParser(
        description="Visión Solidaria - Salida de voz"
    )
    parser.add_argument(
        "--regenerar",
        action="store_true",
        help="Vuelve a generar el audio aunque ya exista.",
    )
    parser.add_argument(
        "--velocidad",
        type=float,
        default=1.0,
        help="Velocidad de la voz (1.0 normal, 1.3 más rápido).",
    )
    parser.add_argument(
        "--id",
        type=int,
        default=None,
        help="Id del documento a leer (por defecto, el más reciente).",
    )
    args = parser.parse_args()

    if not 0.3 <= args.velocidad <= 3.0:
        parser.error("--velocidad debe estar entre 0.3 y 3.0")

    # 1 decimal, igual que en el nombre del archivo.
    velocidad = round(args.velocidad, 1)

    # ---------- Texto ----------

    try:
        if args.id is None:
            fila = documentos.obtener_ultimo()
        else:
            fila = documentos.obtener(args.id)

    except documentos.Error as error:
        print(f"ERROR AL LEER DE MYSQL: {error}")
        return 1

    if fila is None:
        if args.id is None:
            print("No hay textos guardados en la base de datos.")
        else:
            print(f"No existe el documento {args.id}.")
        return 1

    id_texto, fecha, texto, nombre = fila
    texto_voz = limpiar_para_voz(texto)

    print("=" * 70)
    print(f"DOCUMENTO {id_texto}  {nombre or '(sin nombre)'}  ({fecha})")
    print("=" * 70)
    print(texto_voz)
    print("=" * 70)

    if not texto_voz:
        print("El documento no contiene texto legible.")
        return 1

    # ---------- Audio ----------

    voz_nombre = nombre_voz()
    ruta = ruta_audio(id_texto, voz_nombre, velocidad)

    if ruta.exists() and not args.regenerar:
        print(f"Usando audio guardado: {ruta}")

    else:
        print(f"Generando audio con la voz {voz_nombre} "
              f"(velocidad {velocidad}) ...")

        try:
            voz = cargar_voz(voz_nombre)
        except FileNotFoundError as error:
            print(error)
            return 1

        generar_audio(voz, texto_voz, ruta, velocidad)
        print(f"Audio guardado: {ruta}")

    print("Reproduciendo... (Ctrl+C para detener)")

    try:
        reproducir(ruta)
    except KeyboardInterrupt:
        print("\nLectura detenida.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
