"""
Emociones faciales con modelos entrenados en rostros reales (mejora de PREDICCIÓN).

El modelo histórico (modelo_emociones_facial.pkl) se entrenó con datos sintéticos y
sus 9 rasgos se calculaban con bordes y contraste de la imagen: con una cámara real
casi todo rostro salía "sorpresa". Este módulo lo reemplaza por:

1. Clasificador: HSEmotion EfficientNet-B0 (enet_b0_8_best_vgaf.onnx), entrenado con
   AffectNet (rostros reales). Licencia Apache 2.0.
   https://github.com/HSE-asavchenko/face-emotion-recognition
2. Medición facial: MediaPipe Face Landmarker (face_landmarker.task): 478 puntos y
   52 blendshapes (ojos, boca, cejas) y la orientación de la cabeza.

Si un modelo falta o falla, el predictor vuelve al camino histórico sin caerse.
Para descargar los modelos: python -m backend.entrenamiento_prediccion.descargar_modelos_emociones
"""
from __future__ import annotations

import atexit
import logging
import math
import os
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any, Dict, Mapping, Optional, Tuple

import cv2
import numpy as np

from backend.modulos.prediccion.modelos_fase7 import decidir

logger = logging.getLogger(__name__)

BACKEND = Path(__file__).resolve().parent.parent
NOMBRE_CLASIFICADOR = "enet_b0_8_best_vgaf.onnx"
NOMBRE_LANDMARKER = "face_landmarker.task"

# Orden de salida de HSEmotion (AffectNet, 8 clases) traducido al español del grupo
CLASES_AFFECTNET = ("enojo", "desprecio", "disgusto", "miedo",
                    "felicidad", "neutral", "tristeza", "sorpresa")
# Las 7 emociones que muestra la página (mismo orden que el modelo histórico)
EMOCIONES = ("neutral", "felicidad", "tristeza", "enojo", "miedo", "sorpresa", "disgusto")

TAMANO_ENTRADA = 224
MEDIA_IMAGENET = np.array([0.485, 0.456, 0.406], dtype=np.float32)
DESVIO_IMAGENET = np.array([0.229, 0.224, 0.225], dtype=np.float32)

# Decisión: con menos confianza o con un empate se informa "no concluyente".
# Calibrado con 25 rostros reales de las alertas del aula (webcam, 72-244 px).
UMBRAL_EMOCION = 0.40
MARGEN_EMOCION = 0.10

LADO_MINIMO_ROSTRO = 24          # px: por debajo el rostro no se puede leer
LADO_MINIMO_LANDMARKS = 192      # px: los recortes chicos se amplían antes de MediaPipe
MARGEN_RECORTE = 0.05            # margen alrededor de los puntos del rostro
GIRO_MAXIMO_MIRADA = 45.0        # grados: giro con el que la mirada se considera perdida

BLENDSHAPES_USADOS = (
    "eyeBlinkLeft", "eyeBlinkRight", "jawOpen", "mouthSmileLeft", "mouthSmileRight",
    "mouthFrownLeft", "mouthFrownRight", "browInnerUp", "browDownLeft", "browDownRight",
    "eyeSquintLeft", "eyeSquintRight", "mouthPressLeft", "mouthPressRight",
    "noseSneerLeft", "noseSneerRight", "eyeLookOutLeft", "eyeLookOutRight",
    "eyeLookInLeft", "eyeLookInRight",
)


@dataclass(frozen=True)
class Decision:
    clave: Optional[str]
    motivos: Tuple[str, ...]
    maximo: float
    margen: float


@dataclass(frozen=True)
class AnalisisRostro:
    probabilidades: Dict[str, float]          # 7 emociones, suman 1
    dominante: Optional[str]                  # None si no es concluyente
    fuente: str                               # landmarks | haar | recorte | sin_rostro
    rasgos: Optional[Dict[str, float]]        # 9 rasgos medidos (solo con landmarks)
    motivos: Tuple[str, ...]


