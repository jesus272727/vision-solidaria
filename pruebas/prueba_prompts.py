from pathlib import Path

import cv2
from ultralytics import YOLOE


# ---------- Configuración ----------

RUTA_MODELO = (
    Path(__file__).resolve().parents[1]
    / "modelos"
    / "yoloe-26x-seg.pt"
)

CAMARA_ID = 2

# ---------- Prompts para probar ----------

PROMPTS = {
    "1": {
        "objeto": "MOUSE",
        "prompt": "computer mouse",
    },
    "2": {
        "objeto": "MOUSE",
        "prompt": "mouse",
    },
    "3": {
        "objeto": "TELEFONO",
        "prompt": "smartphone",
    },
    "4": {
        "objeto": "TELEFONO",
        "prompt": "cell phone",
    },
    "5": {
        "objeto": "LAPTOP",
        "prompt": "laptop computer",
    },
    "6": {
        "objeto": "TECLADO",
        "prompt": "computer keyboard",
    },
    "7": {
        "objeto": "BOTELLA",
        "prompt": "plastic bottle",
    },
    "8": {
        "objeto": "CAJA",
        "prompt": "cardboard box",
    },
}


class PruebaPrompts:

    def __init__(self):

        # ---------- Comprobar modelo ----------

        if not RUTA_MODELO.exists():
            raise FileNotFoundError(
                f"No se encontró el modelo:\n{RUTA_MODELO}"
            )

        print("==========================================")
        print("       VISION SOLIDARIA")
        print("       PRUEBA DE PROMPTS")
        print("==========================================")
        print()
        print("Cargando YOLOE-26X...")
        print()

        self.modelo = YOLOE(str(RUTA_MODELO))

        self.prompt_actual = None
        self.objeto_actual = None

        print("YOLOE-26X cargado correctamente.")
        print()

    # ---------- Cambiar prompt ----------

    def cambiar_prompt(self, tecla):

        if tecla not in PROMPTS:
            return

        datos = PROMPTS[tecla]

        self.objeto_actual = datos["objeto"]
        self.prompt_actual = datos["prompt"]

        print()
        print("------------------------------------------")
        print(f"OBJETO:  {self.objeto_actual}")
        print(f"PROMPT:  {self.prompt_actual}")
        print("------------------------------------------")

        # ---------- Configurar YOLOE con el nuevo prompt ----------

        self.modelo.set_classes(
            [self.prompt_actual]
        )

        print("Prompt cargado.")
        print()

    # ---------- Detectar ----------

    def detectar(self, frame):

        if self.prompt_actual is None:
            return None

        resultados = self.modelo.predict(
            source=frame,
            conf=0.25,
            imgsz=1280,
            device=0,
            verbose=False,
        )

        return resultados[0]

    # ---------- Dibujar resultados ----------

    def dibujar(self, frame, resultados):

        if resultados is None:
            return frame

        if resultados.boxes is None:
            return frame

        if len(resultados.boxes) == 0:
            return frame

        cajas = resultados.boxes.xyxy.cpu().numpy()
        confianzas = resultados.boxes.conf.cpu().numpy()

        # ---------- Dibujar cada detección ----------

        for caja, confianza in zip(
            cajas,
            confianzas,
        ):

            x1, y1, x2, y2 = map(
                int,
                caja,
            )

            porcentaje = confianza * 100

            texto = (
                f"{self.objeto_actual} "
                f"{porcentaje:.0f}%"
            )

            # ---------- Rectángulo ----------

            cv2.rectangle(
                frame,
                (x1, y1),
                (x2, y2),
                (0, 255, 0),
                3,
            )

            # ---------- Texto ----------

            cv2.putText(
                frame,
                texto,
                (x1, max(y1 - 10, 30)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (0, 255, 0),
                2,
                cv2.LINE_AA,
            )

        return frame

    # ---------- Texto superior ----------

    def dibujar_informacion(self, frame):

        # ---------- Título ----------

        cv2.putText(
            frame,
            "VISION SOLIDARIA - PRUEBA DE PROMPTS",
            (20, 35),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (255, 255, 255),
            2,
            cv2.LINE_AA,
        )

        # ---------- Prompt actual ----------

        if self.prompt_actual is not None:

            texto = (
                f"Prompt: {self.prompt_actual}"
            )

            cv2.putText(
                frame,
                texto,
                (20, 70),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.65,
                (255, 255, 255),
                2,
                cv2.LINE_AA,
            )

        # ---------- Instrucciones ----------

        cv2.putText(
            frame,
            "1-8 cambiar prompt | Q salir",
            (20, frame.shape[0] - 20),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.6,
            (255, 255, 255),
            2,
            cv2.LINE_AA,
        )

        return frame

    # ---------- Mostrar menu ----------

    def mostrar_menu(self):

        print()
        print("==========================================")
        print("              PROMPTS")
        print("==========================================")

        for tecla, datos in PROMPTS.items():

            print(
                f"[{tecla}] "
                f"{datos['objeto']:<12} "
                f"-> {datos['prompt']}"
            )

        print()
        print("[Q] Salir")
        print("==========================================")
        print()

    # ---------- Ejecutar ----------

    def ejecutar(self):

        # ---------- Cámara ----------

        camara = cv2.VideoCapture(
            CAMARA_ID,
            cv2.CAP_V4L2,
        )

        if not camara.isOpened():

            print()
            print(
                "ERROR: No se pudo abrir "
                "la cámara."
            )

            return

        print("Cámara iniciada correctamente.")

        self.mostrar_menu()

        while True:

            correcto, frame = camara.read()

            if not correcto:

                print(
                    "ERROR: No se pudo leer "
                    "la cámara."
                )

                break

            # ---------- Detectar ----------

            resultados = self.detectar(frame)

            # ---------- Dibujar ----------

            frame = self.dibujar(
                frame,
                resultados,
            )

            frame = self.dibujar_informacion(
                frame
            )

            # ---------- Mostrar ----------

            cv2.imshow(
                "Vision Solidaria - Prueba de Prompts",
                frame,
            )

            # ---------- Teclado ----------

            tecla = cv2.waitKey(1) & 0xFF

            # Q = salir
            if tecla == ord("q"):

                break

            # ---------- Cambiar prompt ----------

            if chr(tecla) in PROMPTS:

                self.cambiar_prompt(
                    chr(tecla)
                )

        # ---------- Cerrar cámara ----------

        camara.release()
        cv2.destroyAllWindows()


# ---------- Programa principal ----------

def main():

    prueba = PruebaPrompts()

    prueba.ejecutar()


if __name__ == "__main__":
    main()