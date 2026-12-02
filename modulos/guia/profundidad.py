"""Distancia en metros con una sola cámara.

Modelo por defecto: YOLO26s Depth (en prueba). Para usar Depth Anything V2:
    GUIA_MODELO_PROF=depth-anything/Depth-Anything-V2-Metric-Indoor-Small-hf

- EstimadorProfundidad.medir(frame) -> MapaProfundidad
- MapaProfundidad.distancia_caja(caja, mascara): distancia de un objeto
- MapaProfundidad.distancia_franja(x, y): lo más cercano en una zona
- sin_imagen(frame): cámara tapada o a oscuras

Calibrar (recomendado): frente a una pared a 1, 2 y 3 m.
    .venv/bin/python modulos/guia/profundidad.py --calibrar
Solo medir:
    .venv/bin/python modulos/guia/profundidad.py

Es una estimación (error típico 10-20 %). Mide mal a menos de medio metro,
con vidrio, espejos o poca luz.

Variables de entorno: GUIA_ESCALA, GUIA_MODELO_PROF, GUIA_ANCHO_PROF (518), GUIA_IMGSZ_PROF (640).
"""

import json
import logging
import os
from pathlib import Path

import cv2
import numpy as np
import torch
import torch.nn.functional as F

log = logging.getLogger("vision_solidaria")


# ---------- Configuración ----------

# Por defecto YOLO26 Depth (en prueba). Cambiar con GUIA_MODELO_PROF.
MODELO_DA = "depth-anything/Depth-Anything-V2-Metric-Indoor-Small-hf"
MODELO = os.getenv("GUIA_MODELO_PROF", "yolo26s-depth")

# Depth Anything se entrenó a 518 px; no cambiarlo.
ANCHO_MODELO = int(os.getenv("GUIA_ANCHO_PROF", "518"))

# Los lados deben ser múltiplos de esto.
PARCHE = 14

# Corrección extra de la escala (se aplica después de la calibración).
ESCALA = float(os.getenv("GUIA_ESCALA", "1.0"))

# Tamaño de entrada de YOLO26 Depth (múltiplo de 32).
IMGSZ_YOLO = int(os.getenv("GUIA_IMGSZ_PROF", "640"))

# Carpeta con los pesos de YOLO del proyecto.
CARPETA_MODELOS = Path(__file__).resolve().parents[2] / "modelos"


def es_yolo(modelo):
    """True si el modelo es de profundidad de Ultralytics (yolo26?-depth)."""

    return "yolo" in Path(modelo).name.lower()


def archivo_calibracion(modelo=MODELO):
    """Cada modelo tiene su propio archivo de calibración."""

    carpeta = Path(__file__).resolve().parent

    if es_yolo(modelo):
        return carpeta / f"calibracion_{Path(modelo).stem}.json"

    return carpeta / "calibracion.json"


# Calibración de la cámara: distancia real = a * distancia del modelo + b.
ARCHIVO_CALIBRACION = archivo_calibracion()

# Distancia mínima (con b negativo la recta podría dar cero).
DISTANCIA_MINIMA = 0.1

# Ángulo horizontal de la cámara (igual que camino.py).
ANGULO_VISTA = float(os.getenv("GUIA_ANGULO", "60"))

# Zonas que se calibran: nombre -> (x1, x2) en fracción del ancho.
ZONAS = {
    "izquierda": (0.06, 0.26),
    "centro": (0.42, 0.58),
    "derecha": (0.74, 0.94),
}
ALTO_ZONAS = (0.35, 0.65)


SIN_CALIBRAR = {zona: (1.0, 0.0) for zona in ZONAS}


