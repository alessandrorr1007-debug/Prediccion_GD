"""Pruebas de la proyección conductual basada en evidencia (riesgo, causas, consecuencias)."""
import json
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

from backend.entrenamiento_prediccion import emociones_reales as er
from backend.entrenamiento_prediccion import predictor
from backend.entrenamiento_prediccion import proyeccion_conductual as pc

RASGOS = {
    "eye_openness": 0.85, "eyebrow_slope": 0.0, "mouth_smile": 0.0, "mouth_open": 0.05,
    "head_tilt": 4.0, "head_pitch": 8.0, "gaze_stability": 0.9, "blink_rate": 0.15,
    "facial_tension": 0.2,
}


def probs(**valores):
    resto = (1.0 - sum(valores.values())) / (len(er.EMOCIONES) - len(valores))
    return {e: valores.get(e, resto) for e in er.EMOCIONES}


def evidencia(emo="neutral", p=0.8, **cambios):
    """Evidencia con la emoción emo (probabilidad p); cambios sobrescribe cualquier campo."""
    base = pc.Evidencia(
        probabilidades=probs(**{emo: p}), emocion=emo, rostro_visible=True,
        celular=False, audifonos=False, mirada_desviada=False, cansancio=False,
        rasgos=RASGOS, alertas_previas=0, minutos_sesion=None)
    return replace(base, **cambios)


class RiesgoTests(unittest.TestCase):
    def test_sin_senales_el_riesgo_es_bajo(self):
        resultado = pc.proyectar(evidencia(), 1)
        self.assertLess(resultado.score, 30)
        self.assertIn("BAJO", resultado.nivel_riesgo)

    def test_el_celular_sube_el_riesgo(self):
        sin = pc.proyectar(evidencia(), 1).score
        con = pc.proyectar(evidencia(celular=True), 1).score
        self.assertGreater(con, sin)

    def test_la_emocion_cambia_el_riesgo(self):
        feliz = pc.proyectar(evidencia("felicidad", 0.9, celular=True), 1).score
        enojo = pc.proyectar(evidencia("enojo", 0.9, celular=True), 1).score
        self.assertLess(feliz, enojo)

    def test_la_reincidencia_sube_el_riesgo_y_se_menciona(self):
        primera = pc.proyectar(evidencia(celular=True), 1)
        tercera = pc.proyectar(evidencia(celular=True, alertas_previas=2, minutos_sesion=12.0), 1)
        self.assertGreater(tercera.score, primera.score)
        self.assertIn("3.ª alerta", tercera.narrativa)

    def test_emocion_no_concluyente_no_suma_riesgo_emocional(self):
        _, aportes = pc.logit_riesgo(evidencia("enojo", 0.45, emocion=None))
        self.assertNotIn("enojo", aportes)

    def test_score_y_atencion_en_rango(self):
        for caso in (evidencia(), evidencia("miedo", 0.9, celular=True, cansancio=True,
                                            mirada_desviada=True, alertas_previas=9)):
            resultado = pc.proyectar(caso, 1)
            self.assertTrue(0 <= resultado.score <= 100)
            self.assertTrue(0 <= resultado.atencion <= 100)


class AtencionTests(unittest.TestCase):
    def test_el_celular_baja_la_atencion_medida(self):
        self.assertLess(pc.atencion_medida(evidencia(celular=True)), pc.atencion_medida(evidencia()))

    def test_ojos_cerrandose_bajan_la_atencion(self):
        cansado = evidencia(rasgos=dict(RASGOS, eye_openness=0.2))
        self.assertLess(pc.atencion_medida(cansado), pc.atencion_medida(evidencia()))