def _buscar_modelo(nombre: str) -> Path:
    configurada = os.environ.get("AULAPREDICT_EMOCIONES_DIR")
    carpetas = ([Path(configurada)] if configurada else []) + [
        BACKEND / "modelo_ia", BACKEND.parent / "modelo_ia"]
    for carpeta in carpetas:
        if (carpeta / nombre).is_file():
            return carpeta / nombre
    return carpetas[-1] / nombre


RUTA_CLASIFICADOR = _buscar_modelo(NOMBRE_CLASIFICADOR)
RUTA_LANDMARKER = _buscar_modelo(NOMBRE_LANDMARKER)

_LOCK = Lock()
_MODELOS: Dict[str, Any] = {}
_ESTADO: Dict[str, str] = {}


# ============================================================
# Probabilidades y decisión
# ============================================================

def probabilidades_7(p8: Mapping[str, float]) -> Dict[str, float]:
    """Pasa de las 8 clases de AffectNet a las 7 de la página (sin "desprecio")."""
    valores = {e: max(0.0, float(p8.get(e, 0.0))) for e in EMOCIONES}
    total = sum(valores.values())
    if total <= 0 or not math.isfinite(total):
        return {e: 1.0 / len(EMOCIONES) for e in EMOCIONES}
    return {e: v / total for e, v in valores.items()}


def decidir_emocion(p8: Mapping[str, float]) -> Decision:
    """Emoción solo si supera el umbral con margen; "desprecio" (media sonrisa) es ambiguo."""
    puntajes = {c: float(p8.get(c, 0.0)) for c in CLASES_AFFECTNET}
    clave, criterio = decidir(puntajes, UMBRAL_EMOCION, MARGEN_EMOCION)
    motivos = tuple(criterio["motivos"])
    if criterio["hipotesis"] == "desprecio":
        clave, motivos = None, motivos + ("expresion_ambigua",)
    return Decision(clave=clave, motivos=motivos,
                    maximo=criterio["maximo"], margen=criterio["margen_observado"])


# ============================================================
# Rasgos medidos con MediaPipe
# ============================================================

def _media(bs: Mapping[str, float], *nombres: str) -> float:
    return float(np.mean([bs.get(n, 0.0) for n in nombres]))


def rasgos_desde_blendshapes(bs: Mapping[str, float], yaw: float, roll: float,
                             head_pitch: float) -> Dict[str, float]:
    """Los 9 rasgos del grupo, ahora medidos en el rostro (mismas escalas que antes)."""
    cierre_ojos = _media(bs, "eyeBlinkLeft", "eyeBlinkRight")
    mirada_lateral = (bs.get("eyeLookOutLeft", 0.0) + bs.get("eyeLookOutRight", 0.0)
                      + bs.get("eyeLookInLeft", 0.0) + bs.get("eyeLookInRight", 0.0)) / 2.0
    giro = max(abs(yaw), abs(roll))
    return {
        "eye_openness": float(np.clip(1.0 - cierre_ojos, 0.05, 0.99)),
        "eyebrow_slope": float(np.clip(
            bs.get("browInnerUp", 0.0) - _media(bs, "browDownLeft", "browDownRight"), -1.0, 1.0)),
        "mouth_smile": float(np.clip(
            _media(bs, "mouthSmileLeft", "mouthSmileRight")
            - _media(bs, "mouthFrownLeft", "mouthFrownRight"), -1.0, 1.0)),
        "mouth_open": float(np.clip(bs.get("jawOpen", 0.0), 0.0, 1.0)),
        "head_tilt": float(round(giro, 2)),
        "head_pitch": float(head_pitch),
        "gaze_stability": float(np.clip(
            1.0 - abs(yaw) / GIRO_MAXIMO_MIRADA - mirada_lateral * 0.5, 0.05, 0.99)),
        "blink_rate": float(np.clip(cierre_ojos, 0.0, 1.0)),
        "facial_tension": float(np.clip(_media(
            bs, "browDownLeft", "browDownRight", "eyeSquintLeft", "eyeSquintRight",
            "mouthPressLeft", "mouthPressRight", "noseSneerLeft", "noseSneerRight"), 0.0, 1.0)),
    }


