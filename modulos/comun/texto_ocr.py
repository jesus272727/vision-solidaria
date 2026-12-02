"""Limpieza del texto del OCR.

- corregir_texto_ocr(): separa palabras y puntuación pegadas (antes de guardar).
- limpiar_para_voz(): quita HTML y Markdown para que la voz no los lea.
"""

import html
import re

# ---------- Corrección de errores del OCR ----------

# El OCR pega palabras: "encontróuna" -> "encontró una".
# Solo se separa si lo que sigue es una de estas palabras exactas.
_PALABRAS_CORTAS = (
    "una|un|unos|unas|de|del|el|la|las|lo|los|le|les|en|con|que|por|"
    "para|al|y|su|sus|se|me|te|mi|sin|muy|mas|pero"
)

# Mínimo 2 letras antes del acento ("sólo" no se toca).
_PEGADA = re.compile(
    rf"\b(\w{{2,}}[áéíóú])({_PALABRAS_CORTAS})\b"
)

# "a" aparte: tras í/ú es parte de la palabra ("tenía").
_PEGADA_A = re.compile(r"\b(\w{2,}[áéó])(a)\b")

# Puntuación pegada: "queso.Una" -> "queso. Una", "beberla,pero" -> "beberla, pero".
# No toca números (3.5, 10:30) ni webs (www.sitio.com).
_PUNTO_PEGADO = re.compile(r"([.!?])(?=[A-ZÁÉÍÓÚÑÜ¿¡])")
_COMA_PEGADA = re.compile(r"([,;])(?=[^\W\d_])")

# No se corrige dentro de etiquetas HTML ni enlaces Markdown.
_PROTEGIDO = re.compile(r"(<[^>]+>|!?\[[^\]]*\]\([^)]*\))")


def _corregir_fragmento(texto):

    texto = _PEGADA.sub(r"\1 \2", texto)
    texto = _PEGADA_A.sub(r"\1 \2", texto)
    texto = _PUNTO_PEGADO.sub(r"\1 ", texto)
    texto = _COMA_PEGADA.sub(r"\1 ", texto)

    return texto


def corregir_texto_ocr(texto):
    """Separa palabras y puntuación pegadas. Respeta saltos de línea, Markdown y HTML."""

    if not texto:
        return texto

    partes = _PROTEGIDO.split(texto)

    # Las posiciones impares son las partes protegidas.
    return "".join(
        parte if i % 2 else _corregir_fragmento(parte)
        for i, parte in enumerate(partes)
    )


# ---------- Limpieza para la voz ----------

def limpiar_para_voz(texto):
    """Quita HTML, Markdown y símbolos que la voz leería. También corrige el OCR."""

    if not texto:
        return ""

    texto = corregir_texto_ocr(texto)

    # Imágenes y bloques HTML (ej. <div><img src=...></div>)
    texto = re.sub(r"<img[^>]*>", " ", texto, flags=re.IGNORECASE)
    texto = re.sub(r"<br\s*/?>|</p>|</div>|</h\d>|</li>|</tr>", ". ", texto,
                   flags=re.IGNORECASE)
    texto = re.sub(r"<[^>]+>", " ", texto)
    texto = html.unescape(texto)

    # Markdown: imágenes, enlaces, títulos, viñetas, tablas, énfasis
    texto = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", texto)
    texto = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", texto)
    texto = re.sub(r"^\s*#{1,6}\s*(.+)$", r"\1.", texto, flags=re.MULTILINE)
    texto = re.sub(r"^\s*([-*+]|\d+[.)])\s+", "", texto, flags=re.MULTILINE)
    texto = re.sub(r"^\s*\|?\s*:?-{2,}.*$", "", texto, flags=re.MULTILINE)
    texto = re.sub(r"[#*_`|>~]+", " ", texto)

    # Saltos de línea dobles = pausa
    texto = re.sub(r"\n\s*\n", ". ", texto)
    texto = re.sub(r"\s+", " ", texto)

    # Puntuación repetida que generan los reemplazos (". ." -> ".")
    texto = re.sub(r"\s+([.,;:])", r"\1", texto)
    texto = re.sub(r"([.:;])(\s*\.)+", r"\1", texto)

    texto = texto.strip(" .")

    return texto + "." if texto else ""
