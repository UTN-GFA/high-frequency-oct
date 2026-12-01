---
title: Temas abiertos
status: Borrador
date: 2026-11-27
author: Claude (agente revisor)
version: 0.2
---

# Temas abiertos y decisiones

Esta es la lista única de los temas abiertos y de las decisiones de [arquitectura.md](arquitectura.md) y de las cuatro SDS ([espectrometro.md](espectrometro.md), [procesamiento.md](procesamiento.md), [visualizacion.md](visualizacion.md) y [adquisicion.md](adquisicion.md)), revisadas en la fase 3 del [plan de diseño](plan_de_diseno.md#fase-3-revisión-cruzada-1-agente). Un tema que aparece en varias fuentes figura una sola vez, con todas sus fuentes. Los temas que ya estaban resueltos se cerraron en su SDS (marcados `[x]`, con el lugar donde se resolvieron) y no figuran aquí.

- [Decididas el 2026-11-27](#decididas-el-2026-11-27)
- [Verificaciones con hardware en el laboratorio](#verificaciones-con-hardware-en-el-laboratorio)
- [Mejoras futuras](#mejoras-futuras)

**Convenciones.**

- La columna *Antes de* indica el entregable que el tema condiciona: «E1 Esp» es el entregable 1 de Espectrómetro. Los módulos se abrevian Esp, Proc, Vis y Adq; Arq es la arquitectura y App, la Aplicación.
- La columna *Fuente* enlaza la sección donde se origina el tema. Los marcados con *(revisión)* surgieron en esta revisión cruzada.

---

## Decididas el 2026-11-27

El usuario decidió D1 a D8 el 2026-11-27. Cada decisión ya está aplicada en los documentos.

| Id | Decisión | Dónde quedó |
|----|----------|-------------|
| D1 | Se aprueban A3–A5 de Procesamiento: OPD máxima de 6,81 mm, resolución axial como FWHM (10,05 µm) y piso de DC de 2 × FWHM con resta de fondo. La verificación con un espejo queda en H17 | [procesamiento.md](procesamiento.md#registro-de-decisiones), [arquitectura.md](arquitectura.md#temas-abiertos) |
| D2 | Los datos ya medidos no se reprocesan | [arquitectura.md](arquitectura.md#temas-abiertos), [procesamiento.md](procesamiento.md#verificación-del-código-actual) |
| D3 | `"frame_mean"` resta la media por píxel en ventanas consecutivas de 100 líneas, en todos los usos; el resto usa la última ventana completa, o toda la entrada si tiene menos de 100 líneas. V13 deja de depender de `"frame_mean"` | [procesamiento.md](procesamiento.md#a5-rechazo-de-dc), [adquisicion.md](adquisicion.md#a5-cuándo-y-dónde-se-procesa) |
| D4 | Los tiempos y la configuración se guardan siempre | [adquisicion.md](adquisicion.md#registro-de-decisiones) |
| D5 | El fondo de referencia no se persiste; solo se recuerda `capture_blocks` | [arquitectura.md](arquitectura.md#persistencia), [visualizacion.md](visualizacion.md#liveviewconfig) |
| D6 | Con `--sim` la aplicación se conecta sola; con el equipo real, nunca | [espectrometro.md](espectrometro.md#registro-de-decisiones), [arquitectura.md](arquitectura.md#ventana-principal) |
| D7 | El `ltm` mínimo real es 25 µs (40 000 líneas/s), medido en el laboratorio; el manual dice 22. Un valor menor es error V1 de Adquisición, y `within_rate_spec` se quitó. Cierra el tema de `ltm` = 22 µs; el exceso de 31,1 µs por línea sigue en H3 | [espectrometro.md](espectrometro.md#tipos-en-memoria), [arquitectura.md](arquitectura.md#del-espectrómetro), [adquisicion.md](adquisicion.md#manejo-de-errores-y-tolerancia-a-fallos) |
| D8 | La transformada usa una CZT propia en `complex64` desde el entregable 1; `scipy.signal.ZoomFFT` en float64 queda como referencia de las pruebas, con un error relativo ≤ 1·10⁻⁵ | [procesamiento.md](procesamiento.md#a8-costo-y-presupuesto-de-rendimiento), [visualizacion.md](visualizacion.md#registro-de-decisiones) |

## Verificaciones con hardware en el laboratorio

| Id | Tema | Módulo | Fuente | Antes de | Recomendación |
|----|------|--------|--------|----------|---------------|
| H1 | **Benchmark en la PC del laboratorio.** Medir B1 y B3 con `bench_processing.py` y la CZT en `complex64`, la tasa real de la vista a 20, 30 y 60 Hz con `length_opd` = 2048 y 18 000, el presupuesto de dibujo G1 y la contención por el GIL. Con eso se confirman la tasa por defecto (20 Hz), el `line_time` mínimo para procesar en línea (B2) y el procesamiento del `CostModel` | Proc, Vis, Adq | [procesamiento.md](procesamiento.md#temas-abiertos), [visualizacion.md](visualizacion.md#temas-abiertos), [visualizacion.md](visualizacion.md#registro-de-decisiones), [adquisicion.md](adquisicion.md#temas-abiertos) | E1 Proc (benchmark); cierre de E1 Vis (tasa) | Correrlo antes de fijar valores por defecto; se esperan 16–25 ms de mediana, dentro de B1 |
| H2 | **Borde de la integración.** Probar `int = ltm − 2` en el equipo, con el `ltm` mínimo de 25 µs y con valores mayores | Esp | [espectrometro.md](espectrometro.md#registro-de-decisiones) | Cierre de E1 Esp | Hacerlo con `test_hardware.py` en la primera conexión |
| H3 | **Período real de línea y deriva del reloj.** Hay un exceso de unos 0,27 ms por bloque en `measured_time_ms.npy`, ritmos ×2,0 (`acq_10.npz`) y ×0,10 (`acq_1000.npz`), y 31,1 µs por línea en las tomas pedidas a 22 µs, que probablemente se aplicaron a 25 µs (×1,24). A6 de Espectrómetro supone un período exacto de `ltm` | Esp, Adq | [espectrometro.md](espectrometro.md#temas-abiertos), [adquisicion.md](adquisicion.md#temas-abiertos) | Primera medición publicable (E3 Esp) | Corrida larga con `ltm` de 25, 100 y 1000 µs; ajustar la pendiente de `d_j − m_j·L·T` |
| H4 | **Configuración de la placa y del ICD.** Confirmar `L` = 100, `BYTESPERPIXEL` = 2, los *taps* (con 1 *tap* a 85 MHz, el límite es de unas 41 500 líneas/s, apenas por encima de las 40 000 de `ltm` = 25 µs), el terminador serie `
` y que la ranura PCIe trabaje a x4 (164 MB/s está cerca del límite x1) | Esp | [espectrometro.md](espectrometro.md#temas-abiertos), [espectrometro.md](espectrometro.md#interfaces-externas) | Cierre de E1 Esp | Registrarlo en la primera conexión y guardarlo en el manifiesto de cada medición |
| H5 | **Primer bloque tras iniciar el stream o tras `lsc 1`.** Verificar que es válido | Esp | [espectrometro.md](espectrometro.md#temas-abiertos) | Cierre de E1 Esp | Dejar `discard_first_frames = 0` salvo que aparezca un bloque anómalo |
| H6 | **`FRAMEWAIT_MSEC` con *line times* largos.** Con `ltm` > 40 ms, un bloque tarda más de 4 s | Esp | [espectrometro.md](espectrometro.md#temas-abiertos) | E1 Esp | Probar con `ltm` = 65 535 µs y fijar en NI MAX un valor mayor que `3·L·ltm` |
| H7 | **Semántica de `LOST_FRAMES`.** Saber si las pérdidas del grabber cuentan en `FRAME_COUNT` | Esp | [espectrometro.md](espectrometro.md#temas-abiertos) | E2 Esp | Provocar desbordes reales con lecturas lentas y comparar los dos contadores |
| H8 | **Sensor y semántica de `gain` y `offset`.** El manual no nombra el sensor ni documenta el efecto de esos registros, y el simulador no los modela | Esp | [espectrometro.md](espectrometro.md#temas-abiertos) | E2 Esp | Pedir el modelo a Wasatch con el número de serie y medir las cuentas en oscuridad y con luz contra cada registro |
| H9 | **Alineación de los valores de 10 y 11 bit, y fondo de escala.** Es requisito del aviso de saturación (E2 Esp) y de la escala completa del ADC en la vista | Esp, Vis | [espectrometro.md](espectrometro.md#a2-profundidad-de-bit), [visualizacion.md](visualizacion.md#temas-abiertos) | E2 Esp | Saturar el sensor a 12, 11 y 10 bit y registrar el máximo en cuentas |
| H10 | **Verificación de parámetros por consulta.** No está documentado el formato de la respuesta a `gain` sin argumento | Esp | [espectrometro.md](espectrometro.md#registro-de-decisiones) | E2 Esp | Registrar las respuestas de los cuatro comandos con `test_hardware.py` |
| H11 | **Fuente de la calibración píxel→λ.** Las constantes actuales no tienen origen ni fecha | Esp, Proc | [espectrometro.md](espectrometro.md#temas-abiertos), [procesamiento.md](procesamiento.md#interfaces-externas) | Primera medición publicable | Buscar el archivo de calibración en el USB del equipo o pedirlo a Wasatch con el número de serie |
| H12 | **Espectro de la fuente.** No están documentados su FWHM ni su centro (los datos sugieren unos 67 nm, cortado en el extremo azul) | Proc | [procesamiento.md](procesamiento.md#temas-abiertos) | Fijar `source_fwhm_nm`; E2 Proc (`estimate_source_fwhm_nm`) | Medir el espectro con el brazo de muestra tapado y restar un espectro oscuro |
| H13 | **Roll-off de sensibilidad.** Amplitud de un espejo entre 0,1 y 6,8 mm de OPD, para conocer la OPD útil real | Proc | [procesamiento.md](procesamiento.md#temas-abiertos) | E2 Proc (decide M7) | Barrer el espejo con la platina y comparar con la atenuación por interpolación de A3 |
| H14 | **h5py en la PC del laboratorio.** Instalar `h5py>=3.15`, confirmar al menos 200 MB/s de escritura en el disco de datos y medir el tamaño real de un archivo de toma (los 16 kB de A3 son un supuesto) | Adq | [adquisicion.md](adquisicion.md#temas-abiertos), [adquisicion.md](adquisicion.md#registro-de-decisiones) | E1 Adq | Medirlo con `scripts/measure.py --sim` en esa PC |
| H15 | **`CostModel` con hardware.** `apply_s` (0,1 s supuesto), `stream_start_s` (15 ms) y la latencia de 5 ms del criterio de ritmo | Adq | [adquisicion.md](adquisicion.md#temas-abiertos), [adquisicion.md](adquisicion.md#a7-tiempos-y-verificación-de-ritmo) | Cierre de E1 Adq | Ajustarlo con la comparación entre lo estimado y lo real del resumen de las primeras mediciones |
| H16 | **RAM de la PC del laboratorio.** En el peor caso se suman el ring `MEASUREMENT` (0,82 GB con 25 µs, con un tope de 1 GiB), la salida de `read_lines()` (2 GiB) y los buffers de la vista | Esp, Adq | [espectrometro.md](espectrometro.md#a7-dimensionado-del-ring) *(revisión)* | E1 Adq | Con menos de 16 GB, bajar el presupuesto de `read_lines()` a 1 GiB |
| H17 | **Verificación de la física con un espejo.** Medir un espejo a varias OPD conocidas con la platina y comparar con `peak_opd_nm`, para confirmar A3–A5 con el equipo (D1) | Proc | [procesamiento.md](procesamiento.md#temas-abiertos), [arquitectura.md](arquitectura.md#temas-abiertos) | Primera medición publicable | Hacerlo junto con H13, que usa el mismo barrido del espejo |

## Mejoras futuras

| Id | Tema | Módulo | Fuente | Antes de | Recomendación |
|----|------|--------|--------|----------|---------------|
| M1 | **Lecturas de menos de 100 líneas.** Es una limitación conocida, que fija la latencia mínima de la vista (6,6 s con `ltm` = 65 535 µs) | Esp, Vis | [arquitectura.md](arquitectura.md#temas-abiertos), [espectrometro.md](espectrometro.md#temas-abiertos) | Sin fecha | Evaluar primero la altura de la ventana del ICD y el ROI vertical (`set_roi`), antes que otra biblioteca |
| M2 | **Espectro oscuro.** Restarlo separa el pedestal del espectro de la fuente | Proc | [procesamiento.md](procesamiento.md#temas-abiertos) | E2 Proc | Hacerlo junto con H12, porque `estimate_source_fwhm_nm()` lo necesita |
| M3 | **Ventana de Hann.** Baja el sesgo a OPD baja, pero ensancha la PSF de 10,0 a 16,6 µm | Proc | [procesamiento.md](procesamiento.md#temas-abiertos) | E2 Proc | Agregar el campo `window` con `"none"` por defecto |
| M4 | **Pico con interpolación entre bins.** Baja el error RMS de 964 a 13 nm; la traza del pico lo usa sin cambios | Proc, Vis | [procesamiento.md](procesamiento.md#temas-abiertos), [visualizacion.md](visualizacion.md#temas-abiertos) | E2 Proc | Parábola sobre el logaritmo de tres bins; revisar el rótulo de la traza |
| M5 | **Detección de varios picos.** | Proc | [procesamiento.md](procesamiento.md#temas-abiertos) | E3 Proc | `find_peaks` con los N mayores en arreglos `(n_lines, N)` rellenos con `NaN` |
| M6 | **Fase compleja del pico.** Da sensibilidad por debajo del nanómetro | Proc | [procesamiento.md](procesamiento.md#temas-abiertos) | E3 Proc | Agregar `peak_phase_rad` y fijar la referencia en `k_min` |
| M7 | **Interpolación cúbica en el remuestreo.** Recupera 1,6 dB a 4 mm y 2,9 dB a 6,8 mm, al doble de costo | Proc | [procesamiento.md](procesamiento.md#temas-abiertos) | E2 Proc | Decidir con H13 |
| M8 | **Fondo capturado con el brazo destapado.** Detectar franjas en el fondo | Vis | [visualizacion.md](visualizacion.md#temas-abiertos) | E2 Vis | Procesarlo con `"none"` y avisar si tiene un pico claro dentro de la banda |
| M9 | **Mostrar la medición en curso.** Una vista previa de los picos en la pantalla de progreso y en la vista en vivo | Vis, Adq, App | [visualizacion.md](visualizacion.md#temas-abiertos), [adquisicion.md](adquisicion.md#entregables) | E3 Vis, E3 Adq | Que Adquisición emita `ProcessedFrame` de vista previa y que la Aplicación los conecte a la vista, sin que los módulos se conozcan |
| M10 | **Modo continuo de la vista.** Procesar todas las líneas para una traza sin huecos | Vis | [visualizacion.md](visualizacion.md#temas-abiertos) | E3 Vis | Requiere `read_available()` (E2 Esp) y cumplir B2 |
| M11 | **Espectrograma del pico.** | Vis | [visualizacion.md](visualizacion.md#temas-abiertos) | E3 Vis | Solo es útil con un paso de OPD fino frente a la amplitud del movimiento |
| M12 | **Deriva del fondo en barridos largos.** | Adq | [adquisicion.md](adquisicion.md#temas-abiertos) | E2 Adq | Capturar también un fondo al final y guardar la diferencia |
| M13 | **Abrir las tomas con `xr.open_dataset(engine="h5netcdf")`.** | Adq | [adquisicion.md](adquisicion.md#temas-abiertos) | E2 Adq | Evaluarlo solo si `to_xarray()` no alcanza |
| M14 | **Observaciones del ancla en `Frame`** (`d_j`, `m_j`), para que la verificación de ritmo no dependa de `progress` | Esp, Adq | [adquisicion.md](adquisicion.md#temas-abiertos) | Después de H3 | No exponerlas por ahora; revisarlo con el resultado de H3 |
