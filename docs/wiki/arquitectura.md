---
title: Arquitectura
status: Revisado
date: 2026-11-27
version: 0.2
---

# Arquitectura de high-frequency-oct

- [Introducción](#introducción)
- [Módulos](#módulos)
- [Capas](#capas)
- [Tipos compartidos](#tipos-compartidos)
- [Acceso al espectrómetro](#acceso-al-espectrómetro)
- [Modelo de hilos](#modelo-de-hilos)
- [Ventana principal](#ventana-principal)
- [Errores y registro](#errores-y-registro)
- [Persistencia](#persistencia)
- [Estructura del repositorio](#estructura-del-repositorio)
- [Convenciones](#convenciones)
- [Glosario](#glosario)
- [Registro de Decisiones](#registro-de-decisiones)
- [Temas abiertos](#temas-abiertos)

---

## Introducción

**high-frequency-oct** es una aplicación de escritorio para hacer mediciones de OCT de dominio de Fourier (OCT-FD) en el tiempo con un espectrómetro Wasatch Photonics Cobra 2048, conectado por Camera Link a una placa NI PCIe-1433 y controlado con `pylablib` (`IMAQ`). Permite ver la señal en tiempo real y ejecutar barridos de *line time* que guardan los datos para analizarlos en notebooks.

Este documento fija lo que comparten los módulos: sus responsabilidades, los tipos de datos que se pasan, el acceso al espectrómetro, los hilos y las convenciones. Cada módulo tiene su SDS (basada en [template.md](template.md)), que detalla su diseño sin contradecir este documento. Si una SDS necesita cambiar algo de acá, se cambia primero acá.

**Alcance.**

- Funciona con el equipo real o con un **simulador** que fabrica interferogramas. Todo lo que hace la aplicación tiene que poder probarse con el simulador.
- Corre en la PC del laboratorio con Windows, Python 3.14 y NI-IMAQ.
- Quedan fuera:
  - el análisis de los datos, que se hace en notebooks (la aplicación solo les da funciones de carga y de procesamiento);
  - el control de otros equipos (motores, fuentes);
  - la integración con gfa-lib.

## Módulos

| Módulo | Paquete | Responsabilidad | Depende de | SDS |
|--------|---------|-----------------|------------|-----|
| Espectrómetro | `hfoct.spectrometer` | Conectar el Cobra 2048, aplicar los parámetros del sensor, leer frames y arbitrar quién lo usa. Incluye el simulador | — | [espectrometro.md](espectrometro.md) |
| Procesamiento | `hfoct.processing` | Pasar de la señal cruda a la transformada: λ→k, remuestreo, `zoom_fft`, picos. Guarda la configuración de procesamiento vigente | Espectrómetro (solo tipos) | [procesamiento.md](procesamiento.md) |
| Visualización | `hfoct.live_view` | Bucle en vivo y gráficos configurables | Espectrómetro, Procesamiento | [visualizacion.md](visualizacion.md) |
| Adquisición | `hfoct.acquisition` | Configurar, ejecutar y guardar mediciones y barridos | Espectrómetro, Procesamiento | [adquisicion.md](adquisicion.md) |
| Aplicación | `hfoct.app` | Ventana principal, composición de los módulos, preferencias y registro | Todos | Este documento |

```mermaid
flowchart BT
    esp[Espectrómetro]
    proc[Procesamiento]
    vis[Visualización]
    adq[Adquisición]
    app[Aplicación]
    proc -.->|tipos| esp
    vis --> esp
    vis --> proc
    adq --> esp
    adq --> proc
    app --> esp
    app --> proc
    app --> vis
    app --> adq
```

Reglas de dependencia:

- **Solo hacia abajo.** Visualización y Adquisición **no se conocen entre sí**. Se coordinan a través de la [reserva del espectrómetro](#acceso-al-espectrómetro).
- **Solo por la API pública.** Un módulo importa de otro únicamente lo que este reexporta en su `__init__.py` (`from hfoct.spectrometer import Frame`), nunca sus archivos internos.
- **El Model de Procesamiento no depende del hardware.** Usa los tipos de Espectrómetro (`Frame`), pero nunca un driver ni una sesión, para poder usarse desde las notebooks sin equipo. Solo `ProcessingSession` (ViewModel) conoce a `SpectrometerSession`, y únicamente por `info` e `infoChanged`, para seguir el eje λ.

## Capas

Cada módulo se organiza en capas inspiradas en MVVM. Una capa solo conoce a la de abajo.

| Capa | Tecnología | Responsabilidad | Regla |
|------|------------|-----------------|-------|
| View | PySide6 `QWidget` + pyqtgraph | Pantallas, controles y gráficos | No contiene lógica: muestra propiedades de la sesión, conecta señales y llama métodos |
| ViewModel | PySide6 `QObject` (`<Modulo>Session`) | Estado observable, acciones e hilos de trabajo | No crea widgets. Sus métodos públicos no bloquean el hilo de la interfaz |
| Model | Python puro (`dataclass`, numpy, scipy) | Datos, validación, cálculo, persistencia | **No importa Qt.** Se testea sin `QApplication` |
| Infraestructura | `pylablib`, sistema de archivos | Acceso a hardware y a disco | Detrás de una interfaz (`Protocol`) para poder reemplazarla por el simulador o un doble de prueba |

**Uso sin interfaz.** Cuando la lógica de un módulo vale también para scripts (conectar, reservar y leer; ejecutar un barrido; cargar datos), vive en un objeto del Model sin Qt, y la sesión lo envuelve: agrega los hilos y convierte sus avisos en señales. Espectrómetro lo hace con `SpectrometerController`.

La composición la hace la Aplicación al arrancar:

```python
driver = SimulatedDriver() if args.sim else CobraDriver()
spectrometer = SpectrometerSession(driver)
processing = ProcessingSession(spectrometer)   # sigue el eje λ del equipo conectado
live_view = LiveViewSession(spectrometer, processing)
acquisition = AcquisitionSession(spectrometer, processing)
```

## Tipos compartidos

Son los contratos entre módulos. Cada tipo pertenece a un módulo, que lo define y lo documenta en su SDS. El dueño **puede agregar campos**, pero renombrar, quitar o cambiar unidades requiere actualizar antes este documento.

Todos son `dataclass(frozen=True)`, y sus arreglos se marcan como de solo lectura (`array.flags.writeable = False`) al crearse. Así pueden pasar de un hilo a otro sin copias ni bloqueos. Los que contienen arreglos se declaran con `eq=False`, porque el `==` de un dataclass con `ndarray` lanza un error.

```mermaid
classDiagram
    direction LR

    class SensorSettings {
        <<Espectrómetro>>
        +gain: int
        +offset: int
        +integration_time_us: int
        +line_time_us: int
        +line_rate_hz: float
        +bit_depth: int
        +block_period_s(L) float
        +read_duration_s(n_lines, L) float
    }
    class SpectrometerInfo {
        <<Espectrómetro>>
        +camera_id: str
        +model: str
        +n_pixels: int
        +wavelength_nm: ndarray
        +calibration: tuple~float~
        +calibration_source: str
        +calibration_date: str | None
        +lines_per_frame: int
        +bits_per_pixel: int
        +grabber_serial: str | None
        +max_read_lines: int
    }
    class Frame {
        <<Espectrómetro>>
        +lines: ndarray
        +line_times_s: ndarray
        +settings: SensorSettings
        +lost_lines: int
        +sequence: int
    }
    class ProcessingConfig {
        <<Procesamiento>>
        +min_opd_nm: float | None
        +max_opd_nm: float | None
        +length_opd: int | None
        +dc_rejection_factor: float
        +source_fwhm_nm: float | None
        +background_mode: str
    }
    class BackgroundReference {
        <<Procesamiento>>
        +counts: ndarray
        +n_lines: int
        +settings: SensorSettings
        +camera_id: str
        +captured_at: str
    }
    class ProcessedFrame {
        <<Procesamiento>>
        +frame: Frame
        +opd_nm: ndarray
        +spectra: ndarray
        +peak_opd_nm: ndarray
        +peak_amplitude: ndarray
        +peak_index: ndarray
        +resolved: ResolvedConfig
        +background_stale: bool
    }

    Frame --> SensorSettings
    ProcessedFrame --> Frame
    BackgroundReference --> SensorSettings
```

### Del Espectrómetro

| Campo | Tipo | Descripción |
|-------|------|-------------|
| `SensorSettings.gain` | `int` | Ganancia del sensor, de 0 a 255. El manual no documenta su efecto; ver [espectrometro.md](espectrometro.md#temas-abiertos) |
| `SensorSettings.offset` | `int` | *Offset* del sensor, de 0 a 255. Su efecto tampoco está documentado |
| `SensorSettings.integration_time_us` | `int` | Tiempo de integración (`int`), de 1 a 32 767 µs. El manual pide que sea al menos 2 µs menor que el *line time*: `int ≤ ltm − 2` |
| `SensorSettings.line_time_us` | `int` | *Line time* (`ltm`), de 25 a 65 535 µs: como máximo, 40 000 líneas/s. El manual admite 22 µs, pero el equipo da error con menos de 25 (medido en el laboratorio) |
| `SensorSettings.line_rate_hz`, `.bit_depth` | propiedades: `float`, `int` | *Line rate* (`1e6 / line_time_us`) y profundidad de bit según el *line rate* (12, 11 o 10) |
| `SensorSettings.block_period_s(L)`, `.read_duration_s(n_lines, L)` | métodos, `float` | Duración en s de un bloque y de una lectura de `n_lines` líneas, redondeada a bloques completos |
| `SpectrometerInfo.camera_id` | `str` | Identificador IMAQ, o `"sim"` para el simulador |
| `SpectrometerInfo.model` | `str` | Nombre legible del equipo |
| `SpectrometerInfo.n_pixels` | `int` | Píxeles espectrales (2048) |
| `SpectrometerInfo.wavelength_nm` | `ndarray (n_pixels,)` | Longitud de onda calibrada de cada píxel, creciente con el índice |
| `SpectrometerInfo.calibration` | `tuple[float, ...]` | Coeficientes del polinomio píxel→λ, para guardarlos con los datos |
| `SpectrometerInfo.calibration_source`, `.calibration_date` | `str`, `str \| None` | Origen y fecha ISO 8601 de la calibración, para guardarlos con los datos |
| `SpectrometerInfo.lines_per_frame` | `int` | `L`, líneas por [bloque](#glosario), leído del grabber al conectar |
| `SpectrometerInfo.bits_per_pixel`, `.grabber_serial` | `int`, `str \| None` | Bits por píxel que informa el grabber y número de serie de la placa (`None` en el simulador) |
| `SpectrometerInfo.max_read_lines` | `int` | Máximo de líneas de un `read_lines()` según el presupuesto de memoria (524 288 con 2 GiB), para planificar sin reservar |
| `Frame.lines` | `ndarray (n_lines, n_pixels)`, `uint16` | Irradiancia por línea y píxel, en cuentas. `n_lines` es cualquier cantidad de líneas consecutivas: uno o más [bloques](#glosario) |
| `Frame.line_times_s` | `ndarray (n_lines,)` | Fin del período de cada línea, en segundos, en el reloj monotónico del host (`time.perf_counter()`). El hardware no fecha las líneas: los instantes se reconstruyen a partir del índice de línea (ver [espectrometro.md](espectrometro.md#a6-reconstrucción-de-tiempos)) |
| `Frame.settings` | `SensorSettings` | Parámetros vigentes durante la lectura. Un `Frame` nunca mezcla dos configuraciones |
| `Frame.lost_lines` | `int` | Líneas sobrescritas en el *ring buffer* antes de leerse, entre el `Frame` anterior de la misma lectura y la última línea de este, incluidos los huecos internos |
| `Frame.sequence` | `int` | Número correlativo del `Frame` dentro de la lectura en curso |

Los límites de `SensorSettings` vienen del manual del Cobra 2048 (§2.3 y Tabla 1), salvo el `ltm` mínimo, que se midió en el laboratorio. La SDS de Espectrómetro los cita y define cómo se validan.

#### Referencia de tiempo

Se usan dos relojes, porque ninguno sirve solo:

- `time.perf_counter()` es monotónico y de alta resolución, pero su origen es arbitrario;
- `time.time()` da la fecha real, pero puede saltar por la sincronización del reloj del sistema.

Por eso:

- **En memoria**, todos los instantes (`Frame.line_times_s`) usan `perf_counter`.
- **Al iniciar cada medición**, Adquisición lee los dos relojes uno tras otro y guarda el par (`started_at`, `perf_counter_at_start_s`). Al terminar toma otro par (`finished_at`, `perf_counter_at_end_s`).
- **En los archivos**, los instantes se guardan en segundos desde el inicio de la medición (`t − perf_counter_at_start_s`, `float64`). `started_at` y `finished_at` se guardan en ISO 8601 con zona horaria.
- **Para la fecha real** de una línea se usa `started_at + t`. El par final permite estimar la deriva entre los dos relojes y detectar un salto del reloj del sistema durante la medición.

### Del Procesamiento

| Campo | Tipo | Descripción |
|-------|------|-------------|
| `ProcessingConfig.min_opd_nm` | `float \| None` | Borde inferior de la banda de análisis. `None` usa `dc_rejection_factor × resolución axial` |
| `ProcessingConfig.max_opd_nm` | `float \| None` | Borde superior de la banda. `None` usa la OPD máxima sin aliasing (6,81 mm con la calibración actual) |
| `ProcessingConfig.length_opd` | `int \| None` | Discretización en profundidad: cantidad de bins de la transformada. `None` usa `n_pixels` |
| `ProcessingConfig.dc_rejection_factor` | `float` | Múltiplo de la resolución axial que se excluye para evitar el término de DC (por defecto 2.0) |
| `ProcessingConfig.source_fwhm_nm` | `float \| None` | FWHM del espectro de la fuente en λ, para calcular la resolución axial. `None` usa la resolución que limita el detector |
| `ProcessingConfig.background_mode` | `str` | Resta de fondo antes de transformar: `"none"` (por defecto), `"reference"` (resta un `BackgroundReference`) o `"frame_mean"` (resta la media por píxel en ventanas consecutivas de `L` = 100 líneas, un bloque) |
| `BackgroundReference.counts` | `ndarray (n_pixels,)` | Espectro de fondo por píxel, en cuentas, capturado con el brazo de muestra tapado |
| `BackgroundReference.n_lines`, `.settings`, `.camera_id`, `.captured_at` | | Líneas promediadas, parámetros del sensor y equipo de la captura, y fecha ISO 8601 con zona horaria |
| `ProcessedFrame.frame` | `Frame` | Frame de origen |
| `ProcessedFrame.opd_nm` | `ndarray (length_opd,)` | Eje OPD de la banda, alineado bin a bin con `spectra` |
| `ProcessedFrame.spectra` | `ndarray (n_lines, length_opd)` | Módulo de la transformada de cada línea |
| `ProcessedFrame.peak_opd_nm` | `ndarray (n_lines,)` | OPD del pico dominante de cada línea |
| `ProcessedFrame.peak_amplitude` | `ndarray (n_lines,)` | Amplitud de ese pico |
| `ProcessedFrame.peak_index` | `ndarray (n_lines,)` | Índice del pico en `opd_nm`. Permite detectar los picos que caen en el borde de la banda |
| `ProcessedFrame.resolved` | `ResolvedConfig` | Configuración concreta con la que se calculó, con sus valores derivados (ver [procesamiento.md](procesamiento.md#resolvedconfig-frozen)) |
| `ProcessedFrame.background_stale` | `bool` | El fondo de referencia se capturó con otros parámetros del sensor |

El cálculo lo hace `Processor(wavelength_nm, config, background=None)` con `process(frame) -> ProcessedFrame`. Para las notebooks, `spectra(lines)`, `peaks(spectra)` y `peaks_from_lines(lines)` aceptan arreglos sueltos; el último conserva solo los picos, con memoria acotada. `Processor` es un objeto del Model, inmutable: precalcula lo que depende de la configuración y se reemplaza por uno nuevo cuando esta cambia.

### Estado compartido de la aplicación

| Qué | Dónde vive | Quién lo cambia | Quién lo lee |
|-----|------------|-----------------|--------------|
| Equipo conectado (`SpectrometerInfo`) y parámetros vigentes (`SensorSettings`) | `SpectrometerSession` | Panel del espectrómetro; Adquisición durante una medición | Todos |
| Configuración de procesamiento vigente (`ProcessingConfig`) y su `Processor` | `ProcessingSession` | Visualización; la propia `ProcessingSession` al restablecer la banda o desactivar la resta de fondo (S1 y S4 de [procesamiento.md](procesamiento.md#manejo-de-errores-y-tolerancia-a-fallos)) | Visualización; Adquisición (copia al iniciar una medición) |
| Fondo de referencia vigente (`BackgroundReference`) | `ProcessingSession` | Visualización (captura desde la vista en vivo). Adquisición captura un fondo por cada configuración del sensor del barrido y, al terminar, deja como vigente solo el que coincide con los parámetros restaurados. `ProcessingSession` lo borra ante un equipo nuevo (S4) | Los mismos; Adquisición guarda sus fondos con cada medición |

Cada propiedad tiene su señal (`infoChanged`, `settingsChanged`, `configChanged`, `backgroundChanged`).

## Acceso al espectrómetro

El espectrómetro es un recurso único: la vista en vivo y una medición no pueden leerlo al mismo tiempo. `SpectrometerSession` lo arbitra con **reservas**:

- `reserve(owner, *, preemptible, lock_settings)` devuelve una reserva, que da acceso a la lectura de frames y, si corresponde, a cambiar parámetros. Se usa como context manager y se libera con `release()`.
- Hay **una sola reserva activa** a la vez. `ownerChanged(str | None)` avisa quién la tiene.
- **Reserva preemptible.** La vista en vivo reserva con `preemptible=True`. Si llega un pedido no preemptible, `SpectrometerSession` emite `preemptionRequested(owner: str)` y marca la reserva, de modo que cualquier lectura en curso del dueño actual lanza `PreemptedError`. Este deja de leer y libera, y recién entonces se concede el nuevo pedido. `reserve()` se llama desde un hilo de trabajo y espera, con un tiempo máximo.
- Si el dueño actual no es preemptible, `reserve()` lanza `SpectrometerBusyError`.
- **`lock_settings=True`** (lo usa la medición) bloquea los cambios de parámetros desde el panel. Solo el dueño de la reserva puede cambiar parámetros.
- Sin reserva, o con una reserva sin `lock_settings`, el panel pide cambios con `request_settings(settings)`. El pedido no bloquea y se aplica entre dos lecturas. `settingsChanged` informa los valores **efectivamente aplicados**.

```mermaid
sequenceDiagram
    actor U as Usuario
    participant A as AcquisitionSession
    participant S as SpectrometerSession
    participant V as LiveViewSession
    U->>A: start()
    Note over A: en su hilo de trabajo
    A->>S: reserve("acquisition", preemptible=False, lock_settings=True)
    S-->>V: preemptionRequested
    V->>V: detiene el bucle (estado Paused)
    V->>S: release()
    S-->>A: reserva concedida
    Note over A: ejecuta el barrido
    A->>S: release()
    S-->>V: ownerChanged(None)
    V->>S: reserve("live_view", preemptible=True)
    Note over V: retoma porque estaba en Paused
```

Así, Visualización y Adquisición no se conocen. La SDS de Espectrómetro detalla las operaciones de lectura disponibles en una reserva. Como mínimo son dos: lectura continua de frames, para la vista en vivo, y lectura de una cantidad fija de líneas, para las mediciones.

## Modelo de hilos

| Hilo | Dueño | Qué corre |
|------|-------|-----------|
| Interfaz (GUI) | Qt | Widgets y métodos públicos de las sesiones, que no bloquean |
| E/S del espectrómetro | `SpectrometerSession` | Conexión, desconexión y cambios de parámetros pedidos desde el panel |
| Vista en vivo | `LiveViewSession` | Ciclo de reservar, leer frame, procesar y emitir el resultado |
| Medición | `AcquisitionSession` | Ciclo de reservar; luego, por cada punto, aplicar parámetros, leer, procesar si hace falta y escribir; finalmente liberar |

Reglas:

- Los objetos `Session` viven en el hilo de la interfaz. El trabajo corre en *workers* (`QObject` movidos a un `QThread`, como `AcquisitionWorker` en el `gui.py` actual).
- Los datos cruzan de hilo **solo por `Signal`** (conexión encolada) y son inmutables ([tipos compartidos](#tipos-compartidos)).
- Todo acceso al driver pasa por `SpectrometerController`, que lo serializa con un *lock* y que `SpectrometerSession` envuelve; los scripts lo usan directamente. Ningún otro módulo toca el driver.
- Un worker que no llega a tiempo **descarta** trabajo (frames viejos), nunca acumula una cola sin límite.
- Al cerrar, cada sesión detiene sus workers y espera a que terminen antes de liberar el hardware. El orden del cierre está en [Ventana principal](#ventana-principal).

## Ventana principal

```text
┌──────────────────────┬───────────────────────────────────────────────┐
│ Espectrómetro        │  [ Vista en vivo ]  [ Medición ]              │
│  Cámara   [img0   ▾] │                                               │
│  [ Conectar ]        │                                               │
│  Ganancia      194   │        contenido de la pestaña activa         │
│  Offset        255   │                                               │
│  T. integr. µs  90   │                                               │
│  T. línea µs   100   │                                               │
│  ● Conectado         │                                               │
├──────────────────────┴───────────────────────────────────────────────┤
│ Conectado a img0 · En uso por: vista en vivo · 19,8 Hz               │
└──────────────────────────────────────────────────────────────────────┘
```

| Zona | Módulo que la provee |
|------|----------------------|
| Panel izquierdo | Espectrómetro (`SpectrometerPanel`) |
| Pestaña *Vista en vivo* | Visualización |
| Pestaña *Medición* | Adquisición |
| Barra de estado | Aplicación, con datos de las sesiones |

Reglas:

- El panel del espectrómetro está siempre visible. Su edición se deshabilita mientras haya una reserva con `lock_settings`.
- Cambiar de pestaña no inicia ni detiene nada.
- Iniciar una medición pausa la vista en vivo, por preempción, y la retoma al terminar.
- **Cierre asíncrono.** `closeEvent` ignora el evento. Si hay una medición en curso, pide confirmación, llama a `acquisition.cancel()` y espera `AcquisitionSession.finished`, mostrando «Terminando la toma en curso…»: confirmar una toma larga puede tardar más que cualquier tiempo máximo. Luego llama a `live_view.shutdown()` y a `spectrometer.shutdown()`, guarda las preferencias y cierra la ventana. Ninguna sesión retoma trabajo después de su `shutdown()`.
- La Aplicación muestra en la barra de estado, y registra, el `errorOccurred` de las cuatro sesiones. `ProcessingSession` no tiene vista propia, así que sus avisos (S1, S2 y S4) llegan solo por ahí.
- Arranque: `uv run hfoct` con el equipo real, que siempre se conecta a mano, o `uv run hfoct --sim` con el simulador, que se conecta solo al arrancar.

## Errores y registro

- **Jerarquía de excepciones.** Hay una excepción base, `HfoctError`, en `hfoct/errors.py`. Cada módulo define las suyas, por ejemplo:
  - en Espectrómetro: `SpectrometerError`, `NotConnectedError`, `SpectrometerBusyError`, `InvalidSettingsError` y `ReadTimeoutError`;
  - en Procesamiento: `ProcessingConfigError`;
  - en Adquisición: `MeasurementError`.
- **No se pierde la causa.** Al envolver un error se usa `raise NuevoError(...) from error`. Nunca se usa `except Exception: pass`.
- **Errores en workers.** El worker captura la excepción, la registra con su traza y la sesión emite `errorOccurred(str)` con un mensaje en español para el usuario.
- **Registro.** Se usa `logging` de la biblioteca estándar, con `logging.getLogger(__name__)` en cada archivo. No se usa `print`. La Aplicación configura la salida a consola y a un archivo rotativo en el directorio de datos del usuario. La SDS de Adquisición decide si cada medición guarda además su propio registro.

## Persistencia

| Qué | Formato y lugar | Dueño |
|-----|-----------------|-------|
| Preferencias: última cámara, `SensorSettings`, `ProcessingConfig`, gráficos visibles, carpeta de datos | Un JSON en el directorio de configuración del usuario (`QStandardPaths.AppConfigLocation`). Cada módulo aporta su sección como dataclass con `to_dict()` / `from_dict()` | Aplicación |
| Datos de medición | Carpeta de datos configurable, **fuera del repositorio**. El formato lo define la SDS de Adquisición | Adquisición |
| Presets de barrido | JSON, en un lugar que define la SDS de Adquisición | Adquisición |

Una preferencia inválida o de una versión anterior se descarta con un aviso en el registro, sin impedir que arranque la aplicación.

El fondo de referencia no se persiste: depende de la alineación del día y se vuelve a capturar en cada sesión. Solo se recuerda `capture_blocks`.

## Estructura del repositorio

```text
high-frequency-oct/
├── src/hfoct/
│   ├── __init__.py
│   ├── __main__.py              python -m hfoct [--sim]
│   ├── errors.py                HfoctError
│   ├── app/                     Aplicación: MainWindow, preferencias, registro
│   ├── spectrometer/            Espectrómetro (incluye el simulador)
│   ├── processing/              Procesamiento
│   ├── live_view/               Visualización
│   └── acquisition/             Adquisición
├── tests/
│   └── <modulo>/                pytest, un subdirectorio por módulo
├── scripts/                     Scripts de línea de comandos (mediciones ad hoc, captura de la GUI)
├── notebooks/                   Análisis; importan hfoct.processing y hfoct.acquisition
└── docs/wiki/                   Esta arquitectura y las SDS
```

El paquete se vuelve instalable: `build-system` con hatchling y el script `hfoct = "hfoct.__main__:main"` en `pyproject.toml`, que además declara explícitamente `numpy` y `scipy` (hoy llegan solo como dependencias de `pylablib-lightweight`) y agrega `h5py>=3.15` para los datos de medición (ver [adquisicion.md](adquisicion.md)). Así, `uv sync` lo deja importable desde las notebooks. Reemplaza al `src/` plano actual (`WasatchAPI.py`, `gui.py`, `simulator.py`).

## Convenciones

**Código.**

- Python 3.14, con anotaciones de tipo en toda la API pública.
- Docstrings en estilo Google y la configuración de ruff que ya tiene `pyproject.toml`.
- Código, identificadores y docstrings en inglés. Textos de la interfaz y wiki en español.

**Nombres.**

| Elemento | Convención | Ejemplo |
|----------|------------|---------|
| Paquetes y archivos | minúsculas con guion bajo, en inglés | `live_view/session.py` |
| ViewModel | `<Modulo>Session` | `AcquisitionSession` |
| Vistas | `<Nombre>View` o `<Nombre>Panel` | `LiveView`, `SpectrometerPanel` |
| Partes de una vista | `<Nombre>Bar`, `<Nombre>Box`, `<Nombre>Area`, `<Nombre>Dialog` o `<Nombre>Prompt` | `StatsBar`, `CaptureDialog` |
| Estados | `enum.Enum` anidado en la sesión | `AcquisitionSession.State.RUNNING` |
| Señales | camelCase, como Qt | `stateChanged`, `frameProcessed` |
| Métodos y propiedades | snake_case | `request_settings()` |

**Unidades.** Las magnitudes físicas llevan la unidad como sufijo. Internamente se usan siempre las mismas unidades; la vista convierte solo para mostrar.

| Magnitud | Unidad interna | Sufijo |
|----------|----------------|--------|
| Longitud de onda, OPD | nm | `_nm` |
| Número de onda | rad/nm | `_rad_per_nm` |
| Tiempos del sensor | µs | `_us` |
| Instantes y duraciones | s | `_s` |
| Frecuencias | Hz | `_hz` |
| Estadísticas y presupuestos de rendimiento | ms | `_ms` |
| Tamaños en memoria y en disco | B | `_bytes` |
| Tasas de datos | MB/s | `_mb_s` |
| OPD en pantalla | µm; en resúmenes, mm para valores ≥ 1 mm | `_um` o `_mm` (solo en la View) |

**Pruebas.**

- El Model se prueba con pytest, sin Qt.
- Las sesiones se prueban con `pytest-qt` y el simulador, con `QT_QPA_PLATFORM=offscreen`.
- Las pruebas que requieren el equipo se marcan `@pytest.mark.hardware` y no corren por defecto.
- Cada funcionalidad tiene al menos una prueba que corre con el simulador.

## Glosario

| Término | Definición |
|---------|------------|
| Línea (A-line) | Una lectura completa de los 2048 píxeles: un interferograma. El sensor entrega una por *line time* |
| Bloque | Unidad que transfiere el frame grabber: `L` líneas consecutivas. Con el archivo de cámara actual, `L` = 100, y no se encontró forma de leer menos: es la granularidad mínima de lectura (ver [temas abiertos](#temas-abiertos)). pylablib lo llama *frame* |
| `Frame` | Tipo de dato con un conjunto de líneas consecutivas de una misma configuración, entregado por una lectura: un bloque en la vista en vivo, N líneas en una medición ([tipos compartidos](#tipos-compartidos)) |
| *Line time* (`ltm`) | Período entre líneas, en µs. *Line rate* = 10⁶ / *line time* líneas/s |
| Tiempo de integración (`int`) | Tiempo de exposición de cada píxel dentro de una línea, en µs |
| Señal cruda | Irradiancia por píxel, en cuentas, contra λ |
| Señal transformada | Módulo de la `zoom_fft` de la señal remuestreada a k uniforme, contra OPD |
| OPD | Diferencia de camino óptico entre los brazos del interferómetro, en nm. Todos los ejes y campos `_opd_nm` son OPD |
| Profundidad | Desplazamiento del reflector: OPD/2 en reflexión. Solo aparece como valor derivado (por ejemplo, la profundidad máxima) |
| Banda de análisis | Intervalo `[min_opd, max_opd)` sobre el que se evalúa la transformada |
| Discretización en profundidad | Cantidad de bins de la transformada (`length_opd`) dentro de la banda |
| Resolución axial | Ancho a media altura (FWHM) del pico de un reflector en la señal transformada, en OPD. Con el detector actual son 10,05 µm (ver [procesamiento.md](procesamiento.md#a4-resolución-axial)). El código anterior usaba `2π / Δk`, que es el primer cero del pico y no su ancho |
| Pico | OPD del máximo de la señal transformada de una línea |
| Vista en vivo | Ciclo continuo de leer, procesar y graficar, sin guardar |
| Medición | Ejecución de un barrido que guarda datos en una carpeta propia |
| Barrido | Lista ordenada de puntos de barrido |
| Punto de barrido | Una configuración del sensor (*line time*, tiempo de integración) con su duración o cantidad de líneas y sus repeticiones |
| Toma | Una repetición de un punto de barrido: una lectura de N líneas y un archivo de datos ([adquisicion.md](adquisicion.md)) |
| Reserva | Derecho exclusivo y temporal a leer del espectrómetro ([Acceso al espectrómetro](#acceso-al-espectrómetro)) |
| Sesión | Objeto ViewModel de un módulo (`<Modulo>Session`) |

## Registro de Decisiones

| Decisión | Motivación |
|----------|------------|
| Cuatro módulos más la Aplicación, con Procesamiento separado | La configuración de la transformada la usan la vista en vivo, la medición y las notebooks. Dentro de Visualización, Adquisición dependería de la interfaz; dentro de Espectrómetro, se repetiría la mezcla actual de `WasatchAPI` |
| QtWidgets + pyqtgraph, sin QML | Ya lo usa `gui.py` y rinde bien para gráficos en vivo. QML suma un lenguaje y un puente sin ganancia para esta aplicación |
| MVVM adaptado, con el Model sin Qt | Permite testear la lógica sin interfaz y reutilizar Procesamiento y la carga de datos desde las notebooks |
| Reserva exclusiva con preempción de la vista en vivo | Desacopla Visualización y Adquisición. Alternativa descartada: que la ventana principal detenga la vista antes de medir, lo que pone lógica de coordinación en la Aplicación |
| Cierre asíncrono de la aplicación ([Ventana principal](#ventana-principal)), decidido en la revisión cruzada del 2026-11-27 | Confirmar una toma larga puede tardar más que cualquier tiempo máximo de `shutdown()`. Esperar `finished` evita salir con el hilo de medición vivo o con un archivo a medias |
| Tipos compartidos inmutables | Cruzan hilos sin copias ni *locks*, y evitan que un consumidor modifique datos que otro está usando |
| Unidades como sufijo, con nm, µs y s internos | El código actual mezcla nm y µm entre la API y la GUI. El sufijo hace visible la unidad en cada uso |
| Paquete instalable `hfoct` con layout `src/` | Las notebooks importan el mismo código que la aplicación sin manipular `sys.path` |
| No depender de gfa-lib por ahora | Mantener dos repositorios cuesta más de lo que aporta. La interfaz del driver (`Protocol`) permite agregar un adaptador si gfa-lib se retoma |
| Preferencias en JSON en lugar de `QSettings` | El archivo es legible, se copia entre PCs y se testea sin Qt (en Windows, `QSettings` escribe en el registro) |
| Datos de medición fuera del repositorio | Hoy hay unos 60 `.npz` en git. Los datos crecen sin límite y no son código |
| `pytest-qt` como dependencia de desarrollo | Simplifica esperar señales en las pruebas de sesiones (`qtbot.waitSignal`) |
| Simulador obligatorio para todo | Permite desarrollar y probar sin acceso al laboratorio |
| Instantes con `perf_counter` en memoria y relativos al inicio en los archivos, con un par de relojes al inicio y al final de cada medición ([Referencia de tiempo](#referencia-de-tiempo)) | Combina la resolución y monotonía de `perf_counter` con la fecha real de `time.time()`. Guardar solo `time.time()` por línea expondría los datos a saltos del reloj del sistema |
| Resta de fondo desde el entregable 1, con el fondo como dato aparte de la configuración (decidido el 2026-11-26) | Con los datos reales y sin restar fondo, el 100 % de los picos con la banda por defecto son el faldón de DC (ver [procesamiento.md](procesamiento.md#a5-rechazo-de-dc)). Separar el fondo mantiene `ProcessingConfig` serializable sin arreglos |
| `hfoct` reemplaza a `src/`, `main.py` y los scripts actuales, sin mantener compatibilidad | El código actual puede dejar de funcionar durante la migración. Mantener las dos versiones cuesta más que reescribir los pocos scripts y notebooks que lo usan |
| El código actual, las notas de teoría y `docs/adquisicion_tiempo_memoria.md` no son referencia de corrección | Las notas de teoría se quitaron porque tienen errores, y la API actual puede tenerlos. La SDS de Espectrómetro encontró errores en `adquisicion_tiempo_memoria.md`: bits por puerto, bytes por línea, una ranura del ring tratada como una línea, y Mb/s confundido con MB/s. Cada fórmula y cada límite se verifica con una derivación o con el manual; para tamaños y tasas, vale [espectrometro.md](espectrometro.md#a7-dimensionado-del-ring) |
| `ltm` mínimo de 25 µs, medido en el laboratorio (decidido el 2026-11-27) | El manual admite 22 µs, pero el equipo da error con menos de 25. La API anterior recortaba a 25 en silencio, así que es probable que nunca se haya aplicado 22 µs |
| Fondo de referencia sin persistir (decidido el 2026-11-27) | Depende de la alineación del día. Solo se recuerda `capture_blocks` |
| Conexión automática solo con `--sim` (decidido el 2026-11-27) | Con el equipo real, conectar lo ocupa; con el simulador, ahorra un paso |
| Implementación de F4 (`hfoct.app` y `__main__.py`): `GarbageCollector` de pyqtgraph en el hilo principal, descarte por sección en `AppPreferences`, `tolerate_console_encoding()` en `log_setup.py` y `live_view.stop()` antes de `acquisition.cancel()` en `closeEvent` | Evita violaciones de acceso en Windows por GC desde hilos secundarios, conserva las secciones válidas si una sección de `preferences.json` está corrupta, evita `UnicodeEncodeError` en consolas cp1252 y garantiza que la vista en vivo no vuelva a reservar al cerrarse durante una medición |

## Temas abiertos

La lista consolidada de todos los módulos, con las decisiones pendientes, está en [temas_abiertos.md](temas_abiertos.md).

- [ ] **Lecturas de menos de 100 líneas.**
  - **Limitación conocida:** con `pylablib` y NI-IMAQ no se encontró forma de leer menos de 100 líneas por frame. Eso fija la latencia mínima de la vista en vivo: con un *line time* de 65 535 µs, un frame tarda 6,6 s.
  - Queda abierto, sin fecha, por si más adelante se evalúan otras bibliotecas o la configuración de la cámara en NI MAX.
- [x] **Revisión de la física del procesamiento.** Decidido el 2026-11-27: el usuario aprobó A3–A5 de [procesamiento.md](procesamiento.md#verificación-del-código-actual) (OPD máxima, resolución axial y rechazo de DC). La verificación con un espejo a una OPD conocida queda como H17 de [temas abiertos](temas_abiertos.md#verificaciones-con-hardware-en-el-laboratorio).
- [x] **Datos ya medidos.** Decidido el 2026-11-27: los análisis hechos con el código anterior no se reprocesan. Los `.npz` conservan la señal cruda, por si hiciera falta más adelante.
