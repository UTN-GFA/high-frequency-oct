---
title: Visualización
status: Revisado
date: 2026-11-27
author: Claude (agente de diseño)
version: 0.2
---

# Especificación de Diseño de Software: Visualización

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
  - [Interfaces de Usuario](#interfaces-de-usuario): [Pestaña Vista en vivo](#pestaña-vista-en-vivo), [Panel de procesamiento](#panel-de-procesamiento), [Captura del fondo](#diálogo-captura-del-fondo), [Gráficos](#diálogo-gráficos)

---

## Introducción

**Visualización** (`hfoct.live_view`) es un módulo que permite ver en tiempo real la señal cruda, la señal transformada y el pico de cada línea, con una tasa de refresco, una banda de análisis y unos gráficos configurables. No guarda datos: eso lo hace Adquisición.

Contexto técnico que condiciona el diseño:

- **Lectura por bloques.** La vista lee con `read_latest()`, que entrega el bloque más nuevo de 100 líneas y descarta los anteriores. Un bloque tarda `100 × line_time`: de 2,5 ms a 6,55 s, y no se puede leer menos ([limitación conocida](arquitectura.md#temas-abiertos)).
- **Costo del procesamiento.** Con `length_opd` = 2048, procesar 100 líneas tardaba 27–41 ms de mediana en una portátil con `ZoomFFT` (p95 45–62 ms). Con la CZT en `complex64` del entregable 1 se esperan 16–25 ms (p95 27–37 ms), y 74–94 ms con 18 000 bins ([procesamiento.md, A8](procesamiento.md#a8-costo-y-presupuesto-de-rendimiento)). La PC del laboratorio no está medida. Por eso la vista **descarta frames** en lugar de encolarlos y muestra si alcanza la tasa pedida.
- **Costo del dibujo.** Dibujar los tres gráficos actuales cuesta unos 9 ms en el hilo de la interfaz. Un gráfico de dispersión con un punto por línea, como el actual, cuesta 62 ms con 50 000 puntos ([A8](#a8-costo-de-dibujo)).
- **Picos en el borde.** Con los datos reales, la banda por defecto y sin resta de fondo, el 100 % de los picos cae en el borde inferior por el faldón de DC ([procesamiento.md, A5](procesamiento.md#a5-rechazo-de-dc)). La vista lo detecta con `peak_index`, lo avisa y propone capturar el fondo.

### Propósito

Que el usuario vea en vivo la señal del interferómetro, ajuste la banda de análisis, la discretización y la resta de fondo, y sepa en todo momento si lo que ve es confiable: tasa real, picos en el borde, fondo desactualizado.

### Alcance

- **Depende de** Espectrómetro (reserva preemptible, `open_stream(StreamProfile.LIVE)`, `read_latest()`) y Procesamiento (`ProcessingSession`, `Processor`, `ProcessedFrame`, `BackgroundReference`).
- **Lo usa** la Aplicación: aloja `LiveView` en la pestaña *Vista en vivo*, guarda `LiveViewConfig` en las preferencias y muestra la tasa real en la barra de estado.
- **No conoce a Adquisición.** Una medición la pausa por preempción, y la vista se reanuda sola al terminar ([arquitectura](arquitectura.md#acceso-al-espectrómetro)).
- **Modos:** equipo real o simulador, sin diferencias.
- **Fuera de alcance:** guardar datos, mostrar la medición en curso ([tema abierto](#temas-abiertos)) y el panel del espectrómetro.

#### Entregables

| Entregable | Alcance |
|------------|---------|
| 1 | `LiveViewSession` con worker, ritmo configurable, descarte de frames y control de flujo. Estados, incluida la pausa por preempción. `LiveStats` y avisos: tasa no alcanzada, picos en el borde, `resolved.warnings`, `background_stale`. Panel de procesamiento con banda, `length_opd` o paso, y valores derivados. Resta de fondo: modo, captura y borrado. Interfaz `LivePlot` con registro y los tres gráficos actuales (señal cruda, transformada y traza del pico), con sus opciones (autoescala, línea mostrada, ventana temporal). Elegir qué gráficos se ven y su orden en una columna. `LiveViewConfig` en las preferencias. Pruebas y `scripts/capture_live_view.py` |
| 2 | Disposición en grilla con tramos y ajustes predefinidos, varias instancias de un mismo gráfico, cascada (`WaterfallPlot`), escala logarítmica, `scripts/bench_live_view.py` con criterio de aceptación |
| 3 | Espectrograma del pico (`PeakSpectrogramPlot`). Modo continuo, que procesa todas las líneas, si el benchmark lo permite ([temas abiertos](#temas-abiertos)) |

### Definiciones y Acrónimos

Los términos comunes (línea, bloque, `Frame`, OPD, banda de análisis, discretización en profundidad, reserva) están en el [glosario](arquitectura.md#glosario).

| Término | Definición |
|---------|------------|
| Ciclo | Una vuelta del worker: leer el bloque más nuevo, procesarlo y emitirlo ([A1](#a1-ritmo-del-ciclo)) |
| Tasa objetivo | `refresh_rate_hz`: cuántos ciclos por segundo pide el usuario |
| Tasa real | Frames dibujados por segundo, medidos en una ventana deslizante ([A3](#a3-tasa-real-y-factor-limitante)) |
| Cobertura | Fracción de las líneas producidas por el sensor que llegan a dibujarse. El resto se descarta |
| Edad | Tiempo entre la última línea de un frame y el momento en que se dibuja |
| Frame viejo | `ProcessedFrame` cuyo `resolved` no es el vigente (`is`): se calculó con otra configuración y se descarta |
| Crédito | Permiso que la interfaz devuelve al worker tras dibujar. Acota los frames en vuelo ([A2](#a2-control-de-flujo-hacia-la-interfaz)) |
| Pico en el borde | Pico con `peak_index` igual a 0 o a `length_opd − 1` (E5 de [procesamiento.md](procesamiento.md#manejo-de-errores-y-tolerancia-a-fallos)) |
| Aviso | `Notice`: mensaje persistente en la barra de avisos, con una acción sugerida opcional |
| Ranura | `PlotSlot`: un gráfico de la disposición, con su tipo, su posición y sus opciones |

## Diseño Detallado

### Funciones

| Título | Descripción | Motivación |
|--------|-------------|------------|
| Iniciar y detener la vista | Botón *Iniciar/Detener*. La vista reserva el equipo como preemptible | Ver la señal sin bloquear las mediciones |
| Fijar la tasa de refresco | Cada cuánto se lee, se procesa y se dibuja un frame (0,1–60 Hz) | Adaptar la carga a la PC y a la configuración |
| Ver el rendimiento | Tasa real junto a la objetivo, tiempo de procesamiento y de dibujo, edad y cobertura, con aviso si no se alcanza | Saber si lo que se ve está al día y qué lo limita |
| Ajustar el procesamiento | Banda (OPD mín. y máx.), `length_opd` o paso en nm, factor de DC y FWHM de la fuente, con los valores derivados antes de aplicar | Ubicar el reflector con el muestreo adecuado |
| Restar el fondo | Elegir `none`, `reference` o `frame_mean`; capturar o borrar el fondo de referencia | Quitar el faldón de DC y los componentes estáticos |
| Elegir los gráficos | Mostrar u ocultar cada gráfico, ordenarlos y fijar sus opciones | Ver lo que importa en cada momento |
| Recibir avisos | Picos en el borde, fondo desactualizado, avisos de `resolved.warnings`, tasa no alcanzada | Evitar interpretar como señal el faldón de DC o un frame viejo |

### Flujo normal

```mermaid
flowchart TD
    inicio([Iniciar]) --> pre{"¿Equipo conectado, Processor y reserva libre?"}
    pre -->|No| pausa["PAUSED con su motivo"]
    pausa -->|"ownerChanged(None), CONNECTED o processorChanged"| pre
    pre -->|Sí| reservar["Worker: reserve('live_view', preemptible=True) y open_stream(LIVE)"]
    reservar --> espera{"¿Llegó el turno y hay crédito?"}
    espera -->|No| espera
    espera -->|Sí| leer["read_latest(timeout_s=0,1)"]
    leer -->|ReadTimeoutError| espera
    leer -->|PreemptedError| liberar["Cerrar el stream y liberar"] --> pausa
    espera -->|"preemptionRequested (encolada)"| liberar
    leer -->|Frame| procesar["processor.process(frame) y LiveFrame"]
    procesar --> emitir["Emitir frameReady (crédito − 1)"]
    emitir --> gui{"GUI: ¿resolved vigente?"}
    gui -->|No| descartar["Descartar y devolver el crédito"] --> espera
    gui -->|Sí| dibujar["Actualizar cada gráfico visible"]
    dibujar --> credito["acknowledge_frame: crédito + 1 y estadísticas"]
    credito --> espera
```

- **Hilos.** Todo lo que está antes de «GUI» corre en el hilo del worker; el resto, en el de la interfaz. Los datos cruzan solo por `Signal` con conexión encolada, y son inmutables.
- **Descarte en dos lugares.** `read_latest()` descarta los bloques que llegaron mientras el worker esperaba su turno. La interfaz descarta los frames viejos. Nunca se forma una cola: como máximo hay dos frames emitidos sin dibujar ([A2](#a2-control-de-flujo-hacia-la-interfaz)).
- **Esperas cortas.** El worker no bloquea más de 0,1 s por lectura. Entre lecturas vuelve a su bucle de eventos, así atiende `processorChanged`, `preemptionRequested`, la detención y los créditos.
- **Preempción.** El worker recibe `spectrometer.preemptionRequested` por conexión encolada. Si el dueño indicado es `"live_view"`, libera enseguida, aunque esté esperando su turno o un crédito; la marca de la reserva cubre el caso de una lectura en curso. Así libera en ≤ 0,2 s con cualquier tasa, también a 0,1 Hz, cuando el turno siguiente puede tardar 10 s.
- **Cambio de configuración.** `ProcessingSession` emite `processorChanged` y el worker usa el `Processor` nuevo desde el frame siguiente. Los frames en vuelo se descartan por `resolved` (secuencia en [procesamiento.md](procesamiento.md#gestión-de-estado)).

### Estructura Interna

| Capa | Tecnología | Responsabilidad | Clases |
|------|------------|-----------------|--------|
| View | PySide6 `QWidget` + pyqtgraph | Pestaña, barras de estado y avisos, panel de procesamiento, gráficos | `LiveView`, `StatsBar`, `NoticeBar`, `ProcessingPanel`, `BackgroundBox`, `PlotArea`, `PlotsDialog`, `LivePlot` y derivadas |
| ViewModel | PySide6 `QObject` | Estado de la vista, worker, edición del procesamiento | `LiveViewSession`, `_LiveViewWorker`, `ProcessingEditor` |
| Model | Python puro, numpy | Configuración, frames enriquecidos, ritmo, estadísticas, avisos, buffers de los gráficos y borrador del procesamiento | `LiveViewConfig`, `PlotSlot`, `PlotOptions` y derivadas, `LiveFrame`, `FrameTiming`, `EdgeSummary`, `Pacer`, `LiveMonitor`, `LiveStats`, `Notice`, `PeakTraceBuffer`, `ProcessingDraft` |
| Infraestructura | — | No aplica: el hardware lo accede Espectrómetro | — |

```mermaid
classDiagram
    direction LR
    class LiveViewSession {
        <<ViewModel>>
        +state: State
        +config: LiveViewConfig
        +stats: LiveStats
        +notices: tuple~Notice~
        +start() None
        +stop() None
        +capture_background(n_blocks) None
        +acknowledge_frame(frame, drawn_s) None
    }
    LiveView --> LiveViewSession
    LiveView --> PlotArea
    PlotArea --> LivePlot
    LiveViewSession --> _LiveViewWorker : señales encoladas
    LiveViewSession --> ProcessingEditor
    LiveViewSession --> LiveMonitor
    _LiveViewWorker --> Pacer
    _LiveViewWorker ..> SpectrometerReservation : reserva y lee
    _LiveViewWorker ..> Processor : process()
    LiveViewSession ..> SpectrometerSession : ownerChanged, stateChanged
    _LiveViewWorker ..> SpectrometerSession : preemptionRequested
    LiveViewSession ..> ProcessingSession : processorChanged, set_background
    ProcessingEditor ..> ProcessingSession : preview, set_config
    LivePlot <|-- RawSpectrumPlot
    LivePlot <|-- TransformPlot
    LivePlot <|-- PeakTracePlot
    PeakTracePlot --> PeakTraceBuffer
    <<ViewModel>> _LiveViewWorker
    <<ViewModel>> ProcessingEditor
    <<View>> LivePlot
    <<Model>> LiveMonitor
    <<Model>> Pacer
    <<Model>> PeakTraceBuffer
```

- `LiveViewSession`, `ProcessingEditor` y la View viven en el hilo de la interfaz. `_LiveViewWorker` vive en un `QThread` propio, creado con la sesión y detenido en `shutdown()`. La reserva y el stream solo los toca el worker.
- Cada gráfico es una clase de la View con sus opciones en el Model. Si acumula historia (traza, cascada), la guarda en un buffer del Model, que se prueba sin Qt.
- `ProcessingEditor` está separado del bucle: edita `ProcessingConfig` aunque la vista esté detenida.

#### Estructura de archivos y carpetas

```text
src/hfoct/live_view/
├── __init__.py            API pública (Interfaces Internas)
├── errors.py              LiveViewError, LiveViewConfigError                          (Model)
├── config.py              LiveViewConfig, PlotSlot, DEFAULT_PLOTS                     (Model)
├── plot_options.py        PlotOptions y derivadas, LineChoice, PLOT_OPTIONS (registro) (Model)
├── frames.py              LiveFrame, FrameTiming, EdgeSummary, make_live_frame()      (Model)
├── pacing.py              Pacer, BackgroundCapture                                    (Model)
├── monitor.py             LiveMonitor, LiveStats, RateLimit, Notice, build_notices()  (Model)
├── buffers.py             PeakTraceBuffer, TraceWindow, YRangeTracker; WaterfallBuffer (entregable 2) (Model)
├── draft.py               ProcessingDraft                                             (Model)
├── units.py               Conversión nm→µm y formato numérico en español              (Model)
├── worker.py              _LiveViewWorker, _PreemptionListener                        (ViewModel)
├── session.py             LiveViewSession                                             (ViewModel)
├── editor.py              ProcessingEditor                                            (ViewModel)
├── view.py                LiveView, StatsBar, NoticeBar                               (View)
├── processing_panel.py    ProcessingPanel, BackgroundBox, CaptureDialog               (View)
├── plot_area.py           PlotArea, PlotsDialog, PlotOptionsDialog                    (View)
└── plots/
    ├── __init__.py        Reexporta LivePlot, register_plot(), PLOT_TYPES y gráficos
    ├── base.py            LivePlot, register_plot(), PLOT_TYPES, options_form()
    ├── raw.py             RawSpectrumPlot
    ├── transform.py       TransformPlot
    ├── peak_trace.py      PeakTracePlot
    ├── waterfall.py       WaterfallPlot (entregable 2)
    └── peak_spectrogram.py PeakSpectrogramPlot (entregable 3)
tests/live_view/
├── conftest.py            QT_QPA_PLATFORM=offscreen, QT_QPA_FONTDIR, frames sintéticos
├── test_config.py         Validación, to_dict/from_dict, kinds desconocidos
├── test_pacing.py         Pacer con reloj virtual; captura del fondo
├── test_monitor.py        Tasa real, factor limitante, histéresis de avisos, picos en el borde
├── test_buffers.py        Cortes por discontinuidad, ventana, capacidad
├── test_draft.py          Borrador → ProcessingConfig, modo paso
├── test_session.py        pytest-qt + SimulatedDriver: estados, preempción (también a 0,1 Hz y sin crédito), frames viejos, créditos
├── test_plots.py          Contrato de LivePlot, parametrizado sobre PLOT_TYPES
└── test_view.py           Humo: la pestaña se arma y dibuja offscreen
scripts/
├── capture_live_view.py   Reemplaza a capture_gui.py
└── bench_live_view.py     Tasa real contra objetivo con el simulador (entregable 2)
```

#### Pautas de implementación

- **Pautas comunes de la plantilla.** La lógica vive en el Model y la View solo muestra, conecta señales y llama métodos. Todo cambio observable emite su señal. Los métodos de la sesión no bloquean, salvo `shutdown()`.
- **Unidades.** Internamente nm, s y Hz; las estadísticas de rendimiento, en ms (`_ms`), como fija la [arquitectura](arquitectura.md#convenciones). La View convierte la OPD a µm en el borde, con `NM_PER_UM = 1e3`. El eje es siempre OPD; la profundidad (`OPD/2`) aparece solo como dato derivado.
- **Ejes sin prefijo SI automático.** pyqtgraph rotula «kµm» y «kcuentas» si se le pasan unidades (verificado con pyqtgraph 0.14.0). Se usa `axis.enableAutoSIPrefix(False)` y la unidad fija en el rótulo.
- **Reserva y stream sin `with`.** El ciclo se reparte en *ticks*, así que el worker llama a `stream.close()` y `reservation.release()` en un único método `_teardown()`, que se ejecuta en todas las salidas, también ante errores.
- **Un gráfico que falla no tira la vista.** `PlotArea` llama a `update()` dentro de `try`. Si un gráfico lanza una excepción, se registra con su traza, se desactiva y su título muestra «Error: ver registro».
- **Nada de registro por frame.** Solo se registran los cambios de estado, los errores y los avisos nuevos.
- **Antialiasing apagado por defecto.** Duplica el costo de las curvas ([A8](#a8-costo-de-dibujo)). Es una opción de `LiveViewConfig`.
- **Pruebas offscreen con fuentes.** En Windows, la plataforma `offscreen` no encuentra fuentes (0 familias) y dibuja el texto como cuadrados, como en `docs/gui_preview.png`. `conftest.py` y `capture_live_view.py` fijan `QT_QPA_FONTDIR` a la carpeta de fuentes del sistema (177 familias, texto correcto).

### Estructuras de Datos

Todos los tipos del Model son `dataclass(frozen=True)`. Los que tienen arreglos usan `eq=False` y los marcan de solo lectura.

#### `LiveViewConfig`

Es la sección que la vista aporta a las preferencias ([arquitectura](arquitectura.md#persistencia)). No incluye `ProcessingConfig`, que guarda la Aplicación por su lado, ni el fondo de referencia, que no se persiste porque depende de la alineación del día (decidido por el usuario el 2026-11-27). Sí guarda `capture_blocks`.

| Campo | Tipo | Defecto | Descripción |
|-------|------|---------|-------------|
| `refresh_rate_hz` | `float` | `20.0` | Tasa objetivo, de 0,1 a 60 Hz ([decisión](#registro-de-decisiones)) |
| `plots` | `tuple[PlotSlot, ...]` | `DEFAULT_PLOTS` | Gráficos en el orden de la disposición |
| `antialias` | `bool` | `False` | Antialiasing de pyqtgraph |
| `start_on_connect` | `bool` | `False` | Iniciar la vista al conectarse el equipo |
| `capture_blocks` | `int` | `10` | Bloques que promedia la captura del fondo, de 1 a 100 |

`DEFAULT_PLOTS`: señal cruda (fila 0), transformada (fila 1) y traza del pico (fila 2), todas visibles y en una columna, como hoy.

Métodos: `__post_init__()` valida y lanza `LiveViewConfigError(field, mensaje)`; `to_dict()` agrega `"format_version": 1`; `from_dict(data)`.

- **Validación:** rangos de la tabla; `slot_id` únicos; `kind` registrado; posiciones dentro de la grilla (`MAX_ROWS = 4`, `MAX_COLS = 3`) y sin superposición entre los visibles.
- **`from_dict()`:** una ranura con un `kind` desconocido se omite con un aviso en el registro, para tolerar un gráfico quitado del código. Cualquier otro problema lanza `LiveViewConfigError`, y la Aplicación descarta la sección.

#### `PlotSlot` y opciones

| Campo | Tipo | Descripción |
|-------|------|-------------|
| `slot_id` | `str` | Identificador único, por ejemplo `"transform-1"` |
| `kind` | `str` | Tipo de gráfico registrado: `"raw"`, `"transform"`, `"peak_trace"`, `"waterfall"`, `"peak_spectrogram"` |
| `visible` | `bool` | Se muestra o no |
| `row`, `col` | `int` | Posición en la grilla. En el entregable 1, `col = 0` y `row` es el orden |
| `row_span`, `col_span` | `int` | Tramos, ≥ 1 (entregable 2) |
| `options` | `PlotOptions` | Opciones del tipo, según `PLOT_OPTIONS[kind]` |

`PlotOptions` es la base, con `autoscale_y: bool = True`. Cada campo declara en `metadata` su rótulo en español y su rango, para que la View arme el formulario de opciones sin código propio por gráfico. `LineChoice` es un `Enum` con `LAST` («última línea») y `MEAN` («promedio del frame»).

| Opciones | Campos propios | Entregable |
|----------|----------------|------------|
| `RawOptions` | `line: LineChoice = LAST` | 1 |
| `TransformOptions` | `line: LineChoice = LAST`, `show_band_marks: bool = True`, `log_y: bool = False` (entregable 2) | 1 |
| `PeakTraceOptions` | `window_s: float = 5.0` (0,5–60 s), `show_edge_peaks: bool = True` | 1 |
| `WaterfallOptions` | `history_frames: int = 300` (10–500), `line: LineChoice = MEAN`, `log_scale: bool = True` | 2 |
| `PeakSpectrogramOptions` | `history_frames: int = 300`, `detrend: bool = True` | 3 |

#### `LiveFrame` y tipos del ciclo

`LiveFrame` es lo que el worker emite por cada ciclo: el `ProcessedFrame` más lo que los gráficos necesitan, ya calculado fuera del hilo de la interfaz.

| Campo | Tipo | Descripción |
|-------|------|-------------|
| `processed` | `ProcessedFrame` | Resultado de `processor.process(frame)` |
| `wavelength_nm` | `ndarray (n_pixels,)` | `processor.axis.wavelength_nm`, sin copia. Garantiza que el eje λ corresponde al `Processor` usado |
| `mean_counts` | `ndarray (n_pixels,)` float64 | Media de `frame.lines` sobre las líneas |
| `mean_spectrum` | `ndarray (length_opd,)` float64 | Media de `spectra` sobre las líneas |
| `mean_peak_index` | `int` | `argmax(mean_spectrum)` |
| `edges` | `EdgeSummary` | `lower`, `upper` y `valid`: líneas con el pico en el índice 0, en `length_opd − 1` y con pico finito |
| `skipped_lines` | `int` | Incremento de `stream.status().skipped_lines_total` desde el ciclo anterior |
| `timing` | `FrameTiming` | Instantes en `perf_counter`: `due_s`, `read_start_s`, `read_end_s`, `processed_s` |

`LiveStats` (resultado de `LiveMonitor.snapshot()`):

| Campo | Tipo | Descripción |
|-------|------|-------------|
| `target_hz` | `float` | Tasa objetivo |
| `achieved_hz` | `float \| None` | Tasa real en la ventana; `None` con menos de dos frames |
| `hardware_limit_hz` | `float \| None` | `1 / (L · line_time_us · 1e-6)`, del último frame |
| `processing_ms`, `processing_p95_ms` | `float \| None` | Mediana y p95 de `processed_s − read_end_s` |
| `read_wait_ms` | `float \| None` | Mediana de `read_end_s − read_start_s` |
| `gui_ms` | `float \| None` | Mediana de `drawn_s − processed_s`: espera en la cola más dibujo |
| `age_ms` | `float \| None` | Mediana de `drawn_s − line_times_s[-1]` |
| `coverage` | `float \| None` | Líneas dibujadas / (líneas leídas + descartadas + perdidas) |
| `lost_lines`, `stale_frames` | `int` | En la ventana: `Frame.lost_lines` sumadas y frames viejos descartados |
| `limit` | `RateLimit` | `NONE`, `HARDWARE`, `PROCESSING`, `GUI` o `UNKNOWN` ([A3](#a3-tasa-real-y-factor-limitante)) |
| `below_target` | `bool` | La tasa real no alcanza la objetivo, con histéresis |

`Notice`: `kind` (`RATE`, `EDGE_LOWER`, `EDGE_UPPER`, `BACKGROUND_STALE`, `PROCESSING`, `LINES_LOST`), `severity` (`INFO` o `WARNING`), `text` en español y `action` opcional (`CAPTURE_BACKGROUND`, `USE_BACKGROUND`, `EDIT_BAND`, `LOWER_RATE`), que la View muestra como botón.

`CaptureProgress`: `done` y `total` (bloques) y `restarted` (la captura volvió a empezar porque cambiaron los parámetros del sensor).

`ProcessingDraft`: borrador editable del panel, en nm, que puede ser inválido mientras se escribe. Campos: `min_opd_nm`, `max_opd_nm` (`float | None`), `discretization` (`"bins"` o `"step"`), `length_opd` (`int | None`), `opd_step_nm` (`float | None`), `dc_rejection_factor` y `source_fwhm_nm`. `to_config(background_mode)` arma el `ProcessingConfig`: con `"step"` usa `ProcessingConfig.with_opd_step()`, que exige la banda explícita. Errores: `ProcessingConfigError` de Procesamiento, o `LiveViewConfigError(field="min_opd_nm")` si falta la banda en modo paso.

### Algoritmos

Las mediciones de costo usan scripts descartables, corridos con `uv run python` y `QT_QPA_PLATFORM=offscreen` en la misma portátil del benchmark de Procesamiento (i5-1334U, Windows 11), con PySide6 6.11.1 y pyqtgraph 0.14.0.

#### A1. Ritmo del ciclo

`Pacer(period_s = 1 / refresh_rate_hz)` es un objeto del Model con reloj inyectable:

```text
inicio_k   = max(turno_k, ahora)            el ciclo empieza en su turno o, si va tarde, enseguida
turno_k+1  = inicio_k + period_s            sin recuperar atrasos: nunca hay ráfagas
```

- `read_latest()` entrega el bloque más nuevo, así que leer tarde no acumula atraso: los bloques intermedios se descartan.
- Si un bloque dura más que el período (`L · ltm > period_s`), `read_latest()` espera el próximo y la tasa real queda limitada por el equipo.
- La tasa alcanzable es `min(objetivo, 1 / max(L·ltm, t_proceso, t_interfaz))`.
- **Lectura en tramos.** El worker llama a `read_latest(timeout_s=0.1)`. Un `ReadTimeoutError` solo significa «todavía no»: el worker vuelve a su bucle de eventos y reintenta. Si no llega ningún bloque en `max(1 s, 3 · L · ltm)`, el mismo tiempo que fija Espectrómetro, se considera un atasco ([errores](#manejo-de-errores-y-tolerancia-a-fallos)).
- **Cambio de tasa.** `set_refresh_rate()` cambia `period_s` del `Pacer` en el ciclo siguiente.

#### A2. Control de flujo hacia la interfaz

Sin control, si la interfaz dibuja más lento de lo que el worker emite, las señales encoladas crecen sin límite. El código actual tiene ese problema.

- El worker arranca con `MAX_IN_FLIGHT = 2` créditos y gasta uno por cada `frameReady`. Sin crédito, no lee: espera a que la interfaz lo devuelva.
- La sesión devuelve el crédito (señal encolada al worker) cuando la View llama a `acknowledge_frame()` después de dibujar, o enseguida si descarta el frame por viejo.
- Con dos créditos, el worker procesa el frame siguiente mientras la interfaz dibuja el actual, y como máximo hay un frame esperando. Memoria acotada: 2 × 1,6 MB con `length_opd` = 2048 y 2 × 14 MB con 18 000.
- No se lee sin crédito, para no gastar CPU en frames que se descartarían. El GIL lo comparten los dos hilos ([A8](#a8-costo-de-dibujo)).

#### A3. Tasa real y factor limitante

`LiveMonitor` (Model) recibe cada frame dibujado o descartado, y la sesión le pide un `snapshot()` cada 0,5 s con un `QTimer` mientras está en `RUNNING`.

- **Ventana:** `max(2 s, 3 / refresh_rate_hz)`, así con tasas bajas hay al menos tres frames.
- **Tasa real:** `(n − 1) / (t_último − t_primero)` sobre los instantes de dibujo de la ventana.
- **Debajo del objetivo:** `achieved_hz < 0,9 · target_hz` en dos *snapshots* seguidos. El aviso se retira cuando supera 0,95 · objetivo, para que no parpadee.
- **Factor limitante**, en este orden, con `P = 1 / target_hz`:

| Condición | `limit` | Texto del aviso |
|-----------|---------|-----------------|
| `L · ltm > 0,9 · P` | `HARDWARE` | «El *line time* limita la vista a {x} Hz: un bloque cada {y} ms.» (`INFO`) |
| `processing_ms > 0,9 · P` | `PROCESSING` | «El procesamiento tarda {t} ms: se alcanzan {x} Hz. Baja la tasa, reduce `length_opd` o la banda.» (acción `LOWER_RATE`) |
| `gui_ms > 0,5 · P` | `GUI` | «Los gráficos tardan {t} ms. Oculta gráficos o acorta la ventana de la traza.» |
| ninguna | `UNKNOWN` | «La PC no alcanza {objetivo} Hz ({x} Hz reales).» |

#### A4. Picos en el borde

- **Por frame (worker):** `EdgeSummary`, con `lower = Σ(peak_index == 0)`, `upper = Σ(peak_index == length_opd − 1)` y `valid = Σ isfinite(peak_opd_nm)`.
- **En la ventana (`LiveMonitor`):** se suman los frames dibujados del último segundo, o el último frame si la tasa es menor. Se avisa cuando `lower / valid ≥ 10 %` y se retira por debajo del 5 %. Lo mismo para `upper`.
- **Texto del aviso del borde inferior,** según el fondo (`build_notices()`, Model):

| Situación | Texto | Acción |
|-----------|-------|--------|
| Sin fondo capturado | «El {p} % de los picos cae en el borde inferior de la banda ({min} µm): suele ser el faldón de DC. Tapa el brazo de muestra y captura el fondo, o sube la OPD mínima.» | `CAPTURE_BACKGROUND` |
| Con fondo y `background_mode = "none"` | «… Activa la resta del fondo capturado.» | `USE_BACKGROUND` |
| Con resta de fondo activa | «… Revisa el fondo o sube la OPD mínima.» | `EDIT_BAND` |

- **Borde superior:** «El {p} % de los picos cae en el borde superior ({max} µm): el reflector puede estar fuera de la banda. Amplía la OPD máxima.», con `EDIT_BAND`.
- **En los gráficos:** el marcador del pico en la transformada cambia a color de aviso. La traza dibuja esos picos en una serie aparte, en rojo, o los omite con `show_edge_peaks = False`.

#### A5. Captura del fondo

1. `capture_background(n_blocks)` solo vale en `RUNNING`. El usuario tapa antes el brazo de muestra; la vista no puede verificarlo ([tema abierto](#temas-abiertos)).
2. El worker guarda `frame.lines` de los próximos `n_blocks` frames que lee en su ciclo normal, que se siguen procesando y dibujando. Emite `captureProgress(k, n, reiniciada)`.
3. Todos deben tener los mismos `frame.settings`. Si cambian a mitad de camino (un pedido del panel), la captura vuelve a empezar y se avisa.
4. Al completar, el worker arma `BackgroundReference.from_lines(np.stack(lineas), settings=primer_frame.settings, camera_id=reservation.info.camera_id)`: unos 2 ms para 1000 líneas.
5. La sesión, en el hilo de la interfaz, llama a `processing.set_background(ref)`. Si el usuario dejó marcada «Activar la resta con este fondo», sigue con `processing.set_config(replace(processing.config, background_mode="reference"))`. El orden evita el error C9.
6. Duración: `n_blocks / tasa real`; por ejemplo, 0,5 s con 10 bloques a 20 Hz y 65 s con `ltm` = 65 535 µs. El diálogo la estima antes de empezar. Memoria: `n_blocks · 409 600` B (4 MB por defecto, 41 MB con 100 bloques).
7. Detener la vista, una preempción o `cancel_capture()` cancelan la captura sin cambiar el fondo vigente.

Borrar el fondo es `processing.set_background(None)`. Con `background_mode = "reference"`, Procesamiento pasa a `"none"` y avisa (S4).

#### A6. Traza del pico

`PeakTraceBuffer` (Model) guarda pares (t, OPD) en dos arreglos circulares `float64` con capacidad `MAX_TRACE_POINTS = 400 000`: 60 s a 60 Hz × 100 líneas, en 6,4 MB.

- **Un punto por línea dibujada**, con `t = frame.line_times_s` y `OPD = peak_opd_nm`.
- **Cortes.** Entre dos frames dibujados se inserta un `NaN` si `t_primera(nuevo) − t_última(anterior) > 1,5 · T`, con `T = settings.line_time_us · 1e-6` del frame nuevo. Dentro de un bloque las líneas son consecutivas. También se corta cuando cambia `resolved`, y la traza marca ese instante con una línea vertical punteada; no se borra, porque la OPD es la misma magnitud en cualquier banda.
- **Picos en el borde:** van a la serie aparte de [A4](#a4-picos-en-el-borde); en la serie principal quedan como `NaN`.
- **Eje x:** `t − t_más_nuevo`, en s, con rango fijo `[−window_s, 0]`. Lo que queda fuera de la ventana se descarta.
- **Dibujo:** línea con `connect="finite"`, `setDownsampling(auto=True, method="peak")` y `setClipToView(True)`. No se usan símbolos de dispersión ([A8](#a8-costo-de-dibujo)). `test_plots.py` verifica que el *downsampling* respete los cortes.

#### A7. Línea mostrada y autoescala

- **Señal cruda:** `frame.lines[-1]` (`LAST`) o `mean_counts` (`MEAN`) contra `wavelength_nm`.
- **Transformada:** `spectra[-1]` o `mean_spectrum` contra `processed.opd_nm / 1000` (µm). El marcador se ubica en `peak_index[-1]` o `mean_peak_index`, de la misma curva que se muestra. Siempre se usa el `opd_nm` del frame, nunca un eje guardado aparte.
- **Marcas de banda** (`show_band_marks`): el rango x es `[min, max)` de `resolved`. Si la banda incluye el piso de DC (W2), se dibuja una línea en `dc_floor_nm`.
- **Autoescala vertical:** el rango se amplía enseguida si los datos lo superan, y se reduce solo si el máximo queda por debajo del 50 % del rango durante 1 s. Así no salta en cada frame, como hoy. Sin autoescala, se conserva el rango que el usuario fijó con el mouse.
- **Escala completa del ADC:** no se ofrece hasta que Espectrómetro verifique la alineación de bits ([tema abierto](#temas-abiertos)).

#### A8. Costo de dibujo

Mediana de `setData` + pintado sincrónico de un `PlotWidget` de 900 × 300 px, sin antialiasing:

| Caso | Costo | Con antialiasing |
|------|-------|------------------|
| Curva de 2048 puntos (señal cruda o transformada) | 2,4 ms | 4,7 ms |
| Curva de 18 000 puntos | 6,7 ms | 11,7 ms |
| Dispersión de 5 000 / 50 000 / 227 000 puntos (traza actual) | 12 / 62 / 436 ms | similar |
| Línea `connect="finite"`, 5 000 / 50 000 / 227 000 puntos | 2,4 / 5,3 / 10,4 ms | similar |
| Ídem con *downsampling* `peak` | 2,4 / 1,8 / 2,4 ms | — |
| Imagen 500 × 2048 / 2000 × 2048 / 500 × 18 000 | 3,7 / 29–35 / 24 ms | — |
| Los tres gráficos actuales (2048, 2048 y línea de 50 000) | 8,6 ms (p95 11,9) | 11,7 ms |

Contención por el GIL, con un hilo que procesa sin pausa mientras otro dibuja los tres gráficos: el dibujo pasa de 8,1 a 10,8 ms y el procesamiento de 15,2 a 19,6 ms (`length_opd` = 2048). Con 18 000: de 11,1 a 14,5 ms y de 66 a 78 ms. Un 25–35 % de penalización, aceptable frente a mover el cálculo a otro proceso ([decisión](#registro-de-decisiones)).

Consecuencias:

- **Presupuesto G1:** la interfaz dibuja todos los gráficos visibles en ≤ 15 ms de mediana (30 % del período a 20 Hz). Lo verifica `bench_live_view.py` en la PC del laboratorio.
- La traza nunca usa dispersión.
- La cascada limita la historia a 500 filas y reduce las columnas a ≤ 2048 tomando el máximo de cada grupo, para conservar los picos.
- El antialiasing queda apagado por defecto.

#### A9. Verificación del código actual

| Código actual (`gui.py`, pruebas y captura) | Valor verificado | ¿Coincide? | Acción |
|---------------------------------------------|------------------|------------|--------|
| `REFRESH_MS = 30` fijo, con un `QTimer` en el worker | El plan pide una tasa configurable | No | `refresh_rate_hz` y `Pacer` ([A1](#a1-ritmo-del-ciclo)) |
| `frameReady` sin control de flujo hacia la interfaz | Si dibujar tarda más que el período, la cola de eventos crece sin límite | No | Créditos ([A2](#a2-control-de-flujo-hacia-la-interfaz)) |
| La barra de estado muestra fps y líneas/s, sin objetivo ni tiempos | El plan pide tasa real junto a la objetivo, tiempo de procesamiento y aviso | No | `LiveStats` y aviso `RATE` ([A3](#a3-tasa-real-y-factor-limitante)) |
| Descarta un frame viejo si `len(spectrum) != len(opd_axis)` | `length_opd` no cambia al cambiar la banda, así que un frame calculado con la banda anterior se dibuja sobre el eje nuevo | No | `resolved is` vigente, y cada gráfico usa `processed.opd_nm` |
| Escribe `api.min_opd` y `api.max_opd` desde el hilo de la interfaz mientras el worker llama a `zoom_fft` | Carrera: el worker puede usar el mínimo nuevo con el máximo viejo | No | `Processor` inmutable por `processorChanged` |
| Piso de la OPD mínima y ancho mínimo de banda = `2π/Δk` (8,33 µm) | Resolución = FWHM, 10,05 µm; piso de DC = 2 × FWHM; banda angosta → C6, banda en el DC → W2 (procesamiento.md, A4 y A5) | No | Rangos y errores desde `preview()` |
| Tope de la OPD máxima = `2 · api.max_opd` = π/δk = 8,52 mm | OPD máxima sin aliasing: 6,81 mm (procesamiento.md, A3) | No | Tope `resolved.max_opd_limit_nm` |
| Una banda inválida se ignora sin aviso | — | No | Error en línea, en el campo de `ProcessingConfigError.field` |
| Etiqueta «Resolución axial» = 8,33 µm | 10,05 µm (FWHM) | No | `resolved.axial_resolution_nm` |
| Etiqueta «nm/bin» = `opd[1] − opd[0]` | Igual a `opd_step_nm` | Sí | `resolved.opd_step_nm` |
| Traza del pico con dispersión (`symbol="o"`), un punto por línea | 62 ms con 50 000 puntos y 436 ms con 227 000 ([A8](#a8-costo-de-dibujo)) | No (rendimiento) | Línea con cortes `NaN` y *downsampling* ([A6](#a6-traza-del-pico)) |
| Borra la historia al cambiar la banda, pero los frames en vuelo con la banda vieja entran después | — | No | Descarte de frames viejos; corte y marca en lugar de borrar |
| Autoescala `[0, 1,1 · máx]` en cada frame | El rango salta con el ruido | Parcial | Autoescala con reducción lenta ([A7](#a7-línea-mostrada-y-autoescala)) |
| Muestra solo la última línea | El plan pide la última o el promedio | Parcial | `LineChoice` |
| No detecta picos en el borde | Con datos reales, el 100 % cae en el borde inferior (procesamiento.md, V9) | No | [A4](#a4-picos-en-el-borde) |
| Marcador del pico = último pico válido de la traza | Puede no ser la línea que se muestra si la última es `NaN` | Parcial | Índice de la misma curva |
| Ventana de la traza fija en 5 s | El plan la pide configurable | No | `PeakTraceOptions.window_s` |
| `units="µm"` y `units="cuentas"` en los ejes | pyqtgraph rotula «kµm» y «kcuentas» (verificado) | No | `enableAutoSIPrefix(False)` |
| `antialias=True` | Duplica el costo de las curvas ([A8](#a8-costo-de-dibujo)) | — | Apagado por defecto |
| `closeEvent` llama a `worker.stop()` desde el hilo de la interfaz | Ese `stop()` detiene un `QTimer` creado en el hilo del worker: Qt no permite detener *timers* desde otro hilo | No | Detención por señal encolada y `shutdown()` con espera |
| Errores: `except Exception` y `str(error)` en la barra de estado | La arquitectura pide registrar la traza y emitir `errorOccurred` en español | No | [Manejo de errores](#manejo-de-errores-y-tolerancia-a-fallos) |
| `capture_gui.py` con `offscreen` | 0 familias de fuentes: todo el texto de `gui_preview.png` sale como cuadrados. Con `QT_QPA_FONTDIR` hay 177 | No | `scripts/capture_live_view.py` fija `QT_QPA_FONTDIR` |
| `test_gui.py` usa atributos privados (`_opd_axis_um`) y `api.full_max_opd`, que no existe | Pruebas acopladas a la implementación; una falla siempre | No | Pruebas contra la sesión y el contrato de `LivePlot` |

### Manejo de Errores y Tolerancia a Fallos

Jerarquía: `LiveViewError(HfoctError)` y `LiveViewConfigError(LiveViewError, ValueError)`, con `field: str`. Las excepciones de otros módulos se manejan así:

| Situación | Comportamiento |
|-----------|----------------|
| Sin equipo conectado al iniciar, o `reserve()` lanza `NotConnectedError` | `PAUSED(DISCONNECTED)`; se reanuda con `stateChanged(CONNECTED)` |
| Sin `Processor` al iniciar (`NO_AXIS`) | `PAUSED(NO_PROCESSOR)`; se reanuda con `processorChanged` distinto de `None` |
| `reserve()` lanza `SpectrometerBusyError` (medición en curso o desconexión) | `PAUSED(DEVICE_BUSY)`; se reintenta con `ownerChanged(None)` |
| `preemptionRequested("live_view")`, `PreemptedError` o `reservation.preemption_requested` | `_teardown()` y `PAUSED(PREEMPTED)` en ≤ 0,2 s. La señal libera aunque el worker espere su turno o un crédito; la marca se revisa también antes de procesar, para liberar sin esperar la lectura siguiente |
| `ReadTimeoutError` en un tramo de 0,1 s | Normal: se reintenta |
| Sin bloques durante `max(1 s, 3 · L · ltm)` | `_teardown()`, `IDLE` y `errorOccurred("El espectrómetro dejó de enviar datos. Revisa la conexión y vuelve a iniciar.")` |
| `CommunicationError` o `ReservationError` | `_teardown()`, `IDLE` y `errorOccurred` con el mensaje del módulo |
| `ProcessingInputError` en `process()` | Se descarta el frame y se registra. Con 10 seguidos: `IDLE` y `errorOccurred` |
| `processorChanged(None)` en `RUNNING` | `_teardown()` y `PAUSED(NO_PROCESSOR)` |
| Frame viejo (`resolved` no vigente) | Se descarta, se devuelve el crédito y se cuenta en `stale_frames`. No es un error |
| `Frame.lost_lines > 0` | Se cuenta; aviso `LINES_LOST` (`INFO`) si hubo pérdidas en la ventana |
| `ProcessedFrame.background_stale` | Aviso `BACKGROUND_STALE`: «El fondo se capturó con otros parámetros del sensor (en la captura: int {a} µs, ltm {b} µs, ganancia {g}, offset {o}). Vuelve a capturarlo.», con `CAPTURE_BACKGROUND` |
| Picos en el borde | Avisos de [A4](#a4-picos-en-el-borde) |
| `resolved.warnings` (W1, W2) | Un aviso `PROCESSING` por cada uno, mientras ese `resolved` sea el vigente |
| Tasa no alcanzada | Aviso `RATE` de [A3](#a3-tasa-real-y-factor-limitante) |
| `set_config()` de Procesamiento lanza `ProcessingConfigError` (C1–C6, C9) | `ProcessingEditor.issue` con el campo y el mensaje; el panel marca el control. No cambia nada |
| `set_background()` lanza `ProcessingInputError` | `errorOccurred`; el fondo vigente no cambia |
| S4: Procesamiento borra el fondo (equipo nuevo o borrado con modo `reference`) | La vista refleja `backgroundChanged(None)` y `configChanged`; el mensaje llega por `processing.errorOccurred`, que muestra la Aplicación |
| Cambian los parámetros durante la captura | La captura vuelve a empezar; `captureChanged` lo informa |
| Preempción, `stop()` o `cancel_capture()` durante la captura | Se cancela; el fondo vigente no cambia |
| Un `LivePlot.update()` lanza | Se registra la traza; ese gráfico se desactiva con «Error: ver registro». Los demás siguen |
| `set_refresh_rate()` fuera de 0,1–60 Hz o `LiveViewConfig` inválida | `LiveViewConfigError` sincrónico |
| Preferencias inválidas | `from_dict()` lanza `LiveViewConfigError`; la Aplicación usa `LiveViewConfig()` y lo registra |
| `shutdown()` y el worker no termina en `timeout_s` | Se registra un error; la Aplicación sigue cerrando, y Espectrómetro preempta igual al desconectar |
| Menos de 100 líneas por lectura | **Limitación conocida**: el mínimo es un bloque; con `ltm` = 65 535 µs, la vista se actualiza cada 6,6 s |

### Gestión de Estado

`LiveViewSession` expone `state` y `pause_reason`, ambos con `stateChanged`. La sesión guarda además la intención del usuario (`_want_running`): `PAUSED` es «quiere correr y no puede».

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> STARTING: start() con equipo, Processor y reserva libre
    IDLE --> PAUSED: start() sin alguna de esas condiciones
    STARTING --> RUNNING: stream abierto
    STARTING --> PAUSED: Busy, NotConnected o Preempted
    STARTING --> IDLE: otro error
    RUNNING --> PAUSED: preempción o Processor None
    RUNNING --> IDLE: error
    PAUSED --> STARTING: ownerChanged(None), CONNECTED o processorChanged
    STARTING --> STOPPING: stop()
    RUNNING --> STOPPING: stop()
    STOPPING --> IDLE: el worker liberó
    PAUSED --> IDLE: stop()
```

| Estado | Descripción |
|--------|-------------|
| `IDLE` | Detenida por el usuario o por un error. Sin reserva |
| `STARTING` | El worker reserva y abre el stream |
| `RUNNING` | Ciclo en marcha |
| `PAUSED` | Quiere correr, pero no puede. `pause_reason`: `PREEMPTED` (medición en curso o desconexión), `DEVICE_BUSY` (otro dueño no preemptible), `DISCONNECTED` o `NO_PROCESSOR`. Sin reserva. Los gráficos conservan el último frame, atenuados, con el motivo encima |
| `STOPPING` | El worker cierra el stream y libera |

Reglas de transición:

- `start()` solo actúa en `IDLE`, y `stop()` en `STARTING`, `RUNNING` y `PAUSED`. En los demás estados no hacen nada.
- Antes de reservar, la sesión revisa en el hilo de la interfaz `spectrometer.state`, `processing.processor` y `spectrometer.owner`, para no pedir una reserva que va a fallar.
- `capture_background()` solo en `RUNNING`; en otro estado lanza `LiveViewError`.
- `ProcessingEditor` funciona en cualquier estado, incluso sin equipo (`preview()` devuelve `None` en `NO_AXIS`).
- Con `start_on_connect`, `stateChanged(CONNECTED)` en `IDLE` llama a `start()`.

```mermaid
sequenceDiagram
    participant A as AcquisitionSession
    participant S as SpectrometerSession
    participant W as _LiveViewWorker
    participant V as LiveViewSession (GUI)
    A->>S: reserve("acquisition", preemptible=False)
    S-->>W: preemptionRequested (encolada) y marca preemption_requested
    W->>W: libera en ≤ 0,2 s, aunque espere su turno o un crédito
    W->>S: stream.close(), reservation.release()
    W-->>V: paused(PREEMPTED)
    V->>V: PAUSED, aviso «Pausada: medición en curso»
    Note over A,S: medición
    A->>S: release()
    S-->>V: ownerChanged(None)
    V->>W: start(processor, refresh_rate_hz)
    W->>S: reserve("live_view", preemptible=True), open_stream(LIVE)
    W-->>V: running()
```

### Registro de Decisiones

| Decisión | Motivación |
|----------|------------|
| Un worker por sesión, con ciclo en *ticks* de un `QTimer` de disparo único y lecturas de 0,1 s como máximo | El worker atiende entre lecturas su bucle de eventos: recibe `processorChanged` por conexión encolada, la detención y los créditos. Un bucle `while` bloqueante no recibiría esas señales |
| Ritmo sin recuperar atrasos (`turno = inicio + período`) | Un ciclo que va tarde no provoca ráfagas. `read_latest()` ya entrega el bloque más nuevo |
| Liberar ante `preemptionRequested`, además de la marca de la reserva | La marca solo se ve al leer o procesar. Con tasas bajas (0,1 Hz: un turno cada 10 s) o sin crédito, la vista no liberaría antes de que venza el `reserve()` de la medición (5 s por defecto) |
| Control de flujo por créditos, con `MAX_IN_FLIGHT = 2`, devueltos por señal | Acota la cola sin compartir estado con *locks*, como pide la arquitectura. Dos créditos permiten procesar mientras se dibuja. Se descartó un buzón compartido con *lock* |
| Tasa por defecto: 20 Hz | Con la CZT en `complex64` se esperan 16–25 ms de procesamiento: a 20 Hz (50 ms) queda lugar para el dibujo (G1, ≤ 15 ms), y a 30 Hz (33 ms) no hay margen. Se confirma con el benchmark del laboratorio (H1 de [temas abiertos](temas_abiertos.md)) |
| Rango de 0,1 a 60 Hz | Más de 60 Hz no se ve en un monitor común. 0,1 Hz permite una vista de bajo consumo |
| El procesamiento queda en un hilo y no en otro proceso | La contención por el GIL medida es del 25–35 % ([A8](#a8-costo-de-dibujo)). Un proceso aparte suma copias de 1,6–14 MB por frame y complejidad. Se revisa si la PC del laboratorio no cumple B1 |
| Descartar los frames viejos por `resolved is` y graficar siempre con `processed.opd_nm` | Lo pide Procesamiento, y elimina la carrera actual entre el eje y el frame |
| Medias, picos en el borde y resumen calculados en el worker (`LiveFrame`) | El hilo de la interfaz solo dibuja: cuesta 0,2–2 ms por frame fuera de él |
| Interfaz `LivePlot` con registro, opciones en el Model y formulario generado desde `metadata` | Agregar un gráfico es una clase de opciones, una de View y, si acumula historia, un buffer. Una prueba de contrato parametrizada sobre `PLOT_TYPES` lo cubre automáticamente |
| Disposición en grilla en el modelo desde el entregable 1, con la interfaz de una columna | Evita migrar las preferencias en el entregable 2 |
| Traza del pico como línea con cortes y no como dispersión | 62 ms contra 5 ms con 50 000 puntos |
| No borrar la traza al cambiar la configuración: se corta y se marca | La OPD es la misma magnitud con cualquier banda. Hoy se borra, y además se mezclan frames viejos |
| Botón «Aplicar» para la banda y la discretización; el modo de fondo se aplica al elegirlo | Editar la banda pasa por estados intermedios inválidos, como en el panel del espectrómetro. El modo de fondo es una elección discreta que el usuario compara en vivo |
| El modo `reference` solo se habilita con un fondo vigente | Evita C9. Tras capturar, el diálogo propone activarlo |
| Captura del fondo con los frames del ciclo normal | No requiere otra reserva ni otro stream. Los parámetros se fijan con los del primer frame |
| Antialiasing apagado por defecto | Duplica el costo de dibujo |
| Sin escala completa del ADC ni aviso de saturación | El fondo de escala no está verificado (Espectrómetro, A2) |
| `start_on_connect = False` por defecto | Iniciar es explícito, como hoy. Se puede activar en las preferencias |
| Importación diferida por PEP 562 en `live_view/__init__.py` | Importar `hfoct.live_view` y usar el Model no carga `PySide6` ni `pyqtgraph` |
| Preempción directa en `spectrometer.controller` mediante `_PreemptionListener` con referencia débil | Si el hilo de la interfaz está bloqueado, el aviso de preempción llega igual al worker en ≤ 0,2 s sin esperar al bucle de eventos de la GUI |
| Deshabilitar el recolector cíclico durante la ejecución de pruebas Qt (`conftest.py`) y usar `weak_slot` en los menús | Evita violaciones de acceso en Windows cuando el GC cíclico libera ítems de pyqtgraph con ciclos desde otro hilo |

### Temas abiertos

- [ ] **Benchmark integral en la PC del laboratorio** (antes de cerrar el entregable 1). Medir con el simulador y con el equipo la tasa real a 20, 30 y 60 Hz, con `length_opd` = 2048 y 18 000, y el presupuesto G1 (H1 de [temas abiertos](temas_abiertos.md)). Ajustar la tasa por defecto. `bench_live_view.py` lo automatiza en el entregable 2.
- [x] **Cancelación de `read_latest()`.** Resuelto en [espectrometro.md](espectrometro.md#framestream): `read_latest(timeout_s, cancel)` acepta `cancel`, y un `ReadTimeoutError` con un `timeout_s` menor que el período de bloque se registra en nivel `DEBUG`.
- [ ] **Fondo con el brazo destapado** (entregable 2). Detectar franjas en el fondo capturado: procesarlo con `background_mode = "none"` y avisar si tiene un pico claro dentro de la banda.
- [x] **Persistencia del fondo.** Decidido por el usuario el 2026-11-27: no se persiste, porque depende de la alineación del día; solo se recuerda `capture_blocks` ([`LiveViewConfig`](#liveviewconfig)).
- [x] **Preferencias con `background_mode = "reference"` al arrancar.** Resuelto en [procesamiento.md](procesamiento.md#manejo-de-errores-y-tolerancia-a-fallos): S4 cubre el arranque sin fondo (pasa a `"none"` con un aviso), y `preview()` no verifica C9.
- [ ] **Aviso de saturación y escala completa del ADC**, cuando Espectrómetro verifique la alineación de bits (su entregable 2).
- [ ] **Mostrar la medición en curso.** Con el modelo de reservas, la vista no lee durante una medición. Recomendación: que Adquisición emita una vista previa de sus `ProcessedFrame` y que la Aplicación la conecte a `LiveViewSession`, sin que los módulos se conozcan. Entregable 3.
- [ ] **Modo continuo** (entregable 3). Procesar todas las líneas para una traza sin huecos y el espectrograma requiere `read_available()` (Espectrómetro, entregable 2) y un procesamiento más rápido que el *line rate* (B2 de Procesamiento).
- [ ] **Espectrograma del pico** (entregable 3). Una columna por frame con `|FFT(peak_opd − media)|` de sus 100 líneas: resolución `1/(100·T)` hasta `1/(2T)` (100 Hz a 5 kHz con `ltm` = 100 µs). Sirve solo si el paso de OPD es fino frente a la amplitud del movimiento, por la cuantización del pico.
- [ ] **Pico interpolado** (Procesamiento, entregable 2). Cuando llegue, la traza lo usa sin cambios; revisar el rótulo.

## Diseño de Interfaces

### Interfaces Internas

Se reexportan en `hfoct/live_view/__init__.py`: `LiveViewSession`, `ProcessingEditor`, `LiveView`, `LiveViewConfig`, `PlotSlot`, `PlotOptions` y derivadas, `PLOT_OPTIONS`, `DEFAULT_PLOTS`, `MAX_ROWS`, `MAX_COLS`, `LineChoice`, `LiveFrame`, `FrameTiming`, `EdgeSummary`, `make_live_frame`, `Pacer`, `BackgroundCapture`, `CaptureProgress`, `LiveMonitor`, `LiveStats`, `RateLimit`, `Notice`, `NoticeAction`, `NoticeKind`, `Severity`, `build_notices`, `PeakTraceBuffer`, `TraceWindow`, `YRangeTracker`, `ProcessingDraft`, `LivePlot`, `register_plot`, `PLOT_TYPES`, `LiveViewError` y `LiveViewConfigError`.

#### `LiveViewSession`: propiedades

| Propiedad | Tipo | Señal | Descripción |
|-----------|------|-------|-------------|
| `state` | `LiveViewSession.State` | `stateChanged` | Ver [Gestión de Estado](#gestión-de-estado) |
| `pause_reason` | `LiveViewSession.PauseReason \| None` | `stateChanged` | Motivo en `PAUSED`; `None` en otros estados |
| `config` | `LiveViewConfig` | `configChanged` | Tasa, gráficos y opciones |
| `stats` | `LiveStats \| None` | `statsChanged` | Último *snapshot*; `None` fuera de `RUNNING` |
| `notices` | `tuple[Notice, ...]` | `noticesChanged` | Avisos vigentes, ordenados por severidad |
| `capture` | `CaptureProgress \| None` | `captureChanged` | `(done, total, restarted)` durante una captura del fondo |
| `last_frame` | `LiveFrame \| None` | `frameReady` | Último frame aceptado |
| `editor` | `ProcessingEditor` | — | Editor del procesamiento, creado por la sesión |
| `error_message` | `str` | `errorOccurred` | Último error, en español |

#### `LiveViewSession`: métodos

| Método | Hilo | Propósito | Errores |
|--------|------|-----------|---------|
| `LiveViewSession(spectrometer: SpectrometerSession, processing: ProcessingSession, config: LiveViewConfig \| None = None, parent: QObject \| None = None)` | GUI | Crea el worker y su `QThread`, y conecta las señales de las dos sesiones | — |
| `start() -> None` | GUI, no bloquea | Inicia o deja la vista en `PAUSED` | — |
| `stop() -> None` | GUI, no bloquea | Detiene y libera; cancela la captura | — |
| `set_refresh_rate(rate_hz: float) -> None` | GUI | Cambia la tasa desde el ciclo siguiente y emite `configChanged` | `LiveViewConfigError` |
| `set_config(config: LiveViewConfig) -> None` | GUI | Reemplaza la configuración completa (gráficos, tasa, opciones) | `LiveViewConfigError` |
| `set_plot_options(slot_id: str, options: PlotOptions) -> None` | GUI | Atajo para una ranura | `LiveViewConfigError` si no existe o el tipo no coincide |
| `acknowledge_frame(frame: LiveFrame, drawn_s: float) -> None` | GUI | La llama la View tras dibujar: devuelve el crédito y alimenta `LiveMonitor` | — |
| `capture_background(n_blocks: int \| None = None, *, activate: bool = True) -> None` | GUI, no bloquea | [A5](#a5-captura-del-fondo); `None` usa `config.capture_blocks` | Fuera de `RUNNING` → `LiveViewError`; rango → `LiveViewConfigError` |
| `cancel_capture() -> None` | GUI | Cancela la captura en curso | — |
| `clear_background() -> None` | GUI | `processing.set_background(None)` | — |
| `shutdown(timeout_s: float = 2.0) -> None` | GUI; bloquea hasta `timeout_s` | Desconecta las señales de las otras sesiones, para no reanudarse después; emite `stop` encolado, y luego `QThread.quit()` y `wait(timeout_s)`. El worker libera la reserva en su `_teardown()`. La Aplicación la llama cuando ya terminó la medición y antes de `spectrometer.shutdown()` ([cierre](arquitectura.md#ventana-principal)) | — |

#### `LiveViewSession`: señales

| Señal | Argumentos | Descripción |
|-------|------------|-------------|
| `stateChanged` | `object` (`State`) | Cambió el estado o el motivo de pausa |
| `configChanged` | `object` (`LiveViewConfig`) | Cambió la configuración de la vista |
| `frameReady` | `object` (`LiveFrame`) | Frame aceptado para dibujar. La View debe llamar a `acknowledge_frame()` |
| `statsChanged` | `object` (`LiveStats`) | Nuevo *snapshot*, cada 0,5 s |
| `noticesChanged` | `object` (`tuple[Notice, ...]`) | Cambió el conjunto de avisos |
| `captureChanged` | `object` (`CaptureProgress \| None`) | Progreso, reinicio o fin de la captura |
| `errorOccurred` | `str` | Error, en español |

#### `_LiveViewWorker` (interno)

Vive en el hilo de la vista. Todas sus entradas son *slots* conectados con conexión encolada.

| Entrada | Efecto | Salida |
|---------|--------|--------|
| `start(processor, rate_hz)` | `reserve("live_view", preemptible=True)`, `open_stream(StreamProfile.LIVE)` y primer *tick* | `running()`, o `paused(reason)` / `failed(str)` |
| `on_preemption_requested(owner)` | Conectado a `spectrometer.preemptionRequested`. Si `owner == "live_view"`, cancela la captura y llama a `_teardown()`, aunque espere su turno o un crédito | `paused(PREEMPTED)` |
| `stop()` | Cancela la captura, `_teardown()` | `stopped()` |
| `set_processor(processor)` | Conectado a `processing.processorChanged`; vale desde el ciclo siguiente | `paused(NO_PROCESSOR)` si es `None` en marcha |
| `set_rate(rate_hz)` | Cambia `Pacer.period_s` | — |
| `grant_credit()` | Crédito + 1; reprograma el *tick* si esperaba | — |
| `start_capture(n_blocks)` / `cancel_capture()` | [A5](#a5-captura-del-fondo) | `captureProgress(int, int, bool)`, `captureFinished(object)`, `captureFailed(str)` |
| *tick* | [A1](#a1-ritmo-del-ciclo): leer, procesar y armar `LiveFrame` | `frameReady(object)` |

#### `ProcessingEditor`

| Miembro | Hilo | Descripción |
|---------|------|-------------|
| `draft: ProcessingDraft` / `draftChanged` | GUI | Borrador; empieza igual a `processing.config` |
| `edit(draft: ProcessingDraft) -> None` | GUI | Guarda el borrador y calcula `preview` e `issue` con `processing.preview()` |
| `preview: ResolvedConfig \| None` / `previewChanged` | GUI | Valores derivados y `warnings` del borrador; `None` sin eje o con error |
| `issue: tuple[str, str] \| None` / `previewChanged` | GUI | `(campo, mensaje)` del error de validación |
| `dirty: bool` | GUI | El borrador difiere de lo aplicado |
| `apply() -> None` | GUI, ≤ 5 ms | `processing.set_config(draft.to_config(processing.config.background_mode))`. Si lanza `ProcessingConfigError` o `LiveViewConfigError`, guarda `issue` y no cambia nada |
| `revert() -> None` | GUI | Vuelve el borrador a `processing.config` |
| `reset_band() -> None` | GUI | `processing.reset_band()` y actualiza el borrador |
| `set_background_mode(mode: str) -> None` | GUI | `processing.set_config(replace(processing.config, background_mode=mode))`; con `"reference"` sin fondo, el control está deshabilitado (C9) |
| `background_available: bool` / `backgroundChanged` | GUI | `processing.background is not None` |

El editor sigue `processing.configChanged` y `backgroundChanged`. Si el borrador no tiene cambios, se reemplaza; si los tiene, se conservan y se avisa «La configuración cambió desde otro lugar».

#### `LivePlot` (View)

```python
class LivePlot(ABC):
    kind: ClassVar[str]                       # "transform"
    title: ClassVar[str]                      # "Transformada (OPD)"
    options_type: ClassVar[type[PlotOptions]]

    def __init__(self, options: PlotOptions) -> None: ...
    @property
    def item(self) -> pg.GraphicsItem: ...    # lo que PlotArea agrega a la grilla
    def set_options(self, options: PlotOptions) -> None: ...
    def on_resolved(self, resolved: ResolvedConfig | None) -> None: ...   # ejes, marcas de banda
    def update(self, frame: LiveFrame) -> None: ...   # GUI; objetivo ≤ 5 ms
    def clear(self) -> None: ...
    def set_paused(self, reason: str | None) -> None: ...   # atenuar y mostrar el motivo
```

- `register_plot(cls)` agrega la clase a `PLOT_TYPES`, y su `options_type` debe estar en `PLOT_OPTIONS` (Model).
- `options_form(options) -> QWidget` arma el formulario desde los `metadata` de los campos.
- **Contrato** (verificado en `test_plots.py` para cada tipo registrado):
  - `update()` acepta un frame de 0 líneas, picos `NaN` y picos en el borde;
  - `update()` no guarda referencias más allá de su historia acotada;
  - `clear()` vacía la historia;
  - las opciones hacen ida y vuelta por `to_dict()` y `from_dict()`.

### Interfaces Externas

| Sistema | Relación | Implicación |
|---------|----------|-------------|
| Espectrómetro: `SpectrometerSession` | Usa `reserve("live_view", preemptible=True)` desde el worker; `state`, `owner` y `info`; señales `stateChanged`, `ownerChanged`, `infoChanged` y `preemptionRequested` (encolada al worker) | Sin interfaces nuevas. La señal hace que el worker libere aunque esté esperando su turno o un crédito; la marca de la reserva cubre la lectura en curso |
| Espectrómetro: reserva y stream | `open_stream(StreamProfile.LIVE)`, `read_latest(timeout_s=0.1)`, `status().skipped_lines_total`, `lines_per_frame`, `settings`, `close()`, `release()`, `preemption_requested`, `info.camera_id` | Los descartes por frame se derivan de un contador acumulado (`status()`, entregable 1 de Espectrómetro) |
| Procesamiento: `ProcessingSession` | `processor`, `resolved`, `config`, `background`; `set_config()`, `preview()`, `reset_band()`, `set_background()`; señales `processorChanged` (encolada al worker), `configChanged`, `backgroundChanged`, `errorOccurred` | El worker usa `processor.process()`; la interfaz compara `resolved` con `is` |
| Procesamiento: Model | `Processor.axis.wavelength_nm`, `ProcessedFrame` (`peak_index`, `resolved`, `background_stale`), `BackgroundReference.from_lines()`, `ProcessingConfig.with_opd_step()`, `ProcessingConfigError.field` | Sin cambios pedidos |
| Adquisición | Ninguna directa. La pausa por preempción y la reanudación con `ownerChanged(None)` | Conviene que Adquisición mantenga una sola reserva por barrido: si libera entre puntos, la vista reserva y la vuelven a preemptar |
| Aplicación | Compone `LiveViewSession(spectrometer, processing, config)` y aloja `LiveView(session)` en la pestaña. Persiste `config.to_dict()`. Muestra `stats.achieved_hz` en la barra de estado. Llama a `shutdown()` antes de desconectar | Orden del cierre asíncrono de la [arquitectura](arquitectura.md#ventana-principal): medición, vista, espectrómetro. La barra de estado muestra Hz, como la arquitectura |
| pyqtgraph 0.14 | `PlotDataItem` (`connect="finite"`, *downsampling*, `clipToView`), `ImageItem`, `GraphicsLayout` | Fijar la versión menor; `enableAutoSIPrefix(False)` |
| Qt `offscreen` (pruebas, capturas) | Sin fuentes en Windows | `QT_QPA_FONTDIR` en `conftest.py` y en `capture_live_view.py` |

### Interfaces de Usuario

#### Pestaña Vista en vivo

Va en la pestaña *Vista en vivo* de la [ventana principal](arquitectura.md#ventana-principal). El panel del espectrómetro queda a la izquierda; el panel de procesamiento, a la derecha y plegable.

![Captura de la pestaña Vista en vivo con el simulador](img/live_view.png)

```text
┌ Vista en vivo ────────────────────────────────────────────────────────────────────────┐
│ [▶ Iniciar]  Tasa [ 20 ] Hz (cada 50 ms)   Real 19,7 Hz · proc. 31 ms (p95 45) ·      │
│              dibujo 9 ms · edad 48 ms · cobertura 20 %   Pico 1 980,3 µm (prof. 990,2) │
├───────────────────────────────────────────────────────────────────────────────────────┤
│ (!) El 100 % de los picos cae en el borde inferior (20,1 µm): suele ser el faldón de  │
│     DC. Tapa el brazo de muestra y captura el fondo, o sube la OPD mínima.            │
│                                                            [Capturar fondo…]  [×]     │
├──────────────────────────────────────────────────────────┬────────────────────────────┤
│  Señal cruda                           [⚙]               │  Procesamiento         [«] │
│  ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~            │  (ver el panel)            │
│  Transformada (OPD)                    [⚙]               │                            │
│  ______/\_____________ (marcador del pico)               │                            │
│  Pico de cada línea (últimos 5 s)      [⚙]               │                            │
│  ‾‾\__/‾‾\__/‾‾  (rojo: picos en el borde)               │  [Gráficos…]               │
└──────────────────────────────────────────────────────────┴────────────────────────────┘
```

| Control | Acción |
|---------|--------|
| «Iniciar» / «Detener» | `start()` / `stop()`. En `PAUSED` dice «Detener» y muestra el motivo: «Pausada: medición en curso», «Esperando el espectrómetro». El texto de `PREEMPTED` depende de quién preemptó (`spectrometer.owner`): «Pausada: medición en curso» con `"acquisition"` y «Pausada: desconectando el espectrómetro» con `"spectrometer"` |
| «Tasa» (Hz) | `set_refresh_rate()`. Muestra el período en ms al lado |
| Barra de rendimiento | `stats`: tasa real, `processing_ms` y p95, `gui_ms`, `age_ms`, `coverage`. La tasa real va en color de aviso con `below_target`. Pico de la última línea en µm, con la profundidad (OPD/2) entre paréntesis |
| Barra de avisos | `notices`, uno por renglón, con el botón de su `action`: `CAPTURE_BACKGROUND` abre el diálogo de captura; `USE_BACKGROUND` llama a `editor.set_background_mode("reference")`; `EDIT_BAND` enfoca la OPD mínima o máxima; `LOWER_RATE` enfoca la tasa. «×» oculta el aviso hasta que cambie su contenido |
| «⚙» de cada gráfico | Formulario de sus opciones; `set_plot_options()` |
| Menú contextual de cada gráfico | «Limpiar» (`clear()`), «Autoescala» y «Exportar imagen…» (el de pyqtgraph) |

#### Panel de procesamiento

```text
┌ Procesamiento ─────────────────────────────┐
│ Banda de análisis (OPD)                    │
│  Mínima µm   [   20,10 ] ☑ auto (piso DC)  │
│  Máxima µm   [ 6813,10 ] ☑ auto            │
│ Discretización  (•) bins  ( ) paso         │
│  Bins        [ 2048 ]  ☑ auto              │
│  Paso nm     [ 3317,0 ]                    │
│ ▸ Avanzado: factor DC [2,0] · FWHM fuente  │
│ ─ Derivados ─────────────────────────────  │
│  Paso           3 317 nm/bin (2 048 bins)  │
│  Resolución axial (FWHM)        10,05 µm   │
│  OPD máxima     6 813 µm (prof. 3 407 µm)  │
│  Bin natural 8,32 µm · piso de DC 20,1 µm  │
│  (!) W1/W2 del borrador                    │
│ [Aplicar]  [Revertir]  [Banda completa]    │
│ ─ Resta de fondo ────────────────────────  │
│  Modo [Referencia        ▾]                │
│  Fondo: 14:32 · 1000 líneas · int 90 µs ·  │
│         ltm 100 µs · img0                  │
│  [Capturar fondo…]  [Borrar]               │
└────────────────────────────────────────────┘
```

| Control | Acción |
|---------|--------|
| Campos de banda, bins, paso y avanzados | `editor.edit(draft)`, con la conversión µm→nm en la View. Con «auto», el campo queda en `None` y muestra el valor de `preview`. Rango de la OPD máxima: hasta `preview.max_opd_limit_nm` |
| «bins» / «paso» | Cambia `discretization`. En modo paso, la banda pasa a explícita con los valores resueltos |
| Derivados | `editor.preview`: `opd_step_nm`, `length_opd`, `axial_resolution_nm`, `max_opd_limit_nm` y `max_depth_nm`, `natural_bin_nm`, `dc_floor_nm` y `warnings`. Si no hay equipo, «Conecta el espectrómetro para ver los valores derivados» |
| Error de validación | `editor.issue`: borde rojo en el campo indicado y el mensaje debajo. «Aplicar» queda deshabilitado |
| «Aplicar» (o Enter) / «Revertir» / «Banda completa» | `editor.apply()` / `revert()` / `reset_band()`. «Aplicar» se resalta con `dirty` |
| «Modo» | `editor.set_background_mode()`: «Sin resta», «Referencia» (deshabilitado sin fondo) y «Media por bloque». Esta última tiene la descripción «Resta la media de cada bloque de 100 líneas. Solo si el reflector se mueve dentro del bloque; con el espejo quieto borra la señal» |
| Estado del fondo | `processing.background`: hora, `n_lines`, parámetros y `camera_id`. Si no coincide con los parámetros vigentes del espectrómetro, se muestra «desactualizado» |
| «Capturar fondo…» / «Borrar» | Abre el diálogo de captura / `clear_background()`. «Capturar» solo en `RUNNING` |

#### Diálogo Captura del fondo

```text
┌ Captura del fondo ─────────────────────────────┐
│ 1. Tapa el brazo de muestra.                   │
│ 2. Bloques a promediar [ 10 ] (1000 líneas,    │
│    unos 0,5 s a la tasa actual)                │
│ ☑ Activar la resta con este fondo              │
│ ▓▓▓▓▓▓░░░░ 6/10                                │
│                    [Cancelar]  [Capturar]      │
└────────────────────────────────────────────────┘
```

| Control | Acción |
|---------|--------|
| «Bloques» | Estimación de duración: `n / stats.achieved_hz` |
| «Capturar» | `capture_background(n, activate=…)`. El progreso viene de `captureChanged`. Al terminar, el diálogo se cierra y recuerda destapar el brazo |
| «Cancelar» | `cancel_capture()` |

#### Diálogo Gráficos

En el entregable 1 es una lista: cada fila tiene una casilla de visibilidad, el nombre del gráfico y los botones «Subir» y «Bajar». «Aceptar» llama a `set_config()` con las ranuras reordenadas en una columna. En el entregable 2 se agregan:

- una grilla de hasta 4 × 3, con fila, columna y tramos por ranura;
- disposiciones predefinidas: «Columna», «Grilla 2 × 2» y «Principal + laterales»;
- «Agregar gráfico», que elige un tipo de `PLOT_TYPES`, incluso uno ya presente con otras opciones;
- «Quitar».
