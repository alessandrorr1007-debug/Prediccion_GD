"""Pruebas sin internet del descargador de modelos de emociones (usa URLs file://)."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.entrenamiento_prediccion import descargar_modelos_emociones as dm

CONTENIDO = b"pesos de prueba"
HASH = hashlib.sha256(CONTENIDO).hexdigest()


class DescargaTests(unittest.TestCase):
    def setUp(self):
        self.carpeta = Path(tempfile.mkdtemp())
        self.origen = self.carpeta / "origen.bin"
        self.origen.write_bytes(CONTENIDO)
        self.destino = self.carpeta / "modelo_ia"
        self.destino.mkdir()

    def modelos(self, sha):
        return {"modelo.onnx": (self.origen.as_uri(), sha)}

    def test_sha256_de_un_archivo(self):
        self.assertEqual(dm.sha256(self.origen), HASH)

    def test_descarga_y_verifica(self):
        with patch.dict(dm.MODELOS, self.modelos(HASH), clear=True):
            ruta = dm.descargar("modelo.onnx", self.destino)
        self.assertEqual(ruta.read_bytes(), CONTENIDO)

    def test_hash_incorrecto_no_guarda_nada(self):
        with patch.dict(dm.MODELOS, self.modelos("0" * 64), clear=True):
            with self.assertRaises(ValueError):
                dm.descargar("modelo.onnx", self.destino)
        self.assertEqual(list(self.destino.iterdir()), [])

    def test_no_descarga_de_nuevo_si_ya_es_correcto(self):
        (self.destino / "modelo.onnx").write_bytes(CONTENIDO)
        with patch.dict(dm.MODELOS, {"modelo.onnx": ("file:///no/existe", HASH)}, clear=True):
            ruta = dm.descargar("modelo.onnx", self.destino)
        self.assertEqual(ruta.read_bytes(), CONTENIDO)


if __name__ == "__main__":
    unittest.main()
