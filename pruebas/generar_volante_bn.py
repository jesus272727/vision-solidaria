"""Genera el volante de Visión Solidaria en blanco y negro.

    python generar_volante_bn.py salida.pdf          dos por hoja (A4 horizontal)
    python generar_volante_bn.py salida.pdf --a4     uno en A4 vertical

Coordenadas en "píxeles" de una A4 a 100 ppp (827 x 1169), desde arriba.
"""
import sys
from reportlab.pdfgen import canvas
from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.graphics import renderPDF

URL_PAGINA = "https://denisse532.github.io/"

F = "/usr/share/fonts/truetype/liberation/"
pdfmetrics.registerFont(TTFont("R", F + "LiberationSans-Regular.ttf"))
pdfmetrics.registerFont(TTFont("B", F + "LiberationSans-Bold.ttf"))

NAVY = HexColor("#000000")
YEL = HexColor("#ffc21a")
TEAL = HexColor("#000000")
FONDO = HexColor("#ffffff")
CLARO = HexColor("#f0f0f0")
CONO = HexColor("#e4e4e4")
GRIS = HexColor("#555555")
SUAVE = HexColor("#3a3a3a")
GRIS_CLARO = HexColor("#3a3a3a")
ROJO = HexColor("#000000")
GRIS_MEDIO = HexColor("#707070")
YEL_ = None

QR_COLOR = NAVY
ANCHO, ALTO = 827, 1169.3          # A4 a 100 ppp
PX = A4[0] / ANCHO                 # puntos por "píxel" (0.72)