class ExplicacionTests(unittest.TestCase):
    def test_celular_con_ansiedad_y_con_risa_explican_distinto(self):
        ansiedad = pc.proyectar(evidencia("miedo", 0.8, celular=True), 1)
        risa = pc.proyectar(evidencia("felicidad", 0.8, celular=True), 1)
        self.assertNotEqual(ansiedad.causas[0]["texto"], risa.causas[0]["texto"])
        self.assertIn("ansiedad", ansiedad.causas[0]["texto"].lower())
        self.assertNotEqual(ansiedad.narrativa, risa.narrativa)
        self.assertNotEqual(ansiedad.recomendacion, risa.recomendacion)

    def test_sin_senales_no_inventa_problemas(self):
        resultado = pc.proyectar(evidencia(), 1)
        self.assertIn("sin señales", resultado.causas[0]["texto"].lower())

    def test_formato_de_causas_y_consecuencias(self):
        resultado = pc.proyectar(evidencia("tristeza", 0.7, audifonos=True, alertas_previas=1), 1)
        self.assertTrue(2 <= len(resultado.causas) <= 3)
        self.assertEqual(len(resultado.consecuencias), 3)
        for item in resultado.causas + resultado.consecuencias:
            self.assertIsInstance(item["texto"], str)
            self.assertIsInstance(item["prob"], int)
            self.assertTrue(0 <= item["prob"] <= 100)

    def test_la_conducta_de_la_captura_va_antes_que_la_reincidencia(self):
        resultado = pc.proyectar(evidencia("miedo", 0.8, celular=True, alertas_previas=6,
                                           minutos_sesion=20.0), 1)
        self.assertIn("celular", resultado.causas[0]["texto"])
        self.assertTrue(any("repetida" in c["texto"] for c in resultado.causas))

    def test_primera_consecuencia_es_desaprobar_con_la_misma_probabilidad(self):
        resultado = pc.proyectar(evidencia(celular=True), 1)
        self.assertIn("desaprobar", resultado.consecuencias[0]["texto"].lower())
        self.assertEqual(resultado.consecuencias[0]["prob"], resultado.score)

    def test_rostro_no_visible_lo_dice(self):
        resultado = pc.proyectar(evidencia(emocion=None, rostro_visible=False, celular=True), 1)
        self.assertIn("no se ve", resultado.narrativa.lower())


class HistorialTests(unittest.TestCase):
    def setUp(self):
        self.carpeta = Path(tempfile.mkdtemp())
        self.ahora = datetime(2026, 12, 4, 16, 30, 0)

    def guardar(self, nombre, minutos_antes, veredicto=None):
        generado = (self.ahora - timedelta(minutes=minutos_antes)).isoformat(timespec="seconds")
        estudiantes = [{"revision": {"veredicto": veredicto}}] if veredicto else [{}]
        datos = {"generado": generado, "estudiantes": estudiantes}
        (self.carpeta / nombre).write_text(json.dumps(datos), encoding="utf-8")

    def test_falsa_alarma_no_cuenta_como_reincidencia(self):
        self.guardar("falsa.json", 5, veredicto="falsa_alarma")
        self.guardar("confirmada.json", 8, veredicto="confirmado")
        self.assertEqual(pc.alertas_recientes(self.carpeta, self.ahora)[0], 1)

    def test_cuenta_solo_las_alertas_de_la_ventana(self):
        self.guardar("a.json", 5)
        self.guardar("b.json", 20)
        self.guardar("vieja.json", 200)
        n, minutos = pc.alertas_recientes(self.carpeta, self.ahora, ventana_min=30)
        self.assertEqual(n, 2)
        self.assertAlmostEqual(minutos, 20.0)

    def test_carpeta_inexistente_o_archivo_roto_no_falla(self):
        self.assertEqual(pc.alertas_recientes(self.carpeta / "no", self.ahora), (0, None))
        (self.carpeta / "roto.json").write_text("{no es json", encoding="utf-8")
        self.assertEqual(pc.alertas_recientes(self.carpeta, self.ahora), (0, None))


class PredictorTests(unittest.TestCase):
    def analisis(self, emocion, p):
        return er.AnalisisRostro(probabilidades=probs(**{emocion: p}), dominante=emocion,
                                 fuente="landmarks", rasgos=None, motivos=())

    def test_predictor_usa_la_proyeccion_con_modelo_real(self):
        caja = {"x": 0.3, "y": 0.2, "w": 0.3, "h": 0.6}
        feliz = predictor.predecir_estudiante_multimodal(
            1, RASGOS, caja, {"accion_celular": 1.0}, analisis_emocion=self.analisis("felicidad", 0.9))
        enojo = predictor.predecir_estudiante_multimodal(
            1, RASGOS, caja, {"accion_celular": 1.0}, analisis_emocion=self.analisis("enojo", 0.9))
        self.assertLess(feliz["score"], enojo["score"])
        self.assertNotEqual(feliz["narrativa"], enojo["narrativa"])
        self.assertIn("proyeccion", feliz)
        self.assertEqual(feliz["esRiesgoAlto"], feliz["score"] >= 50)


if __name__ == "__main__":
    unittest.main()
