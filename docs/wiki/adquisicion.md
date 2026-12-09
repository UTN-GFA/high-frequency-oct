---
title: Adquisición
status: Revisado
date: 2026-12-03
author: Claude (agente de diseño)
version: 0.3
---

# Especificación de Diseño de Software: Adquisición

- [Introducción](#introducción)
  - [Propósito](#propósito)
  - [Alcance](#alcance)
  - [Definiciones y Acrónimos](#definiciones-y-acrónimos)
- [Diseño Detallado](#diseño-detallado)
  - [Funciones](#funciones)
  - [Flujo normal](#flujo-normal)
  - [Estructura Interna](#estructura-interna)
    - [Estructura de archivos y carpetas](#estructura-de-archivos-y-carpetas)
    - [Pautas de implementación](#pautas-de-implementación)
  - [Estructuras de Datos](#estructuras-de-datos)
  - [Algoritmos](#algoritmos)
  - [Manejo de Errores y Tolerancia a Fallos](#manejo-de-errores-y-tolerancia-a-fallos)
  - [Gestión de Estado](#gestión-de-estado)
  - [Registro de Decisiones](#registro-de-decisiones)
  - [Temas abiertos](#temas-abiertos)
- [Diseño de Interfaces](#diseño-de-interfaces)
  - [Interfaces Internas](#interfaces-internas)
  - [Interfaces Externas](#interfaces-externas)
  - [Interfaces de Usuario](#interfaces-de-usuario): [Configuración](#configuración), [Aviso de fondo](#aviso-de-fondo), [Progreso](#progreso), [Resumen](#resumen)

---

## Introducción

**Adquisición** (`hfoct.acquisition`) es un módulo que permite configurar, validar y ejecutar mediciones (barridos de *line time* con repeticiones) y guardar, en una carpeta por medición, la señal cruda, los tiempos y la configuración aplicada, y si se piden, la señal transformada y los picos.

Contexto técnico que condiciona el diseño:

- **Lectura.** Con una reserva exclusiva de Espectrómetro. La granularidad es el bloque de `L` = 100 líneas (409 600 B). Un `read_lines()` admite hasta `max_read_lines` = 524 288 líneas (2 GiB), es decir 13,1 s a 25 µs o 52 s a 100 µs ([espectrometro.md A7](espectrometro.md#a7-dimensionado-del-ring)). Para puntos más largos está `read_available()`, que llega en el entregable 2 de Espectrómetro.
- **Tiempos.** El hardware no fecha las líneas: Espectrómetro las reconstruye por índice con el `ltm` nominal ([A6](espectrometro.md#a6-reconstrucción-de-tiempos)). Los datos actuales tienen ritmos que no coinciden con el nominal ([A10](#a10-verificación-del-código-actual)), así que cada toma guarda además observaciones independientes del reloj.
- **Cálculo.** Con la CZT en `complex64` de Procesamiento se esperan 16–25 ms por cada 100 líneas en la portátil del benchmark (27–41 ms medidos con `ZoomFFT`). Procesar mientras se lee solo sería viable con `ltm` ≥ 340–460 µs (criterio B2, [procesamiento.md A8](procesamiento.md#a8-costo-y-presupuesto-de-rendimiento)).
- **Errores de los datos actuales que este diseño hace imposibles:** el eje de tiempo armado con el `line_time` nominal en coma flotante (de 0,4 % a 2,0 % de error), el recorte silencioso de 250 000 µs a 65 535 µs (eje 3,8 veces más largo) y los ritmos sin explicar (`acq_10.npz`, 2,0 veces más lento; `acq_1000.npz`, 9,8 veces más rápido).

### Propósito

Que el usuario defina un barrido de *line time*, vea antes de empezar qué se va a aplicar, cuánto dura y cuánto ocupa, lo ejecute con progreso y cancelación, y lo abra en una notebook con una línea, con los parámetros aplicados y los instantes reales.

### Alcance

- **Depende de:**
  - Espectrómetro: `reserve()`, `SpectrometerReservation`, `SensorSettings`, `SpectrometerInfo`, `Frame` y sus excepciones;
  - Procesamiento: `Processor`, `ProcessingConfig`, `ResolvedConfig`, `BackgroundReference`, `PROCESSING_VERSION` y `ProcessingSession` (`processor`, `background` y `set_background()`).
- **Lo usan:** la Aplicación (pestaña *Medición*, preferencias, `shutdown()`), las notebooks (`load_measurement()`) y los scripts de `scripts/` (`MeasurementRunner`, sin Qt).
- **Modos:** equipo real o simulador, con el mismo código.
- **Fuera de alcance:** el análisis (notebooks), otros equipos, mostrar la medición en curso en la vista en vivo (tema abierto de Visualización) y el formato de los `.npz` actuales, que no se migra.

#### Entregables

| Entregable | Alcance |
|------------|---------|
| 1 | `MeasurementConfig` con lista explícita o frecuencia × líneas por período, reglas de integración y de largo, y repeticiones. Plan validado con avisos y estimaciones de tamaño y duración. `MeasurementRunner` con `read_lines()` (tomas ≤ `max_read_lines`), fondo por combinación de parámetros, procesamiento tras cada toma, política de errores, verificación de ritmo y escritura atómica por toma en HDF5. `AcquisitionSession`, las tres pantallas, presets JSON, `load_measurement()` y `scripts/measure.py` |
| 2 | Tomas largas con `open_stream(MEASUREMENT)` + `read_available()`, escritas por porciones. Procesamiento en línea (`inline`/`auto`, criterio B2) y al final de la medición (`after_measurement`). `reprocess_measurement()`. Repetir solo las tomas fallidas. Fondo también al final, para medir la deriva. Ajuste del `CostModel` con las mediciones anteriores |
| 3 | Escritura en un hilo aparte, solapada con la lectura de la toma siguiente. Vista previa de los picos de la última toma en la pantalla de progreso |

### Definiciones y Acrónimos

Los términos comunes (barrido, punto de barrido, toma, medición, bloque, *line time*) están en el [glosario](arquitectura.md#glosario).

| Término | Definición |
|---------|------------|
| Plan | Expansión validada de un `MeasurementConfig` contra el equipo: tomas en orden, parámetros aplicados, avisos, errores y estimaciones ([A1](#a1-expansión-del-barrido-y-redondeo)) |
| Pedido / aplicado | Valor que surge de la configuración (puede ser `float`) y valor entero que se envía y que devuelve `Frame.settings`. Solo el aplicado sirve para el eje de tiempo |
| Fondo por parámetros | `BackgroundReference` capturado con una de las combinaciones de `SensorSettings` del barrido ([A6](#a6-fondo-por-parámetros)) |
| Observación de ritmo | Par (`perf_counter`, líneas leídas) que se registra en cada llamada a `progress` de `read_lines` ([A7](#a7-tiempos-y-verificación-de-ritmo)) |
| Manifiesto | `measurement.json`: metadatos, plan, estado e índice de tomas |
| Confirmación atómica | Escribir `*.partial` y renombrar al terminar: un archivo con su nombre final está completo ([A8](#a8-escritura-atómica-y-recuperación)) |

## Diseño Detallado

### Funciones

| Título | Descripción | Motivación |
|--------|-------------|------------|
| Definir el barrido | Lista de *line times* o frecuencias × líneas por período, con regla de integración, de largo y repeticiones | Reproducir los barridos de los scripts actuales sin editar código |
| Revisar el plan | Ver por toma los valores pedidos y aplicados, los redondeos, la profundidad de bit, la duración y el tamaño | Validar antes de empezar; nada se recorta en silencio |
| Elegir qué guardar | Señal cruda, picos y transformada (tiempos y configuración siempre) | Equilibrar disco, tiempo y la posibilidad de reprocesar |
| Capturar el fondo | Paso previo con el brazo de muestra tapado, un fondo por combinación de parámetros | Restar el fondo correcto en cada toma |
| Ejecutar | Progreso por toma y total, detener tras la toma o cancelar ya | Mediciones largas sin perder lo medido |
| Recuperarse de errores | Reintentar, saltear o abortar según la política | Barridos desatendidos |
| Usar presets | Guardar, cargar, importar y exportar configuraciones en JSON | Repetir barridos de otros días |
| Abrir en una notebook | `load_measurement(carpeta)` con vistas `xarray` | Análisis con tiempos y parámetros correctos |
| Medir sin interfaz | `MeasurementRunner` desde `scripts/` | Automatizar y probar sin Qt |

### Flujo normal

```mermaid
flowchart TD
    inicio([Inicio]) --> editar["Editar MeasurementConfig o cargar preset"]
    editar --> plan["plan_measurement(): tomas, avisos, errores, estimaciones"]
    plan --> ok{"¿Sin errores?"}
    ok -->|No| editar
    ok -->|Sí| start["start(): copia processor y background"]
    start --> reservar["reserve('acquisition', preemptible=False, lock_settings=True)"]
    reservar --> replan["Replanificar con info y max_read_lines reales, crear carpeta y manifiesto"]
    replan --> fondo{"¿Capturar fondo?"}
    fondo -->|Sí| tapar["Pedir tapar el brazo, un fondo por combinación de parámetros, pedir destapar"]
    fondo -->|No| toma
    tapar --> toma["Toma i: apply_settings, read_lines(n)"]
    toma --> proc["Procesar en bloques si hace falta"]
    proc --> escribir["Escribir t000i.h5.partial, renombrar, actualizar manifiesto"]
    escribir --> mas{"¿Quedan tomas y no se detuvo?"}
    mas -->|Sí| toma
    mas -->|No| fin["Restaurar parámetros, cerrar manifiesto, liberar"]
    fin --> resumen([Resumen])
```

- **Hilos.** Editar y planificar corren en el hilo de la interfaz (el plan es O(tomas) y no toca hardware). Todo lo demás corre en el hilo de medición de `AcquisitionSession`, o en el hilo del script.
- **Se guarda toma por toma.** Al terminar cada toma, su archivo queda confirmado y el manifiesto actualizado. Un corte de luz pierde, como mucho, la toma en curso.
- **Replanificación.** El plan de la interfaz usa `SpectrometerInfo`, incluido `info.max_read_lines`. Con la reserva tomada se repite con los valores reales; si aparece un error, se aborta antes de crear la carpeta.

```mermaid
sequenceDiagram
    participant S as AcquisitionSession (GUI)
    participant W as Hilo de medición
    participant R as MeasurementRunner
    participant E as Espectrómetro (reserva)
    participant D as Disco
    S->>W: start(config, processor, background)
    W->>R: run(...)
    R->>E: reserve(...) (preempta la vista en vivo)
    R->>D: carpeta + measurement.json (status running)
    loop cada toma
        R->>E: apply_settings(settings_i)
        R->>E: read_lines(n_i, cancel, progress, allow_loss)
        E-->>R: Frame (settings aplicados, line_times_s, lost_lines)
        R->>R: verificación de ritmo, spectra/peaks por bloques
        R->>D: t000i.h5.partial → t000i.h5, manifiesto
        R-->>S: takeFinished (señal encolada)
    end
    R->>E: apply_settings(original), release()
    R->>D: manifiesto final (status, finished_at)
    R-->>S: finished(summary)
```

### Estructura Interna

| Capa | Tecnología | Responsabilidad | Clases |
|------|------------|-----------------|--------|
| View | PySide6 `QWidget` | Pestaña *Medición*: configuración, aviso de fondo, progreso y resumen | `MeasurementView`, `ConfigView`, `BackgroundPrompt`, `ProgressView`, `SummaryView` |
| ViewModel | PySide6 `QObject` | Borrador, plan, presets, hilo de medición y traducción de avisos a señales | `AcquisitionSession`, `_MeasurementWorker` |
| Model | Python puro, numpy | Configuración, validación, plan, estimaciones, ejecución, carga | `MeasurementConfig` y tipos del barrido, `MeasurementPlan`, `CostModel`, `MeasurementRunner`, `Measurement` |
| Infraestructura | h5py, sistema de archivos, git | Carpeta, manifiesto, archivos de toma, presets, procedencia | `MeasurementStore` (`Protocol`), `Hdf5Store`, `presets.py`, `provenance.py` |

```mermaid
classDiagram
    direction LR
    MeasurementView --> AcquisitionSession
    AcquisitionSession --> MeasurementRunner : en el hilo de medición
    AcquisitionSession --> SpectrometerSession
    AcquisitionSession --> ProcessingSession
    MeasurementRunner --> ReservationProvider
    MeasurementRunner --> MeasurementStore
    MeasurementRunner ..> MeasurementPlan : plan_measurement
    MeasurementPlan --> MeasurementConfig
    Hdf5Store ..|> MeasurementStore
    Measurement ..> Hdf5Store : lee el formato
    SpectrometerSession ..|> ReservationProvider
    SpectrometerController ..|> ReservationProvider
    <<View>> MeasurementView
    <<ViewModel>> AcquisitionSession
    <<Model>> MeasurementRunner
    <<Model>> MeasurementPlan
    <<Model>> MeasurementConfig
    <<Model>> Measurement
    <<Protocol>> ReservationProvider
    <<Protocol>> MeasurementStore
```

- **`MeasurementRunner` no importa Qt**, como `SpectrometerController`. Bloquea en el hilo que lo llama y avisa con un `MeasurementListener`. `AcquisitionSession` lo envuelve: le da un hilo y convierte los avisos en señales.
- **`ReservationProvider`** es cualquier objeto con `reserve(owner, *, preemptible, lock_settings, timeout_s)`: `SpectrometerSession` o `SpectrometerController`.
- **`MeasurementStore`** separa el formato del runner. Las pruebas usan un `MemoryStore`.

#### Estructura de archivos y carpetas

```text
src/hfoct/acquisition/
├── __init__.py          API pública (Interfaces Internas)
├── errors.py            MeasurementError y derivadas                          (Model)
├── config.py            MeasurementConfig, tipos del barrido, to_dict/from_dict (Model)
├── plan.py              plan_measurement, MeasurementPlan, CostModel           (Model)
├── runner.py            MeasurementRunner, listener, política, ritmo           (Model)
├── loading.py           load_measurement, Measurement, TakeData                (Model)
├── store.py             MeasurementStore, Hdf5Store, confirmación atómica      (Infraestructura)
├── presets.py           Lectura y escritura de presets JSON                    (Infraestructura)
├── preferences.py       AcquisitionPreferences (agregado en F2)                (Model)
├── provenance.py        Versiones, commit de git, equipo                       (Infraestructura)
├── session.py           AcquisitionSession, _MeasurementWorker                 (ViewModel)
└── views.py             MeasurementView y sus pantallas                         (View)
tests/acquisition/
├── test_config.py       Expansión, redondeo, reglas, to_dict/from_dict
├── conftest.py          Simulador con VirtualClock y listener que «tapa el brazo» apagando las franjas
├── test_plan.py         Códigos V1–V19 y estimaciones contra cálculos a mano
├── test_runner.py       SimulatedDriver + VirtualClock: reintentos, pérdidas (OVERWRITE), STALL, COMMAND_ERR, cancelación, fondo por parámetros, restauración
├── test_store.py        .partial, manifiesto atómico, nombres de carpeta, PermissionError simulado
├── test_loading.py      Ida y vuelta: medición simulada → load_measurement → mismos picos; xarray; medición cortada
├── test_session.py      pytest-qt: estados, aviso de fondo, señales, importación diferida (F3c)
└── test_views.py        pytest-qt offscreen: ConfigView, BackgroundPrompt, ProgressView, SummaryView (F3c)
scripts/measure.py       Medición sin interfaz desde un preset
scripts/presets/         Presets de ejemplo (barrido-espejo, barrido-rapido)
notebooks/ejemplo_load_measurement.py   Mide con el simulador y lee con load_measurement()
```

#### Pautas de implementación

- **Pautas comunes de la plantilla**, y además:
- **Nada se recorta ni se ajusta en silencio.** Todo valor pedido que no se puede aplicar tal cual produce un error de plan, y todo redondeo un aviso visible. Se guardan los dos valores.
- **El eje de tiempo sale siempre de `Frame.line_times_s`** y los parámetros de `Frame.settings`, nunca de la configuración ni del nombre de archivo.
- **Aritmética entera para los largos.** `n = ceil(duration_us / ltm)` con `duration_us = round(duration_s · 1e6)` y división entera. En coma flotante, 10 s a 25 µs da 400 100 líneas en lugar de 400 000.
- **h5py solo en `store.py` y `loading.py`.** Cada lectura de una notebook abre, lee y cierra el archivo: no quedan archivos tomados en Windows.
- **El runner nunca lanza después de crear la carpeta** (salvo `KeyboardInterrupt`, que relanza tras cerrar el manifiesto): devuelve un `MeasurementSummary` con el estado. Antes, lanza `MeasurementSetupError`.
- **Registro por medición.** Durante la ejecución se agrega un `FileHandler` al logger `hfoct`, que escribe `measurement.log` en la carpeta de la medición.

### Estructuras de Datos

#### Configuración (`config.py`)

Todos son `dataclass(frozen=True)` con `to_dict()` y `from_dict()`. Las uniones llevan la clave `"kind"`. `__post_init__` valida lo que no depende del equipo (tipos y rangos de la tabla) y lanza `MeasurementConfigError`.

| Campo | Tipo | Defecto | Descripción |
|-------|------|---------|-------------|
| `name` | `str` | `"medicion"` | Nombre corto, de 1 a 60 caracteres. Va al nombre de la carpeta |
| `description`, `operator` | `str` | `""` | Texto libre. `operator` toma el último usado (preferencias) |
| `sweep` | `ExplicitLineTimes \| FrequencyGrid` | — | Ver abajo |
| `line_time_rounding` | `"nearest" \| "down" \| "up"` | `"nearest"` | Redondeo a µs enteros ([A1](#a1-expansión-del-barrido-y-redondeo)) |
| `integration` | regla | `FixedIntegration(1)` | Ver abajo |
| `length` | regla | `FixedLines(400)` | Ver abajo |
| `repetitions` | `int` | 1 | 1 a 1000 |
| `order` | `"consecutive" \| "interleaved"` | `"consecutive"` | Repeticiones seguidas (p₀p₀p₁p₁…) o barrido completo repetido (p₀p₁…p₀p₁…), que permite ver la deriva |
| `gain`, `offset` | `int \| None` | `None` | `None` usa los vigentes al reservar |
| `settle_s` | `float` | 0.0 | Espera tras cambiar parámetros, de 0 a 60 s |
| `save` | `SaveOptions` | — | Ver abajo |
| `processing_timing` | `"after_take" \| "after_measurement" \| "inline" \| "auto"` | `"after_take"` | Cuándo se calcula ([A5](#a5-cuándo-y-dónde-se-procesa)). En el entregable 1, solo `"after_take"` |
| `background` | `BackgroundOptions` | — | Ver abajo |
| `errors` | `ErrorPolicy` | — | Ver abajo |
| `rate_tolerance` | `float` | 0.01 | Desvío relativo de ritmo admitido ([A7](#a7-tiempos-y-verificación-de-ritmo)) |
| `restore_settings` | `bool` | `True` | Al terminar, vuelve a los parámetros previos a la medición |

| Tipo | Campos | Regla |
|------|--------|-------|
| `ExplicitLineTimes` | `line_times_us: tuple[float, ...]` | Cada valor pedido, de 1 a 10 000 elementos |
| `FrequencyGrid` | `frequencies_hz: tuple[float, ...]`, `lines_per_period: tuple[float, ...]` | `ltm` pedido = `1e6 / (f · lpp)`. Orden: frecuencia afuera, `lpp` adentro |
| `FixedIntegration` | `integration_time_us: int` | El mismo `int` en todas las tomas (1 a 32 767) |
| `LineTimeMinus` | `margin_us: int = 2`, `cap_us: int \| None = None` | `int = ltm − margin_us`, con `margin_us ≥ 2`; `cap_us` lo limita con aviso |
| `FractionOfLineTime` | `fraction: float`, `cap_us: int \| None = None` | `int = floor(fraction · ltm)`, con `0 < fraction < 1` |
| `FixedLines` | `n_lines: int` | `n` pedido |
| `FixedDuration` | `duration_s: float` | `n = ceil(duration_us / ltm)` |
| `FixedPeriods` | `periods: float` | Solo con `FrequencyGrid`: `n = ceil(periods · 1e6 / (f · ltm))`, con el `ltm` aplicado |
| `SaveOptions` | `raw = True`, `peaks = True`, `spectra = False`, `spectra_dtype = "float32"`, `compression = "none"`, `gzip_level = 1` | Los tiempos, la configuración y los metadatos se guardan siempre. `compression` puede ser `"none"` o `"gzip"` (con *shuffle*) |
| `BackgroundOptions` | `capture = True`, `lines = 500`, `max_duration_s = 2.0`, `reuse_session = True`, `save_lines = True` | [A6](#a6-fondo-por-parámetros) |
| `ErrorPolicy` | `retries = 2`, `retry_delay_s = 1.0`, `after_retries = "skip"`, `accept_lost_lines = False` | [A4](#a4-ejecución-de-una-toma-y-política-de-errores) |

#### Plan y resultados (`plan.py`, `runner.py`)

| Tipo | Campos principales |
|------|--------------------|
| `PlanContext` | `info: SpectrometerInfo \| None` (sin equipo se supone `L` = 100 y `P` = 2048, y el plan queda `provisional`), `current_settings`, `max_read_lines`, `processor`, `background`, `free_disk_bytes`, `cost: CostModel`, `data_root` (para V16) |
| `SweepPoint` | `index`, `frequency_hz` y `lines_per_period_requested` (`None` en una lista), `line_time_us_requested: float`, `line_time_us` e `integration_time_us` (redondeado y dado por la regla, aun fuera de rango), `settings: SensorSettings \| None` (aplicado; `None` si el punto es inválido, V1 o V4), `lines_per_period` efectivo = `1e6 / (f · ltm)`, `n_lines_requested`, `n_lines`, `background_key: int \| None` |
| `Take` | `index` (orden de ejecución), `point: SweepPoint`, `repetition` |
| `PlanIssue` | `code` (V1…V20, o `"CFG"` para un campo de la configuración fuera de rango), `severity` (`"error"` o `"warning"`), `message` en español, `takes: tuple[int, ...]`, `field: str \| None` (campo de la configuración, para marcar su control). Vive en `errors.py` |
| `Estimate` | `duration_s` y su desglose (`read_s`, `background_s`, `overhead_s`, `processing_s`, `write_s`), `bytes_total`, `bytes_by_kind` (`raw`, `spectra`, `peaks`, `times`, `background`, `overhead`) y `take_duration_s` (por toma, para el tiempo restante) |
| `MeasurementPlan` | `config`, `points`, `takes`, `distinct_settings`, `background_origins` (`"captured"` o `"session"` por clave), `background_lines` (`n_ref` por clave), `resolved` (`ResolvedConfig \| None`), `effective_background_mode`, `issues`, `estimate`, `provisional`, `lines_per_frame`, `n_pixels`, `max_read_lines`; `ok` = sin errores, `errors`, `warnings`, `issue(code)` y `to_dict()` (lo que va al manifiesto) |
| `CostModel` | `apply_s = 0.1`, `stream_start_s = 0.015`, `proc_ms_per_100 = (23.9, 0.00834)` y `proc_p95_ms_per_100 = (42.1, 0.00972)` como `a + b·length_opd`, `write_mb_s = 200`, `gzip_mb_s = 175` y `gzip_ratio_raw = 0.53` ([A3](#a3-estimación-de-duración-y-tamaño)). Los coeficientes de procesamiento se midieron con `ZoomFFT` en float64: sobrestiman el costo con la CZT hasta ajustarlos con el benchmark del laboratorio |
| `MeasurementProgress` | `phase` (`RESERVING`, `BACKGROUND`, `RUNNING`, `FINALIZING`), `take_index`, `n_takes`, `settings`, `lines_read`, `n_lines`, `attempt`, `elapsed_s`, `remaining_s`, `bytes_written`, `folder` |
| `TakeResult` | `index`, `status` (`TakeStatus`: `OK`, `OK_WITH_LOSS`, `PROCESSING_FAILED`, `SKIPPED` y `FAILED`, la toma no guardada por el error que terminó la medición), `attempts`, `error`, `file`, `lost_lines`, `observed_line_time_us`, `rate_ok`, `edge_peak_fraction`, `background_stale`, `duration_s`; `saved` |
| `MeasurementSummary` | `folder` (`None` si se canceló antes de crearla), `status` (`RunStatus`: `COMPLETED`, `STOPPED`, `CANCELLED`, `ABORTED`, `FAILED`; los valores son los `status` del manifiesto), `takes: tuple[TakeResult, ...]`, `started_at`, `finished_at`, `duration_s`, `bytes_written`, `estimate`, `warnings`, `error`, `backgrounds` y `session_background` (el fondo capturado que coincide con los parámetros restaurados, para `set_background()`); `n_ok`, `n_skipped`, `lost_lines_total`, `rate_warnings` |
| `RateCheck` | `observed_line_time_us`, `rate_ok`, `deviation_s`: resultado de `check_rate()` ([A7](#a7-tiempos-y-verificación-de-ritmo)) |

#### Carpeta de medición

Vive en `data_root` (preferencia, por defecto `~/hfoct-datos`, fuera del repositorio). No se sobrescribe: si el nombre existe, se agrega `-2`, `-3`, etc.

```text
<data_root>/2026-11-26_153012_barrido-espejo/   fecha_hora local + slug del nombre ([a-z0-9-], ≤ 40)
├── measurement.json    manifiesto (se reescribe de forma atómica tras cada toma)
├── measurement.log     registro de la medición
├── background.h5       fondos capturados o copiados (si hay)
└── takes/
    ├── t00000.h5       una toma por archivo, confirmada al renombrar
    └── t00001.h5
```

#### `measurement.json`

| Clave | Contenido |
|-------|-----------|
| `format`, `format_version` | `"hfoct.measurement"`, 1 |
| `measurement_id` | UUID4; se repite en cada archivo de toma y de fondo |
| `name`, `description`, `operator` | De la configuración |
| `status` | `running`, `completed`, `stopped`, `cancelled`, `aborted` o `failed` |
| `started_at`, `perf_counter_at_start_s` | Par de relojes leído al empezar ([referencia de tiempo](arquitectura.md#referencia-de-tiempo)). ISO 8601 con zona horaria; `perf_counter` en s |
| `finished_at`, `perf_counter_at_end_s`, `clock_offset_change_s` | Par final y `(finished_at − started_at) − (pc_end − pc_start)`. Si supera 1 s, aviso de salto del reloj |
| `software` | `hfoct_version`, `git_commit`, `git_dirty`, versiones de Python, numpy, scipy, h5py y pylablib, y el sistema operativo |
| `spectrometer` | `camera_id`, `model`, `n_pixels`, `lines_per_frame`, `bits_per_pixel`, `grabber_serial`, `calibration`, `calibration_source`, `calibration_date`, `wavelength_nm` (lista de `n_pixels` valores, nm) y `simulated` (`camera_id == "sim"`) |
| `settings_before` | `SensorSettings` vigentes al reservar, para restaurarlos |
| `processing` | `applied` (si se calculó en la medición), `timing`, `config` (`ProcessingConfig.to_dict()` efectivo, con `background_mode`), `resolved` (`ResolvedConfig.to_dict()`), `processing_version` (`PROCESSING_VERSION`) |
| `backgrounds` | Por fondo: `key`, `origin` (`captured` o `session`), `settings`, `n_lines`, `camera_id`, `captured_at`, `dataset`. Los `counts` van en `background.h5` |
| `config` | `MeasurementConfig.to_dict()`: sirve como preset |
| `plan` | `issues`, `estimate`, `n_takes` |
| `takes` | Por toma: `index`, `point`, `repetition`, `file`, `status`, `line_time_us`, `integration_time_us`, `n_lines`, `lost_lines`, `rate_ok`, `error` |
| `warnings`, `error` | Avisos de la ejecución y error que terminó la medición (`null` si no hubo). Agregados en F2 |
| `summary` | `n_ok`, `n_skipped`, `lost_lines_total`, `rate_warnings`, `bytes_written`, `duration_s` |

#### Archivo de toma (`takes/tNNNNN.h5`)

Atributos de la raíz, todos escalares:

| Atributo | Tipo | Unidad | Descripción |
|----------|------|--------|-------------|
| `format_version`, `measurement_id`, `take_index`, `point_index`, `repetition` | `int`, `str` | — | Identificación |
| `frequency_hz`, `lines_per_period_requested`, `lines_per_period` | `float` | Hz, — | `NaN` si el barrido es una lista |
| `line_time_us_requested` | `float` | µs | Pedido, antes de redondear |
| `line_time_us`, `integration_time_us`, `gain`, `offset` | `int` | µs | **Aplicados**, copiados de `Frame.settings` |
| `bit_depth`, `line_rate_hz` | `int`, `float` | bit, Hz | Derivados de `Frame.settings` |
| `n_lines_requested`, `n_lines`, `lost_lines`, `attempts` | `int` | líneas | `lost_lines` = `Frame.lost_lines` |
| `read_started_s`, `read_finished_s` | `float` | s | `perf_counter` al llamar y al volver de `read_lines`, relativos al inicio |
| `observed_line_time_us`, `rate_ok` | `float`, `bool` | µs | [A7](#a7-tiempos-y-verificación-de-ritmo). `NaN` con menos de 2 observaciones |
| `status`, `processing_status`, `processing_error` | `str` | — | `processing_status`: `none`, `ok` o `failed` |
| `background_key`, `background_stale`, `edge_peak_fraction` | `int`, `bool`, `float` | — | −1 sin fondo. `edge_peak_fraction`: fracción de líneas con `peak_index` 0 o `length_opd − 1` |

| Dataset | Forma y tipo | Unidad | Cuándo |
|---------|--------------|--------|--------|
| `raw` | `(n_lines, n_pixels)` `uint16`, en bloques de `(L, n_pixels)` | cuentas | `save.raw` |
| `line_times_s` | `(n_lines,)` `float64` | s desde `perf_counter_at_start_s` | Siempre |
| `rate_obs_t_s`, `rate_obs_lines` | `(k,)` `float64` e `int64` | s desde el inicio, líneas | Siempre |
| `spectra` | `(n_lines, length_opd)` `float32` o `float64`, en bloques de `(L, length_opd)` | cuentas | `save.spectra` |
| `peak_opd_nm`, `peak_amplitude`, `peak_index` | `(n_lines,)` `float64`, `float64`, `int32` | nm, cuentas, — | `save.peaks` |

El eje OPD no se guarda: `load_measurement()` lo reconstruye de `resolved` (`min_opd_nm + opd_step_nm · arange(length_opd)`), como prevé `ResolvedConfig.to_dict()`.

#### `background.h5`

Un grupo por fondo, `/b00`, `/b01`…, con los atributos de `BackgroundReference` (`n_lines`, `camera_id`, `captured_at`, los cuatro campos de `settings`, `origin`) y los datasets `counts` (`(n_pixels,)` `float64`, cuentas) y, con `save_lines`, `lines` (`(n_lines, n_pixels)` `uint16`), para poder recalcularlo.

#### Presets y preferencias

- **Preset**: `{"format": "hfoct.acquisition.preset", "format_version": 1, "saved_at": "…", "config": MeasurementConfig.to_dict()}`, en `<AppConfigLocation>/presets/acquisition/<nombre>.json`. No incluye `ProcessingConfig`: la medición usa la configuración vigente de Procesamiento, que queda guardada en el manifiesto. Un preset con claves desconocidas o de otra versión lanza `PresetError` y no se carga.
- **`AcquisitionPreferences`**, la sección de este módulo en el JSON de la Aplicación: `data_root`, `operator`, `last_config` y `cost` (`CostModel`). Si es inválida, se descarta con un aviso.

Ejemplo de `config` (el barrido de `frequency_analysis_2.py`):

```json
{"name": "barrido-espejo", "description": "Espejo en parlante", "operator": "",
 "sweep": {"kind": "frequency_grid", "frequencies_hz": [1, 5, 10, 20, 50, 100, 500, 750, 1000, 1250, 1500, 1750, 2000], "lines_per_period": [16]},
 "line_time_rounding": "nearest", "integration": {"kind": "fixed", "integration_time_us": 1},
 "length": {"kind": "lines", "n_lines": 400}, "repetitions": 1, "order": "consecutive",
 "gain": null, "offset": null, "settle_s": 0.0,
 "save": {"raw": true, "peaks": true, "spectra": false, "spectra_dtype": "float32", "compression": "none", "gzip_level": 1},
 "processing_timing": "after_take",
 "background": {"capture": true, "lines": 500, "max_duration_s": 2.0, "reuse_session": true, "save_lines": true},
 "errors": {"retries": 2, "retry_delay_s": 1.0, "after_retries": "skip", "accept_lost_lines": false},
 "rate_tolerance": 0.01, "restore_settings": true}
```

### Algoritmos

#### A1. Expansión del barrido y redondeo

1. **`ltm` pedido** por punto: la lista, o `1e6 / (f · lpp)` para cada par (frecuencia afuera, `lpp` adentro).
2. **Redondeo a µs enteros** según `line_time_rounding`. `"nearest"` usa `floor(x + 0.5)`, con empates hacia el `ltm` mayor. El error queda en ±0,5 µs, contra hasta −1 µs de la truncación actual. Si cambia el valor, aviso V2 con el máximo error relativo.
3. **Rango.** Si el `ltm` aplicado queda fuera de 25–65 535 µs, error V1. El mínimo es el real del equipo, medido en el laboratorio; el manual dice 22. No se recorta.
4. **`int`** según la regla. Se construye `SensorSettings(gain, offset, int, ltm)`. Si lanza `InvalidSettingsError`, sus `violations` se convierten en un error V4 por punto.
5. **Largo**: `n_lines_requested` según la regla, y `n_lines = ceil(n / L) · L`. Si cambia, aviso V5.
6. **Tomas**: los puntos × `repetitions`, según `order`.

**Granularidad: se redondea hacia arriba y no se recorta.** `read_lines()` lee igual `ceil(N/L)` bloques ([espectrometro.md A5](espectrometro.md#a5-lectura-del-ring)) y devuelve las primeras N. Recortar descartaría líneas ya medidas sin ganar tiempo. Así cada toma tiene bloques completos, que coinciden con los *chunks* de HDF5, y `n_lines_requested` queda guardado por si el análisis necesita exactamente N.

Ejemplo, con el barrido de `frequency_analysis_2.py` (16 líneas por período, 400 líneas por toma):

| f (Hz) | `ltm` pedido | Truncado (actual) | Aplicado (`nearest`) | Error | `lpp` efectivo | bit |
|--------|--------------|-------------------|----------------------|-------|----------------|-----|
| 1 a 500 | 62 500 a 125 | igual | igual | 0 % | 16 | 12 |
| 750 | 83,333 | 83 | 83 | −0,40 % | 16,064 | 11 |
| 1000 | 62,5 | 62 | 63 | +0,80 % | 15,873 | 11 |
| 1250 | 50 | igual | igual | 0 % | 16 | 11 |
| 1500 | 41,667 | 41 | 42 | +0,80 % | 15,873 | 11 |
| 1750 | 35,714 | 35 (−2,0 %) | 36 | +0,80 % | 15,873 | 10 |
| 2000 | 31,25 | 31 | 31 | −0,80 % | 16,129 | 10 |

El error en `lpp` no afecta los datos, porque el eje de tiempo usa el `ltm` aplicado. Lo que cambia es la cantidad de líneas por período, que se guarda.

#### A2. Validación

La hace `plan_measurement(config, context)`, que es pura y se prueba sin equipo. Los códigos están en [Manejo de Errores](#manejo-de-errores-y-tolerancia-a-fallos). `start()` solo procede con `plan.ok`.

#### A3. Estimación de duración y tamaño

```text
t_toma  = apply_s·[cambian los parámetros] + settle_s + stream_start_s + read_duration_s(n, L)
          + t_proc(n) + bytes_toma / write_mb_s + [gzip] bytes_raw / gzip_mb_s
t_proc  = (n / 100) · (a + b·length_opd) ms             mediana de procesamiento.md A8; 0 sin procesar
t_fondo = Σ por combinación (apply_s + stream_start_s + read_duration_s(n_ref, L))
total   = t_fondo + Σ t_toma                             no incluye lo que tarde el usuario en tapar el brazo

raw     = n · P · 2 · c          c = 1, o 0,53 con gzip-1 + shuffle
times   = 8·n + 16·ceil(n / L)   line_times_s y observaciones
peaks   = 20·n                   float64 + float64 + int32
spectra = n · length_opd · 4 u 8
fondo   = Σ (8·P + [save_lines] 2·P·n_ref)
otros   = 16 kB por archivo (supuesto, a verificar con h5py) + 50 kB + 0,6 kB por toma de manifiesto
```

- **Implementación (F2).** `settle_s` se suma solo cuando cambian los parámetros, como lo espera el runner. `background_s` incluye el `apply_s` y el `stream_start_s` de cada fondo capturado: el ejemplo de abajo los cuenta en «cambios de parámetros», y el total no cambia. `background.h5` suma 16 kB de archivo. En el manifiesto, NaN se guarda como `null`.
- `read_duration_s` es el de `SensorSettings` ([espectrometro.md](espectrometro.md#tipos-en-memoria)). `stream_start_s` = 15 ms sale del retardo constante de 13,4–14,8 ms que se ajustó a `measured_time_ms.npy` ([A10](#a10-verificación-del-código-actual)). `apply_s` = 0,1 s es un supuesto («decenas de ms» según Espectrómetro). `write_mb_s` = 200 MB/s también es un supuesto. Todos son preferencias ajustables.
- `c` = 0,53 y 175 MB/s salen de comprimir con zlib nivel 1, con los bytes reordenados como el filtro *shuffle* de HDF5, las 800 líneas de `acq_2000hz_25us.npz`.
- Si el espacio libre es menor que `1,1 × bytes_total`, error V15.
- El resumen compara lo estimado con lo real, para ajustar el `CostModel`.

Ejemplo, con el barrido anterior y picos con `length_opd` = 2048: lectura 34,7 s, fondos 14,0 s (5700 líneas), cambios de parámetros 3,0 s, procesamiento 2,1 s y escritura 0,2 s, **≈ 54 s**. Ocupa 21,3 MB de señal cruda y 23,6 MB de fondos (con sus líneas), **≈ 45 MB**. Otro ejemplo: una toma de 10 s a 25 µs son 400 000 líneas y 1,64 GB de señal cruda; su transformada en `float32` ocuparía 3,28 GB, y procesarla, de 108 a 164 s.

#### A4. Ejecución de una toma y política de errores

1. Si `settings_i` difiere de `reservation.settings`, `applied = reservation.apply_settings(settings_i)`. Si `applied ≠ settings_i`, se aborta, porque sería un error del módulo.
2. `settle_s`, con espera interrumpible por `cancel` de a 0,1 s.
3. `frame = reservation.read_lines(n, cancel=cancel, progress=obs, allow_loss=accept_lost_lines)`. `obs` registra las observaciones de ritmo y avisa el progreso, como mucho 10 veces por segundo.
4. Se verifica `frame.settings == applied` y el ritmo ([A7](#a7-tiempos-y-verificación-de-ritmo)).
5. Procesamiento ([A5](#a5-cuándo-y-dónde-se-procesa)) y escritura ([A8](#a8-escritura-atómica-y-recuperación)).

| Excepción | ¿Se reintenta? | Después de `retries` intentos |
|-----------|----------------|-------------------------------|
| `ReadTimeoutError`, `LinesLostError` (si `accept_lost_lines` es falso) | Sí, tras `retry_delay_s` | `after_retries`: saltear (`SKIPPED`) o abortar |
| `CommandRejectedError` en `apply_settings` | Sí | Igual |
| `CommunicationError`, `NotConnectedError`, `ReservationError`, `PreemptedError` | No: el equipo quedó en un estado incierto | Abortar (`ABORTED`) |
| `ReadCancelledError` | — | Cancelar (`CANCELLED`); la toma en curso no se guarda |
| `ProcessingError`, `MemoryError` al procesar | No | Se guarda la cruda y la toma queda `PROCESSING_FAILED`. Sin cruda, la toma se pierde y se aplica `after_retries` |
| `OSError` al escribir | El renombrado, 5 veces cada 0,2 s | Abortar (`FAILED`): sin disco no tiene sentido seguir |
| Ritmo fuera de tolerancia | No es un error | Aviso, y `rate_ok = False` en la toma |

#### A5. Cuándo y dónde se procesa

| `processing_timing` | Dónde | Cuándo sirve | Entregable |
|---------------------|-------|--------------|------------|
| `after_take` | Hilo de medición, después de `read_lines` y antes de la toma siguiente | Siempre: la lectura ya terminó, así que no se pierden líneas con ningún `ltm`. El costo se suma a la duración | 1 |
| `after_measurement` | Hilo de medición, al terminar todas las tomas, releyendo `raw` de disco | Para que las tomas queden más juntas en el tiempo. Requiere `save.raw` | 2 |
| `inline` / `auto` | Durante el stream, por porción de `read_available()` | Solo si se cumple B2: `t_p95(100 líneas) ≤ 0,8 · 100 · ltm`. `auto` lo decide por toma y usa `after_take` en las demás | 2 |

- **Cómo.** Con cualquier `background_mode`, cada línea depende como mucho de su ventana de 100 líneas ([A5 de procesamiento.md](procesamiento.md#a5-rechazo-de-dc)), así que el runner llama a `processor.spectra(lines[a:b])` y `processor.peaks(...)` en porciones de 1000 líneas, alineadas a los bloques, y escribe cada porción en el dataset. Si solo se piden picos, usa `processor.peaks_from_lines(frame.lines)`. La memoria queda en `1000 · length_opd · 8` B (144 MB con 18 000 bins).
- **Sin señal cruda.** Solo con `after_take`, porque la cruda vive en memoria hasta procesarla. Se pide una confirmación explícita (V11), porque sin cruda no se puede reprocesar con otro fondo o con otra banda.
- **Tamaño.** La transformada ocupa `length_opd · b / 4096` veces la cruda: 2,0 con 2048 bins en `float32` y 35 con 18 000 bins en `float64`. Por eso se guarda en `float32` por defecto. Los picos se calculan antes, en `float64`, así que no cambian. Si la transformada supera 4 veces la cruda, aviso V12.
- **Valores por defecto:** cruda y picos sí, transformada no. Los picos ocupan 20 B por línea, y la transformada se recalcula desde la cruda con `load_measurement()`.

#### A6. Fondo por parámetros

El fondo depende del tiempo de integración, la ganancia y el *offset*, y el `ltm` cambia la profundidad de bit ([procesamiento.md](procesamiento.md#backgroundreference-frozen), `matches()`). Un barrido cambia justamente esos parámetros.

**Recomendación (adoptada): un fondo por cada combinación distinta de `SensorSettings` del barrido**, capturado en un único paso previo. Motivos:

- con un fondo desactualizado quedan los faldones de DC, y `argmax` los toma por el pico ([procesamiento.md A5](procesamiento.md#a5-rechazo-de-dc));
- la alineación de los valores de 10 y 11 bit no está verificada ([espectrometro.md A2](espectrometro.md#a2-profundidad-de-bit)), así que ni con `int` fijo se puede suponer el mismo fondo a 12 y a 10 bit;
- cuesta un solo «tapar y destapar», y la captura está acotada a `max_duration_s` por combinación, con un mínimo de un bloque (14 s en total en el ejemplo de A3). Con un solo `ltm` y `int` fijo, se captura una sola vez.

La alternativa descartada, un solo fondo con aviso `background_stale`, queda solo para cuando no se captura.

| `background.capture` | `background_mode` de la sesión | Modo efectivo en la medición | Fondo de cada toma |
|----------------------|--------------------------------|------------------------------|--------------------|
| Sí | cualquiera | `"reference"` | El de su combinación. Con `reuse_session`, si `processing.background.matches(settings)` se copia en lugar de capturarlo |
| No | `"reference"` | `"reference"` | El de la sesión, copiado al iniciar. Las tomas que no coinciden dan el aviso V10 (`background_stale`, W3 de Procesamiento) |
| No | `"frame_mean"` o `"none"` | El de la sesión | — Con `"none"`, aviso V9: los picos pueden caer en el borde |

**Captura**, en el hilo de medición y con la reserva tomada:

1. `listener.ask("Tapa el brazo de muestra y presiona Continuar. Se capturarán K fondos (≈ X s).")`.
2. Para cada combinación: `apply_settings`, luego `read_lines(n_ref)` con `n_ref = max(L, ceil_L(min(lines, ceil(max_duration_s / ltm))))`, y luego `BackgroundReference.from_lines(frame.lines, settings=frame.settings, camera_id=info.camera_id)`.
3. `listener.ask("Destapa el brazo de muestra y presiona Continuar.")`.
4. Por cada combinación se construye `Processor(processor.axis.wavelength_nm, replace(processor.config, background_mode="reference"), fondo)` (≤ 2,2 ms) y se guarda en un caché por clave.

Al terminar, si un fondo capturado coincide con los parámetros restaurados, la sesión lo entrega con `processing.set_background()` en el hilo de la interfaz, como prevé el [estado compartido](arquitectura.md#estado-compartido-de-la-aplicación). Si no coincide ninguno, el fondo de la sesión no se toca.

#### A7. Tiempos y verificación de ritmo

- **Instantes guardados:** `line_times_s = frame.line_times_s − perf_counter_at_start_s`. Son los de Espectrómetro, basados en el índice de línea y el `ltm` aplicado. No se corrigen.
- **Observaciones independientes.** En cada `progress(lines_read)` se registra `(perf_counter(), lines_read)`. Cada instante es una cota superior del fin de su bloque.
- **Ritmo observado.** `r_j = t_j − lines_j · T_nom`. Se toman `r_ini = min(r)` sobre el primer cuarto de las observaciones y `r_fin = min(r)` sobre el último cuarto (la misma idea de mínima latencia que el ancla de A6 de Espectrómetro). Con `Δ` = las líneas entre ambos, `T_obs = T_nom + (r_fin − r_ini) / Δ`.
- **Criterio.** `rate_ok = |r_fin − r_ini| ≤ max(rate_tolerance · Δ · T_nom, 5 ms)`. Los 5 ms cubren la latencia de lectura (supuesto, a calibrar). Con menos de 2 observaciones, `NaN` y sin verificación.
- **Qué detecta.** `acq_10.npz` (×2,0), `acq_1000.npz` (×0,10) y las tomas pedidas a 22 µs, probablemente aplicadas a 25 µs (×1,24), que habrían dado `rate_ok = False`. Las observaciones quedan guardadas para que una notebook pueda estimar el período real.

#### A8. Escritura atómica y recuperación

1. Al empezar: crear la carpeta, `measurement.json` (con `status: running`) y `measurement.log`.
2. Por toma: escribir `takes/tNNNNN.h5.partial` (primero `raw` y `line_times_s`, después la transformada y los picos por porciones, al final los atributos), cerrar y renombrar con `os.replace`. Luego reescribir el manifiesto en `measurement.json.tmp` y renombrarlo.
3. Si el renombrado falla con `PermissionError` (OneDrive, antivirus, una notebook con el archivo abierto), se reintenta 5 veces cada 0,2 s. Si falla el manifiesto, se avisa y se reintenta en la toma siguiente: cada archivo de toma se describe solo.
4. Al terminar, incluso si se canceló o abortó: manifiesto final con `status`, `finished_at` y `summary`.
5. **Recuperación.** `load_measurement()` ignora los `*.partial`. Si el manifiesto dice `running` (la medición se cortó), reconstruye el índice desde `takes/*.h5` y marca `status = "interrupted"`.

#### A9. Comparación de formatos

Medido con `uv run python` sobre `acq_2000hz_25us.npz` (800 × 2048 `uint16`), con numpy 2.4.6 y xarray 2026.9.0. h5py no está instalado, así que sus valores son estimaciones.

| Criterio | npz | HDF5 (h5py) | netCDF vía xarray |
|----------|-----|-------------|-------------------|
| Lectura en una línea | `np.load(p)["frames"]`, sin metadatos | `load_measurement(p)`, o `h5py.File(p)["raw"][:]` | `xr.open_dataset(p)`, con lectura diferida |
| Metadatos | Solo arreglos: JSON dentro de un arreglo de texto | Atributos tipados por archivo, grupo y dataset | Atributos planos. Un `dict` anidado da `TypeError` (verificado): JSON en texto |
| Tamaño | 3 277 060 B (1,000); `savez_compressed`, 0,378 a 54 MB/s | ≈ 1,000 sin compresión; gzip-1 + shuffle ≈ 0,53 a 175 MB/s; gzip-4 + shuffle ≈ 0,34 a 96 MB/s (zlib, estimado) | netCDF3, el único motor instalado (`scipy`): 1,00004, **sin compresión** («unexpected encoding», verificado). `uint16` se lee como `int16` |
| Escritura incremental | Un archivo por toma, con todo en memoria; no se escribe por partes | Datasets de tamaño fijo escritos por porciones; un archivo o grupo por toma | `mode="a"` **reescribe el archivo**: 0,40–0,48 s para agregar 3 MB a 164 MB (verificado) |
| Lectura parcial | No (zip) | Sí, por *chunks* | Sí |
| Python 3.14 en Windows | numpy, ya instalado | **h5py 3.15.0, 3.15.1 y 3.16.0 publican `cp314-win_amd64`** (índice de PyPI, consultado el 2026-11-26). Es una dependencia nueva | netCDF4 1.7.5 o posterior publica `cp314-win_amd64`; h5netcdf es Python puro sobre h5py. Ninguno está instalado |

**Recomendación: HDF5 con h5py**, un archivo por toma más un manifiesto JSON. Es el único formato que escribe la transformada por porciones con memoria acotada (indispensable con 18 000 bins) y que lee por partes tomas de gigabytes. Además, guarda los metadatos tipados y `uint16` nativo. netCDF4 se apoya en HDF5 de todos modos, y netCDF3 reescribe el archivo en cada agregado. `load_measurement().to_xarray()` da la comodidad de xarray sin atar el formato a sus convenciones.

#### A10. Verificación del código actual

| Código actual | Valor verificado | ¿Coincide? | Acción |
|---------------|------------------|------------|--------|
| `test_continous_acquisition.py`: `line_time = int(1e6 / (f · lpp))` | Truncar da hasta −2,0 % (1750 Hz × 16: 35,71 → 35). Al más cercano, ±0,8 % en ese barrido | No | `line_time_rounding = "nearest"`, con aviso V2 y los dos valores guardados |
| Notebooks: `time = np.arange(t, step=line_time)` con el `ltm` nominal `float` | Error de 0,40 % (750 Hz), 0,81 % (1000 y 2000), 1,63 % (1500) y 2,04 % (1750) contra el entero aplicado | No | `line_times_s` desde `Frame`; `load_measurement()` nunca usa el nominal |
| `frequency_analysis.py`: 1 Hz × 4 → 250 000 µs, recortado por el *setter* a 65 535 | `acq_1.npz` midió 52 404 ms para 800 líneas = 800 × 65,535 ms. El eje del análisis quedó 3,81 veces más largo | No | Error V1; nunca se recorta |
| `acq_10.npz`: 25 000 µs | Midió 39 989 ms para 800 líneas: 50,0 ms por línea (×2,00). Sin explicación | No | Verificación de ritmo, `Frame.settings` y observaciones guardadas |
| `acq_1000.npz`: 250 µs | Midió 20,5 ms para 800 líneas: 25,6 µs por línea (×0,10). Probablemente quedó aplicado `ltm` = 25 µs | No | Igual |
| `acq_1000hz_22us.npz` y `acq_500hz_22us.npz` | 24,9 ms para 800 líneas: 31,1 µs por línea. La API recortaba a 25 µs en silencio, así que probablemente se aplicaron 25 µs: ×1,24 | No | Error V1 para `ltm` < 25 µs; el exceso queda en «Período real de línea» |
| Los otros 48 `acq_*.npz` | Medido / nominal entre 0,994 y 1,018 | Sí | — |
| `acquire()`: `nframes = 1 + int(t / (100·ltm))`; los scripts restan 1 µs para compensar | Se leen `ceil(N/L)` bloques | No | Redondeo explícito a `L` (V5) |
| `acquire()` guarda solo `frames` y `acquisition_time` (ms) en `data/<nombre>.npz`; el `ltm` va solo en el nombre (`acq_1.0` y `acq_1` conviven) | — | No | Manifiesto y atributos por toma; el nombre no lleva datos |
| `np.savez` sin comprimir: 3 277 338 B por 800 líneas | 4096 B por línea, como A7 de Espectrómetro (2 B/px), más 538 B | Sí | Mismo cálculo en A3 |
| `test_acquisition_time.py` guarda `set_time_ms.npy` solo del último `ltm` (125 µs) | El arreglo va de 12,5 a 3200 ms: solo vale para 125 µs | No | Todo se guarda por toma |
| `acquisition_time_analysis.ipynb`: tiempo ideal con j bloques, pero `acquire()` espera j + 1 | Ajustando con j + 1 bloques: constante de 13,4–14,8 ms y exceso de 0,265–0,274 ms por bloque (2,7 µs por línea: 10,6 % a 25 µs, 2,2 % a 125 µs), independiente del `ltm` | No | `stream_start_s` = 15 ms. El exceso por bloque contradice los `.npz` (≈ 1,00): tema abierto, a resolver con las observaciones de A7 |
| `integration_time = ltm − 3` y `int = 1` en los scripts | Cumplen `int ≤ ltm − 2` | Sí | `LineTimeMinus(3)` y `FixedIntegration(1)` |
| Los *setters* ajustan `int` o `ltm` en silencio | Espectrómetro valida sin ajustar | No | `SensorSettings` completo por toma con `apply_settings` |

### Manejo de Errores y Tolerancia a Fallos

Códigos del plan (`PlanIssue.code`). Los errores impiden `start()`; los avisos se muestran y se guardan en el manifiesto.

| Código | Situación | Severidad |
|--------|-----------|-----------|
| V1 | `ltm` aplicado fuera de 25–65 535 µs (por ejemplo, 22 µs, o 1 Hz × 4 = 250 000 µs) | Error, con las tomas y el rango posible de `f · lpp` |
| V2 | Redondeo de `ltm` a µs enteros | Aviso, con el máximo error relativo |
| V3 | Sin uso desde el 2026-11-27: un `ltm` menor que 25 µs es error V1 | — |
| V4 | `int` de la regla inválido para algún punto (`InvalidSettingsError.violations`), o mayor que 32 767 sin `cap_us`. Si `cap_us` limita el `int`, el mismo código con severidad de aviso | Error (aviso con `cap_us`) |
| V5 | `n_lines` redondeado a múltiplo de `L` | Aviso |
| V6 | `n_lines > max_read_lines` | Error en el entregable 1 («requiere lectura por stream»). En el 2, pasa a stream |
| V7 | `FixedPeriods` con una lista explícita (en el plan); listas vacías o valores no finitos o ≤ 0 (los rechaza el constructor del barrido con `MeasurementConfigError`, cuyo `PlanIssue` tiene el código V7) | Error |
| V8 | Menos de 2 líneas por período efectivas (submuestreo), o puntos duplicados tras redondear | Aviso |
| V9 | Picos pedidos con modo efectivo `"none"`: los picos pueden ser el faldón de DC | Aviso |
| V10 | Fondo de la sesión que no coincide con los parámetros de algunas tomas (`background_stale`) | Aviso, con las tomas |
| V11 | Sin señal cruda | Aviso en el plan; `run(confirm_no_raw=True)` (o `start()`) exige la confirmación. Sin cruda, ni picos ni transformada: error («no se guardaría ninguna señal») |
| V12 | Transformada mayor que 4 veces la cruda | Aviso, con el factor |
| V13 | `after_measurement` sin cruda, o un `processing_timing` del entregable 2 en el 1 | Error |
| V14 | La profundidad de bit cambia entre tomas (12, 11 y 10 bit) | Aviso: las amplitudes no son directamente comparables |
| V15 | Espacio libre menor que 1,1 veces el estimado | Error. Con menos del doble, aviso |
| V16 | `data_root` dentro de una carpeta sincronizada por OneDrive | Aviso: bloqueos al renombrar y subida de gigabytes |
| V17 | `ResolvedConfig.warnings` (W1, W2), `ProcessingConfigError` al resolver, o picos o transformada pedidos sin `Processor` | Aviso o error, con el texto de Procesamiento |
| V18 | Duración estimada mayor que 1 h | Aviso |
| V19 | Plan provisional, sin equipo conectado | Aviso: se revalida al iniciar |
| V20 | `processing_timing = "inline"` con tomas que no cumplen B2 | Aviso; esas tomas usan `after_take` (entregable 2). No aparece en el entregable 1, donde `"inline"` es error V13 |
| CFG | Un campo de la configuración fuera de su tipo o rango (por ejemplo, `repetitions = 0`), detectado en el constructor. Agregado en F2 | Error (`MeasurementConfigError`) |

| Situación en la ejecución | Comportamiento |
|---------------------------|----------------|
| `reserve()` lanza `SpectrometerBusyError`, `ReservationTimeoutError`, `NotConnectedError` o `CommunicationError` (equipo en `FAULTED`) | `MeasurementSetupError`, sin carpeta. La sesión vuelve a `IDLE` y emite `errorOccurred` |
| El replan con los valores reales tiene errores | `MeasurementSetupError` con los `PlanIssue`, sin carpeta |
| Error en una toma | Según [A4](#a4-ejecución-de-una-toma-y-política-de-errores). La toma fallida queda en el manifiesto con su error |
| Cancelación durante `read_lines` | `ReadCancelledError` en menos de 0,1 s. La toma en curso se descarta; las anteriores quedan |
| Cancelación durante la escritura | Se espera a confirmar la toma: es breve y evita un archivo a medias |
| Cancelación durante el aviso de fondo | Se libera la espera, `CANCELLED`, sin tomas |
| `Ctrl+C` en un script | Como una cancelación: se cierra el manifiesto y se relanza `KeyboardInterrupt` |
| Falla al restaurar los parámetros | Se registra y se avisa. La medición conserva su estado |
| El proceso muere a mitad de una toma | Quedan las tomas confirmadas; `load_measurement()` informa `interrupted` ([A8](#a8-escritura-atómica-y-recuperación)) |
| Salto del reloj del sistema (`clock_offset_change_s` > 1 s) | Aviso en el resumen. Los instantes relativos no cambian, porque usan `perf_counter` |
| Preset inválido o de otra versión | `PresetError` con el motivo; no se carga nada |

Excepciones: `MeasurementError(HfoctError)`, con `MeasurementConfigError(MeasurementError, ValueError)` (que tiene `issues`), `MeasurementSetupError` (también con `issues`, los errores del plan), `StorageError` (además `OSError`), `PresetError` (además `ValueError`) y `MeasurementFormatError` (al cargar: versión desconocida o archivos faltantes). Al envolver se usa `from`.

Comportamientos fijados en F2:

- Si `cancel` ya está activo cuando vuelve `reserve()`, `run()` libera y devuelve un resumen `CANCELLED` con `folder=None`, en lugar de lanzar.
- Si la captura de un fondo agota sus reintentos, la medición termina `ABORTED`: `after_retries = "skip"` no aplica, porque las tomas de esa combinación quedarían sin fondo.
- Si `ask()` del listener lanza, la medición termina `FAILED` con el error. Los demás métodos del listener que lanzan solo se registran.
- El aviso de salto de reloj se da solo con el reloj del sistema; con el `VirtualClock` de las pruebas, el par de relojes se guarda igual, pero no se compara.

### Gestión de Estado

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> STARTING: start()
    STARTING --> WAITING_USER: aviso de fondo
    WAITING_USER --> RUNNING: answer_prompt(True)
    STARTING --> RUNNING: reserva concedida, sin fondo
    RUNNING --> WAITING_USER: aviso de destapar
    RUNNING --> STOPPING: request_stop() o cancel()
    WAITING_USER --> STOPPING: cancel() o answer_prompt(False)
    STARTING --> IDLE: MeasurementSetupError
    STARTING --> IDLE: cancel()
    RUNNING --> FINISHED: fin del plan o aborto
    STOPPING --> FINISHED: toma confirmada o cancelada
    FINISHED --> IDLE: new_measurement() o set_config()
    FINISHED --> STARTING: start()
```

| Estado | Descripción |
|--------|-------------|
| `IDLE` | Se edita la configuración y el plan se actualiza solo. Pantalla *Configuración* |
| `STARTING` | Esperando la reserva (preempción de la vista en vivo) y replanificando |
| `WAITING_USER` | Aviso de fondo pendiente; el hilo de medición espera `answer_prompt()` |
| `RUNNING` | Capturando fondos o midiendo tomas (`progress.phase`). Pantalla *Progreso* |
| `STOPPING` | Terminando la toma en curso (`request_stop`) o cancelándola (`cancel`) |
| `FINISHED` | `summary` disponible. Pantalla *Resumen* |

Reglas de transición:

- `set_config()` y los presets solo funcionan en `IDLE` y `FINISHED`. En los demás estados lanzan `RuntimeError`, y la vista deshabilita los controles.
- `cancel()` funciona en `STARTING`, `WAITING_USER`, `RUNNING` y `STOPPING`, y es idempotente. `request_stop()` solo hace algo en `RUNNING`.
- En `STARTING`, la reserva no se interrumpe: `cancel()` espera a que vuelva `reserve()` (hasta `timeout_s`), libera y vuelve a `IDLE`, sin crear la carpeta.
- Mientras el estado no es `IDLE` ni `FINISHED`, la reserva con `lock_settings` deshabilita el panel del espectrómetro.

### Registro de Decisiones

| Decisión | Motivación |
|----------|------------|
| HDF5 (h5py) con un archivo por toma y un manifiesto JSON | [A9](#a9-comparación-de-formatos). Un archivo por toma limita la pérdida a la toma en curso ante un corte, a diferencia de un HDF5 único, que puede quedar ilegible. Alternativas descartadas: npz (sin escritura por porciones ni lectura parcial) y netCDF3 (sin compresión y reescribe el archivo en cada agregado) |
| `h5py>=3.15` como dependencia nueva | Es la primera versión con *wheels* `cp314-win_amd64`. **Pendiente:** probarla en la PC del laboratorio antes del entregable 1 (H14 de [temas abiertos](temas_abiertos.md)) |
| `n_lines` hacia arriba a múltiplo de `L`, sin recortar | [A1](#a1-expansión-del-barrido-y-redondeo): leer el último bloque cuesta lo mismo y no se descartan datos |
| Redondeo de `ltm` al más cercano por defecto | Divide por dos el error máximo de la truncación actual; el aplicado se guarda |
| Errores de plan en lugar de recortes | Elimina la causa del error ×3,8 de `acq_1.npz` |
| Tiempos y configuración siempre se guardan | Sin ellos los datos no se interpretan bien (fue el origen de los errores actuales), y cuestan menos del 0,4 % de la cruda. La casilla se muestra marcada y deshabilitada. Decidido por el usuario el 2026-11-27 |
| Señal cruda por defecto; quitarla pide confirmación | Permitió reprocesar los datos actuales cuando se encontraron errores de física, y permite reprocesar con otro fondo |
| Transformada en `float32` por defecto | Divide el tamaño por dos con un error relativo de 6·10⁻⁸; los picos se calculan en `float64` |
| `after_take` como único momento del entregable 1 | Con `read_lines()`, procesar después de leer no pierde líneas con ningún `ltm`; el costo se ve en la estimación. B2 solo condiciona el modo en línea, que llega con `read_available()` |
| Un fondo por combinación de parámetros, capturado en un paso previo | [A6](#a6-fondo-por-parámetros). Alternativa descartada: un solo fondo con `background_stale` |
| Verificación de ritmo con observaciones propias | Los datos actuales tienen ritmos ×2,0, ×0,10 y ×1,24 sin explicar. Espectrómetro no expone sus observaciones del ancla |
| El runner devuelve un resumen en lugar de lanzar, una vez creada la carpeta | El llamador siempre sabe qué quedó en disco |
| Presets sin `ProcessingConfig` | Una sola fuente de la configuración de procesamiento (la de la vista en vivo), que queda en cada manifiesto |
| Restaurar los parámetros previos al terminar | La vista en vivo se retoma como estaba |
| Registro propio por medición (`measurement.log`) | Lo deja a criterio de esta SDS la [arquitectura](arquitectura.md#errores-y-registro). Explica después los avisos y reintentos |
| Implementación de F2, con los desvíos detallados en cada sección: `PlanIssue` con `field` y el código `CFG`; V4 como aviso con `cap_us`; V11 como aviso con la confirmación en `run()`; tipos del plan y del resumen ampliados (`TakeStatus.FAILED`, `session_background`, `error`); cancelación previa a la carpeta como resumen con `folder=None`; `clock` en `MeasurementRunner`; posiciones de tomas guardadas en `Measurement`; grilla de `to_xarray()` con el `lpp` pedido; `preferences.py`; sin `MemoryStore`. Decidido en F2 | Lo que la SDS dejaba abierto o no se podía implementar tal cual: el reloj virtual de las pruebas no es `perf_counter`; la vista necesita saber qué campo marcar; con el `lpp` efectivo la grilla sería diagonal; la sesión necesita el fondo que va a `set_background()`; y una toma salteada deja huecos en los índices. Las pruebas usan `Hdf5Store` en una carpeta temporal porque es rápido y prueba el formato real |
| Durante la medición, el logger `hfoct` baja a `INFO` si estaba más alto, y vuelve a su nivel al terminar. Decidido en F2 | Sin eso, `measurement.log` quedaría vacío en un script que no configuró el registro |
| La transformada se procesa en porciones de 1000 líneas, y una cola menor que 100 líneas se suma a la porción anterior. Decidido en F2 | Así `"frame_mean"` ve las mismas ventanas que sobre la toma entera, y la transformada guardada coincide con la que se recalcula en una notebook |
| Importación diferida por PEP 562 para `AcquisitionSession` y `MeasurementView` en `acquisition/__init__.py`. Decidido en F3c | Permite importar `hfoct.acquisition` desde scripts y notebooks sin cargar `PySide6` |
| `AcquisitionSession.finished` se emite siempre al terminar `start()`, incluso con `folder=None` si falla el setup o se cancela antes de crear la carpeta. Decidido en F3c | La vista y el cierre asíncrono de la Aplicación tienen una única señal de término por cada `start()` |
| Referencias débiles a `QObject` en `_SessionListener` / `_MeasurementWorker` y métodos ligados (sin *lambdas* que capturen `self`) en `views.py`. Decidido en F3c | Evita ciclos de referencia que el recolector cíclico de Python podría liberar desde otro hilo en Windows |
| La tabla del plan en `ConfigView` muestra como máximo `MAX_TABLE_ROWS = 2000` filas y usa `ask_user` para confirmaciones. Decidido en F3c | Mantiene fluida la interfaz en barridos enormes y permite responder confirmaciones desde las pruebas sin diálogos modales |

### Temas abiertos

- [ ] **Verificación de ritmo con pocas observaciones.** Visto en F2: con el simulador sobre el reloj del host, `measure.py --sim` marca `rate_ok = False` en tomas de 400 líneas, a 31 y 63 µs (y a veces a 625 µs). El simulador genera cada bloque al leerlo (≈ 4 ms, contra un período de bloque de 3,1 ms), así que las observaciones se atrasan. Además, con 4 observaciones por toma cada cuarto tiene una sola, y una primera observación tardía basta para salir de tolerancia. Con `VirtualClock` el período observado coincide exactamente con el nominal. Revisar en la visita 1 con el equipo real la latencia de 5 ms y la cantidad mínima de observaciones, antes de confiar en el aviso.
- [ ] **Período real de línea.** `measured_time_ms.npy` sugiere 0,27 ms de exceso por bloque (≈ 2,7 µs por línea); los `.npz` no, salvo las tomas pedidas a 22 µs, que probablemente se aplicaron a 25 µs y dan 31,1 µs por línea. Medir con las observaciones de A7 en el equipo real, con `ltm` de 25, 100 y 1000 µs, y llevar el resultado al tema «Período real de línea y deriva» de Espectrómetro. Antes de la primera medición publicable.
- [x] **`ltm` = 22 µs.** Resuelto el 2026-11-27: el mínimo real del equipo es 25 µs, y un valor menor es error V1. El exceso de 31,1 µs por línea contra 25 µs aplicados sigue en «Período real de línea».
- [ ] **h5py en la PC del laboratorio**: instalarlo, confirmar que escribe al menos 200 MB/s en el disco de datos y medir el tamaño real de un archivo de toma (los 16 kB de A3 son un supuesto). Antes del entregable 1.
- [ ] **`CostModel` con hardware**: `apply_s`, la latencia de 5 ms de A7 y el procesamiento con `bench_processing.py` en la PC del laboratorio. Antes del entregable 1.
- [x] **Interfaces a acordar con Espectrómetro.** Resuelto en espectrometro.md: `SpectrometerInfo.max_read_lines` ([Tipos en memoria](espectrometro.md#tipos-en-memoria)); `read_lines(allow_loss=True)` devuelve N líneas reales, con los huecos a la vista en `line_times_s` ([A5](espectrometro.md#a5-lectura-del-ring)), como suponía este diseño; y la firma `load_calibration(path=None) -> Calibration` ([Calibración](espectrometro.md#calibración)).
- [ ] **Observaciones del ancla en `Frame`.** Las observaciones (`d_j`, `m_j`) no salen de Espectrómetro; si `Frame` las incluyera, A7 no necesitaría las de `progress`, que llegan más tarde. Recomendación: no exponerlas por ahora y revisarlo con la medición del período real (M14 de [temas abiertos](temas_abiertos.md)).
- [x] **Interfaz a acordar con Procesamiento.** Resuelto en [procesamiento.md](procesamiento.md#processor-model): `Processor.peaks_from_lines()` da los picos de una toma larga con `"frame_mean"` y memoria acotada ([A5](#a5-cuándo-y-dónde-se-procesa)), y el ejemplo de notebook ya usa `load_measurement()` y `m.processor()`. Con las ventanas de 100 líneas de `"frame_mean"` (decidido el 2026-11-27), también la transformada se escribe por porciones.
- [ ] **Deriva del fondo** en barridos largos: capturarlo también al final (entregable 2) y comparar.
- [ ] **Abrir las tomas con `xr.open_dataset(engine="h5netcdf")`**, siguiendo las convenciones de dimensiones de netCDF4. Evaluar en el entregable 2 si vale la dependencia extra.

## Diseño de Interfaces

### Interfaces Internas

Reexportado en `hfoct/acquisition/__init__.py`: `AcquisitionSession`, `MeasurementView`, `MeasurementConfig`, `ExplicitLineTimes`, `FrequencyGrid`, `FixedIntegration`, `LineTimeMinus`, `FractionOfLineTime`, `FixedLines`, `FixedDuration`, `FixedPeriods`, `SaveOptions`, `BackgroundOptions`, `ErrorPolicy`, `plan_measurement`, `PlanContext`, `MeasurementPlan`, `SweepPoint`, `Take`, `PlanIssue`, `Estimate`, `CostModel`, `MeasurementRunner`, `MeasurementListener`, `ReservationProvider`, `MeasurementProgress`, `TakeResult`, `MeasurementSummary`, `RunStatus`, `load_measurement`, `Measurement`, `TakeData`, `ConsoleListener`, `AutoConfirmListener`, `MeasurementStore`, `load_preset`, `save_preset`, `list_presets`, `AcquisitionPreferences` y las excepciones. F2 suma `Hdf5Store`, `MeasurementPhase`, `TakeStatus`, `RateCheck` y `check_rate`; `AcquisitionSession` y `MeasurementView` llegan en F3c.

Presets (F2): `load_preset(name_or_path, *, directory=None)`, `save_preset(config, name_or_path, *, directory=None) -> Path` (atómico) y `list_presets(directory) -> list[str]`. Un nombre suelto se resuelve en `directory` y se le agrega `.json`.

#### Propiedades de `AcquisitionSession`

| Propiedad | Tipo | Señal | Descripción |
|-----------|------|-------|-------------|
| `state` | `AcquisitionSession.State` | `stateChanged` | [Gestión de Estado](#gestión-de-estado) |
| `config` | `MeasurementConfig` | `configChanged` | Borrador vigente |
| `plan` | `MeasurementPlan` | `planChanged` | Se recalcula ante `configChanged`, `infoChanged`, `settingsChanged`, `processorChanged` y `backgroundChanged` |
| `progress` | `MeasurementProgress \| None` | `progressChanged` | Como mucho 10 veces por segundo |
| `summary` | `MeasurementSummary \| None` | `finished` | Resultado de la última medición |
| `prompt_message` | `str \| None` | `promptRequested` | Aviso pendiente en `WAITING_USER` |
| `presets` | `list[str]` | `presetsChanged` | Nombres de los presets guardados |
| `data_root` | `str` | `dataRootChanged` | Carpeta de datos |
| `error_message` | `str` | `errorOccurred` | Último error, en español |

#### Métodos de `AcquisitionSession`

`AcquisitionSession(spectrometer: SpectrometerSession, processing: ProcessingSession, preferences: AcquisitionPreferences | None = None, presets_dir: Path | None = None, parent: QObject | None = None)`, en el hilo de la interfaz. `presets_dir` es la carpeta de los presets; con `None`, se usa `<AppConfigLocation>/presets/acquisition/`.

| Método | Hilo | Propósito | Errores |
|--------|------|-----------|---------|
| `set_config(config: MeasurementConfig) -> None` | GUI, < 5 ms | Reemplaza el borrador y recalcula el plan | Fuera de `IDLE`/`FINISHED` → `RuntimeError` |
| `start(*, confirm_no_raw: bool = False) -> None` | GUI, no bloquea | Copia `processing.processor` y `processing.background`, y lanza el hilo de medición | `MeasurementConfigError` si el plan tiene errores, o sin señal cruda y sin `confirm_no_raw` (V11); `NotConnectedError`; estado → `RuntimeError` |
| `answer_prompt(ok: bool) -> None` | GUI | Responde el aviso de fondo; `False` cancela | Fuera de `WAITING_USER` → `RuntimeError` |
| `request_stop() -> None` | GUI | Termina después de la toma en curso (`STOPPED`) | — |
| `cancel() -> None` | GUI | Cancela ya (`CANCELLED`) | — |
| `new_measurement() -> None` | GUI | `FINISHED` → `IDLE`, conserva la configuración | — |
| `set_data_root(path: str) -> None` | GUI | Verifica que exista y se pueda escribir | `StorageError` |
| `save_preset(name)`, `load_preset(name)`, `delete_preset(name)`, `import_preset(path)`, `export_preset(path)` | GUI, JSON chico | Presets | `PresetError` |
| `shutdown(timeout_s: float = 10.0) -> None` | GUI, bloquea hasta `timeout_s` | Cancela y espera al hilo de medición. Con una medición en curso, la Aplicación primero llama a `cancel()` y espera `finished`, como fija el [cierre asíncrono](arquitectura.md#ventana-principal); así `shutdown()` no vence mientras se confirma una toma larga | — |

#### Señales de `AcquisitionSession`

| Señal | Argumentos | Descripción |
|-------|------------|-------------|
| `stateChanged` | `State` | Cambio de estado |
| `configChanged`, `planChanged` | `object` | Nuevo borrador, nuevo plan |
| `progressChanged` | `object` (`MeasurementProgress`) | Avance |
| `takeFinished` | `object` (`TakeResult`) | Toma confirmada, salteada o fallida |
| `promptRequested` | `str` | Hay que tapar o destapar el brazo de muestra |
| `warningIssued` | `str` | Aviso durante la ejecución (ritmo, restauración, manifiesto) |
| `finished` | `object` (`MeasurementSummary`) | Terminó, con cualquier `RunStatus` |
| `presetsChanged`, `dataRootChanged` | `list`, `str` | Presets y carpeta |
| `errorOccurred` | `str` | Error en español |

#### `MeasurementRunner` (sin Qt)

| Miembro | Bloquea | Propósito |
|---------|---------|-----------|
| `MeasurementRunner(spectrometer: ReservationProvider, data_root, *, listener: MeasurementListener \| None = None, cost: CostModel \| None = None, store: MeasurementStore \| None = None, clock: Clock \| None = None, reserve_timeout_s: float = 5.0)` | No | `store` es `Hdf5Store` por defecto. `clock` es el reloj de `Frame.line_times_s` (agregado en F2): por defecto, el de `spectrometer.driver` si existe (el `VirtualClock` de las pruebas) o `time.perf_counter`. `SpectrometerSession` debería pasarlo o exponer `driver` |
| `run(config, *, processor: Processor \| None = None, background: BackgroundReference \| None = None, cancel: threading.Event \| None = None, stop: threading.Event \| None = None, confirm_no_raw: bool = False) -> MeasurementSummary` | Toda la medición | [Flujo normal](#flujo-normal). Sin `processor`, no se pueden pedir picos ni transformada (V17). Lanza `MeasurementSetupError` antes de crear la carpeta; después, nunca |

`MeasurementListener` (`Protocol`; todos sus métodos son opcionales y corren en el hilo del runner): `on_phase(phase)`, `on_plan(plan)`, `on_progress(progress)`, `on_take(result)`, `on_warning(message)` y `ask(message) -> bool`, que bloquea hasta la respuesta. En `AcquisitionSession`, `ask()` espera un `threading.Event` que activan `answer_prompt()` y `cancel()`; nunca usa una conexión bloqueante hacia la interfaz. Para scripts hay `ConsoleListener(auto_confirm=False, input_fn=input)` (registra el avance y pregunta con `input()`) y `AutoConfirmListener` (responde que sí). Sin listener, o sin `ask`, el runner continúa. `on_phase` recibe un `MeasurementPhase`.

`MeasurementStore` (`Protocol`): `folder`, `bytes_written`, `create(name, started_at) -> Path`, `log_handler()`, `write_manifest(manifest)`, `write_backgrounds(entries, attrs)` y `open_take(index, *, chunk_lines, compression, gzip_level) -> TakeWriter`, con `write`, `create`, `write_rows`, `set_attrs`, `delete`, `commit` y `discard`. Las pruebas usan `Hdf5Store` en una carpeta temporal en lugar de un `MemoryStore`; `Hdf5Store(data_root, rename_retries=5, rename_delay_s=0.2)`.

`check_rate(times_s, lines, line_time_us, tolerance) -> RateCheck` es la verificación de A7, pública para las notebooks.

```python
from hfoct.spectrometer import SpectrometerController, CobraDriver, DEFAULT_SETTINGS, load_calibration
from hfoct.processing import Processor, ProcessingConfig
from hfoct.acquisition import MeasurementRunner, load_preset, ConsoleListener

controller = SpectrometerController(CobraDriver())
info = controller.connect("img0", DEFAULT_SETTINGS, load_calibration(CALIBRATION_JSON))
processor = Processor(info.wavelength_nm, ProcessingConfig(min_opd_nm=1.2e6, max_opd_nm=3.0e6))
summary = MeasurementRunner(controller, r"D:\hfoct-datos", listener=ConsoleListener()).run(
    load_preset("barrido-espejo.json"), processor=processor)
```

#### `load_measurement()` y `Measurement`

| Miembro | Descripción |
|---------|-------------|
| `load_measurement(path) -> Measurement` | Lee el manifiesto (o reconstruye el índice, A8). Los arreglos se leen al pedirlos |
| `meta: dict`, `status: str`, `wavelength_nm: ndarray`, `n_takes: int` | Manifiesto, estado (incluido `interrupted`) y eje λ |
| `takes: tuple[TakeData, ...]`, `take(i) -> TakeData` | Las tomas **guardadas**; `i` es la posición en `takes` (igual al índice de toma si no se salteó ninguna), y `TakeData.index` es el índice de toma. `TakeData` tiene `path`, `attrs`, `settings` (`SensorSettings`), `n_lines`, y `raw`, `line_times_s`, `spectra`, `peak_opd_nm`, `peak_amplitude`, `peak_index`, `rate_obs_t_s` y `rate_obs_lines` como propiedades de solo lectura (`None` si no se guardaron). `read(name, rows=None)` lee un dataset o algunas de sus filas, y `datasets()` los lista |
| `perf_counter_at_start_s: float` | Para pasar `line_times_s` al reloj del equipo |
| `opd_nm: ndarray \| None` | Reconstruido de `resolved` |
| `background(take: int) -> BackgroundReference \| None` | Fondo de la toma, construido con sus atributos y `counts` |
| `processor(take: int \| None = None) -> Processor` | `Processor(wavelength_nm, ProcessingConfig.from_dict(meta["processing"]["config"]), background(take))`. Sin `take`, sirve si hay un solo fondo o ninguno; si no, `ValueError` |
| `select(**coords) -> list[int]` | Posiciones de las tomas cuyos atributos coinciden, por ejemplo `select(frequency_hz=1000)`. Los `float` se comparan con tolerancia relativa de 1·10⁻⁹, y `NaN` coincide con `NaN` |
| `to_xarray(variables=("raw", "line_times_s", "peak_opd_nm"), *, takes=None, grid=False) -> xarray.Dataset` | Dimensiones `take`, `line`, `pixel` y `opd`. Coordenadas `wavelength_nm`, `opd_nm`, y por toma `take_index`, `point_index`, `repetition`, `line_time_us`, `line_time_us_requested`, `integration_time_us`, `frequency_hz`, `lines_per_period`, `lines_per_period_requested` y `bit_depth`. Variables: `raw`, `line_times_s`, `spectra` y los picos (las observaciones de ritmo tienen otro largo y se leen con `take(i)`). Con `grid=True` reorganiza en `(frequency_hz, lines_per_period_requested, repetition, line, …)` con `set_index(...).unstack()`, o en `(line_time_us_requested, repetition, line, …)` con una lista explícita; con puntos repetidos, `ValueError`. Se usa el `lpp` **pedido**, porque el efectivo cambia con cada punto y daría una grilla diagonal. Si las tomas tienen distinta cantidad de líneas, `ValueError`: usar `take(i)` |

Uso desde una notebook (reemplaza la carga de `frequency_analysis_2.py`):

```python
from hfoct.acquisition import load_measurement
m = load_measurement(r"D:\hfoct-datos\2026-11-26_153012_barrido-espejo")
ds = m.to_xarray(("raw", "line_times_s", "peak_opd_nm"), grid=True)
t = ds.line_times_s          # s, con el ltm aplicado: no hay que armar el eje a mano
for i in range(m.n_takes):   # reproceso, cada toma con su fondo
    p = m.processor(i)
    peaks_i = p.peaks_from_lines(m.take(i).raw)
```

### Interfaces Externas

| Sistema | Relación | Implicación |
|---------|----------|-------------|
| Espectrómetro | `reserve("acquisition", preemptible=False, lock_settings=True)`, `apply_settings`, `read_lines(n, cancel=, progress=, allow_loss=)`, `max_read_lines` (de la reserva y de `info`), `settings`, `info`; `SensorSettings` (validación y `read_duration_s`); `open_stream(MEASUREMENT)` y `read_available()` en el entregable 2 | El entregable 2 de Adquisición depende del 2 de Espectrómetro. Sin reserva, se usa `info.max_read_lines` |
| Procesamiento | Copia `processor` y `background` al iniciar. Usa `spectra(lines, chunk_lines=)`, `peaks`, `peaks_from_lines`, `axis`, `config`, `resolved.to_dict()`, `PROCESSING_VERSION`, `BackgroundReference.from_lines()`, `matches()` y `set_background()` | La memoria queda acotada con cualquier modo de fondo, porque el procesamiento va por porciones ([A5](#a5-cuándo-y-dónde-se-procesa)) |
| Aplicación | Compone `AcquisitionSession(spectrometer, processing, presets_dir=…)`, aloja `MeasurementView` y persiste `AcquisitionPreferences`. Al cerrar, pide confirmación, llama a `cancel()`, espera `finished` y luego llama a `shutdown()` | Pasa `presets_dir`, por defecto `<AppConfigLocation>/presets/acquisition/` |
| Visualización | No la conoce; se coordina por la reserva | La vista se pausa al iniciar y se retoma al liberar |
| h5py ≥ 3.15 y git | Formato de datos; commit en `provenance.py` (`git rev-parse HEAD` y `git status --porcelain` en la carpeta del paquete) | Agregar h5py a `pyproject.toml`. Sin git, `git_commit = null` con un aviso |
| Notebooks y scripts | `load_measurement()`, `MeasurementRunner`, `scripts/measure.py [--preset] P [--sim] [--camera img0] [--calibration C] [--processing J] [--data-root D] [--yes]` (un nombre suelto se busca en `scripts/presets/`; con `--sim`, el aviso de fondo apaga las franjas del simulador) | Reemplazan `test_*.py` y la carga por nombre de archivo |

### Interfaces de Usuario

La pestaña *Medición* de la [ventana principal](arquitectura.md#ventana-principal) tiene tres pantallas en un `QStackedWidget`, que se eligen según `state`.

#### Configuración

```text
┌ Medición ─────────────────────────────────────────────────────────────────┐
│ Preset [barrido-espejo ▾] [Guardar] [Guardar como…] [Borrar] [Importar…]   │
│ Nombre [barrido-espejo   ]  Operador [      ]  Descripción [Espejo en ...] │
│ ┌ Line time ──────────────────────┐ ┌ Por punto ───────────────────────┐   │
│ │ (•) Frecuencias × líneas/período│ │ Integración [Fija ▾]  [1] µs     │   │
│ │   f (Hz) [1, 5, 10, …, 2000   ] │ │ Largo       [Líneas ▾] [400]     │   │
│ │   líneas/período [16          ] │ │ Repeticiones [1] [Seguidas ▾]    │   │
│ │ ( ) Lista (µs) [              ] │ │ Ganancia/offset: los del panel   │   │
│ │ Redondeo [Al más cercano ▾]     │ │ Espera tras cambiar [0] s        │   │
│ └─────────────────────────────────┘ └──────────────────────────────────┘   │
│ ┌ Guardar ────────────────────────┐ ┌ Procesamiento y fondo ───────────┐   │
│ │ [x] Señal cruda   [x] Picos     │ │ Banda 1,20–3,00 mm · 2048 bins   │   │
│ │ [ ] Transformada [float32 ▾]    │ │ [x] Capturar fondo (13 combin.)  │   │
│ │ [■] Tiempos  [■] Configuración  │ │ Errores: reintentar [2] y [saltear▾]│
│ │ Compresión [Ninguna ▾]          │ │ [ ] Aceptar líneas perdidas      │   │
│ │ Carpeta [D:\hfoct-datos ] [...] │ │                                  │   │
│ └─────────────────────────────────┘ └──────────────────────────────────┘   │
│ 13 tomas · lectura 34,7 s · total ≈ 54 s · ≈ 45 MB (libres: 210 GB)        │
│  #  f (Hz)  ltm pedido → aplicado  int  bit  líneas  duración  fondo       │
│  7   750      83,33 →   83 µs       1   11    400    0,03 s    b07         │
│ (!) V2: 5 line times redondeados (máx. 0,80 %) · V14: 12, 11 y 10 bit      │
│                                                      [ Iniciar medición ]  │
└───────────────────────────────────────────────────────────────────────────┘
```

| Control | Acción |
|---------|--------|
| Campos de barrido, regla, largo y guardado | Arman un `MeasurementConfig` y llaman a `set_config()`. Los campos inválidos se marcan con `MeasurementConfigError.issues` |
| Tabla del plan | `plan.takes`: pedido y aplicado, `int`, `bit_depth`, líneas (con el redondeo), duración y fondo. Las filas con avisos se resaltan |
| Línea de totales y avisos | `plan.estimate` y `plan.issues`; un clic en un aviso selecciona sus tomas |
| «Banda» | `processing.resolved` (solo lectura; se edita en *Vista en vivo*) |
| Preset y botones | `load_preset`, `save_preset`, `delete_preset`, `import_preset` y `export_preset` |
| «Iniciar medición» | `start()`. Se deshabilita si `plan.ok` es falso o no hay equipo. Sin señal cruda, primero pide confirmación (V11) |

#### Aviso de fondo

Un panel dentro de la pestaña (no modal) con `prompt_message`, «Continuar» → `answer_prompt(True)` y «Cancelar medición» → `answer_prompt(False)`. La barra de estado muestra «Medición: esperando al usuario».

#### Progreso

```text
┌ Midiendo: barrido-espejo ─────────────────────────────────────────────────┐
│ Toma 9 de 13 · 1000 Hz · ltm 63 µs · int 1 µs · 11 bit · rep. 1/1          │
│ Toma   [████████████░░░░░░░░░░░] 200 / 400 líneas                          │
│ Total  [████████████████░░░░░░░] 72 % · 0:39 transcurrido · ≈ 0:15 restante│
│ Escrito 31,2 MB en D:\hfoct-datos\2026-11-26_153012_barrido-espejo         │
│ Última toma: ok · 0 perdidas · ritmo 63,0 µs ✓ · picos en el borde 0 %     │
│ Tomas: 0✓ 1✓ 2✓ 3✓ 4✓ 5✓ 6✓ 7✓ 8⟳(2/3) …                                  │
│ Avisos (1) ▸                                                              │
│                    [ Detener tras esta toma ]   [ Cancelar ahora ]         │
└───────────────────────────────────────────────────────────────────────────┘
```

| Control | Acción |
|---------|--------|
| Barras y textos | `progress` (`progressChanged`) |
| Lista de tomas | `takeFinished`: ✓ ok, ⚠ con pérdidas, ritmo o fondo desactualizado, ✗ salteada, ⟳ reintentando |
| «Detener tras esta toma» | `request_stop()` |
| «Cancelar ahora» | `cancel()`, con confirmación si la toma en curso dura más de 10 s |

#### Resumen

```text
┌ Medición terminada: completa ─────────────────────────────────────────────┐
│ barrido-espejo · 2026-11-26 15:30:12 → 15:31:08 (56 s; estimado 54 s)     │
│ 13 tomas: 12 ok, 1 salteada (toma 8: LinesLostError tras 3 intentos)      │
│ 45,3 MB escritos (estimado 45,3 MB) · 0 líneas perdidas aceptadas         │
│ Avisos: ritmo fuera de tolerancia en 0 tomas · fondo desactualizado en 0  │
│ D:\hfoct-datos\2026-11-26_153012_barrido-espejo   [Abrir carpeta] [Copiar]│
│ Notebook: load_measurement(r"D:\hfoct-datos\…")   [Copiar]                │
│                         [ Nueva medición ]  [ Repetir con esta config. ]  │
└───────────────────────────────────────────────────────────────────────────┘
```

| Control | Acción |
|---------|--------|
| Encabezado y conteos | `summary.status`, `summary.takes` y `summary.estimate` frente a lo real |
| «Abrir carpeta» y «Copiar» | La vista abre el explorador con `QDesktopServices` o copia al portapapeles; no pasa por la sesión |
| «Nueva medición» | `new_measurement()` |
| «Repetir con esta config.» | `start()` con la misma configuración, en una carpeta nueva |