def volante(c):
    def y(t):
        return ALTO - t

    def rect(x, t, w, h, color, r=0):
        c.setFillColor(color)
        if r:
            c.roundRect(x, y(t + h), w, h, r, stroke=0, fill=1)
        else:
            c.rect(x, y(t + h), w, h, stroke=0, fill=1)

    def texto(x, t, s, fuente="R", tam=12, color=NAVY, alin="l"):
        c.setFont(fuente, tam)
        c.setFillColor(color)
        {"l": c.drawString, "c": c.drawCentredString, "r": c.drawRightString}[alin](x, y(t), s)

    def lineas(s, ancho, fuente, tam):
        res, actual = [], ""
        for p in s.split():
            prueba = (actual + " " + p).strip()
            if pdfmetrics.stringWidth(prueba, fuente, tam) <= ancho:
                actual = prueba
            else:
                res.append(actual)
                actual = p
        return res + [actual]

    def esquinas(x, t, w, h, color=TEAL, largo=14, grosor=3):
        c.setStrokeColor(color)
        c.setLineWidth(grosor)
        c.setLineCap(0)
        x0, y0, x1, y1 = x, y(t + h), x + w, y(t)
        for (px, py, dx, dy) in [(x0, y0, 1, 1), (x1, y0, -1, 1), (x0, y1, 1, -1), (x1, y1, -1, -1)]:
            c.line(px, py, px + dx * largo, py)
            c.line(px, py, px, py + dy * largo)

    def chip(x, t, s, tam=11):
        w = pdfmetrics.stringWidth(s, "B", tam) + 12
        rect(x, t, w, tam + 9, TEAL)
        texto(x + 6, t + tam + 3, s, "B", tam, white)

    def poligono(puntos, color):
        p = c.beginPath()
        p.moveTo(puntos[0][0], y(puntos[0][1]))
        for px, pt in puntos[1:]:
            p.lineTo(px, y(pt))
        p.close()
        c.setFillColor(color)
        c.drawPath(p, stroke=0, fill=1)

    # ---------- Fondo y encabezado ----------
    rect(0, 0, ANCHO, ALTO, FONDO)
    poligono([(0, -5), (ANCHO, -5), (ANCHO, 380), (0, 432)], white)
    poligono([(0, 432), (ANCHO, 380), (ANCHO, 397), (0, 456)], NAVY)

    chip(43, 37, "ExpoIA 2026 · proyecto universitario", 12)
    texto(43, 123, "UNA CÁMARA.", "B", 72, NAVY)
    texto(43, 197, "TU VOZ.", "B", 72, GRIS_MEDIO)
    texto(43, 272, "TU CAMINO.", "B", 72, NAVY)

    # ojo dentro de una caja de detección
    chip(562, 176, "ojo 0.98", 9)
    esquinas(562, 195, 168, 100)
    cx, cy = 646, y(244)
    c.setStrokeColor(NAVY)
    c.setLineWidth(4)
    p = c.beginPath()
    p.moveTo(cx - 72, cy)
    p.curveTo(cx - 30, cy + 58, cx + 30, cy + 58, cx + 72, cy)
    p.curveTo(cx + 30, cy - 58, cx - 30, cy - 58, cx - 72, cy)
    c.drawPath(p, stroke=1, fill=0)
    c.setStrokeColor(GRIS_MEDIO)
    c.setLineWidth(4)
    c.circle(cx, cy, 25, stroke=1, fill=0)
    c.setFillColor(NAVY)
    c.circle(cx, cy, 14, stroke=0, fill=1)
    c.setFillColor(white)
    c.circle(cx + 5, cy + 5, 4, stroke=0, fill=1)

    chip(38, 292, "proyecto 0.99", 9)
    esquinas(37, 311, 334, 47)
    texto(48, 346, "VISIÓN SOLIDARIA", "B", 34, NAVY)
    texto(48, 380, "Asistente Inteligente de Accesibilidad Mediante IA", "R", 18, GRIS_CLARO)

    # ---------- Lo que hace ----------
    texto(43, 492, "LO QUE HACE", "B", 26, NAVY)
    rect(43, 499, 45, 4, NAVY)

    tarjetas = [
        ("Dice qué hay", "Reconoce 60 objetos y dice si están a tu izquierda, al centro o a la derecha."),
        ("Lee por ti", "Lee letreros y documentos en voz alta y los guarda con nombre."),
        ("Te guía", "Mide distancias, avisa de escalones y te lleva: «llévame a la puerta»."),
        ("Te escucha", "Se maneja con la voz o con teclas y confirma todo en voz alta."),
    ]
    for i, (tit, desc) in enumerate(tarjetas):
        ix = 136 + i * 185
        rect(ix - 33, 518, 66, 66, NAVY, 8)
        iy = y(551)
        c.setStrokeColor(white)
        c.setFillColor(white)
        c.setLineWidth(3)
        if i == 0:      # caja de detección con una persona
            esquinas(ix - 19, 532, 38, 38, color=white, largo=9, grosor=3)
            c.circle(ix, iy + 5, 5, stroke=0, fill=1)
            c.rect(ix - 9, iy - 11, 18, 10, stroke=0, fill=1)
        elif i == 1:    # documento
            p = c.beginPath()
            p.moveTo(ix - 13, iy + 18); p.lineTo(ix + 5, iy + 18); p.lineTo(ix + 13, iy + 10)
            p.lineTo(ix + 13, iy - 18); p.lineTo(ix - 13, iy - 18); p.close()
            c.drawPath(p, stroke=1, fill=0)
            for k in range(3):
                c.line(ix - 7, iy + 3 - k * 7, ix + 7, iy + 3 - k * 7)
        elif i == 2:    # marcador de ubicación
            p = c.beginPath()
            p.moveTo(ix, iy - 19)
            p.curveTo(ix - 8, iy - 8, ix - 15, iy - 2, ix - 15, iy + 5)
            p.curveTo(ix - 15, iy + 24, ix + 15, iy + 24, ix + 15, iy + 5)
            p.curveTo(ix + 15, iy - 2, ix + 8, iy - 8, ix, iy - 19)
            c.drawPath(p, stroke=1, fill=0)
            c.circle(ix, iy + 6, 5.5, stroke=0, fill=1)
        else:           # teclado
            c.setLineWidth(2.5)
            c.roundRect(ix - 21, iy - 12, 42, 24, 3, stroke=1, fill=0)
            for fila in range(2):
                for col in range(6):
                    c.rect(ix - 16 + col * 5.6, iy + 3 - fila * 6, 3.4, 3.4, stroke=0, fill=1)
            c.rect(ix - 10, iy - 8, 20, 3.4, stroke=0, fill=1)
        texto(ix, 600, tit, "B", 17, NAVY, "c")
        for k, l in enumerate(lineas(desc, 172, "R", 11)):
            texto(ix, 618 + k * 14, l, "R", 11, SUAVE, "c")

    # ---------- Bastón vs visión solidaria ----------
    partes = [("El bastón detecta lo que está al nivel del piso, pero ", "R"),
              ("no avisa de lo que está a la altura de la cabeza.", "B"),
              (" Visión Solidaria sí: «Cuidado. Algo a la altura de tu cabeza a un metro».", "R")]
    x, t, tam = 43, 682, 15
    for s, f in partes:
        for palabra in s.split(" "):
            if not palabra:
                continue
            w = pdfmetrics.stringWidth(palabra, f, tam)
            if x + w > 784:
                x, t = 43, t + 20
            texto(x, t, palabra, f, tam, NAVY)
            x += w + pdfmetrics.stringWidth(" ", f, tam)

    rect(43, 718, 740, 127, CLARO)
    esquinas(43, 708, 740, 172, largo=34, grosor=4)
    poligono([(176, 770), (768, 700), (768, 840)], CONO)
    c.setStrokeColor(NAVY)
    c.setLineWidth(4)
    c.line(43, y(845), 783, y(845))
    # persona con cámara y bastón
    c.setFillColor(NAVY)
    c.circle(162, y(746), 10, stroke=0, fill=1)
    c.setLineWidth(4)
    c.line(162, y(756), 162, y(800))
    c.line(162, y(800), 154, y(843))
    c.line(162, y(800), 170, y(843))
    c.line(162, y(765), 176, y(782))
    rect(166, 765, 9, 9, NAVY)
    c.setStrokeColor(GRIS_MEDIO)
    c.setLineWidth(3)
    c.line(176, y(782), 414, y(841))
    # obstáculo en el piso
    rect(413, 818, 29, 26, GRIS)
    texto(428, 780, "el bastón lo toca", "R", 11, SUAVE, "c")
    c.setStrokeColor(TEAL)
    c.setLineWidth(3)
    c.line(420, y(798), 427, y(805))
    c.line(427, y(805), 436, y(793))
    # letrero a la altura de la cabeza
    c.setStrokeColor(NAVY)
    c.setLineWidth(3)
    c.line(578, y(733), 578, y(745))
    c.line(606, y(733), 606, y(745))
    rect(561, 743, 62, 30, NAVY)
    rect(564, 746, 56, 24, white)
    poligono([(592, 749), (581, 767), (603, 767)], NAVY)
    rect(590.5, 754, 3, 7, white)
    rect(590.5, 763, 3, 2.5, white)
    texto(591, 732, "a la altura de la cabeza", "R", 11, NAVY, "c")
    c.setStrokeColor(ROJO)
    c.setLineWidth(2.5)
    c.line(586, y(780), 597, y(791))
    c.line(597, y(780), 586, y(791))
    texto(591, 801, "el bastón NO lo detecta", "B", 11, ROJO, "c")
    # etiquetas
    rect(68, 846, 201, 34, HexColor("#d4d4d4"))
    texto(168, 869, "Bastón: nivel del piso", "B", 17, NAVY, "c")
    rect(280, 846, 371, 34, TEAL)
    texto(465, 869, "Visión Solidaria: cabeza, texto y distancia", "B", 17, white, "c")
    rect(651, 846, 132, 34, CLARO)

    # ---------- Cifras ----------
    rect(0, 895, ANCHO, 3, NAVY)
    rect(0, 972, ANCHO, 5, NAVY)
    cifras = [("100 %", "sin internet"),
              ("~6 ms", "por cuadro para medir distancia"),
              ("60", "objetos reconocidos en español"),
              ("14", "documentos guardados con nombre")]
    for i, (n, l) in enumerate(cifras):
        cx = 90 + i * 188
        texto(cx, 935, n, "B", 32, NAVY, "c")
        texto(cx, 955, l, "R", 11, SUAVE, "c")

    # ---------- Equipo ----------
    texto(43, 1001, "EL EQUIPO", "B", 18, NAVY)
    texto(43, 1029, "Luis Jesús Osuna Vázquez", "R", 15, NAVY)
    texto(43, 1050, "Denisse Carolina Navarro García", "R", 15, NAVY)
    texto(43, 1075, "Asesor", "R", 11, SUAVE)
    texto(43, 1094, "Dr. Héctor Escobar Cuevas", "R", 15, NAVY)

    # QR a la página del proyecto (esquina inferior derecha)
    lado, qx, qt = 100, 683, 990
    rect(qx - 4, qt - 4, lado + 8, lado + 8, white)
    qr = QrCodeWidget(URL_PAGINA, barLevel="M", barBorder=1,
                      barFillColor=QR_COLOR, barStrokeColor=QR_COLOR)
    x0, y0, x1, y1 = qr.getBounds()
    d = Drawing(lado, lado, transform=[lado / (x1 - x0), 0, 0, lado / (y1 - y0), 0, 0])
    d.add(qr)
    renderPDF.draw(d, c, qx, y(qt + lado))
    esquinas(qx - 6, qt - 6, lado + 12, lado + 12, largo=16)
    texto(qx + lado / 2, qt + lado + 17, "Aquí para más información", "B", 10.5, NAVY, "c")

    # comandos de voz (entre el equipo y el QR)
    cx0 = 282
    rect(cx0, 990, 331, 118, CLARO)
    esquinas(cx0, 990, 331, 118, largo=18)
    texto(cx0 + 18, 1015, "SOLO DILO", "B", 14, NAVY)
    rect(cx0 + 18, 1021, 28, 3, NAVY)
    comandos = ["Detectar objetos", "Detectar texto", "Leer documento",
                "Modo guía", "Llévame a la puerta", "Ayuda"]
    for k, cmd in enumerate(comandos):
        col, fila = k % 2, k // 2
        texto(cx0 + 18 + col * 155, 1046 + fila * 21, "«" + cmd + "»", "B", 12.5, GRIS)

    # ---------- Pie ----------
    rect(0, 1118, ANCHO, 5, NAVY)
    rect(0, 1123, ANCHO, ALTO - 1123, white)
    texto(43, 1142, "Universidad Autónoma de Sinaloa", "B", 12, NAVY)
    texto(43, 1158, "Facultad de Informática Mazatlán", "R", 11, GRIS_CLARO)
    texto(783, 1150, "Proyecto académico · ExpoIA 2026", "R", 11, GRIS_CLARO, "r")


def main(destino, una_a4=False):
    if una_a4:
        c = canvas.Canvas(destino, pagesize=A4)
        c.setTitle("Visión Solidaria - Volante A4")
        c.scale(PX, PX)
        volante(c)
    else:
        pw, ph = landscape(A4)
        mitad = pw / 2
        escala = mitad / A4[0]                     # A4 -> A5 (0.707)
        c = canvas.Canvas(destino, pagesize=(pw, ph))
        c.setTitle("Visión Solidaria - Volante (2 por hoja)")
        for i in range(2):
            c.saveState()
            c.translate(i * mitad, (ph - A4[1] * escala) / 2)
            c.scale(escala * PX, escala * PX)
            volante(c)
            c.restoreState()
        c.setStrokeColor(HexColor("#9aa6b6"))
        c.setDash(4, 4)
        c.setLineWidth(0.6)
        c.line(mitad, 0, mitad, ph)                # línea para cortar
    c.showPage()
    c.save()


main(sys.argv[1], "--a4" in sys.argv)
