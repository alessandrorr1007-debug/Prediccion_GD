"""
Proyección conductual y académica basada en evidencia (mejora de PREDICCIÓN).

Reemplaza al modelo sintético de sucesos (modelo_sucesos_academicos.pkl) cuando la
emoción viene del modelo real (emociones_reales.py). En lugar de plantillas fijas:

- El riesgo de desaprobar es una regresión logística con pesos tomados de estudios
  publicados (ver PESOS y docs/MEJORA_PREDICCIONES.md). No está calibrada con notas
  del curso: es una estimación explicable, no un diagnóstico.
- Las causas, consecuencias y la recomendación dependen de la combinación real de
  señales (objeto + emoción + mirada + cansancio + alertas previas de la sesión).
- La reincidencia se cuenta con las predicciones ya guardadas de la sesión.
"""
from __future__ import annotations

import json
import logging
import math
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

logger = logging.getLogger(__name__)


def _logit_desde_r(r: float) -> float:
    """Correlación -> log-odds (r -> d de Cohen -> log OR; Chinn, 2000)."""
    d = 2 * r / math.sqrt(1 - r * r)
    return d * math.pi / math.sqrt(3)


# Probabilidad base de desaprobar sin señales (supuesto; ajustable con datos del curso)
PROB_BASE = 0.25
LOGIT_BASE = math.log(PROB_BASE / (1 - PROB_BASE))
# Una sola captura mide la emoción con ruido: se usa la mitad del efecto publicado
REDUCCION_UNA_CAPTURA = 0.5

PESOS = {
    # Camacho-Morles et al. (2021): disfrute ρ=+.27, enojo ρ=-.35, frustración ρ≈-.02,
    # aburrimiento ρ=-.25. "enojo" de AffectNet mezcla enojo y frustración: se usa el promedio.
    "felicidad": -REDUCCION_UNA_CAPTURA * _logit_desde_r(0.27),
    "enojo": REDUCCION_UNA_CAPTURA * _logit_desde_r(0.185),
    "tristeza": REDUCCION_UNA_CAPTURA * _logit_desde_r(0.25),
    # von der Embse et al. (2018): ansiedad ante exámenes, relación negativa (valor conservador)
    "miedo": REDUCCION_UNA_CAPTURA * _logit_desde_r(0.20),
    # Glass y Kang (2019): dispositivos en clase, >=5 puntos (media nota) menos: d≈0.33
    "celular": 0.33 * math.pi / math.sqrt(3),
    "audifonos": 0.33 * math.pi / math.sqrt(3),
    # Okano et al. (2019): el sueño explica ~25% de la nota (r≈.5); ojos cerrándose en una
    # captura es un indicio débil de falta de sueño: se usa un cuarto del efecto
    "cansancio": 0.25 * _logit_desde_r(0.5),
    # Supuestos del grupo (sin estudio directo): mirada fuera de la hoja y reincidencia
    "mirada_desviada": 0.30,
    "reincidencia": 0.35,
}
MAX_REINCIDENCIAS = 3
VENTANA_SESION_MIN = 30
CONFIANZA_OBJETO = 0.90      # objeto detectado por VIDEO y verificado por IMAGEN
FACTOR_DISPOSITIVO = 0.55    # atención que queda mientras usa un dispositivo
FACTOR_DESVIO = 0.8
FACTOR_CANSANCIO = 0.7
INCLINACION_ESCRITURA = 20.0  # grados: cabeza hacia la hoja

NOMBRES = {"neutral": "concentración", "felicidad": "felicidad", "tristeza": "tristeza",
           "enojo": "enojo o frustración", "miedo": "ansiedad", "sorpresa": "sorpresa",
           "disgusto": "disgusto"}
FACTORES = {"celular": "uso de celular", "audifonos": "uso de audífonos",
            "cansancio": "cansancio", "mirada_desviada": "mirada fuera de la hoja",
            "reincidencia": "alertas repetidas", "felicidad": "expresión de felicidad",
            "enojo": "expresión de enojo o frustración", "tristeza": "expresión de tristeza",
            "miedo": "expresión de ansiedad"}


@dataclass(frozen=True)
class Evidencia:
    probabilidades: Mapping[str, float]
    emocion: Optional[str]            # emoción concluyente o None
    rostro_visible: bool
    celular: bool
    audifonos: bool
    mirada_desviada: bool
    cansancio: bool
    rasgos: Mapping[str, float]
    alertas_previas: int
    minutos_sesion: Optional[float]

    @property
    def dispositivo(self) -> bool:
        return self.celular or self.audifonos

    @property
    def p_emocion(self) -> float:
        return float(self.probabilidades.get(self.emocion, 0.0)) if self.emocion else 0.0


