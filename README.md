# Visión Solidaria

Asistente para personas ciegas o con baja visión. Usa una cámara para
**ver objetos, leer documentos y guiar al caminar**, y lo dice todo en voz
alta en español. Se controla con **teclas** o con **comandos de voz**.

Funciona sin internet. Los modelos corren en la computadora.

> ⚠️ Es un apoyo: **no reemplaza al bastón ni al perro guía**. Las distancias
> son estimaciones hechas con una sola cámara.

## Qué hace

| Función | Qué dice / hace |
|---|---|
| **Detector de objetos** | "Silla a la izquierda", "persona al centro". Reconoce más de 100 objetos (YOLOE-26X) y no repite lo que ya dijo. |
| **Lector de texto** | Lee el texto que tenga enfrente (PaddleOCR / PP-StructureV3) y lo guarda en MySQL con un nombre. |
| **Mis documentos** | Busca, lista y lee en voz alta los documentos guardados. |
| **Modo guía** | Distancia de cada objeto ("mesa a un metro al frente"), "Detente" si hay algo cerca, por dónde caminar, "llévame a la puerta", y avisos de escalones y de cosas a la altura de la cabeza. |
| **Comandos de voz** | "Detectar objetos", "leer documento", "llévame a la silla", "silencio"... (Vosk). |
| **Voz** | Voz neuronal en español de México (Piper). |

## Estructura

```
modulos/
├── interfaz_web/       página web (servidor.py) y sus trabajadores
├── detecion_objetos/   detector de objetos (YOLOE + BoT-SORT)
├── deteccion_texto/    OCR y captura de documentos
├── guia/               modo guía: profundidad, camino, destino, peligros
├── comandos_voz/       comandos de voz con Vosk (versión sin página web)
├── salida_voz/         leer un documento en voz alta (Piper)
└── comun/              cámaras, voz, OCR y MySQL (lo comparten todos)
modelos/                pesos de YOLO (no vienen en el repositorio)
pruebas/                scripts de prueba y calibración
```

## Instalación

Probado en Ubuntu con Python 3.12 y una NVIDIA RTX 4060 (también corre en CPU, más lento).

Cada parte usa su propio entorno virtual, porque sus librerías chocan entre sí:

| Entorno | Para qué | Paquetes principales |
|---|---|---|
| `.venv` | objetos y modo guía | `torch`, `ultralytics`, `transformers`, `opencv-python`, `aiohttp` |
| `.venv_ocr` | texto y página web | `paddlepaddle-gpu`, `paddleocr`, `aiohttp`, `piper-tts`, `mysql-connector-python`, `python-dotenv` |
| `.venv_voz` | comandos de voz | ver `modulos/comandos_voz/requirements.txt` |

```bash
python3 -m venv .venv      && .venv/bin/pip install torch ultralytics transformers opencv-python aiohttp
python3 -m venv .venv_ocr  && .venv_ocr/bin/pip install paddlepaddle-gpu paddleocr aiohttp piper-tts mysql-connector-python python-dotenv
python3 -m venv .venv_voz  && .venv_voz/bin/pip install -r modulos/comandos_voz/requirements.txt
sudo apt install v4l-utils pulseaudio-utils   # elegir cámara y micrófono
```

### Modelos (no vienen en el repositorio porque pesan mucho)

| Modelo | Dónde va |
|---|---|
| `yoloe-26x-seg.pt` (y `yolo26s-depth.pt` para la profundidad) | `modelos/`. Ultralytics los descarga solo la primera vez. |
| Voz Piper `es_MX-claude-high.onnx` + `.onnx.json` | `modulos/salida_voz/voces/`, desde [rhasspy/piper-voices](https://huggingface.co/rhasspy/piper-voices) |
| Vosk `vosk-model-small-es-0.42` | descomprimir en `modulos/comandos_voz/modelo/`, desde [alphacephei.com/vosk/models](https://alphacephei.com/vosk/models) |

### Base de datos MySQL

```sql
CREATE DATABASE vision_solidaria CHARACTER SET utf8mb4;
USE vision_solidaria;
CREATE TABLE textos (
    id        INT AUTO_INCREMENT PRIMARY KEY,
    fecha     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    texto     LONGTEXT NOT NULL,
    confianza DECIMAL(5,4)
) COLLATE utf8mb4_unicode_ci;   -- la columna `nombre` se agrega sola
```

Copia `modulos/deteccion_texto/.env.example` a `.env` en esa misma carpeta y pon tus datos.
El `.env` **no se sube** a GitHub porque tiene la contraseña.

## Uso

```bash
.venv_ocr/bin/python modulos/interfaz_web/servidor.py
```

Abre **http://127.0.0.1:8000**.

### Teclas principales

| Tecla | Acción | | Tecla | Acción |
|---|---|---|---|---|
| `1`-`6` | cambiar de pantalla | | `C` | capturar / describir |
| `V` | encender comandos de voz | | `L` | leer documento |
| `S` | callar la voz | | `I` | modo guía: llévame a... |
| `H` | escuchar los atajos | | `A` | modo guía: guía de camino |
| `Q` | volver al inicio | | `P` | modo guía: ¿por dónde voy? |

La lista completa de teclas y frases de voz está en [`comandos_pagina_web.txt`](comandos_pagina_web.txt).

### Otros scripts

```bash
.venv/bin/python modulos/guia/profundidad.py --calibrar   # calibrar distancias (pared a 1, 2 y 3 m)
.venv/bin/python modulos/guia/peligros.py                 # qué alcanza a ver la cámara según su inclinación
.venv_voz/bin/python modulos/comandos_voz/comandos_voz.py # solo voz, sin página web
```

## Límites

- La distancia se calcula con una sola cámara: tiene un error de 10 a 20 %, y es peor con vidrio, espejos o poca luz.
- No detecta rampas, cables, ramas delgadas ni vidrios.
- "Llévame a..." solo funciona con objetos que la cámara ve en ese momento: no hay mapa del lugar.

## Autor

Luis Jesús Vázquez Osuna
