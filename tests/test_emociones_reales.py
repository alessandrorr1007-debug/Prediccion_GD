"""Pruebas de la mejora de emociones con modelos entrenados en rostros reales."""
import unittest

import numpy as np

from backend.entrenamiento_prediccion import emociones_reales as er
from backend.entrenamiento_prediccion import predictor

RASGOS_BASE = {
    "eye_openness": 0.8, "eyebrow_slope": 0.0, "mouth_smile": 0.0, "mouth_open": 0.05,
    "head_tilt": 3.0, "head_pitch": 8.0, "gaze_stability": 0.9, "blink_rate": 0.2,
    "facial_tension": 0.2,
}
CAJA = {"x": 0.3, "y": 0.2, "w": 0.3, "h": 0.6}


def p8(**valores):
    """Distribucion de 8 clases: lo no indicado se reparte en partes iguales."""
    resto = (1.0 - sum(valores.values())) / (len(er.CLASES_AFFECTNET) - len(valores))
    return {c: valores.get(c, resto) for c in er.CLASES_AFFECTNET}


def analisis(probabilidades, dominante, fuente="landmarks"):
    return er.AnalisisRostro(probabilidades=probabilidades, dominante=dominante,
                             fuente=fuente, rasgos=None, motivos=())


class ProbabilidadesTests(unittest.TestCase):
    def test_quita_desprecio_y_normaliza_a_siete(self):
        resultado = er.probabilidades_7(p8(desprecio=0.5, felicidad=0.3))
        self.assertEqual(set(resultado), set(er.EMOCIONES))
        self.assertAlmostEqual(sum(resultado.values()), 1.0, places=6)
        self.assertEqual(max(resultado, key=resultado.get), "felicidad")

    def test_distribucion_vacia_devuelve_uniforme(self):
        resultado = er.probabilidades_7({c: 0.0 for c in er.CLASES_AFFECTNET})
        self.assertAlmostEqual(resultado["neutral"], 1 / 7, places=6)


class DecisionTests(unittest.TestCase):
    def test_emocion_clara_es_concluyente(self):
        decision = er.decidir_emocion(p8(neutral=0.8))
        self.assertEqual(decision.clave, "neutral")
        self.assertEqual(decision.motivos, ())

    def test_probabilidad_baja_no_es_concluyente(self):
        decision = er.decidir_emocion(p8(neutral=0.3))
        self.assertIsNone(decision.clave)
        self.assertIn("probabilidad_insuficiente", decision.motivos)

    def test_empate_no_es_concluyente(self):
        decision = er.decidir_emocion(p8(neutral=0.45, enojo=0.43))
        self.assertIsNone(decision.clave)
        self.assertIn("margen_insuficiente", decision.motivos)

    def test_desprecio_dominante_es_ambiguo(self):
        decision = er.decidir_emocion(p8(desprecio=0.9))
        self.assertIsNone(decision.clave)
        self.assertIn("expresion_ambigua", decision.motivos)


class RasgosTests(unittest.TestCase):
    def blendshapes(self, **valores):
        return {nombre: valores.get(nombre, 0.0) for nombre in er.BLENDSHAPES_USADOS}

    def test_devuelve_los_nueve_rasgos_del_modelo(self):
        rasgos = er.rasgos_desde_blendshapes(self.blendshapes(), yaw=0.0, roll=0.0, head_pitch=12.0)
        self.assertEqual(set(rasgos), set(predictor.RASGOS_FACIALES))
        self.assertEqual(rasgos["head_pitch"], 12.0)

    def test_ojos_cerrados_bajan_la_apertura(self):
        rasgos = er.rasgos_desde_blendshapes(
            self.blendshapes(eyeBlinkLeft=0.9, eyeBlinkRight=0.9), yaw=0.0, roll=0.0, head_pitch=8.0)
        self.assertLess(rasgos["eye_openness"], 0.32)

    def test_sonrisa_y_boca_abierta_se_miden(self):
        rasgos = er.rasgos_desde_blendshapes(
            self.blendshapes(mouthSmileLeft=0.8, mouthSmileRight=0.8, jawOpen=0.6),
            yaw=0.0, roll=0.0, head_pitch=8.0)
        self.assertGreater(rasgos["mouth_smile"], 0.5)
        self.assertAlmostEqual(rasgos["mouth_open"], 0.6, places=6)

    def test_giro_de_cabeza_baja_la_estabilidad_de_mirada(self):
        de_frente = er.rasgos_desde_blendshapes(self.blendshapes(), yaw=0.0, roll=0.0, head_pitch=8.0)
        de_lado = er.rasgos_desde_blendshapes(self.blendshapes(), yaw=-30.0, roll=2.0, head_pitch=8.0)
        self.assertEqual(de_lado["head_tilt"], 30.0)
        self.assertLess(de_lado["gaze_stability"], de_frente["gaze_stability"])