@dataclass(frozen=True)
class Proyeccion:
    score: int
    atencion: int
    causas: List[Dict[str, Any]]
    consecuencias: List[Dict[str, Any]]
    nivel_riesgo: str
    alerta_examen: str
    narrativa: str
    recomendacion: str
    aportes: Dict[str, float] = field(default_factory=dict)

    def campos(self) -> Dict[str, Any]:
        """Campos con el mismo contrato que ya muestra la página."""
        return {
            "score": self.score, "atencion": self.atencion, "causas": self.causas,
            "consecuencias": self.consecuencias, "nivelRiesgo": self.nivel_riesgo,
            "esRiesgoAlto": self.score >= 50, "alertaExamen": self.alerta_examen,
            "narrativa": self.narrativa,
            "proyeccion": {
                "metodo": "logistica_con_pesos_de_literatura",
                "probabilidad_desaprobar": self.score / 100,
                "probabilidad_base": PROB_BASE,
                "aportes_log_odds": {k: round(v, 3) for k, v in self.aportes.items()},
                "recomendacion": self.recomendacion,
                "calibrada_con_notas_del_curso": False,
            },
        }


# ============================================================
# Historial de la sesión (predicciones ya guardadas)
# ============================================================

def ruta_historial() -> Path:
    configurada = os.environ.get("AULAPREDICT_HISTORIAL_DIR")
    if configurada:
        return Path(configurada)
    return Path(__file__).resolve().parents[3] / "resultados" / "prediccion"


def _es_falsa_alarma(datos: Mapping[str, Any]) -> bool:
    """El docente revisó la alerta y marcó a todos los alumnos revisados como falsa alarma."""
    revisiones = [e.get("revision") for e in datos.get("estudiantes") or [] if isinstance(e, dict)]
    revisadas = [r for r in revisiones if isinstance(r, dict) and r.get("veredicto")]
    return bool(revisadas) and all(r["veredicto"] == "falsa_alarma" for r in revisadas)


def alertas_recientes(carpeta: Path, ahora: datetime,
                      ventana_min: float = VENTANA_SESION_MIN) -> Tuple[int, Optional[float]]:
    """Alertas guardadas en la ventana y minutos desde la más antigua de ellas."""
    if not carpeta.is_dir():
        return 0, None
    minutos: List[float] = []
    for ruta in carpeta.glob("*.json"):
        try:
            datos = json.loads(ruta.read_text(encoding="utf-8"))
            generado = datetime.fromisoformat(datos["generado"])
        except (OSError, ValueError, KeyError, TypeError) as error:
            logger.debug("Historial ignorado %s: %s", ruta.name, error)
            continue
        if _es_falsa_alarma(datos):
            continue
        delta = (ahora - generado).total_seconds() / 60.0
        if 0 <= delta <= ventana_min:
            minutos.append(delta)
    return (len(minutos), max(minutos)) if minutos else (0, None)


# ============================================================
# Riesgo y atención
# ============================================================

