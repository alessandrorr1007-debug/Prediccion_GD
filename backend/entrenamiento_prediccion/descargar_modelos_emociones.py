"""
Descarga los modelos de emociones entrenados con rostros reales y verifica su SHA-256.

Uso (desde la carpeta que contiene backend/):
    python -m backend.entrenamiento_prediccion.descargar_modelos_emociones

Los pesos no se suben a Git (.gitignore excluye *.onnx): este script los recupera.
"""
import argparse
import hashlib
import logging
import sys
import urllib.request
from pathlib import Path

from .emociones_reales import BACKEND, NOMBRE_CLASIFICADOR, NOMBRE_LANDMARKER

logger = logging.getLogger(__name__)

MODELOS = {
    NOMBRE_CLASIFICADOR: (
        "https://github.com/HSE-asavchenko/face-emotion-recognition/raw/main/"
        "models/affectnet_emotions/onnx/enet_b0_8_best_vgaf.onnx",
        "fa07e841fd06c7a67ee651ea4e6e4a3a2bb5695f47b37a7da50492526f59c898",
    ),
    NOMBRE_LANDMARKER: (
        "https://storage.googleapis.com/mediapipe-models/face_landmarker/"
        "face_landmarker/float16/1/face_landmarker.task",
        "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff",
    ),
}
TIEMPO_MAXIMO_S = 120


def sha256(ruta: Path) -> str:
    resumen = hashlib.sha256()
    with ruta.open("rb") as archivo:
        for bloque in iter(lambda: archivo.read(1 << 20), b""):
            resumen.update(bloque)
    return resumen.hexdigest()


def descargar(nombre: str, destino: Path) -> Path:
    url, esperado = MODELOS[nombre]
    ruta = destino / nombre
    if ruta.is_file() and sha256(ruta) == esperado:
        logger.info("%s ya está y es correcto", nombre)
        return ruta
    temporal = ruta.with_suffix(ruta.suffix + ".parcial")
    logger.info("Descargando %s ...", nombre)
    with urllib.request.urlopen(url, timeout=TIEMPO_MAXIMO_S) as respuesta, temporal.open("wb") as archivo:
        for bloque in iter(lambda: respuesta.read(1 << 20), b""):
            archivo.write(bloque)
    obtenido = sha256(temporal)
    if obtenido != esperado:
        temporal.unlink(missing_ok=True)
        raise ValueError(f"{nombre}: SHA-256 inesperado ({obtenido}); no se guardó")
    temporal.replace(ruta)
    return ruta


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destino", type=Path, default=BACKEND.parent / "modelo_ia")
    args = parser.parse_args()
    args.destino.mkdir(parents=True, exist_ok=True)
    try:
        for nombre in MODELOS:
            descargar(nombre, args.destino)
    except Exception as error:  # noqa: BLE001 - mensaje claro para quien lo ejecuta
        logger.error("No se pudieron preparar los modelos: %s", error)
        return 1
    logger.info("Modelos listos en %s", args.destino)
    return 0


if __name__ == "__main__":
    sys.exit(main())
