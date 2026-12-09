---
title: Procesamiento
status: Revisado
date: 2026-12-01
author: Claude (agente de diseño)
version: 0.3
---

# Especificación de Diseño de Software: Procesamiento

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
  - [Interfaces de Usuario](#interfaces-de-usuario)

---

## Introducción

**Procesamiento** (`hfoct.processing`) es un módulo que convierte la señal cruda de cada línea (cuentas por píxel contra λ) en la [señal transformada](arquitectura.md#glosario) contra OPD dentro de la banda de análisis, y ubica el pico de cada línea. Es el único lugar donde se calcula la transformada: la vista en vivo, las mediciones y las notebooks usan el mismo `Processor`.

Contexto técnico que condiciona el diseño:

- **Eje λ.** La calibración actual da λ = 794,22 a 877,97 nm en 2048 píxeles, lo que corresponde al Cobra SRC (800–880 nm, 0,04 nm/píxel, Tabla 1 del manual). λ es casi lineal en el píxel, así que k = 2π/λ **no es uniforme**: el paso entre píxeles va de 4,61·10⁻⁷ rad/nm (píxel 0) a 2,89·10⁻⁷ rad/nm (píxel 2047).
- **Señal.** Un reflector produce franjas cos(k·OPD): la OPD es la frecuencia de esa oscilación en k. Hay que remuestrear a k uniforme antes de transformar.
- **Ritmo.** El espectrómetro entrega bloques de 100 líneas, a hasta 40 000 líneas/s con el `ltm` mínimo de 25 µs. El costo del cálculo decide qué se puede procesar en vivo ([presupuesto](#a8-costo-y-presupuesto-de-rendimiento)).
- **Código actual.** Las fórmulas de `src/WasatchAPI.py` se trataron como hipótesis y se derivaron de nuevo. Varias no coinciden: ver la [tabla de verificación](#verificación-del-código-actual).

### Propósito

Le permite al usuario elegir la banda de análisis (rango de la `zoom_fft`) y la discretización en profundidad (`length_opd`), y obtener para cada línea la transformada y la OPD de su pico, con el mismo resultado en la aplicación y en las notebooks.

### Alcance

- **Depende de** Espectrómetro solo por tipos: `Frame` y `SpectrometerInfo.wavelength_nm`. `ProcessingSession` además escucha `SpectrometerSession.infoChanged` para seguir el eje λ del equipo conectado (ver [Interfaces Externas](#interfaces-externas)).
- **Lo usan** Visualización (vista en vivo y edición de la configuración), Adquisición (procesamiento durante o después de una medición) y las notebooks.
- **Modos.** Funciona igual con el equipo real y con el simulador: solo necesita el eje λ.
- **Fuera de alcance:** los instantes por línea (el `line_timestamps` actual pasa a Espectrómetro, como `Frame.line_times_s`), la calibración píxel→λ (Espectrómetro), el guardado (Adquisición) y los controles de edición (Visualización).

#### Entregables

| Entregable | Alcance |
|------------|---------|
| 1 | `ProcessingConfig` (con `source_fwhm_nm`, `background_mode` y `with_opd_step`), `SpectralAxis`, `ResolvedConfig` (valores derivados, validaciones y avisos), `BackgroundReference`, `Processor` (resta de fondo, remuestreo lineal precalculado, CZT propia en `complex64`, módulo normalizado, pico por `argmax`), `ProcessedFrame`, excepciones, `ProcessingSession`, `PROCESSING_VERSION`, pruebas y `scripts/bench_processing.py` |
| 2 | Pico con interpolación entre bins, estimación de la resolución desde el espectro medido, resta de un espectro oscuro y ventana de Hann opcional |
| 3 | Detección de varios picos y fase compleja del pico |

### Definiciones y Acrónimos

Los términos comunes (línea, bloque, `Frame`, OPD, banda de análisis, discretización en profundidad, resolución axial, pico) están en el [glosario](arquitectura.md#glosario).

| Término | Definición |
|---------|------------|
| k uniforme | Grilla `k_j = k_min + j·δk`, `j = 0…n_k−1`, sobre la que se remuestrea cada línea ([A1](#a1-eje-k-y-remuestreo)) |
| PSF | Forma del pico de un reflector único contra OPD. Su ancho a media altura es la resolución axial ([A4](#a4-resolución-axial)) |
| Bin natural | `2π / (n_k·δk)`: paso de OPD de una DFT común de la línea remuestreada (8,32 µm con la calibración actual) |
| Paso de OPD (nm por bin) | `(max_opd − min_opd) / length_opd`. Más fino que el bin natural, interpola la PSF, pero no mejora la resolución |
| OPD máxima | Mayor OPD sin aliasing en ningún píxel: `π / max(δk_píxel)` ([A3](#a3-opd-máxima-y-profundidad-máxima)) |
| Profundidad | Desplazamiento del reflector en reflexión, en aire: `OPD / 2`. Solo se usa como valor derivado para mostrar |
| Lóbulo de DC | Transformada de los términos no interferométricos (espectro de la fuente y pedestal del ADC), centrada en OPD = 0 ([A5](#a5-rechazo-de-dc)) |
| Piso de DC | `dc_rejection_factor × resolución axial`: borde inferior por defecto de la banda |
| Pico en el borde | Pico cuyo índice es `0` o `length_opd − 1`. Suele indicar que el máximo real está fuera de la banda |
| CZT / `ZoomFFT` | Transformada chirp-z: evalúa la DFT en una banda arbitraria con FFT. El módulo usa una CZT propia en `complex64`; `scipy.signal.ZoomFFT`, en float64, es la referencia de las pruebas |
| NUDFT | DFT evaluada directamente en los k reales de los píxeles. No se usa en el pipeline; es la referencia exacta de las pruebas |

## Diseño Detallado

### Funciones

| Título | Descripción | Motivación |
|--------|-------------|------------|
| Elegir la banda de análisis | El usuario fija `min_opd_nm` y `max_opd_nm`, o deja `None` para usar el piso de DC y la OPD máxima | Concentrar los bins donde está el reflector y excluir el lóbulo de DC |
| Elegir la discretización en profundidad | Fija `length_opd`, o un paso en nm con `ProcessingConfig.with_opd_step()` | Controlar el paso de OPD y, con él, el error de cuantización del pico y el costo |
| Ver los valores derivados | Resolución axial, nm por bin, OPD y profundidad máximas, bin natural y avisos | Saber qué significa la configuración antes de medir |
| Transformar frames | `Processor.process(frame)` en la vista en vivo y en la medición | Graficar y guardar la señal transformada y los picos |
| Procesar arreglos sueltos | `Processor.spectra(lines)`, `Processor.peaks(spectra)` y `Processor.peaks_from_lines(lines)` con dimensiones iniciales arbitrarias | Que las notebooks reproduzcan exactamente el cálculo de la aplicación |
| Ubicar el pico de cada línea | OPD, amplitud e índice del máximo de cada línea | Seguir el movimiento del reflector línea a línea |

### Flujo normal

```mermaid
flowchart TD
    inicio([Inicio]) --> eje{"¿Hay eje λ?"}
    eje -->|No| espera[Sin Processor: estado NO_AXIS]
    espera -->|infoChanged| construir
    eje -->|Sí| construir["Resolver la configuración y construir el Processor (hilo GUI)"]
    construir --> valida{"¿Válida para el eje?"}
    valida -->|No| respaldo["Restablecer la banda y emitir errorOccurred"]
    respaldo --> construir
    valida -->|Sí| publicar["Emitir configChanged y processorChanged"]
    publicar --> worker["El worker toma el Processor nuevo antes del siguiente frame"]
    worker --> proc["process(frame): k uniforme en float64 → resta de fondo → CZT complex64 → módulo/n_k en float64 → argmax"]
    proc --> salida["ProcessedFrame (inmutable)"]
    salida --> proc
    publicar -->|set_config o nuevo eje| construir
```

- La construcción del `Processor` corre en el hilo de la interfaz porque tarda entre 1 y 3,4 ms, y hasta 4,6 ms a batería (medido en F1b, ver [A8](#a8-costo-y-presupuesto-de-rendimiento)).
- `process()` corre en el hilo de quien lo llama: el worker de la vista en vivo, el de la medición o el hilo principal de una notebook.
- El `Processor` nunca se modifica: cada cambio de configuración o de eje crea uno nuevo. Un frame que ya se estaba procesando termina con el anterior, y su `ProcessedFrame.resolved` lo identifica.

### Estructura Interna

| Capa | Tecnología | Responsabilidad | Clases |
|------|------------|-----------------|--------|
| View | — | No aplica: los controles de banda y `length_opd` los provee Visualización | — |
| ViewModel | PySide6 `QObject` | Configuración vigente, `Processor` vigente y su reconstrucción | `ProcessingSession` |
| Model | Python puro, numpy y scipy, sin Qt | Eje k, validación, valores derivados y cálculo | `ProcessingConfig`, `SpectralAxis`, `ResolvedConfig`, `Processor`, `ProcessedFrame`, `Peaks` |
| Infraestructura | — | No aplica: no accede a hardware ni a disco | — |

```mermaid
classDiagram
    direction LR
    class ProcessingSession {
        <<ViewModel>>
        +config: ProcessingConfig
        +processor: Processor | None
        +background: BackgroundReference | None
        +set_config(config) None
        +preview(config) ResolvedConfig | None
        +set_background(reference) None
        +configChanged(ProcessingConfig)
        +processorChanged(object)
        +backgroundChanged(object)
    }
    class ProcessingConfig {
        <<Model, frozen>>
        +min_opd_nm: float | None
        +max_opd_nm: float | None
        +length_opd: int | None
        +dc_rejection_factor: float
        +source_fwhm_nm: float | None
        +background_mode: str
        +resolve(axis) ResolvedConfig
        +with_opd_step(...)$ ProcessingConfig
    }
    class Processor {
        <<Model, inmutable>>
        +process(frame) ProcessedFrame
        +spectra(lines) ndarray
        +peaks(spectra) Peaks
        +peaks_from_lines(lines) Peaks
        +resample(lines) ndarray
    }
    ProcessingSession --> ProcessingConfig
    ProcessingSession --> Processor
    ProcessingSession ..> SpectrometerSession : infoChanged
    Processor --> SpectralAxis
    Processor --> ResolvedConfig
    ProcessingConfig ..> ResolvedConfig : resolve
    Processor ..> ProcessedFrame : crea
    ProcessedFrame --> Frame
```

`ProcessingSession` vive en el hilo de la interfaz y no tiene workers. Todos los objetos del Model son inmutables y reentrantes: dos hilos pueden usar el mismo `Processor` a la vez.

#### Estructura de archivos y carpetas

```text
src/hfoct/
└── processing/
    ├── __init__.py          API pública (lo listado en Interfaces Internas)
    ├── errors.py            ProcessingError y derivadas                  (Model)
    ├── axis.py              SpectralAxis                                  (Model)
    ├── config.py            ProcessingConfig, ResolvedConfig, MAX_LENGTH_OPD (Model)
    ├── background.py        BackgroundReference                           (Model)
    ├── czt.py               ChirpZ: CZT de Bluestein precalculada en complex64 (Model, interno)
    ├── processor.py         Processor, ProcessedFrame, Peaks, PROCESSING_VERSION, FRAME_MEAN_LINES (Model)
    └── session.py           ProcessingSession                             (ViewModel)
tests/
└── processing/
    ├── conftest.py          Eje λ con la calibración real y un Processor por defecto
    ├── synthetic.py         Calibración de load_calibration(), interferogramas sintéticos y frames
    ├── test_axis.py         k uniforme, OPD máxima, resolución del detector, ejes inválidos
    ├── test_config.py       Validaciones, valores por defecto, avisos, with_opd_step, to_dict/from_dict
    ├── test_background.py   from_lines, E7, matches, to_dict/from_dict
    ├── test_processor.py    OPD recuperada (también la de SimulationModel), CZT contra ZoomFFT (≤ 1·10⁻⁵), resta de fondo, ventanas de frame_mean, frame = arreglos, orden de líneas, NaN, hilos
    └── test_session.py      pytest-qt: estados, señales, reconstrucción y respaldo
scripts/
└── bench_processing.py      Benchmark del presupuesto de rendimiento
```

#### Pautas de implementación

- **Pautas comunes de la plantilla.** La lógica vive en el Model, que no importa Qt. Todo cambio observable emite su señal. En el hilo de la interfaz solo se construye el `Processor` (≤ 5 ms): `process()` nunca corre ahí. Los mensajes de `ProcessingConfigError` son para el usuario y van en español.
- **Unidades en el nombre:** `_nm` para OPD y λ, `_rad_per_nm` para k. El eje es siempre **OPD**; la profundidad (`OPD/2`) solo aparece como valor derivado.
- **Precalcular todo lo que depende solo del eje y la configuración** en `Processor.__init__`: índices y pesos del remuestreo, los *chirps* y la FFT del filtro de la CZT, y el eje OPD. `process()` no crea planes ni grillas.
- **Arreglos de solo lectura.** Todo arreglo que sale del Model se marca `flags.writeable = False`.
- **Igualdad por identidad.** `SpectralAxis`, `ResolvedConfig` y `ProcessedFrame` contienen arreglos, así que se declaran con `eq=False`: el `==` de un dataclass con `ndarray` lanza un error. `ProcessingConfig` solo tiene escalares y sí compara por valor.
- **Un solo camino de cálculo.** `process(frame)` es exactamente `peaks(spectra(frame.lines))`. Ninguna variante "rápida" para la vista.
- **Precisión.** Remuestreo, resta de fondo y pico en float64; la transformada en `complex64`, con una CZT propia ([decisión](#registro-de-decisiones)). El módulo se calcula sobre el resultado `complex64` y se entrega en float64. La aplicación y las notebooks usan el mismo camino.
- **Sin registro por frame.** Se registra con `logging` (nivel DEBUG) solo al construir un `Processor`, con la configuración resuelta.

### Estructuras de Datos

Todo vive en memoria. La persistencia de `ProcessingConfig` la hace la Aplicación (preferencias) con `to_dict()`/`from_dict()`, y Adquisición guarda `config.to_dict()`, `resolved.to_dict()`, `PROCESSING_VERSION` y `wavelength_nm` con cada medición.

#### `ProcessingConfig` (frozen)

Intención del usuario. `None` significa «automático» y se resuelve contra el eje.

| Campo | Tipo | Defecto | Descripción |
|-------|------|---------|-------------|
| `min_opd_nm` | `float \| None` | `None` | Borde inferior de la banda. `None` → piso de DC |
| `max_opd_nm` | `float \| None` | `None` | Borde superior (excluido). `None` → OPD máxima del eje (6,81 mm con la calibración actual) |
| `length_opd` | `int \| None` | `None` | Bins de la banda, entre 2 y `MAX_LENGTH_OPD = 32 768`. `None` → `n_pixels` |
| `dc_rejection_factor` | `float` | `2.0` | Piso de DC en múltiplos de la resolución axial (FWHM). ≥ 0 |
| `source_fwhm_nm` *(nuevo)* | `float \| None` | `None` | FWHM del espectro de la fuente en λ, modelo gaussiano. `None` → resolución limitada por el detector |
| `background_mode` *(nuevo)* | `str` | `"none"` | Resta de fondo antes de remuestrear ([A5](#a5-rechazo-de-dc)): `"none"`, `"reference"` (resta un `BackgroundReference`) o `"frame_mean"` (resta la media por píxel en ventanas de 100 líneas, [A5](#a5-rechazo-de-dc)) |

Métodos:

| Método | Descripción |
|--------|-------------|
| `__post_init__()` | Validaciones que no dependen del eje (C1–C4 y C8 de la [tabla de errores](#manejo-de-errores-y-tolerancia-a-fallos)), incluidos los tipos. Guarda los números como `float` (y `length_opd` como `int`), para que dos configuraciones iguales comparen iguales |
| `resolve(axis: SpectralAxis) -> ResolvedConfig` | Completa los `None`, aplica C5–C6 y calcula los avisos |
| `with_opd_step(opd_step_nm, min_opd_nm, max_opd_nm, **others) -> ProcessingConfig` *(classmethod)* | Reemplaza al setter `axial_resolution`. Exige la banda explícita y usa `length_opd = ceil((max − min) / paso)`, así que el paso real es ≤ al pedido. Un cociente exacto que el redondeo deja apenas por encima de un entero (18 000,000 000 000 004) no suma un bin |
| `to_dict() -> dict` / `from_dict(data) -> ProcessingConfig` | Claves iguales a los campos. `from_dict` lanza `ProcessingConfigError` (C7) ante claves desconocidas o tipos inválidos; las claves que faltan toman su valor por defecto |

#### `BackgroundReference` (frozen)

Espectro de fondo por píxel, capturado con el brazo de muestra tapado. Es un dato, no una configuración: por eso no vive en `ProcessingConfig`, que solo dice si se usa (`background_mode = "reference"`). Lo captura Visualización o Adquisición con las líneas que leen, y Adquisición lo guarda con cada medición.

| Campo | Tipo | Descripción |
|-------|------|-------------|
| `counts` | `ndarray (n_pixels,)` float64, de solo lectura | Media por píxel de las líneas capturadas, en cuentas |
| `n_lines` | `int` | Líneas promediadas |
| `settings` | `SensorSettings` | Parámetros del sensor durante la captura |
| `camera_id` | `str` | Equipo con el que se capturó |
| `captured_at` | `str` | Fecha y hora ISO 8601 con zona horaria |

| Método | Descripción |
|--------|-------------|
| `from_lines(lines, *, settings, camera_id, captured_at=None, n_pixels=None) -> BackgroundReference` *(classmethod)* | Promedia `lines (..., n_pixels)` sobre todas las dimensiones menos la última (un arreglo 1-D es una línea). `captured_at=None` usa la hora actual con la zona horaria local. `n_pixels`, si se da, es el largo esperado de cada línea. Lanza `ProcessingInputError` (E7) si la forma no corresponde o hay valores no finitos |
| `matches(settings: SensorSettings) -> bool` | `settings == self.settings`. Si no coincide, el fondo puede no corresponder a la señal: el fondo depende del tiempo de integración, la ganancia y el *offset*, y el *line time* cambia la profundidad de bit |
| `to_dict() -> dict` / `from_dict(data) -> BackgroundReference` | Escalares, `settings` y `counts` como lista. Adquisición puede guardar `counts` como arreglo nativo de su formato |

#### `SpectralAxis` (frozen)

Depende solo de `wavelength_nm`. Se construye con `SpectralAxis.from_wavelength(wavelength_nm)`.

| Campo | Tipo | Valor con la calibración actual |
|-------|------|----------------------------------|
| `wavelength_nm` | `ndarray (n_pixels,)` | 794,223 … 877,973 nm |
| `k_pixel_rad_per_nm` | `ndarray (n_pixels,)` | `2π/λ`, decreciente con el píxel |
| `k_uniform_rad_per_nm` | `ndarray (n_k,)` | 7,156 469·10⁻³ … 7,911 110·10⁻³, creciente |
| `n_k` | `int` | `n_pixels` = 2048 |
| `dk_rad_per_nm` | `float` | 3,6866·10⁻⁷ |
| `center_wavelength_nm` | `float` | `2π / k_medio` = 834,0 nm |
| `max_opd_limit_nm` | `float` | `π / max(δk_píxel)` = 6,8131·10⁶ nm |
| `max_depth_nm` | `float` | `max_opd_limit_nm / 2` = 3,4065·10⁶ nm |
| `natural_bin_nm` | `float` | `2π / (n_k·δk)` = 8322 nm |
| `detector_resolution_nm` | `float` | `7,582 / Δk` = 10 047 nm |
| `n_pixels`, `k_span_rad_per_nm` *(propiedades)* | `int`, `float` | Píxeles y `Δk = k_max − k_min` |

#### `ResolvedConfig` (frozen)

Configuración concreta más los valores derivados. Es lo que muestra Visualización y lo que guarda Adquisición.

| Campo | Tipo | Descripción |
|-------|------|-------------|
| `config` | `ProcessingConfig` | Configuración de origen, con sus `None` |
| `min_opd_nm`, `max_opd_nm` | `float` | Banda concreta `[min, max)` |
| `length_opd` | `int` | Bins concretos |
| `opd_step_nm` | `float` | Nm por bin: `(max − min) / length_opd` |
| `opd_nm` | `ndarray (length_opd,)` | `min + opd_step_nm·arange(length_opd)`, igual a `linspace(min, max, length_opd, endpoint=False)` |
| `axial_resolution_nm` | `float` | FWHM de la PSF en OPD ([A4](#a4-resolución-axial)) |
| `dc_floor_nm` | `float` | `dc_rejection_factor × axial_resolution_nm` |
| `max_opd_limit_nm`, `max_depth_nm`, `natural_bin_nm` | `float` | Copiados de `SpectralAxis` para mostrarlos juntos |
| `warnings` | `tuple[str, ...]` | Avisos en español (W1–W2 de la [tabla de errores](#manejo-de-errores-y-tolerancia-a-fallos)) |
| `to_dict()` | método | Escalares, `config.to_dict()` y `warnings` como lista, sin el eje OPD (se reconstruye) |

#### `ProcessedFrame` (frozen)

| Campo | Tipo | Descripción |
|-------|------|-------------|
| `frame` | `Frame` | Frame de origen |
| `opd_nm` | `ndarray (length_opd,)` | El mismo arreglo que `resolved.opd_nm` (sin copia) |
| `spectra` | `ndarray (n_lines, length_opd)` float64 | Módulo de la transformada dividido por `n_k`, en cuentas ([A6](#a6-pico-y-normalización)). La transformada se calcula en `complex64` y el módulo se devuelve en float64 |
| `peak_opd_nm` | `ndarray (n_lines,)` float64 | OPD del máximo de cada línea. `NaN` si la línea tiene valores no finitos |
| `peak_amplitude` | `ndarray (n_lines,)` float64 | Valor de `spectra` en ese máximo, en cuentas |
| `peak_index` *(nuevo)* | `ndarray (n_lines,)` intp | Índice del máximo. Permite detectar picos en el borde y, más adelante, interpolar entre bins |
| `resolved` *(nuevo)* | `ResolvedConfig` | Configuración con la que se calculó. Visualización descarta los frames cuyo `resolved` no es el vigente (`is`), en lugar de comparar largos como hoy |
| `background_stale` *(nuevo)* | `bool` | Con `background_mode = "reference"`, verdadero si `frame.settings` no coincide con los del fondo (`BackgroundReference.matches`). La resta se aplica igual; la vista lo avisa |

`Peaks` es un `NamedTuple(opd_nm, amplitude, index)` con la forma `spectra.shape[:-1]`.

Memoria: un `ProcessedFrame` de 100 líneas con `length_opd` = 2048 ocupa 1,6 MB, y con 18 000, 14 MB.

### Algoritmos

Las derivaciones parten de cero. Las pruebas numéricas usan la calibración actual y señales sintéticas de OPD conocida. Los scripts descartables V1–V16 se corrieron con `uv run python` en la máquina del [benchmark](#a8-costo-y-presupuesto-de-rendimiento).

#### A1. Eje k y remuestreo

**Señal.** En un Michelson con espejo de referencia y un reflector, para k = 2π/λ:

```text
I(k) = S(k)·(R_r + R_s) + P  +  2·S(k)·√(R_r·R_s)·cos(k·OPD)
       └── términos no interferométricos ──┘  └──── franjas ────┘
OPD = 2·n·(z_s − z_r)      (reflexión: doble paso; en aire n ≈ 1)
```

`P` es el pedestal del ADC, que no depende de S(k). En las mediciones reales, `P` vale unas 600 cuentas, contra un máximo de unas 975.

**Remuestreo.** La DFT supone muestras equiespaciadas, pero los píxeles no lo están en k. Se interpola cada línea a `k_j = k_min + j·δk`, con `δk = (k_max − k_min)/(n_k − 1)` y `n_k = n_pixels`. Para cada `j` se precalculan los dos píxeles vecinos `i0_j` e `i1_j` y el peso `w_j = (k_j − k[i0_j]) / (k[i1_j] − k[i0_j])`, y entonces:

```text
y_j = x[i0_j] + w_j·(x[i1_j] − x[i0_j])        (vectorizado sobre las líneas: dos gathers y un FMA)
```

Trabajar con índices en orden de píxel evita el `flip` del código actual: el emparejamiento k ↔ muestra queda fijado por construcción.

#### A2. Frecuencia de la DFT y OPD

Con `x_j = cos(OPD·(k_min + j·δk))`, la DTFT `X(f) = Σ x_j·e^{−2πi·f·j·δk}` tiene picos donde `2π·f·δk = ±OPD·δk`, es decir, en **f = OPD/2π** ciclos por (rad/nm), con frecuencia de muestreo `fs = 1/δk`. `k_min` solo agrega una fase global, que el módulo descarta.

- La DFT de `n_k` puntos tiene bins `OPD_m = 2π·m/(n_k·δk)`: ese es el bin natural (8,32 µm).
- `ZoomFFT(n_k, [min/2π, max/2π], length_opd, fs=1/δk, endpoint=False)` evalúa `X` en `f_m = (min + m·paso)/2π`, de modo que `opd_nm[m] = min + m·paso`.
- **Implementación.** El entregable 1 evalúa esa misma transformada con una CZT propia en `complex64` ([A8](#a8-costo-y-presupuesto-de-rendimiento)). `scipy.signal.ZoomFFT` en float64 queda como referencia de las pruebas: el módulo de la CZT tiene que coincidir con un error relativo ≤ 1·10⁻⁵ respecto del máximo de cada línea. El benchmark midió 2·10⁻⁷.
- **Verificación (V1).** La salida de `zoom_fft` coincide con la DFT explícita en esas frecuencias (`allclose`, tolerancia 10⁻⁸). Un coseno en k uniforme se recupera a ≤ 5 nm entre 1,2 y 8 mm, con paso de 2 nm. A 100 µm aparece un sesgo de 37 nm, causado por la imagen en −OPD ([A6](#a6-pico-y-normalización)).

#### A3. OPD máxima y profundidad máxima

Una muestra real no distingue `OPD` de `−OPD` ni de `2π/δk − OPD`, así que el rango sin ambigüedad es `0 ≤ OPD < π/δk`. Hay dos grillas:

| Límite | Fórmula | Valor |
|--------|---------|-------|
| Nyquist de la grilla uniforme | `π / δk` | 8,52 mm |
| Nyquist de los píxeles (el más grueso es el píxel 0, en el extremo azul) | `π / max(δk_píxel)` | **6,81 mm** |
| Profundidad máxima (reflexión) | `π / (2·max(δk_píxel))` | 3,41 mm |
| Código actual (`max_opd`) | `π / (2·δk)` | 4,26 mm |

Por encima de 6,81 mm, el extremo azul del espectro ya llega con aliasing al remuestreo, y ninguna interpolación lo recupera. Por eso `max_opd_limit_nm = π / max(δk_píxel)`. El valor del código es la fórmula de **profundidad** con la grilla uniforme, pero usada como cota de **OPD**: la banda por defecto cubre el 63 % del rango útil. **V2** lo confirma: los reflectores de 4,5 a 8,4 mm se informan en 0,0208 mm, el borde inferior de la banda, sin aviso. Con la banda extendida se recuperan todos los que caen dentro de ella.

Atenuación con la OPD (V2, espectro plano, amplitud relativa a la ideal):

| OPD | 2 mm | 4 mm | 6,8 mm |
|-----|------|------|--------|
| Interpolación lineal | −0,4 dB | −1,7 dB | −5,1 dB |
| Interpolación cúbica | −0,0 dB | −0,1 dB | −2,2 dB |
| NUDFT (sin interpolación) | 0 dB | 0 dB | 0 dB |

A esto se suma el roll-off óptico del espectrómetro, que no está medido ([tema abierto](#temas-abiertos)).

#### A4. Resolución axial

El pico de un reflector es la transformada de la ventana espectral efectiva `W(k) = S(k)·rect_detector(k)`. Se define **resolución axial = FWHM de esa PSF, en OPD**.

| Espectro | PSF | FWHM en OPD | Con la calibración actual |
|----------|-----|-------------|---------------------------|
| Plano en todo el detector (`Δk = k_max − k_min`) | `\|sinc(OPD·Δk/2)\|` | `4·1,8955/Δk = 7,582/Δk` | 10,05 µm (primer cero en `2π/Δk` = 8,33 µm) |
| Gaussiano de FWHM `Δλ` centrado en `λ0` (`Δk_F ≈ 2π·Δλ/λ0²`) | gaussiana | `8·ln2/Δk_F = (4·ln2/π)·λ0²/Δλ` | 840 nm y 50 nm → 12,45 µm |

- Regla: `axial_resolution_nm = max(detector_resolution_nm, gaussiana(source_fwhm_nm))`, porque una fuente más ancha que el detector queda limitada por el detector. Para `λ0` se usa `center_wavelength_nm`: el error es < 2 % si la fuente está centrada a ±8 nm.
- La resolución en profundidad es la mitad: `(2·ln2/π)·λ0²/Δλ`, la longitud de coherencia clásica.
- **Verificación (V5, V11).**
  - Simulador (`Δk_F = 0,50·Δk`): la fórmula da 14,71 µm y se mide 15,37 µm; el truncamiento en los bordes del detector ensancha un 4 %.
  - Espectro plano: se miden 10,03 µm.
  - Datos reales (`acq_2000hz_31us`, `acq_1000hz_62us`): el pico del espejo mide **11,6 µm** de FWHM.
  - El `2π/Δk` del código (8,33 µm) es el primer cero del caso plano: la FWHM real es 1,21 veces mayor (plano), 1,39 (datos reales) y 1,85 (simulador).

#### A5. Rechazo de DC

Los términos `S(k)·(R_r + R_s) + P` se transforman en un lóbulo centrado en OPD = 0 con dos partes:

- **el núcleo**, del ancho de la PSF;
- **los faldones**, que decaen como `1/OPD` por las discontinuidades en los bordes del detector (el pedestal `P` y un `S(k)` cortado).

Su altura relativa al reflector es del orden de `1/visibilidad`.

| Técnica | Efecto | Evidencia |
|---------|--------|-----------|
| (a) Banda desde `factor × resolución` (código actual) | Excluye el núcleo, no los faldones | Simulador: con el factor 1 falla, con 1,5 o más recupera desde 17 µm (V6). **Datos reales: el 100 % de las líneas da el pico en el borde inferior** (V9). El faldón supera al reflector 12,7 veces a 20 µm, 0,69 a 100 µm y 0,36 a 200 µm; el pico real (1,98 mm) recién aparece con `min_opd` ≥ 300 µm (V10) |
| (b) Restar la media de cada línea | Quita solo la constante. Si el espectro tiene forma, crea un escalón en los bordes y empeora | Simulador: el faldón a 20 µm pasa de 0,03 a 0,30 del pico (V6). Datos reales: sigue en el borde (V9) |
| (c) Restar un fondo `B(k)` antes de remuestrear | Quita el núcleo, los faldones y los componentes estáticos | Datos reales con `B` = media por píxel de las líneas del frame: el pico se encuentra en el 100 % de las líneas, con pico/mediana = 153 (V9). Sin fondo, un componente estático puede ganarle al espejo aun dentro de la banda (`acq_100.npz`, V16) |

El entregable 1 aplica (a), con el factor en unidades de FWHM, y (c), según `background_mode`. Además expone `peak_index` para detectar picos en el borde. **No resta la media de cada línea** (b).

La resta de fondo equivale a `y = float64(lines) − B` antes del remuestreo. Como el remuestreo lineal y la media por ventanas son lineales, la implementación remuestrea primero y resta el fondo ya en k uniforme: el resultado es el mismo salvo el redondeo, y el fondo de referencia se remuestrea una sola vez, al construir el `Processor` ([decisión](#registro-de-decisiones)).

| `background_mode` | `B` | Cuándo sirve |
|-------------------|-----|--------------|
| `"none"` | 0 | Solo con `min_opd` por encima de los faldones (≥ 300 µm con los datos actuales) |
| `"reference"` | `BackgroundReference.counts`, el mismo para todas las líneas | Siempre, si se capturó con el brazo de muestra tapado y con los mismos parámetros del sensor. Es el modo recomendado para medir |
| `"frame_mean"` | Media por píxel en ventanas consecutivas de `FRAME_MEAN_LINES` = 100 líneas sobre el eje `-2`, un bloque del grabber | Solo si la OPD varía dentro de cada ventana (el espejo oscila, como en V9). Con el espejo quieto, borra la señal. Útil cuando no hay referencia |

**Ventanas de `"frame_mean"`** (decidido por el usuario el 2026-11-27). Las líneas se agrupan en ventanas consecutivas de `FRAME_MEAN_LINES` = 100 sobre el eje `-2`, el bloque del grabber, y a cada línea se le resta la media de su ventana. Así la vista en vivo (un bloque por frame), las tomas y las notebooks dan el mismo resultado línea por línea.

- **Resto.** Si al final quedan `r < 100` líneas, se les resta la media de la última ventana completa. Si la entrada tiene menos de 100 líneas, se usa la media de toda la entrada.
- **Porciones.** Cada media depende solo de su ventana, así que `spectra()` y `peaks_from_lines()` no necesitan el eje `-2` completo. Procesan en porciones de `chunk_lines` redondeado hacia abajo a un múltiplo de 100 (como mínimo 100; 1000 con el valor por defecto), y el resto final va junto con la última porción. El resultado no depende de `chunk_lines`, y la memoria queda acotada.
- `FRAME_MEAN_LINES` es una constante del módulo y no un campo de `ProcessingConfig`. Si cambiara, cambia `PROCESSING_VERSION`.

#### A6. Pico y normalización

- `spectra = |ZoomFFT(y)| / n_k`. Un coseno de amplitud `A` sobre un espectro plano da un pico de ≈ `A/2` cuentas, independiente de `length_opd` y de la banda.
- Pico: `index = argmax(spectra, axis=-1)`, `opd = opd_nm[index]` y `amplitude = spectra[…, index]`. Si una fila tiene `NaN`, `argmax` devuelve el primer `NaN`: se fuerza `opd = NaN` donde `amplitude` no es finita.
- **Cuantización.** El error es uniforme en ±paso/2, con RMS = paso/√12. Con la banda por defecto (paso de 3317 nm): 958 nm teóricos y 964 nm medidos (V7).
- **Sesgo a OPD baja.** Las colas de la imagen en −OPD y del lóbulo de DC desplazan el pico: +306 nm a 50 µm y +123 nm a 100 µm, contra < 21 nm a partir de 300 µm (V7, simulador). Es una **limitación conocida**; la ventana de Hann lo reduce ([tema abierto](#temas-abiertos)).

#### A7. Discretización en profundidad

- **El zoom no mejora la resolución.** El ancho de la PSF lo fija el espectro. Un paso menor que el bin natural muestrea la PSF más fino (como el *zero padding*) y reduce el error de cuantización del pico.
- **Pauta:** paso ≤ resolución/2, para muestrear cada pico con al menos dos bins. Si no se cumple, se emite el aviso W1.
- **Valores por defecto:** banda de 20,1 µm a 6,81 mm con `length_opd` = 2048, es decir, un paso de 3,32 µm, menor que 10,05/2.
- **El setter `axial_resolution` del código no fija una resolución.** Fija `length_opd = int((max − min)/valor)`, o sea, el **paso**. Además depende del orden de las asignaciones (si la banda cambia después, el largo no se recalcula) y trunca, así que el paso queda mayor que el pedido. Se reemplaza por `ProcessingConfig.with_opd_step()`.
  - Ejemplo de `frequency_analysis_2.py`: banda de 1,2 a 3,0 mm con paso de 100 nm, o sea, `length_opd` = 18 000 bins.

#### A8. Costo y presupuesto de rendimiento

| Paso | Costo | Medido, 100 líneas, `length_opd` = 2048 (V4) |
|------|-------|-----------------------------------|
| `uint16 → float64` | O(n·n_px) | 0,4 ms |
| Remuestreo (gather) | O(n·n_k) | 2,9 ms |
| Transformada con `ZoomFFT` en float64 | O(n·M·log M), con `M = next_fast_len(n_k + length_opd − 1)` | 12,4 ms (con 18 000 bins: 74 ms) |
| Transformada con la CZT propia en `complex64` (adoptada) | Igual | 5,9 ms |
| Módulo y `argmax` | O(n·length_opd) | 0,6 ms (con 18 000 bins: 7 ms) |
| Construcción del `Processor` | Una vez | 0,7 ms (con 18 000 bins: 2,2 ms) |

**Máquina del benchmark:** Intel Core i5-1334U (portátil, 10 núcleos y 12 hilos), 15,7 GB de RAM, Windows 11 Pro 10.0.26200, plan de energía Alto rendimiento, con cargador, Python 3.14.7, numpy 2.4.6 y scipy 1.17.1. Los tiempos variaron mucho entre corridas, probablemente por el control térmico.

| Pipeline, frame de 100 líneas | Mediana | p95 | Líneas/s |
|-------------------------------|---------|-----|----------|
| Actual (`interp1d` + `zoom_fft()`), `length_opd` = 2048 | 26,5 ms | 47,6 ms | ≈ 3800 |
| Propuesto (gather + `ZoomFFT`), `length_opd` = 2048, 5 corridas | 27–41 ms (mínimo 15,6) | 45–62 ms | 2400–3700 |
| Propuesto, `length_opd` = 18 000 | 137–174 ms | 172–217 ms | ≈ 600 |
| Adoptado (F1b): `process(frame)` con gather + CZT propia en `complex64`, `length_opd` = 2048, corrida 1 | 21,1 ms | 38,1 ms | ≈ 4700 |
| Adoptado (F1b), `length_opd` = 2048, corridas 2–7, a batería y con la CPU compartida | 36,6–43,0 ms (mínimo por llamada ≈ 8,5) | 46,9–58,5 ms | 2300–2700 |
| Adoptado (F1b), `length_opd` = 8192: corrida 1 / corridas 2–7 | 50,6 / 82–94 ms | 105 / 103–126 ms | ≈ 2000 / 1100 |
| Adoptado (F1b), `length_opd` = 18 000 (1,2–3,0 mm con 100 nm): corrida 1 / corridas 2–7 | 93,0 / 136–161 ms | 193 / 161–213 ms | ≈ 1100 / 620–740 |
| Variante: NUDFT matricial `complex64`, `length_opd` = 2048 | 29,8 ms | 34,8 ms | — |

Las filas «Adoptado (F1b)» son mediciones de `scripts/bench_processing.py` sobre la implementación, con `background_mode = "reference"`, el 2026-12-01, en la misma portátil (Windows 11 Pro 10.0.26300). Reemplazan a las estimaciones de la versión 0.2 (16–25 ms y 27–37 ms con 2048 bins; 74–94 ms y 93–117 ms con 18 000). La corrida 1 se hizo con la máquina más libre; en las corridas 2–7 la portátil estaba a batería (`Win32_Battery` en descarga, 1,3 GHz) y otros procesos (otro agente en paralelo y el antivirus) ocupaban entre el 40 y el 70 % de la CPU. El mínimo por llamada (≈ 8,5 ms) muestra que la diferencia es de la máquina y no del cálculo. Error de la CZT contra `ZoomFFT`, relativo al máximo de cada línea: 5,5·10⁻⁷ (2048), 6,5·10⁻⁷ (8192) y 2,3·10⁻⁷ (18 000). Construcción del `Processor`: 1,0 / 2,4 / 3,4 ms en la corrida 1, con el `exp` complejo, y 2,1–2,3 / 3,2–3,4 / 2,0–4,6 ms a batería, ya con los *chirps* calculados con `cos` y `sin` en lugar del `exp` complejo (cinco veces más rápido con 18 000 bins). El precálculo casi no cambia el tiempo de `process()`, porque domina la transformada. Su valor está en no repetir trabajo y en fijar un único camino de cálculo.

**Presupuesto**, para la PC del laboratorio:

| Id | Criterio | Motivo |
|----|----------|--------|
| B1 | Vista en vivo: 100 líneas con `length_opd` = 2048 en una mediana ≤ 25 ms y un p95 ≤ 50 ms | Con el refresco por defecto de 20 Hz (50 ms), el procesamiento (≤ 25 ms) y el dibujo (G1 de [Visualización](visualizacion.md#a8-costo-de-dibujo), ≤ 15 ms) comparten el GIL y suman 40 ms de mediana: el 80 % del período, con 10 ms de margen. Con un p95 de un período, se descarta como mucho un frame |
| B2 | Medición con procesamiento en línea solo si `t_p95 ≤ 0,8 × 100 × line_time_us·10⁻⁶`. Si no, Adquisición guarda la señal cruda y procesa después | Con `ZoomFFT` exigía `line_time` ≥ 560–780 µs en esta portátil; con la CZT, medido en F1b, ≥ 480 µs (corrida 1) o 590–730 µs (a batería). La cámara llega a 25 µs (40 000 líneas/s) |
| B3 | Construir un `Processor` en ≤ 5 ms | Corre en el hilo de la interfaz |

**Con `ZoomFFT` en float64, esta portátil no cumplía B1.** Por eso el entregable 1 usa la CZT propia en `complex64` (decidido por el usuario el 2026-11-27): divide por dos la transformada, con un error relativo de 2·10⁻⁷. **Medido en F1b:** la corrida 1 dio una mediana de 21,1 ms y un p95 de 38,1 ms, que cumplen B1; a batería y con la CPU compartida, 37–43 ms y 47–58 ms, que no lo cumplen. B3 se cumplió en todas las corridas después de optimizar los *chirps* (≤ 4,6 ms de mediana). Hay que repetir el benchmark con cargador y la máquina libre, y en la PC del laboratorio ([tema abierto](#temas-abiertos)). Si la PC del laboratorio no cumple B1, se baja la tasa de refresco (la vista descarta frames) o se reduce `length_opd`.

**Benchmark (`scripts/bench_processing.py`).**

1. Construye un `Processor` con el eje λ de la calibración actual para `length_opd` ∈ {2048, 8192, 18 000}: la banda por defecto con 2048 y 8192 bins, y 1,2–3,0 mm con un paso de 100 nm (18 000 bins). Mide la mediana y el máximo de 20 construcciones.
2. Genera sus propios frames de 100 × 2048 `uint16`, como el simulador: fuente gaussiana sobre un pedestal y franjas con una OPD que oscila entre líneas, más ruido. (En F1b el simulador de Espectrómetro todavía no existía en la rama.)
3. Hace 20 repeticiones de calentamiento y 200 medidas de `process(frame)` con `perf_counter`, con `background_mode = "reference"` (se cambia con `--background`).
4. Informa la mediana, el p95, las líneas/s, el tiempo de construcción, la CPU, las versiones de numpy y scipy y el error relativo de la CZT contra `scipy.signal.ZoomFFT`.
5. Con `--check` devuelve 1 si no se cumplen B1 o B3.

Las pruebas de pytest no miden tiempos, para que no fallen al azar.

#### Verificación del código actual

| # | Código actual | Valor verificado | ¿Coincide? | Acción |
|---|---------------|------------------|------------|--------|
| 1 | Eje k = `flip(2π/λ)`, grilla `linspace(k_min, k_max, N)`, `interp1d` lineal con la señal invertida | Emparejamiento correcto ([A1](#a1-eje-k-y-remuestreo)). La interpolación lineal atenúa −1,7 dB a 4 mm y −5,1 dB a 6,8 mm (V2) | Sí en posición; atenúa la amplitud | Gather lineal precalculado sin `flip`. Cúbica: [tema abierto](#temas-abiertos) |
| 2 | `f = OPD/2π`, `fs = 1/δk` y `endpoint=False` | Derivación [A2](#a2-frecuencia-de-la-dft-y-opd). La DFT explícita coincide hasta 10⁻⁸ (V1) | Sí | Se mantiene |
| 3 | Eje OPD = `linspace(min, max, length_opd, endpoint=False)` | Coincide bin a bin con la grilla de la `ZoomFFT` (V1) | Sí | Se mantiene |
| 4 | `max_opd` por defecto = `π/(2·δk)` = 4,26 mm, usado como OPD | OPD máxima = `π/max(δk_píxel)` = 6,81 mm; profundidad = OPD/2 = 3,41 mm ([A3](#a3-opd-máxima-y-profundidad-máxima)) | **No** | `max_opd_limit_nm` y `max_depth_nm` por separado. Entre 4,26 y 6,81 mm, el código daba el pico en el borde (V2) |
| 5 | Resolución axial = `2π/Δk` = 8,33 µm | Es el primer cero de la PSF de un espectro plano. FWHM plano: 10,05 µm; gaussiano: `(4·ln2/π)·λ0²/Δλ`; datos reales: 11,6 µm (V5, V11) | **No** | FWHM, con `source_fwhm_nm` opcional y el máximo de los dos casos |
| 6 | Rechazo de DC: `min_opd` = 2 × 8,33 µm = 16,7 µm | Sirve con el simulador, pero en los datos reales el faldón supera al reflector hasta unos 200 µm (V9, V10) | **No** con datos reales | Piso = 2 × FWHM, más `peak_index` y resta de fondo en el entregable 1 (A5) |
| 7 | Setter `axial_resolution` → `length_opd = int((max − min)/res)` | Fija el paso, no la resolución; depende del orden y trunca ([A7](#a7-discretización-en-profundidad)) | **No** | Se quita. `with_opd_step()` con `ceil`, más `opd_step_nm` derivado |
| 8 | Pico = `opd[argmax]` | Correcto, con un error de ±paso/2 (RMS de 964 nm por defecto). La interpolación gaussiana de tres puntos lo baja a 13 nm (V7) | Sí | Se mantiene. Interpolación entre bins: [tema abierto](#temas-abiertos) |
| 9 | Módulo sin normalizar | La escala depende de `n_k` | — | Dividir por `n_k`, para quedar en cuentas |
| 10 | `line_timestamps` con `t_final = perf_counter()` tomado **después** de procesar (`gui.py`) | Los instantes llegan tarde por el tiempo de lectura y de proceso (decenas de ms), con jitter entre frames | **No** | Pasa a Espectrómetro (`Frame.line_times_s`). Procesamiento no calcula tiempos |
| 11 | Simulador: `OPD(t) = media − β·sin(Ωt)`, descrito como la posición `x_s − x_r` | En reflexión, `OPD = 2·(x_s − x_r)`: sus parámetros son OPD, no desplazamiento | No (documentación) | Se informa a Espectrómetro |
| 12 | `tests/test_zoom_fft.py` usa `api.full_max_opd`, que no existe, y tolera un error de `min_opd` (16,7 µm) | Dos pruebas fallan, y la tolerancia es ocho veces el paso por defecto del código (2,07 µm) | No | Pruebas nuevas, con tolerancia de paso/2 y referencia NUDFT |

**Impacto en los datos ya medidos.** Decidido por el usuario el 2026-11-27: los análisis hechos con el código anterior no se reprocesan. Los `.npz` conservan la señal cruda, por si hiciera falta más adelante.

- Los `.npz` de `data/` guardan la señal cruda (`uint16`), así que se pueden reprocesar por completo con el diseño nuevo.
- Picos de las notebooks, que fijan la banda a mano y no restan fondo, comparados con los picos con resta de fondo `frame_mean` (V15, V16):

  | Serie | Banda | Coincidencia (< 10 µm) | Diagnóstico |
  |-------|-------|------------------------|-------------|
  | `acq_<f>hz_<lt>us.npz` (`frequency_analysis_2.py`) | 1,2–3,0 mm | 100 % en los 4 archivos probados | Válidos |
  | `acq_10.npz`, `acq_1000.npz` (`frequency_analysis.py`) | 2–4 mm | 100 % | Válidos |
  | `acq_10000.npz` | 2–4 mm | 90,5 % | Algunas líneas tienen señal débil |
  | `acq_1.npz` | 2–4 mm | 74,2 % | El espejo llega a 4,21 mm: el 26 % de las líneas cae fuera de la banda |
  | `acq_100.npz` | 2–4 mm | **0 %** | Todos los picos están en 2,4434 mm (desvío 0): es un componente estático del frame, no el espejo, que se mueve entre 3,19 y 3,83 mm |

- Afectado:
  - todo pico de la vista en vivo con la banda por defecto: era el faldón de DC, no el espejo;
  - la resolución que mostraba la interfaz: 8,33 µm, contra 11,6 µm medidos;
  - la interpretación de las amplitudes: `frequency_analysis_2.py` grafica `max − min` de la OPD como «Amplitud [nm]». Esa magnitud es el pico a pico de la OPD, que equivale a 2 × el pico a pico del desplazamiento del espejo, o a 4 × su amplitud.

### Manejo de Errores y Tolerancia a Fallos

Jerarquía: `ProcessingError(HfoctError)`, con `ProcessingConfigError(ProcessingError, ValueError)` e `ProcessingInputError(ProcessingError, ValueError)`, como `InvalidSettingsError` de Espectrómetro. `ProcessingConfigError` tiene `field: str`, el nombre del campo en inglés para que la vista marque el control, y un mensaje en español.

| Id | Situación | Comportamiento |
|----|-----------|----------------|
| C1 | `min_opd_nm` < 0 o no finito | `ProcessingConfigError(field="min_opd_nm")` en el constructor |
| C2 | `max_opd_nm` ≤ 0 o no finito, o `min ≥ max` con ambos dados | `ProcessingConfigError` en el constructor |
| C3 | `length_opd` fuera de 2…32 768 | `ProcessingConfigError(field="length_opd")`. El tope acota la memoria transitoria de la CZT (≈ 56 MB por frame) |
| C4 | `dc_rejection_factor` < 0 o no finito; `source_fwhm_nm` ≤ 0 | `ProcessingConfigError` en el constructor |
| C5 | `max_opd` resuelto > `max_opd_limit_nm` | `ProcessingConfigError(field="max_opd_nm")` en `resolve()`: «Supera la OPD máxima sin aliasing (6,81 mm)» |
| C6 | Ancho de banda resuelto < `axial_resolution_nm` (incluye `min ≥ max`) | `ProcessingConfigError(field="min_opd_nm")` en `resolve()` |
| C7 | `from_dict()` con claves desconocidas o tipos inválidos | `ProcessingConfigError`. La Aplicación descarta la preferencia y registra un aviso |
| C8 | `background_mode` fuera de `"none"`, `"reference"` y `"frame_mean"` | `ProcessingConfigError(field="background_mode")` en el constructor |
| C9 | `background_mode = "reference"` sin `BackgroundReference`, o con uno de otro largo | `ProcessingConfigError(field="background_mode")` al construir el `Processor`: «Falta capturar el fondo de referencia» |
| E7 | `BackgroundReference.from_lines()` con una forma que no termina en `n_pixels`, sin líneas o con valores no finitos | `ProcessingInputError` |
| W3 | Fondo capturado con otros parámetros del sensor | `ProcessedFrame.background_stale = True`, frame por frame. No es un error |
| W1 | `opd_step_nm` > `axial_resolution_nm`/2 | Aviso en `ResolvedConfig.warnings`: los picos pueden quedar entre bins |
| W2 | `min_opd_nm` < `dc_floor_nm` | Aviso: la banda incluye el lóbulo de DC |
| E1 | `wavelength_nm` no es 1-D, tiene menos de 2 elementos o valores no finitos o ≤ 0, o no es estrictamente creciente | `ProcessingInputError` en `SpectralAxis.from_wavelength()` |
| E2 | `lines.shape[-1] ≠ n_pixels`, o un arreglo complejo o no numérico | `ProcessingInputError` en `process()`, `spectra()` y `resample()` |
| E3 | Línea con `NaN` o `inf` (solo en entradas float de las notebooks) | Su fila de `spectra` queda `NaN`, y `peak_opd_nm` y `peak_amplitude` también (`peak_index` queda en 0, sin significado). Sin excepción. Con `"frame_mean"`, la media de la ventana ignora esas líneas, así que las demás no se afectan |
| E4 | Frame sin líneas | `ProcessedFrame` con arreglos de 0 filas |
| E5 | Pico en el borde (`peak_index` 0 o `length_opd − 1`) | Se conserva el valor. **Limitación conocida:** el máximo real puede estar fuera de la banda o ser el faldón de DC (A5). Visualización puede marcarlo |
| E6 | Arreglo enorme en una notebook (p. ej. 5200 líneas con `length_opd` = 18 000) | `spectra()` procesa en bloques de `chunk_lines` (por defecto 1024) para acotar la memoria transitoria. El resultado completo igual ocupa `n·length_opd·8` bytes; un `MemoryError` se propaga |
| S1 | La configuración no es válida para un eje nuevo (por ejemplo, otra calibración) | La sesión reintenta con `min_opd_nm = max_opd_nm = None`, emite `errorOccurred("La banda no es válida para el equipo conectado; se restableció la banda completa.")` y `configChanged` |
| S2 | Ni la configuración por defecto es válida (eje degenerado) | `processor = None`, estado `NO_AXIS` y `errorOccurred` |
| S3 | `set_config()` con una configuración inválida (incluido C9) | Lanza `ProcessingConfigError` en el hilo de la interfaz y no cambia nada |
| S4 | `set_background(None)` con `background_mode = "reference"`; un equipo nuevo (cambia `camera_id` o `n_pixels`) que invalida el fondo; o el arranque con `background_mode = "reference"` en las preferencias, donde el fondo no se persiste | La sesión borra el fondo, pasa a `background_mode = "none"`, reconstruye el `Processor` y emite `backgroundChanged`, `configChanged` y `errorOccurred("Se borró el fondo de referencia; la resta de fondo quedó desactivada.")` |

### Gestión de Estado

`ProcessingSession` expone su estado como propiedad (`state`, señal `stateChanged`).

```mermaid
stateDiagram-v2
    [*] --> NO_AXIS
    NO_AXIS --> READY: infoChanged con eje λ (Processor construido)
    READY --> READY: set_config() o eje nuevo (se reconstruye el Processor)
    READY --> NO_AXIS: infoChanged(None) o S2
```

| Estado | Descripción |
|--------|-------------|
| `NO_AXIS` | No hay equipo conectado ni eje λ. `processor` y `resolved` son `None`. La configuración se puede editar: se valida sin el eje (C1–C4) |
| `READY` | Hay un `Processor` vigente para la configuración y el eje actuales |

Reglas de transición:

- `set_config()` funciona en los dos estados. En `READY` reconstruye el `Processor` y emite `processorChanged`.
- `preview()` devuelve `None` en `NO_AXIS`.
- Cada cambio emite, en este orden y solo lo que cambió: `backgroundChanged`, `configChanged`, `processorChanged`, `stateChanged` y, al final, `errorOccurred` por cada mensaje (S1, S2 y S4). Los workers usan el `Processor` recibido a partir del frame siguiente.
- `set_config()` verifica C9 en los dos estados: sin fondo, `"reference"` lanza `ProcessingConfigError` también en `NO_AXIS`.
- Desconectar (`infoChanged(None)`) no borra el fondo: si se reconecta el mismo equipo, se vuelve a usar. Un equipo con otro `camera_id` u otro `n_pixels` lo borra (S4); si el modo no era `"reference"`, solo se emite `backgroundChanged(None)`, sin mensaje.
- En S2 la configuración del usuario se conserva, y `preview()` devuelve `None`. S1 solo restablece la banda: si la banda ya era automática, es S2.
- **Construcción.** Lo que se corrige al construir (S4 por arrancar con `"reference"`, y S1 o S2 si el espectrómetro ya está conectado) queda aplicado en `config` y en `error_message` sin emitir `configChanged`, porque todavía no hay receptores. El `errorOccurred` de esos mensajes se emite en la primera vuelta del bucle de eventos (`QTimer.singleShot(0)`), así lo recibe la Aplicación aunque conecte la señal después de construir la sesión.
- Adquisición copia `processor` al iniciar la medición y no sigue los cambios posteriores, como fija la [arquitectura](arquitectura.md#estado-compartido-de-la-aplicación).

```mermaid
sequenceDiagram
    actor U as Usuario
    participant V as Vista (Visualización)
    participant P as ProcessingSession
    participant W as Worker de la vista en vivo
    U->>V: cambia la banda
    V->>P: preview(config) → ResolvedConfig (nm/bin, resolución, avisos)
    V->>P: set_config(config)
    P->>P: Processor(wavelength_nm, config) en el hilo GUI, ~1 ms
    P-->>V: configChanged, processorChanged
    P-->>W: processorChanged (conexión encolada)
    W->>W: el frame siguiente usa el Processor nuevo
    W-->>V: ProcessedFrame (resolved nuevo)
```

### Registro de Decisiones

| Decisión | Motivación |
|----------|------------|
| Resolución axial = FWHM de la PSF en OPD. Por defecto, la del detector (`7,582/Δk`); con `source_fwhm_nm`, el máximo con la gaussiana | `2π/Δk` es el primer cero de un espectro plano: la FWHM real es entre 1,2 y 1,85 veces mayor (A4). Medir el espectro en cada frame se descartó porque depende de la muestra; queda como herramienta en el entregable 2 |
| OPD máxima = `π/max(δk_píxel)` (6,81 mm), y es la `max_opd` por defecto | Por encima, los píxeles azules tienen aliasing. Se descartaron `π/(2·δk)` (mezcla profundidad y OPD) y `π/δk` (8,52 mm, con aliasing en parte del espectro) |
| El eje es siempre OPD; la profundidad (`OPD/2`) es solo un valor derivado | Lo fija la arquitectura (`_nm` = OPD), y así se evita el factor 2 que hoy se mezcla |
| `n_k = n_pixels` y grilla uniforme entre los k extremos | Conserva la información sin sobremuestrear. Con los píxeles en 6,81 mm, la grilla uniforme (8,52 mm) no es el límite |
| Remuestreo lineal con índices y pesos precalculados | El más barato (2,9 ms). La cúbica de Keys cuesta el doble y queda como tema abierto. La NUDFT es exacta, pero cuesta O(n·n_px·length_opd) y 64 MB para `length_opd` = 2048, y no escala a 18 000: solo se usa como referencia de pruebas |
| Transformada con una CZT propia en `complex64`, precalculada; `scipy.signal.ZoomFFT` en float64 solo como referencia de las pruebas, con un error relativo ≤ 1·10⁻⁵. Decidido por el usuario el 2026-11-27 | Divide por dos el costo de la transformada (5,9 contra 12,4 ms), con un error relativo medido de 2·10⁻⁷. La PC del laboratorio es parecida a la portátil, que con `ZoomFFT` no cumplía B1 |
| `spectra = \|X\|/n_k`, en cuentas | La amplitud no depende de `n_k`, `length_opd` ni la banda |
| No restar la media de cada línea | Empeora el lóbulo con espectros con forma (A5, V6) |
| float64 en el remuestreo, el módulo y el pico; `complex64` solo en la transformada | La aplicación y las notebooks siguen usando el mismo camino, así que dan resultados idénticos. El módulo en float64 mantiene el contrato de `ProcessedFrame.spectra` |
| `Processor` inmutable, reconstruido en el hilo GUI y entregado a los workers por `processorChanged` | Construir cuesta ≤ 2,2 ms. La inmutabilidad permite compartirlo entre hilos sin *locks*, como los tipos compartidos |
| Ante una configuración inválida para un eje nuevo, se restablece la banda y se avisa | La aplicación siempre queda con un `Processor` usable. Se descartó dejarla sin procesamiento hasta que el usuario corrija |
| `ProcessedFrame` agrega `peak_index` y `resolved` | Detectar picos en el borde e identificar la configuración de cada frame sin comparar arreglos |
| `with_opd_step()` reemplaza al setter `axial_resolution` | El nombre era engañoso y el resultado dependía del orden (A7) |
| `PROCESSING_VERSION = 1`, guardado con cada medición | Cambios futuros (ventana, fondo) quedan trazables en los datos. La versión 1 ya incluye la CZT en `complex64` y las ventanas de 100 líneas de `"frame_mean"`, porque los dos entran en el entregable 1 |
| `ProcessingSession(spectrometer)` usa solo `info` e `infoChanged` | Sigue la composición de la arquitectura. Para las pruebas, `set_wavelength_axis()` permite usarla sin espectrómetro |
| Resta de fondo (A5-c) en el entregable 1, con `background_mode` (`"none"`, `"reference"` o `"frame_mean"`) y `BackgroundReference`. Decidido por el usuario el 2026-11-26 | Sin ella, con la banda por defecto, el 100 % de los picos reales caen en el borde y el usuario tiene que subir `min_opd` a mano (≥ 300 µm). Además, un componente estático puede ganarle al espejo dentro de la banda (`acq_100.npz`, V16). El fondo es un dato aparte de la configuración, para que `ProcessingConfig` siga siendo serializable en las preferencias sin arreglos |
| `background_mode = "none"` por defecto en `ProcessingConfig` | El modelo no puede suponer que existe una referencia. La vista avisa los picos en el borde y propone capturar el fondo |
| `"frame_mean"` en ventanas de 100 líneas, el bloque, en todos los usos. Decidido por el usuario el 2026-11-27 | Con la media de toda la entrada, la vista (100 líneas) y una toma (N líneas) daban resultados distintos, y la memoria dependía del largo de la toma ([A5](#a5-rechazo-de-dc)) |
| A3–A5 aprobadas: OPD máxima de 6,81 mm, resolución axial como FWHM (10,05 µm) y piso de DC de 2 × FWHM con resta de fondo. Decidido por el usuario el 2026-11-27 | Las derivaciones se verificaron con señales sintéticas y con los datos reales (V1–V16). La verificación con un espejo a una OPD conocida queda como tema abierto |
| Implementación (F1b, 2026-12-01): la resta de fondo se hace después del remuestreo, en k uniforme | El remuestreo lineal y la media por ventanas son lineales, así que `resample(x − B) = resample(x) − resample(B)` salvo el redondeo (las pruebas lo verifican). El fondo de referencia se remuestrea una vez al construir el `Processor`, y las líneas `uint16` se remuestrean sin convertirlas antes a float64 |
| Implementación (F1b): el módulo se calcula sobre el resultado `complex64` y se escribe en float64; el *chirp* de salida no se aplica para el módulo, porque `\|post_m\| = 1`, y la escala `1/n_k` y el `1/L` de la FFT inversa van dentro del filtro precalculado | Ahorra tres pasadas sobre `(n_lines, L)` sin cambiar el contrato de `spectra` (float64). El error contra `ZoomFFT` medido es ≤ 7·10⁻⁷ del máximo de cada línea, dentro de 1·10⁻⁵ |
| Implementación (F1b): la CZT transforma en lotes internos de ≤ 2²² elementos (32 MiB por búfer) con FFT de un hilo (`workers=1`) | El lote acota la memoria aunque `chunk_lines` sea grande o `length_opd` llegue a 32 768, y no cambia el resultado, porque cada línea se transforma sola. `workers=-1` no fue más rápido con 100 líneas en la portátil del benchmark |
| Implementación (F1b): con `"frame_mean"`, la media de cada ventana ignora las líneas no finitas | Si no, una línea con `NaN` (E3) dejaría en `NaN` las 100 líneas de su ventana |
| Implementación (F1b): `resample()` devuelve la señal con el fondo ya restado | Es la señal que entra a la transformada, que es lo útil para inspeccionar. Para ver las líneas sin fondo alcanza con un `Processor` con `background_mode = "none"` |
| Implementación (F1b): `BackgroundReference.from_lines()` acepta `n_pixels` opcional, y las excepciones derivan además de `ValueError` | `from_lines()` no conoce el eje, así que E7 («la forma no termina en `n_pixels`») solo se puede verificar si quien captura lo pasa. `ValueError` sigue el criterio de `InvalidSettingsError` |
| Implementación (F3a): `ProcessingSession` se reexporta con importación diferida (PEP 562) | El Model y las notebooks importan `hfoct.processing` sin cargar PySide6 |
| Implementación (F3a): orden fijo de las señales (`backgroundChanged`, `configChanged`, `processorChanged`, `stateChanged`, `errorOccurred`), solo las que cambiaron | Generaliza «`configChanged` antes que `processorChanged`»: quien recibe `processorChanged` ya ve la configuración y el fondo nuevos, y el mensaje llega con el estado ya publicado |
| Implementación (F3a): los mensajes de la construcción (S4 al arrancar con `"reference"`; S1 o S2 con el equipo ya conectado) se emiten en la primera vuelta del bucle de eventos, con la corrección ya aplicada | En el constructor todavía no hay receptores conectados: la barra de estado de la Aplicación no los vería |
| Implementación (F3a): C9 se verifica también en `NO_AXIS`; desconectar conserva el fondo y solo un equipo distinto lo borra; en S2 se conserva la configuración del usuario | El fondo no depende del eje sino del equipo, así que reconectar el mismo no obliga a capturarlo de nuevo. Conservar la configuración en S2 permite volver a `READY` con ella si llega un eje válido |
| Implementación (F3a): `spectrometer` es opcional en el constructor | Las pruebas, y una notebook que quiera la sesión, la usan sin espectrómetro con `set_wavelength_axis()` |
| Pendiente de F1b, hecho en F3a: `bench_processing.py` y las pruebas toman el eje de `load_calibration()`, y el benchmark genera sus frames con `SimulationModel`; una prueba cruzada recupera la OPD del simulador con los tres modos de fondo (error ≤ 0,6 bins; 0,7 con `"frame_mean"`) | Una sola fuente para la calibración. El eje es idéntico bit a bit al de la copia anterior, así que los resultados de las pruebas no cambian. Los frames del benchmark son los mismos salvo el signo de la oscilación de la OPD |

### Temas abiertos

- [x] **Resta de fondo.** Decidido el 2026-11-26: va en el entregable 1 ([A5](#a5-rechazo-de-dc)).
- [ ] **Espectro oscuro** (entregable 2). Restar además un espectro con la fuente apagada separa el pedestal del espectro de la fuente. Hace falta para `estimate_source_fwhm_nm()`.
- [ ] **Ventana de Hann** (entregable 2).
  - Ventaja: baja el sesgo a OPD baja de +306 a −8,5 nm a 50 µm (V7) y los lóbulos laterales.
  - Costo: ensancha la PSF de 10,0 a 16,6 µm (espectro plano) y de 15,3 a 21,3 µm (simulador).
  - No reemplaza la resta de fondo: en los datos reales, el pico sigue en el borde (V9).
  - Se agregaría como campo `window` con `"none"` por defecto.
- [ ] **Pico con interpolación entre bins** (entregable 2). La parábola sobre el logaritmo de los tres bins vecinos baja el error de 964 a 13 nm RMS sin costo apreciable (V7). Requiere `length_opd ≥ 3` y no aplica a los picos en el borde.
- [ ] **Detección de varios picos** (entregable 3). Con `scipy.signal.find_peaks`, prominencia mínima y separación ≥ resolución. Hay que definir cómo se representa: los N mayores en arreglos `(n_lines, N)` con `NaN` de relleno.
- [ ] **Espectro de la fuente.** El FWHM y el centro de la fuente no están documentados. La media de las líneas medidas sugiere unos 67 nm de FWHM, cortada en el extremo azul y montada sobre un pedestal de unas 600 cuentas. Hay que documentarlo para fijar `source_fwhm_nm`, y agregar en el entregable 2 `estimate_source_fwhm_nm(background, dark)`. Hace falta restar un espectro oscuro, porque en los datos reales el lóbulo de DC lo domina el pedestal: mide 10,0 µm, mientras que el pico del espejo mide 11,6 µm.
- [ ] **Roll-off de sensibilidad.** Medir la amplitud de un espejo contra la OPD (de 0,1 a 6,8 mm) para conocer la OPD útil real. A3 solo cubre la parte de la interpolación; falta la resolución óptica del espectrómetro (0,04 nm/píxel según el manual).
- [ ] **Interpolación cúbica.** Recupera 1,6 dB a 4 mm y 2,9 dB a 6,8 mm (V2), con el doble de costo de remuestreo. Decidir después de medir el roll-off.
- [ ] **Verificación con un espejo a una OPD conocida.** Medir un espejo en la platina a varias OPD conocidas y comparar con `peak_opd_nm`, para confirmar A3–A5 con el equipo (H17 de [temas abiertos](temas_abiertos.md)). Antes de la primera medición publicable.
- [ ] **Benchmark en la PC del laboratorio** (antes del entregable 1). Correr `bench_processing.py` con la CZT en `complex64` (en F1b, la portátil cumplió B1 en una corrida y no lo cumplió a batería con la CPU compartida; ver [A8](#a8-costo-y-presupuesto-de-rendimiento)), informar a Visualización la tasa de refresco alcanzable y a Adquisición el `line_time` mínimo para procesar en línea (B2).
- [ ] **Fase compleja del pico** (entregable 3). La OPD por `argmax` resuelve micrómetros. Si se buscan vibraciones de nanómetros, la fase de `X` en el pico da sensibilidad sub-nm. Habría que agregar `peak_phase_rad` y fijar la referencia `k_min`.

## Diseño de Interfaces

### Interfaces Internas

Lo que reexporta `hfoct/processing/__init__.py`: `ProcessingConfig`, `SpectralAxis`, `ResolvedConfig`, `BackgroundReference`, `Processor`, `ProcessedFrame`, `Peaks`, `ProcessingSession`, `ProcessingError`, `ProcessingConfigError`, `ProcessingInputError`, `MAX_LENGTH_OPD`, `FRAME_MEAN_LINES` y `PROCESSING_VERSION`. `ProcessingSession` se importa en el primer acceso (PEP 562): importar el paquete no importa Qt, así las notebooks no cargan PySide6.

#### `Processor` (Model)

| Miembro | Hilo | Propósito | Errores |
|---------|------|-----------|---------|
| `Processor(wavelength_nm: ArrayLike, config: ProcessingConfig = ProcessingConfig(), background: BackgroundReference \| None = None)` | Cualquiera | Construye el eje, resuelve la configuración y precalcula el gather y la CZT. `background` solo se usa con `background_mode = "reference"` | `ProcessingInputError` (E1), `ProcessingConfigError` (C5, C6, C9) |
| `axis: SpectralAxis`, `config: ProcessingConfig`, `resolved: ResolvedConfig`, `background: BackgroundReference \| None`, `opd_nm: ndarray` | — | Solo lectura | — |
| `process(frame: Frame) -> ProcessedFrame` | Worker | Transforma las `frame.lines` y ubica los picos | `ProcessingInputError` (E2) |
| `spectra(lines: ArrayLike, *, chunk_lines: int = 1024) -> ndarray` | Cualquiera, nunca el GUI | `(..., n_pixels) → (..., length_opd)` en float64. Admite dimensiones iniciales arbitrarias (p. ej. `(n_freq, n_sweep, n_lines, n_px)`). Con `"frame_mean"`, las porciones se alinean a las ventanas de 100 líneas (A5) | E2 |
| `peaks(spectra: ArrayLike) -> Peaks` | Cualquiera | `(..., length_opd) → Peaks` con la forma `(...)` | `ProcessingInputError` si `shape[-1] ≠ length_opd` |
| `peaks_from_lines(lines: ArrayLike, *, chunk_lines: int = 1024) -> Peaks` | Cualquiera, nunca el GUI | Picos sin guardar la transformada: procesa por bloques de `chunk_lines` y conserva solo los picos. Con `"frame_mean"`, usa las mismas ventanas de 100 líneas que `spectra()` ([A5](#a5-rechazo-de-dc)), así que no necesita el eje `-2` completo. La memoria queda acotada aunque la toma sea larga | E2 |
| `resample(lines: ArrayLike) -> ndarray` | Cualquiera | Señal que entra a la transformada: las líneas en k uniforme `(..., n_k)`, con el fondo de `background_mode` ya restado, para inspección | E2 |
| `n_pixels`, `length_opd` *(nuevo)* | — | Atajos de solo lectura a `axis.n_pixels` y `resolved.length_opd` | — |

Uso desde una notebook, con los metadatos que guarda Adquisición:

```python
from hfoct.acquisition import load_measurement
m = load_measurement("D:/datos/2026-11-26_barrido")
# Una toma, con su propio fondo:
processor = m.processor(0)                # Processor(wavelength_nm, config, background) de la toma 0
peaks = processor.peaks_from_lines(m.take(0).raw)      # raw: (n_lines, 2048) uint16
# Todo el barrido como grilla, si la medición tiene un único fondo o ninguno:
processor = m.processor()                 # ValueError si hay más de un fondo
raw = m.to_xarray(("raw",), grid=True)["raw"].values  # (n_freq, n_lpp, n_rep, n_lines, 2048)
peaks = processor.peaks_from_lines(raw)   # peaks.opd_nm: (n_freq, n_lpp, n_rep, n_lines)
```

Con varios fondos (uno por combinación de parámetros, [A6 de adquisicion.md](adquisicion.md#a6-fondo-por-parámetros)), se usa un `Processor` por toma, como en el ejemplo de esa SDS. `processor.spectra(raw)` da la transformada completa, si cabe en memoria.

#### `ProcessingSession` (ViewModel): propiedades

| Propiedad | Tipo | Señal | Descripción |
|-----------|------|-------|-------------|
| `state` | `ProcessingSession.State` | `stateChanged` | `NO_AXIS` o `READY` |
| `config` | `ProcessingConfig` | `configChanged` | Configuración vigente, con sus `None` |
| `processor` | `Processor \| None` | `processorChanged` | `Processor` vigente; `None` en `NO_AXIS` |
| `resolved` | `ResolvedConfig \| None` | `processorChanged` | Atajo a `processor.resolved`: lo que muestra la vista (nm/bin, resolución, OPD y profundidad máximas, avisos) |
| `background` | `BackgroundReference \| None` | `backgroundChanged` | Fondo de referencia vigente. Adquisición lo copia junto con `processor` al iniciar una medición |
| `error_message` | `str` | `errorOccurred` | Último mensaje de error |

#### Métodos

| Método | Hilo | Propósito | Errores |
|--------|------|-----------|---------|
| `ProcessingSession(spectrometer: SpectrometerSession \| None = None, config: ProcessingConfig \| None = None, parent: QObject \| None = None)` | GUI | Conecta `spectrometer.infoChanged` y toma el eje de `spectrometer.info` si ya hay equipo. Sin `spectrometer` (pruebas), el eje llega con `set_wavelength_axis()` | `TypeError` si `config` no es `ProcessingConfig` |
| `set_config(config: ProcessingConfig) -> None` | GUI, ≤ 5 ms | Valida, reconstruye y emite. No hace nada si `config` es igual a la vigente | `ProcessingConfigError` (S3) |
| `preview(config: ProcessingConfig) -> ResolvedConfig \| None` | GUI | Valores derivados y avisos sin aplicar nada. No verifica C9, porque el fondo no cambia la banda ni los valores derivados | `ProcessingConfigError` (C1–C8) |
| `reset_band() -> None` | GUI | `set_config(replace(config, min_opd_nm=None, max_opd_nm=None))` | — |
| `set_background(reference: BackgroundReference \| None) -> None` | GUI, ≤ 5 ms | Reemplaza el fondo. Si el modo es `"reference"`, reconstruye el `Processor` y emite `processorChanged`; en otro modo solo emite `backgroundChanged`. La captura la hace quien lee las líneas, con `BackgroundReference.from_lines()`. En `NO_AXIS` no se puede verificar el largo: se verifica al llegar el eje (S4) | `ProcessingInputError` si `counts` no tiene `n_pixels` elementos; `TypeError` con otro tipo; con `None` y modo `"reference"`, S4 |
| `set_wavelength_axis(wavelength_nm: ndarray \| None) -> None` (`Slot`) | GUI | La llama la propia sesión ante `infoChanged`. Es pública para las pruebas | S1, S2 por señal |

#### Señales

| Señal | Argumentos | Descripción |
|-------|------------|-------------|
| `configChanged` | `ProcessingConfig` | Cambió la configuración (incluido el respaldo S1) |
| `processorChanged` | `object` (`Processor \| None`) | Hay un `Processor` nuevo. Los workers se conectan con conexión encolada |
| `backgroundChanged` | `object` (`BackgroundReference \| None`) | Se capturó, reemplazó o borró el fondo (incluido S4) |
| `stateChanged` | `ProcessingSession.State` | Cambió el estado |
| `errorOccurred` | `str` | Mensaje en español (S1, S2) |

### Interfaces Externas

| Sistema | Relación | Implicación |
|---------|----------|-------------|
| Espectrómetro: `Frame` y `SpectrometerInfo` | Consume `frame.lines` (cualquier tipo real; se convierte a float64) y `info.wavelength_nm` (estrictamente creciente) | El error relativo de la calibración λ pasa tal cual a la OPD (`OPD ∝ 1/δk`). La calibración necesita una fuente y una fecha |
| Espectrómetro: `SpectrometerSession` | `ProcessingSession` usa `info` e `infoChanged` | Si una lectura en curso cambia de calibración, sus frames se procesan con el eje anterior hasta que llega `processorChanged` |
| Espectrómetro: simulador | Las pruebas de integración usan sus frames | Su `OPD(t)` debe ser OPD (verificación #11). Conviene que exponga la OPD real de cada línea, para usarla como referencia |
| Visualización | Edita la configuración con `set_config()` y `preview()`, muestra `resolved` y grafica `ProcessedFrame`. Captura el fondo con las líneas que lee (`BackgroundReference.from_lines()`) y lo entrega con `set_background()` | Descarta los frames con un `resolved` que no es el vigente, marca los picos en el borde, avisa `background_stale` y convierte nm a µm solo en la vista |
| Adquisición | Copia `processor` y `background` al iniciar. Guarda `config.to_dict()`, `resolved.to_dict()`, `PROCESSING_VERSION`, `wavelength_nm` y, si hay, el fondo (`background.to_dict()`, o `counts` como arreglo nativo) | Decide entre procesar en línea o después según B2. Puede capturar un fondo propio como paso previo de la medición |
| Notebooks | `load_measurement()` de Adquisición, `Processor(...)`, `spectra()`, `peaks()` y `peaks_from_lines()` | Mismos resultados que la aplicación, con la misma configuración y el mismo eje |
| Aplicación | Preferencias con `to_dict()`/`from_dict()`. Composición `ProcessingSession(spectrometer, config)` | Si `from_dict()` falla, usa `ProcessingConfig()` |
| numpy y scipy | `numpy` y `scipy.fft` para la CZT; `scipy.signal.ZoomFFT` (scipy ≥ 1.8) solo en las pruebas, como referencia | Se declaran explícitamente en `pyproject.toml`, como fija la [arquitectura](arquitectura.md#estructura-del-repositorio) |

### Interfaces de Usuario

No aplica: el módulo no tiene pantallas. Los controles de banda y de `length_opd` y la información derivada los provee Visualización, con `ProcessingSession.preview()` y `resolved` (ver el [encargo de Visualización](plan_de_diseno.md#visualización-visualizacionmd)).