def _sigmoide(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def logit_riesgo(e: Evidencia) -> Tuple[float, Dict[str, float]]:
    aportes: Dict[str, float] = {}
    for senal in ("celular", "audifonos", "cansancio", "mirada_desviada"):
        if getattr(e, senal):
            aportes[senal] = PESOS[senal]
    if e.emocion in PESOS:
        aportes[e.emocion] = PESOS[e.emocion] * e.p_emocion
    if e.alertas_previas > 0:
        aportes["reincidencia"] = PESOS["reincidencia"] * min(e.alertas_previas, MAX_REINCIDENCIAS)
    return LOGIT_BASE + sum(aportes.values()), aportes


def atencion_medida(e: Evidencia) -> int:
    mirada = float(e.rasgos.get("gaze_stability", 0.5))
    ojos = float(e.rasgos.get("eye_openness", 0.5))
    if float(e.rasgos.get("head_pitch", 0.0)) > INCLINACION_ESCRITURA and not e.dispositivo:
        mirada = max(mirada, 0.85)  # mirando su hoja: escribiendo
    valor = 0.6 * mirada + 0.4 * ojos
    if e.dispositivo:
        valor *= FACTOR_DISPOSITIVO
    if e.mirada_desviada:
        valor *= FACTOR_DESVIO
    if e.cansancio:
        valor *= FACTOR_CANSANCIO
    return int(round(min(max(valor, 0.0), 1.0) * 100))


# ============================================================
# Explicaciones
# ============================================================

def _pct(valor: float) -> int:
    return int(round(min(max(valor, 0.0), 1.0) * 100))


CAUSA_CELULAR = {
    "miedo": "Ansiedad ante la evaluación: busca respuestas o apoyo en el celular",
    "enojo": "Frustración con una pregunta difícil que lo lleva a consultar el celular",
    "felicidad": "Distracción con mensajes o redes sociales (expresión relajada, no de consulta)",
    "tristeza": "Preocupación o asunto personal atendido por el celular durante la evaluación",
    "neutral": "Consulta deliberada de información en el celular (expresión concentrada)",
}
CAUSA_EMOCION = {
    "miedo": "Ansiedad ante la evaluación",
    "enojo": "Frustración con la dificultad de las preguntas",
    "tristeza": "Desánimo o baja energía durante la evaluación",
}


def causas(e: Evidencia, atencion: int) -> List[Dict[str, Any]]:
    lista: List[Dict[str, Any]] = []
    if e.celular:
        texto = CAUSA_CELULAR.get(e.emocion or "", "Uso del celular durante la evaluación")
        prob = CONFIANZA_OBJETO * (e.p_emocion if e.emocion in CAUSA_CELULAR else 1.0)
        lista.append({"texto": texto, "prob": _pct(prob)})
    elif e.emocion in CAUSA_EMOCION:
        lista.append({"texto": CAUSA_EMOCION[e.emocion], "prob": _pct(e.p_emocion)})
    if e.audifonos:
        lista.append({"texto": "Posible recepción de ayuda o contenido por audio (audífonos)",
                      "prob": _pct(CONFIANZA_OBJETO * 0.95)})
    if e.cansancio:
        lista.append({"texto": "Falta de sueño o cansancio acumulado (ojos cerrándose)",
                      "prob": _pct(1 - float(e.rasgos.get("eye_openness", 0.5)))})
    if e.mirada_desviada and not e.dispositivo:
        lista.append({"texto": "Mirada fuera de su hoja: posible consulta a un compañero o material",
                      "prob": _pct(1 - float(e.rasgos.get("gaze_stability", 0.5)))})
    if not lista:
        lista.append({"texto": "Sin señales de riesgo en esta captura", "prob": max(atencion, 50)})
    # La reincidencia es contexto: va después de lo que se ve en esta captura
    if e.alertas_previas > 0:
        lista.append({"texto": f"Conducta repetida: {e.alertas_previas} alerta(s) previa(s) en "
                               f"los últimos {e.minutos_sesion or 0:.0f} min de la sesión",
                      "prob": min(90, 40 + 12 * e.alertas_previas)})
    if len(lista) < 2:
        lista.append(_causa_contexto(e, atencion))
    return lista[:3]


def _causa_contexto(e: Evidencia, atencion: int) -> Dict[str, Any]:
    if not e.rostro_visible:
        return {"texto": "Rostro no visible de frente: la emoción no se pudo medir", "prob": 100}
    if e.emocion in ("neutral", "felicidad"):
        return {"texto": f"Estado emocional estable (expresión de {NOMBRES[e.emocion]})",
                "prob": _pct(e.p_emocion)}
    if atencion < 60:
        return {"texto": f"Atención medida baja ({atencion}%)", "prob": 100 - atencion}
    return {"texto": f"Postura y mirada compatibles con trabajo en la evaluación ({atencion}% de atención)",
            "prob": atencion}


def consecuencias(e: Evidencia, prob: float, atencion: int) -> List[Dict[str, Any]]:
    repetir = _sigmoide(-1.4 + 0.9 * e.dispositivo + 0.5 * min(e.alertas_previas, MAX_REINCIDENCIAS)
                        + 0.4 * e.mirada_desviada + 0.3 * e.cansancio)
    lista = [
        {"texto": "Desaprobar la evaluación si mantiene este comportamiento", "prob": _pct(prob)},
        {"texto": "Repetir la conducta (nueva alerta) en lo que queda de la sesión", "prob": _pct(repetir)},
    ]
    if e.dispositivo:
        tercera = ("Perder información clave del tema por la distracción con el dispositivo",
                   (100 - atencion) / 100)
    elif e.cansancio:
        tercera = ("Errores por cansancio en las preguntas restantes",
                   1 - float(e.rasgos.get("eye_openness", 0.5)))
    elif e.emocion == "miedo":
        tercera = ("Bloqueo o errores por ansiedad en lo que resta de la evaluación", 0.8 * e.p_emocion)
    elif e.emocion == "enojo":
        tercera = ("Abandonar preguntas difíciles por frustración", 0.7 * e.p_emocion)
    elif e.emocion == "tristeza":
        tercera = ("Rendimiento bajo sostenido si el desánimo continúa", 0.7 * e.p_emocion)
    else:
        tercera = ("Mantener o mejorar su desempeño actual", 1 - prob)
    lista.append({"texto": tercera[0], "prob": _pct(tercera[1])})
    return lista


RECOMENDACION_CELULAR = {
    "miedo": "Acercarse con calma, recordar la regla del celular y ofrecer apoyo: la expresión sugiere ansiedad.",
    "enojo": "Retirar el celular y aclarar dudas del enunciado: la frustración puede venir de una pregunta difícil.",
    "felicidad": "Retirar el celular y registrar la incidencia: la expresión sugiere distracción, no consulta.",
    "tristeza": "Retirar el celular y conversar en privado al terminar: podría estar atendiendo un asunto personal.",
}
RECOMENDACION_EMOCION = {
    "miedo": "Dar un mensaje tranquilizador: la ansiedad baja el rendimiento.",
    "enojo": "Ofrecer aclarar dudas del enunciado.",
    "tristeza": "Acercarse después de la evaluación para preguntar cómo está.",
}


def recomendacion(e: Evidencia) -> str:
    if e.celular:
        texto = RECOMENDACION_CELULAR.get(
            e.emocion or "", "Verificar el celular y registrar la incidencia.")
    elif e.audifonos:
        texto = "Pedir que retire los audífonos y verificar que no reciba ayuda por audio."
    elif e.cansancio:
        texto = "Conversar al terminar sobre su descanso: el cansancio afecta el rendimiento."
    elif e.mirada_desviada:
        texto = "Recordar que mantenga la mirada en su hoja y vigilar a quienes tiene cerca."
    else:
        texto = RECOMENDACION_EMOCION.get(e.emocion or "", "Sin acción: trabaja con normalidad.")
    if e.alertas_previas >= 2:
        texto += " Es reincidente en esta sesión: considerar reubicarlo."
    return texto


def _nivel(score: int) -> Tuple[str, str]:
    if score < 30:
        return "Riesgo de Desempeño: BAJO / ÓPTIMO", "Bajo riesgo de desaprobación ('jalar')"
    if score < 60:
        return "Riesgo de Desempeño: MODERADO / ATENCIÓN", "Riesgo moderado de desaprobación ('jalar')"
    return "Riesgo de Desempeño: CRÍTICO / ALTO", "ALTO RIESGO DE DESAPROBACIÓN ('JALAR')"


def _principales(aportes: Mapping[str, float]) -> List[str]:
    positivos = sorted((v, k) for k, v in aportes.items() if v > 0)
    return [FACTORES[k] for _, k in reversed(positivos)][:3]


def _accion(e: Evidencia) -> str:
    if e.celular:
        return "usa el celular durante la evaluación"
    if e.audifonos:
        return "usa audífonos durante la evaluación"
    if e.cansancio:
        return "muestra signos de cansancio"
    if e.mirada_desviada:
        return "mira fuera de su hoja"
    return "no muestra conductas de riesgo en la captura"


def _frase_emocion(e: Evidencia) -> str:
    if not e.rostro_visible:
        return "No se ve su rostro de frente, así que la emoción no se midió."
    if e.emocion is None:
        return "Expresión facial no concluyente: no se afirma una emoción."
    return f"Su expresión es de {NOMBRES.get(e.emocion, e.emocion)} ({_pct(e.p_emocion)}%)."


def narrativa(e: Evidencia, estudiante_id: int, score: int, atencion: int,
              aportes: Mapping[str, float], texto_recomendacion: str) -> str:
    partes = [f"El Estudiante {estudiante_id} {_accion(e)}.", _frase_emocion(e),
              f"Atención medida: {atencion}%."]
    if e.alertas_previas > 0:
        partes.append(f"Es la {e.alertas_previas + 1}.ª alerta de la sesión en "
                      f"{e.minutos_sesion or 0:.0f} min.")
    principales = _principales(aportes)
    motivo = f" por {', '.join(principales)}" if principales else ""
    partes.append(f"Proyección: {score}% de probabilidad de desaprobar si mantiene este "
                  f"comportamiento{motivo}.")
    partes.append(f"**Recomendación:** {texto_recomendacion}")
    partes.append("(Estimación con pesos de estudios publicados; no calibrada con notas del curso.)")
    return " ".join(partes)


def proyectar(e: Evidencia, estudiante_id: int) -> Proyeccion:
    logit, aportes = logit_riesgo(e)
    prob = _sigmoide(logit)
    score = _pct(prob)
    atencion = atencion_medida(e)
    nivel, encabezado = _nivel(score)
    principales = _principales(aportes)
    detalle = f" Factores: {', '.join(principales)}." if principales else " Sin factores de riesgo visibles."
    texto_recomendacion = recomendacion(e)
    return Proyeccion(
        score=score, atencion=atencion, causas=causas(e, atencion),
        consecuencias=consecuencias(e, prob, atencion), nivel_riesgo=nivel,
        alerta_examen=f"{encabezado}: {score}% de probabilidad estimada.{detalle}",
        narrativa=narrativa(e, estudiante_id, score, atencion, aportes, texto_recomendacion),
        recomendacion=texto_recomendacion, aportes=aportes)