@unittest.skipUnless(er.RUTA_CLASIFICADOR.is_file(), "Falta el modelo de emociones")
class ModelosRealesTests(unittest.TestCase):
    def test_clasificador_devuelve_distribucion_de_ocho_clases(self):
        rostro = np.random.default_rng(0).integers(0, 255, (120, 100, 3), dtype=np.uint8)
        resultado = er.clasificar_rostro(rostro)
        self.assertEqual(set(resultado), set(er.CLASES_AFFECTNET))
        self.assertAlmostEqual(sum(resultado.values()), 1.0, places=4)

    def test_sin_rostro_no_inventa_emocion(self):
        resultado = er.analizar_rostro(np.zeros((160, 160, 3), dtype=np.uint8), head_pitch=8.0)
        self.assertEqual(resultado.fuente, "sin_rostro")
        self.assertIsNone(resultado.dominante)
        self.assertAlmostEqual(sum(resultado.probabilidades.values()), 1.0, places=6)

    def test_recorte_de_rostro_conocido_se_clasifica(self):
        rostro = np.random.default_rng(1).integers(0, 255, (90, 90, 3), dtype=np.uint8)
        resultado = er.analizar_rostro(rostro, head_pitch=8.0, es_rostro=True)
        self.assertEqual(resultado.fuente, "recorte")
        self.assertAlmostEqual(sum(resultado.probabilidades.values()), 1.0, places=6)

    def test_diagnostico_informa_los_modelos(self):
        estado = er.diagnostico()
        self.assertIn("clasificador", estado)
        self.assertIn("landmarks", estado)


class PredictorConEmocionRealTests(unittest.TestCase):
    def setUp(self):
        self.neutral = er.probabilidades_7(p8(neutral=0.8))

    def test_el_celular_no_altera_la_emocion_medida(self):
        est = predictor.predecir_estudiante_multimodal(
            1, RASGOS_BASE, CAJA, {"accion_celular": 1.0},
            analisis_emocion=analisis(self.neutral, "neutral"))
        self.assertAlmostEqual(est["emociones"]["neutral"], round(self.neutral["neutral"] * 100, 1))
        self.assertEqual(est["accionDetectada"], "Uso de teléfono móvil frente a cámara")

    def test_emocion_concluyente_usa_el_nombre_del_grupo(self):
        est = predictor.predecir_estudiante_multimodal(
            1, RASGOS_BASE, CAJA, {}, analisis_emocion=analisis(self.neutral, "neutral"))
        self.assertEqual(est["emociones"]["dominante"], "Neutral / Concentración (😐)")
        self.assertTrue(est["emociones"]["confiable"])

    def test_emocion_no_concluyente_lo_dice(self):
        dudosa = er.probabilidades_7(p8(neutral=0.45, enojo=0.43))
        est = predictor.predecir_estudiante_multimodal(
            1, RASGOS_BASE, CAJA, {}, analisis_emocion=analisis(dudosa, None))
        self.assertTrue(est["emociones"]["dominante"].startswith("No concluyente"))
        self.assertFalse(est["emociones"]["confiable"])
        self.assertIn("no concluyente", est["narrativa"])

    def test_rostro_no_visible_lo_dice(self):
        uniforme = er.probabilidades_7({c: 0.0 for c in er.CLASES_AFFECTNET})
        est = predictor.predecir_estudiante_multimodal(
            1, RASGOS_BASE, CAJA, {}, analisis_emocion=analisis(uniforme, None, "sin_rostro"))
        self.assertTrue(est["emociones"]["dominante"].startswith("Rostro no visible"))

    def test_mantiene_el_contrato_de_salida(self):
        anterior = predictor.predecir_estudiante_multimodal(1, RASGOS_BASE, CAJA, {})
        nuevo = predictor.predecir_estudiante_multimodal(
            1, RASGOS_BASE, CAJA, {}, analisis_emocion=analisis(self.neutral, "neutral"))
        self.assertTrue(set(anterior) <= set(nuevo))
        self.assertTrue(set(er.EMOCIONES) | {"dominante"} <= set(nuevo["emociones"]))

    def test_diagnostico_de_captura_incluye_emociones_reales(self):
        self.assertIn("emociones_reales", predictor._diagnostico_predictivo())


if __name__ == "__main__":
    unittest.main()
