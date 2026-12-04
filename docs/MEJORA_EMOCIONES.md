# Mejora de emociones de PREDICCIÓN (2026-12-04)

## Problema

En las 28 alertas guardadas, **los 44 alumnos analizados salieron "sorpresa" (100%)**,
aunque estuvieran serios o neutrales. Había dos causas:

1. `modelo_emociones_facial.pkl` se entrenó con datos **sintéticos** (`dataset_generator.py`):
   números al azar con reglas fijas. Su 99% de exactitud se mide sobre esos mismos números.
   `docs/MODELOS_INFERENCIA.md` del repositorio ya lo describía como "respaldo experimental
   sin calibración en rostros reales".
2. Los 9 rasgos de `_extraer_rasgos_faciales` se calculaban con bordes y contraste de la imagen,
   no con puntos de la cara. Con una webcam casi todo rostro daba "ojos muy abiertos y boca
   abierta" (en promedio, apertura de ojos 0.93, boca abierta 0.74 y tensión 0.94), que es justo
   el patrón que el modelo aprendió como sorpresa.

El modelo facial real del grupo (Fase 8, CMU Face Images) tuvo 36.8% de exactitud en su prueba
(`docs/fase13_auditoria_facial.json`) y no está en el repositorio (`_archivo/` se ignora en Git).

## Solución

Nuevo módulo `backend/entrenamiento_prediccion/emociones_reales.py`:

| Pieza | Modelo | Origen |
|---|---|---|
| Emoción (8 clases) | HSEmotion EfficientNet-B0 `enet_b0_8_best_vgaf.onnx` (16 MB) | Entrenado con AffectNet (rostros reales). Apache 2.0. github.com/HSE-asavchenko/face-emotion-recognition |
| Medición del rostro | MediaPipe Face Landmarker `face_landmarker.task` (3.7 MB) | 478 puntos + 52 blendshapes. Google MediaPipe |

- **Rasgos reales.** Los 9 rasgos se miden con MediaPipe. La apertura de ojos sale de `eyeBlink`,
  la boca abierta de `jawOpen`, la sonrisa de `mouthSmile - mouthFrown` y las cejas de
  `browInnerUp - browDown`. El giro de cabeza sale de la matriz de orientación. `head_pitch`
  sigue siendo el de YOLO pose.
- **Imagen y espejo.** La emoción se clasifica en la imagen y en su espejo, y se promedian las
  dos respuestas.
- **"No concluyente".** Se muestra si la emoción más probable no llega a 40% o si le saca menos
  de 10 puntos a la segunda. Se usa `decidir()` de `modelos_fase7.py`, la misma regla del grupo,
  con un umbral calibrado en 25 rostros reales del aula. "Desprecio" (media sonrisa) se trata
  como expresión ambigua.
- **Rostro de perfil o de espaldas.** Se informa "Rostro no visible de frente" y no se inventa
  una emoción.
- **Acciones separadas de la emoción.** El celular o el cansancio ya no modifican la emoción
  medida. Antes, por ejemplo, el celular le sumaba +32% a "miedo". Las acciones siguen
  entrando al modelo de riesgo.
- **Respaldo.** Si faltan los modelos o las librerías, el predictor vuelve al camino histórico
  sin caerse.
- **Mismo contrato de salida.** Se mantienen las 7 emociones y `dominante`. Se agregan
  `emociones.confiable` y `emociones.fuente`, y `modelos_predictivos.emociones_reales` en el
  diagnóstico.

## Resultado en las 38 imágenes reales de alertas (51 alumnos)

| | Antes | Ahora |
|---|---|---|
| Sorpresa | 44 de 44 (100%) | 0 forzadas |
| Neutral | 0 | 24 |
| Tristeza / Felicidad / Miedo | 0 | 3 / 1 / 1 |
| No concluyente (se dice) | 0 | 10 |
| Rostro de perfil o de espaldas | se inventaba la emoción | 12 (revisados a mano: todos de perfil o de espaldas) |

Tiempo medio por imagen completa: 0.8 s en CPU.

## Archivos

- `backend/entrenamiento_prediccion/emociones_reales.py` (nuevo)
- `backend/entrenamiento_prediccion/descargar_modelos_emociones.py` (nuevo): descarga y verifica
  el SHA-256 de los modelos. Hace falta porque `.gitignore` excluye `*.onnx`.
- `backend/entrenamiento_prediccion/predictor.py`: cambios marcados con `[MEJORA EMOCIONES]`
- `backend/requirements-emociones.txt` (nuevo): `onnxruntime`, `mediapipe`
- `modelo_ia/enet_b0_8_best_vgaf.onnx`, `modelo_ia/face_landmarker.task` (pesos, no se suben: `.gitignore`)
- `tests/test_emociones_reales.py`, `tests/test_descargar_modelos_emociones.py` (24 pruebas, 87% de cobertura)

Pruebas del repositorio con esta rama: **178 pasan** (154 existentes + 24 nuevas). Sin los pesos
descargados pasan 174 y se omiten las 4 que necesitan los modelos: el respaldo no se cae.

## Instalación en otro equipo

```
pip install -r backend/requirements-emociones.txt
python -m backend.entrenamiento_prediccion.descargar_modelos_emociones
```

## Limitaciones pendientes

- El modelo de riesgo (`modelo_sucesos_academicos.pkl`) sigue entrenado con datos sintéticos.
  Ahora recibe emociones reales, pero sus porcentajes de "jalar" no están validados.
- Se analiza una sola imagen por alerta. Promediar varios cuadros requiere cambiar `integracion/`,
  que es de otro grupo.
- Falta medir la exactitud con alumnos del aula: grabar unos segundos de cada uno poniendo
  cada expresión y comparar.