def cargar_calibracion(archivo=ARCHIVO_CALIBRACION):
    """{zona: (a, b)} de la calibración, o SIN_CALIBRAR."""

    try:
        datos = json.loads(archivo.read_text(encoding="utf-8"))

        if "zonas" in datos:
            rectas = {z: (float(datos["zonas"][z]["a"]),
                          float(datos["zonas"][z]["b"])) for z in ZONAS}
        else:
            recta = (float(datos["a"]), float(datos["b"]))
            rectas = {z: recta for z in ZONAS}

        if all(a > 0 for a, _ in rectas.values()):
            return rectas

        log.warning("calibracion.json no es válido (a <= 0): se ignora.")

    except FileNotFoundError:
        pass
    except (ValueError, KeyError, TypeError) as error:
        log.warning("No se pudo leer calibracion.json: %s", error)

    return dict(SIN_CALIBRAR)


def factor_lateral(x, angulo=ANGULO_VISTA):
    """Factor (>= 1) para pasar la distancia "al frente" a distancia real si está a un lado.
    x: 0 = izquierda, 1 = derecha.
    """

    tangente = (2 * x - 1) * np.tan(np.radians(angulo / 2))

    return float(np.sqrt(1 + tangente * tangente))

# Normalización de ImageNet (la que espera el modelo).
MEDIA = (0.485, 0.456, 0.406)
DESVIACION = (0.229, 0.224, 0.225)

# Distancia de un objeto: percentil bajo (la parte más cercana, sin ruido).
PERCENTIL_OBJETO = 20

# Sin máscara: solo el centro de la caja (en las orillas hay fondo).
CENTRO_CAJA = 0.5

# Mínimo de puntos para usar la máscara.
PUNTOS_MINIMOS = 12

# Percentil bajo para "lo más cercano" (ignora puntos sueltos).
PERCENTIL_FRANJA = 8


# Imagen casi negra = cámara tapada o sin luz.
BRILLO_MINIMO = 14
CONTRASTE_MINIMO = 7


def sin_imagen(frame):
    """True si no se ve nada (tapada o a oscuras): no se puede medir."""

    muestra = frame[::8, ::8]

    return (float(muestra.mean()) < BRILLO_MINIMO
            and float(muestra.std()) < CONTRASTE_MINIMO)


# ---------- Mapa de profundidad ----------

class MapaProfundidad:
    """Distancia en metros de cada punto. Las cajas van en píxeles del cuadro original."""

    def __init__(self, metros, alto_frame, ancho_frame):

        self.metros = metros            # float32 (alto, ancho)
        self.alto_frame = alto_frame
        self.ancho_frame = ancho_frame


    def _recorte(self, caja):
        """Caja del cuadro -> índices del mapa (mínimo un punto)."""

        alto, ancho = self.metros.shape
        fx = ancho / self.ancho_frame
        fy = alto / self.alto_frame

        x1 = min(max(int(caja[0] * fx), 0), ancho - 1)
        y1 = min(max(int(caja[1] * fy), 0), alto - 1)
        x2 = min(max(int(np.ceil(caja[2] * fx)), x1 + 1), ancho)
        y2 = min(max(int(np.ceil(caja[3] * fy)), y1 + 1), alto)

        return x1, y1, x2, y2

    def distancia_caja(self, caja, mascara=None):
        """Distancia (m) de un objeto.
        caja: (x1, y1, x2, y2) en píxeles. mascara: silueta del objeto (opcional, evita el fondo).
        """

        x1, y1, x2, y2 = self._recorte(caja)
        zona = self.metros[y1:y2, x1:x2]

        # A un lado queda más lejos que "al frente".
        lateral = factor_lateral((x1 + x2) / 2 / self.metros.shape[1])

        if mascara is not None:

            alto, ancho = self.metros.shape

            if mascara.shape[:2] != (alto, ancho):
                mascara = cv2.resize(
                    mascara.astype(np.uint8), (ancho, alto),
                    interpolation=cv2.INTER_NEAREST,
                )

            puntos = zona[mascara[y1:y2, x1:x2] > 0]

            if puntos.size >= PUNTOS_MINIMOS:
                return float(np.percentile(puntos, PERCENTIL_OBJETO)) * lateral

        # Sin máscara: el centro de la caja.
        margen_x = int((x2 - x1) * (1 - CENTRO_CAJA) / 2)
        margen_y = int((y2 - y1) * (1 - CENTRO_CAJA) / 2)
        centro = zona[margen_y:(y2 - y1) - margen_y or None,
                      margen_x:(x2 - x1) - margen_x or None]

        if centro.size == 0:
            centro = zona

        return float(np.percentile(centro, PERCENTIL_OBJETO)) * lateral

    def distancia_franja(self, x=(0.35, 0.65), y=(0.2, 1.0),
                         percentil=PERCENTIL_FRANJA):
        """Distancia (m) a lo más cercano en una zona. x, y: fracciones (0 = izq./arriba)."""

        alto, ancho = self.metros.shape

        x1 = int(ancho * x[0])
        x2 = max(int(ancho * x[1]), x1 + 1)
        y1 = int(alto * y[0])
        y2 = max(int(alto * y[1]), y1 + 1)

        return float(np.percentile(self.metros[y1:y2, x1:x2], percentil))

    def color(self, maximo=6.0):
        """
        Imagen en colores (cerca = rojo, lejos = azul) para depurar.
        """

        gris = 255 - np.clip(self.metros / maximo * 255, 0, 255)

        return cv2.applyColorMap(gris.astype(np.uint8), cv2.COLORMAP_TURBO)