def _angulos(matriz: Any) -> Tuple[float, float]:
    """Giro lateral (yaw) e inclinación (roll) en grados desde la matriz de MediaPipe."""
    r = np.asarray(matriz, dtype=np.float64)[:3, :3]
    yaw = math.degrees(math.asin(float(np.clip(r[2, 0], -1.0, 1.0))))
    roll = math.degrees(math.atan2(-r[1, 0], r[0, 0]))
    return yaw, roll


# ============================================================
# Carga de modelos (perezosa y una sola vez)
# ============================================================

def _cargar(nombre: str, ruta: Path, crear) -> Any:
    with _LOCK:
        if nombre in _ESTADO:
            return _MODELOS.get(nombre)
        if not ruta.is_file():
            _ESTADO[nombre] = "sin_pesos"
            return None
        try:
            _MODELOS[nombre] = crear(ruta)
            _ESTADO[nombre] = "cargado"
        except Exception as error:  # noqa: BLE001 - sin el modelo se usa el respaldo
            _ESTADO[nombre] = "error"
            logger.warning("No se pudo cargar %s: %s", ruta.name, error)
        return _MODELOS.get(nombre)


def _crear_clasificador(ruta: Path) -> Any:
    import onnxruntime as ort

    return ort.InferenceSession(str(ruta), providers=["CPUExecutionProvider"])


def _crear_landmarker(ruta: Path) -> Any:
    from mediapipe.tasks.python import BaseOptions, vision

    opciones = vision.FaceLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=str(ruta)),
        output_face_blendshapes=True, output_facial_transformation_matrixes=True, num_faces=1)
    detector = vision.FaceLandmarker.create_from_options(opciones)
    # Se cierra antes de apagar Python (si no, MediaPipe avisa un error al salir)
    atexit.register(detector.close)
    return detector


def diagnostico() -> Dict[str, Dict[str, Any]]:
    return {
        nombre: {"archivo": ruta.name, "pesos_presentes": ruta.is_file(),
                 "carga": _ESTADO.get(nombre, "pendiente")}
        for nombre, ruta in (("clasificador", RUTA_CLASIFICADOR), ("landmarks", RUTA_LANDMARKER))
    }


def disponible() -> bool:
    return _cargar("clasificador", RUTA_CLASIFICADOR, _crear_clasificador) is not None


# ============================================================
# Inferencia
# ============================================================

def _tensor(rostro_rgb: np.ndarray) -> np.ndarray:
    x = cv2.resize(rostro_rgb, (TAMANO_ENTRADA, TAMANO_ENTRADA)).astype(np.float32) / 255.0
    return ((x - MEDIA_IMAGENET) / DESVIO_IMAGENET).transpose(2, 0, 1)


def clasificar_rostro(rostro_bgr: np.ndarray) -> Optional[Dict[str, float]]:
    """Probabilidades de las 8 clases; promedia la imagen y su espejo para más estabilidad."""
    sesion = _cargar("clasificador", RUTA_CLASIFICADOR, _crear_clasificador)
    if sesion is None:
        return None
    rgb = cv2.cvtColor(rostro_bgr, cv2.COLOR_BGR2RGB)
    lote = np.stack([_tensor(rgb), _tensor(rgb[:, ::-1])]).astype(np.float32)
    with _LOCK:
        logits = sesion.run(None, {sesion.get_inputs()[0].name: lote})[0]
    exp = np.exp(logits - logits.max(axis=1, keepdims=True))
    probs = (exp / exp.sum(axis=1, keepdims=True)).mean(axis=0)
    return {c: float(p) for c, p in zip(CLASES_AFFECTNET, probs)}


