# Mejora de predicciones de PREDICCIÓN: riesgo, causas, consecuencias y recomendación (2026-12-04)

## Problema

- **Riesgo inventado.** "Riesgo de jalar", atención, causas y consecuencias salían de
  `modelo_sucesos_academicos.pkl`, entrenado con **datos sintéticos**: el "92% de jalar" no tenía base.
- **Textos casi fijos.** Con celular siempre salían las mismas dos causas y las mismas tres
  consecuencias, y la recomendación era siempre "tutoría o acercamiento preventivo".
- **Pantalla que no se actualiza.** En Chrome, el **traductor automático** de la página impedía
  que Streamlit actualizara los textos: la narrativa quedaba pegada en la de otra alerta.
  Desactivar la traducción para `localhost` ("Nunca traducir este sitio").

## Solución: `backend/entrenamiento_prediccion/proyeccion_conductual.py`

Se usa cuando la emoción viene del modelo real (`emociones_reales.py`). Si no, queda el camino histórico.

### Riesgo de desaprobar

Es una regresión logística con pesos tomados de estudios publicados:

`probabilidad = sigmoide(logit(25%) + suma de aportes)`

| Señal en la captura | Aporte (log-odds) | Multiplica las chances | Base |
|---|---|---|---|
| Celular / audífonos | +0.60 | x1.82 | Glass y Kang (2019): dispositivos en clase, al menos 5 puntos (media nota) menos en el examen; d≈0.33 |
| Tristeza (× su probabilidad) | +0.47 | x1.60 | Camacho-Morles et al. (2021): aburrimiento ρ=-.25, usado como desánimo |
| Ansiedad / miedo (×p) | +0.37 | x1.45 | von der Embse et al. (2018): ansiedad ante exámenes, 238 estudios (valor conservador ρ≈-.20) |
| Enojo / frustración (×p) | +0.34 | x1.41 | Camacho-Morles (2021): enojo ρ=-.35, frustración ρ≈-.02 (promedio) |
| Felicidad (×p) | -0.51 | x0.60 | Camacho-Morles (2021): disfrute ρ=+.27 |
| Cansancio (ojos cerrándose) | +0.52 | x1.69 | Okano et al. (2019): el sueño explica cerca del 25% de la nota (r≈.5); se usa un cuarto |
| Mirada fuera de la hoja | +0.30 | x1.35 | Supuesto del grupo |
| Cada alerta previa en la sesión (máx. 3) | +0.35 | x1.42 | Supuesto del grupo (persistencia) |

- **De correlación a peso:** r → d de Cohen → log OR (Chinn, 2000). Como una sola captura mide
  la emoción con ruido, se usa la mitad del efecto publicado.
- **Solo emociones concluyentes:** una emoción "no concluyente" no suma riesgo.
- **Supuestos:** la probabilidad base (25%) y las filas marcadas como "supuesto del grupo" se
  ajustarán cuando haya notas del curso.

### Atención medida

Sale de los rasgos reales de MediaPipe: 60% estabilidad de mirada y 40% apertura de ojos.

- Usar un dispositivo la multiplica por 0.55.
- Mirar fuera de la hoja la multiplica por 0.8.
- El cansancio la multiplica por 0.7.
- Mirar la hoja (cabeza inclinada, sin dispositivo) cuenta como escribiendo.

### Causas, consecuencias y recomendación

Dependen de la **combinación** de señales, por ejemplo:

| Captura | Causa principal | Recomendación |
|---|---|---|
| Celular + ansiedad | Ansiedad ante la evaluación: busca respuestas o apoyo en el celular | Acercarse con calma, recordar la regla y ofrecer apoyo |
| Celular + felicidad | Distracción con mensajes o redes sociales | Retirar el celular y registrar la incidencia |
| Celular + enojo | Frustración con una pregunta difícil | Retirar el celular y aclarar dudas del enunciado |
| Celular + tristeza | Preocupación o asunto personal atendido por el celular | Retirar el celular y conversar en privado al terminar |
| Celular + concentración | Consulta deliberada de información | Verificar el celular y registrar la incidencia |
| Ojos cerrándose | Falta de sueño o cansancio acumulado | Conversar al terminar sobre su descanso |
| Sin señales | Sin señales de riesgo en esta captura | Sin acción |

- **Porcentaje de cada causa:** es la probabilidad de que esté ocurriendo (confianza del
  objeto × probabilidad de la emoción, o la medida del rasgo).
- **Consecuencias:** desaprobar (la misma probabilidad del riesgo), repetir la conducta en la
  sesión, y una tercera según el caso (perder información, errores por cansancio, bloqueo por
  ansiedad, abandonar preguntas, o mantener el desempeño).
- **Reincidencia:** se cuentan las alertas de los últimos 30 minutos ya guardadas en
  `resultados/prediccion`. Las que el docente marcó como falsa alarma no cuentan. Aparece como
  contexto, después de la causa principal.
- **Narrativa:** dice qué hace el alumno, su emoción (o que no es concluyente o no se ve), la
  atención, si es reincidente, la proyección con sus factores y la recomendación. Termina
  aclarando que es una estimación no calibrada con notas del curso.
- **Mismo contrato de salida que lee la página.** Se agrega el campo `proyeccion`, con método,
  aportes y recomendación.

## Resultado con las alertas reales del 2026-12-04 (celular)

| Emoción medida | Riesgo | Causa principal |
|---|---|---|
| Felicidad | 51 (moderado) | Distracción con mensajes o redes sociales |
| Concentración | 63 | Consulta deliberada de información |
| Enojo | 68-70 | Frustración con una pregunta difícil |
| Tristeza | 69 | Preocupación o asunto personal |

Antes: 63 a 91 sin relación clara con la captura, y siempre las mismas causas.

## Pruebas

`tests/test_proyeccion_conductual.py` tiene 18 pruebas: riesgo, atención, explicaciones,
historial y predictor. En total hay 42 pruebas locales y la cobertura del código nuevo es del 91%.
En este repositorio pasan todas las pruebas: las existentes y las nuevas de emociones y predicciones.

## Cómo hacerlo predicción "de verdad" (con IA entrenada)

Con las notas de un parcial se puede reemplazar los pesos por un modelo entrenado:

1. Por cada alumno identificado en *Revisión del docente*, juntar alertas confirmadas,
   emociones y atención por sesión.
2. Relacionarlas con su nota.
3. Entrenar una regresión logística validando por alumno.

Los pesos de esta versión sirven como punto de partida.

## Fuentes

- Glass, A. L., y Kang, M. (2019). Dividing attention in the classroom reduces exam performance. *Educational Psychology*, 39(3).
- Camacho-Morles, J., et al. (2021). Activity achievement emotions and academic performance: A meta-analysis. *Educational Psychology Review*, 33, 1051-1095.
- von der Embse, N., et al. (2018). Test anxiety effects, predictors, and correlates: A 30-year meta-analytic review. *Journal of Affective Disorders*, 227, 483-493.
- Okano, K., et al. (2019). Sleep quality, duration, and consistency are associated with better academic performance in college students. *npj Science of Learning*, 4, 16.
- Chinn, S. (2000). A simple method for converting an odds ratio to effect size for use in meta-analysis. *Statistics in Medicine*, 19, 3127-3131.