# ---------- Estimador ----------

class EstimadorProfundidad:

    def __init__(self, modelo=MODELO, ancho=ANCHO_MODELO, escala=ESCALA,
                 calibrar=True):
        """calibrar=False: distancias sin corregir (para calibrar)."""

        self.nombre = modelo
        self.yolo = es_yolo(modelo)
        self.ancho = max(PARCHE, ancho // PARCHE * PARCHE)
        self.escala = escala
        self.archivo_calibracion = archivo_calibracion(modelo)
        self.rectas = (cargar_calibracion(self.archivo_calibracion)
                       if calibrar else dict(SIN_CALIBRAR))
        self._columnas = {}   # ancho del mapa -> (a, b) por columna

        if torch.cuda.is_available():
            self.dispositivo = torch.device("cuda")
            self.tipo = torch.float16
        else:
            self.dispositivo = torch.device("cpu")
            self.tipo = torch.float32
            log.warning("CUDA no disponible: la profundidad irá lenta.")

        log.info("Cargando el modelo de profundidad %s ...", modelo)

        if self.yolo:
            self.modelo = self._cargar_yolo(modelo)
        else:
            self.modelo = self._cargar(modelo)
            self.modelo.to(self.dispositivo).eval()

        forma = (1, 3, 1, 1)
        self._media = torch.tensor(
            MEDIA, device=self.dispositivo, dtype=self.tipo
        ).view(forma)
        self._desviacion = torch.tensor(
            DESVIACION, device=self.dispositivo, dtype=self.tipo
        ).view(forma)

        log.info(
            "Profundidad lista | %s | %s | ancho %d | calibración %s | "
            "escala %.2f",
            Path(modelo).name,
            "GPU FP16" if self.dispositivo.type == "cuda" else "CPU",
            self.ancho,
            ", ".join(f"{z} a={a:.2f} b={b:.2f}"
                      for z, (a, b) in self.rectas.items()),
            self.escala,
        )

        if self.rectas == SIN_CALIBRAR and calibrar:
            log.warning("La cámara no está calibrada: las distancias pueden "
                        "salir aplastadas. Corre profundidad.py --calibrar.")

    def _cargar(self, modelo):
        """Primero sin internet (desde la caché); si no está, se descarga."""

        from transformers import AutoModelForDepthEstimation

        try:
            return AutoModelForDepthEstimation.from_pretrained(
                modelo, dtype=self.tipo, local_files_only=True
            )

        except OSError:
            log.info("El modelo no está descargado: se baja de internet "
                     "(solo esta vez).")

        try:
            return AutoModelForDepthEstimation.from_pretrained(
                modelo, dtype=self.tipo
            )

        except OSError as error:
            raise RuntimeError(
                "No se pudo descargar el modelo de profundidad. Conéctate "
                "a internet la primera vez que uses el modo guía."
            ) from error

    def _cargar_yolo(self, modelo):
        """YOLO26 Depth de Ultralytics (el archivo va en modelos/)."""

        from ultralytics import YOLO

        ruta = Path(modelo)

        if not ruta.suffix:
            ruta = ruta.with_suffix(".pt")

        if not ruta.is_absolute() and ruta.parent == Path("."):
            ruta = CARPETA_MODELOS / ruta.name

        if not ruta.exists():
            log.info("El modelo no está descargado: se baja de internet "
                     "(solo esta vez).")
            CARPETA_MODELOS.mkdir(exist_ok=True)
            # Ultralytics descarga en la carpeta actual: bajar y mover.
            try:
                from ultralytics.utils.downloads import attempt_download_asset
                bajado = Path(attempt_download_asset(ruta.name))
                if bajado.resolve() != ruta.resolve():
                    bajado.replace(ruta)
            except Exception as error:
                raise RuntimeError(
                    "No se pudo descargar el modelo de profundidad. "
                    "Conéctate a internet la primera vez que uses el modo "
                    "guía."
                ) from error

        yolo = YOLO(str(ruta), task="depth")

        # Cuadro de prueba: la primera pasada calienta la GPU.
        yolo.predict(np.zeros((IMGSZ_YOLO, IMGSZ_YOLO, 3), np.uint8),
                     imgsz=IMGSZ_YOLO, quantize=16 if self.tipo == torch.float16 else None,
                     device=self.dispositivo, verbose=False)

        return yolo

    @torch.inference_mode()
    def _medir_yolo(self, frame):
        """Mapa en metros con YOLO26 Depth, reducido en la GPU."""

        alto_frame, ancho_frame = frame.shape[:2]

        resultado = self.modelo.predict(
            frame, imgsz=IMGSZ_YOLO, quantize=16 if self.tipo == torch.float16 else None,
            device=self.dispositivo, verbose=False,
        )[0]

        mapa = resultado.depth.data.float()      # (alto_frame, ancho_frame)
        ancho, alto = self._tamano(alto_frame, ancho_frame)

        if mapa.shape != (alto, ancho):
            mapa = F.interpolate(mapa[None, None], size=(alto, ancho),
                                 mode="bilinear", align_corners=False)[0, 0]

        return mapa.cpu().numpy()


    def _por_columna(self, ancho):
        """(a, b) de cada columna, interpolando entre zonas."""

        if ancho not in self._columnas:

            centros = [sum(ZONAS[z]) / 2 for z in ZONAS]
            x = (np.arange(ancho) + 0.5) / ancho

            a = np.interp(x, centros, [self.rectas[z][0] for z in ZONAS])
            b = np.interp(x, centros, [self.rectas[z][1] for z in ZONAS])

            self._columnas[ancho] = (
                a.astype(np.float32)[None, :], b.astype(np.float32)[None, :]
            )

        return self._columnas[ancho]

    def _tamano(self, alto_frame, ancho_frame):
        """Tamaño de entrada: ancho del modelo y alto proporcional, múltiplos de PARCHE."""

        alto = round(self.ancho * alto_frame / ancho_frame / PARCHE) * PARCHE

        return self.ancho, max(PARCHE, alto)

    @torch.inference_mode()
    def medir(self, frame):
        """frame BGR de OpenCV -> MapaProfundidad."""

        alto_frame, ancho_frame = frame.shape[:2]

        if self.yolo:
            return self._corregir(self._medir_yolo(frame),
                                  alto_frame, ancho_frame)

        ancho, alto = self._tamano(alto_frame, ancho_frame)

        # BGR -> RGB y reducir en la GPU (más rápido que OpenCV).
        entrada = (
            torch.from_numpy(np.ascontiguousarray(frame))
            .to(self.dispositivo)
            .permute(2, 0, 1)
            .flip(0)
            .unsqueeze(0)
            .to(self.tipo)
        )

        if (alto_frame, ancho_frame) != (alto, ancho):
            entrada = F.interpolate(
                entrada, size=(alto, ancho), mode="bilinear",
                antialias=True, align_corners=False,
            )

        entrada = (entrada / 255.0 - self._media) / self._desviacion

        salida = self.modelo(pixel_values=entrada).predicted_depth

        return self._corregir(salida[0].float().cpu().numpy(),
                              alto_frame, ancho_frame)

    def _corregir(self, metros, alto_frame, ancho_frame):
        """Aplica la calibración y la escala al mapa del modelo."""

        a, b = self._por_columna(metros.shape[1])
        metros = np.maximum(metros * a + b, DISTANCIA_MINIMA)
        metros *= self.escala

        return MapaProfundidad(metros, alto_frame, ancho_frame)


# ---------- Calibrar (python modulos/guia/profundidad.py --calibrar) ----------

# Separación mínima entre la distancia más corta y la más larga.
SEPARACION_MINIMA = 0.8


def medir_zonas(estimador, camara, cuadros=30):
    """{zona: mediana de la distancia} en varios cuadros, o None si falla."""

    from statistics import median

    medidas = {zona: [] for zona in ZONAS}

    # Descartar los primeros cuadros (viejos o con la luz ajustándose).
    for n in range(cuadros + 10):

        correcto, frame = camara.read()

        if not correcto:
            return None

        if n < 10:
            continue

        if sin_imagen(frame):
            print("  La cámara está tapada o a oscuras.")
            return None

        mapa = estimador.medir(frame)

        for zona, x in ZONAS.items():
            medidas[zona].append(mapa.distancia_franja(x, ALTO_ZONAS, 50))

    return {zona: median(valores) for zona, valores in medidas.items()}


def ajustar_recta(puntos):
    """(a, b) de  real = a * medida + b  por mínimos cuadrados."""

    medidas = np.array([m for m, _ in puntos])
    reales = np.array([r for _, r in puntos])
    a, b = np.polyfit(medidas, reales, 1)

    return float(a), float(b)


def calibrar(estimador, camara):

    print()
    print("CALIBRACIÓN DE DISTANCIAS")
    print("Pon la cámara de frente a una pared lisa y ANCHA (que llene toda la")
    print("imagen, de orilla a orilla), derecha, a una distancia que midas con")
    print("cinta. Escribe esa distancia en metros.")
    print("Hazlo con 2 o 3 distancias distintas, por ejemplo 1, 2 y 3.")
    print("Deja vacío y presiona Enter para terminar.")

    puntos = []   # [(real, {zona: medida})]

    while True:

        print()
        texto = input(f"Distancia real del punto {len(puntos) + 1} "
                      "(metros, o Enter para terminar): ").strip()

        if not texto:
            break

        try:
            real = float(texto.replace(",", "."))
        except ValueError:
            print("  Escribe un número, por ejemplo 1.5")
            continue

        if not 0.3 <= real <= 10:
            print("  Usa una distancia entre 0.3 y 10 metros.")
            continue

        print("  Midiendo... no muevas la cámara.")
        medidas = medir_zonas(estimador, camara)

        if medidas is None:
            print("  No se pudo medir. Intenta otra vez.")
            continue

        puntos.append((real, medidas))
        print("  El modelo midió: " + ", ".join(
            f"{zona} {m:.2f} m" for zona, m in medidas.items()
        ) + f"  (real: {real:.2f} m)")

        # Si una orilla mide muy distinto, no es pared.
        valores = list(medidas.values())
        if max(valores) > 1.6 * min(valores):
            print("  AVISO: las zonas miden muy distinto. Revisa que la pared "
                  "llene toda la imagen y que la cámara esté de frente.")

    if len(puntos) < 2:
        print("\nHacen falta al menos 2 distancias. No se guardó nada.")
        return

    reales = [r for r, _ in puntos]

    if max(reales) - min(reales) < SEPARACION_MINIMA:
        print(f"\nLas distancias están muy juntas: deja al menos "
              f"{SEPARACION_MINIMA} m entre la más corta y la más larga.")
        print("No se guardó nada.")
        return

    rectas = {
        zona: ajustar_recta([(m[zona], r) for r, m in puntos])
        for zona in ZONAS
    }

    malas = [zona for zona, (a, _) in rectas.items() if a <= 0]

    if malas:
        print(f"\nLas medidas de {', '.join(malas)} no tienen sentido (el "
              "modelo no ve más lejos lo que está más lejos). Revisa que la "
              "pared llene toda la imagen.")
        print("No se guardó nada.")
        return

    print("\nResultado (distancia real = a x distancia del modelo + b):")

    for zona, (a, b) in rectas.items():
        print(f"\n  {zona.upper()}:  a = {a:.3f}   b = {b:.3f}")
        print(f"    {'real':>6} {'antes':>7} {'después':>8}")
        for real, medidas in puntos:
            despues = max(a * medidas[zona] + b, DISTANCIA_MINIMA)
            print(f"    {real:6.2f} {medidas[zona]:7.2f} {despues:8.2f}")

    if any(a > 6 for a, _ in rectas.values()):
        print("\nAVISO: la corrección es muy fuerte en alguna zona (el modelo "
              "casi no distingue estas distancias). Las medidas van a variar "
              "mucho ahí.")

    respuesta = input("\n¿Guardar esta calibración? (s/n): ").strip().lower()

    if respuesta not in ("s", "si", "sí"):
        print("No se guardó nada.")
        return

    estimador.archivo_calibracion.write_text(json.dumps({
        "zonas": {zona: {"a": round(a, 4), "b": round(b, 4)}
                  for zona, (a, b) in rectas.items()},
        "puntos": [{"real": r, "modelo": {z: round(m, 3)
                                          for z, m in medidas.items()}}
                   for r, medidas in puntos],
        "modelo_profundidad": estimador.nombre,
    }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"Guardada en {estimador.archivo_calibracion}")
    print("El modo guía la usará la próxima vez que se abra.")


def main():

    import argparse
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

    from comun import camaras

    parser = argparse.ArgumentParser(
        description="Visión Solidaria - calibra o revisa las distancias del "
                    "modo guía."
    )
    parser.add_argument("--calibrar", action="store_true",
                        help="Calibrar con 2 o 3 distancias medidas con cinta.")
    parser.add_argument("--camara", type=int, default=None,
                        help="Índice de la cámara (por defecto, la mejor: la "
                             "misma que usa el modo guía).")
    parser.add_argument("--modelo", default=MODELO,
                        help="Modelo de profundidad (por defecto el del modo "
                             "guía; por ejemplo yolo26s-depth).")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(message)s")

    # Medir sin la calibración anterior.
    estimador = EstimadorProfundidad(modelo=args.modelo,
                                     calibrar=not args.calibrar)
    camara, info = camaras.abrir_camara(args.camara, cv2.CAP_V4L2)

    if camara is None:
        print("No se encontró ninguna cámara que dé imagen. Cierra la "
              "pantalla del modo guía si está abierta.")
        return

    print(f"Usando la {info}")

    try:
        if args.calibrar:
            calibrar(estimador, camara)
        else:
            medidas = medir_zonas(estimador, camara)
            if medidas is not None:
                print("Distancia (ya calibrada) a la pared: " + ", ".join(
                    f"{zona} {m:.2f} m" for zona, m in medidas.items()))
    finally:
        camara.release()


if __name__ == "__main__":
    main()