def _landmarks(roi_bgr: np.ndarray) -> Optional[Tuple[Tuple[int, int, int, int], Dict[str, float], Tuple[float, float]]]:
    detector = _cargar("landmarks", RUTA_LANDMARKER, _crear_landmarker)
    if detector is None:
        return None
    import mediapipe as mp

    h, w = roi_bgr.shape[:2]
    escala = max(1.0, LADO_MINIMO_LANDMARKS / max(1, min(h, w)))
    imagen = cv2.resize(roi_bgr, (int(w * escala), int(h * escala))) if escala > 1.0 else roi_bgr
    rgb = np.ascontiguousarray(cv2.cvtColor(imagen, cv2.COLOR_BGR2RGB))
    with _LOCK:
        resultado = detector.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
    if not resultado.face_landmarks:
        return None
    puntos = resultado.face_landmarks[0]
    xs = np.array([p.x for p in puntos]) * w
    ys = np.array([p.y for p in puntos]) * h
    mx, my = (xs.max() - xs.min()) * MARGEN_RECORTE, (ys.max() - ys.min()) * MARGEN_RECORTE
    caja = (max(0, int(xs.min() - mx)), max(0, int(ys.min() - my)),
            min(w, int(xs.max() + mx)), min(h, int(ys.max() + my)))
    blendshapes = {b.category_name: float(b.score) for b in resultado.face_blendshapes[0]}
    return caja, blendshapes, _angulos(resultado.facial_transformation_matrixes[0])


def _rostro_haar(roi_bgr: np.ndarray) -> Optional[Tuple[int, int, int, int]]:
    from . import predictor  # import perezoso: predictor importa este módulo

    gris = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2GRAY)
    caras = predictor.detectar_rostros(gris, (LADO_MINIMO_ROSTRO, LADO_MINIMO_ROSTRO))
    if len(caras) == 0:
        return None
    x, y, cw, ch = max(caras, key=lambda c: c[2] * c[3])
    return int(x), int(y), int(x + cw), int(y + ch)


def _sin_rostro() -> AnalisisRostro:
    return AnalisisRostro(probabilidades=probabilidades_7({}), dominante=None,
                          fuente="sin_rostro", rasgos=None, motivos=("rostro_no_visible",))


def analizar_rostro(roi_bgr: np.ndarray, head_pitch: float, es_rostro: bool = False) -> Optional[AnalisisRostro]:
    """
    Busca el rostro en la región de la cabeza, mide sus rasgos y clasifica la emoción.
    Devuelve None si el clasificador no está disponible (el predictor usa el respaldo).
    """
    if not disponible() or roi_bgr is None or roi_bgr.size == 0:
        return None
    try:
        medicion = _landmarks(roi_bgr)
    except Exception as error:  # noqa: BLE001 - sin landmarks se intenta con Haar
        logger.warning("MediaPipe no pudo medir el rostro: %s", error)
        medicion = None

    rasgos = None
    if medicion is not None:
        caja, blendshapes, (yaw, roll) = medicion
        rasgos = rasgos_desde_blendshapes(blendshapes, yaw, roll, head_pitch)
        fuente = "landmarks"
    elif es_rostro:
        caja, fuente = (0, 0, roi_bgr.shape[1], roi_bgr.shape[0]), "recorte"
    else:
        caja, fuente = _rostro_haar(roi_bgr), "haar"
        if caja is None:
            return _sin_rostro()

    x1, y1, x2, y2 = caja
    if min(x2 - x1, y2 - y1) < LADO_MINIMO_ROSTRO:
        return _sin_rostro()
    p8 = clasificar_rostro(roi_bgr[y1:y2, x1:x2])
    if p8 is None:
        return None
    decision = decidir_emocion(p8)
    return AnalisisRostro(probabilidades=probabilidades_7(p8), dominante=decision.clave,
                          fuente=fuente, rasgos=rasgos, motivos=decision.motivos)
