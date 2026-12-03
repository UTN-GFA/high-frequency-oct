---
title: Espectrómetro
status: Revisado
date: 2026-12-03
author: Claude (agente de diseño)
version: 0.3
---

# Especificación de Diseño de Software: Espectrómetro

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
  - [Interfaces de Usuario](#interfaces-de-usuario): [Panel del espectrómetro](#panel-del-espectrómetro)

---

## Introducción

**Espectrómetro** (`hfoct.spectrometer`) es un módulo que permite conectar el Wasatch Photonics Cobra 2048, configurar su sensor y leer sus líneas espectrales con su instante y la cuenta de líneas perdidas. Arbitra el acceso exclusivo entre la vista en vivo y las mediciones, e incluye un simulador con la misma interfaz.

Contexto técnico que condiciona el diseño:

- **Equipo.** Rejilla VPH y un arreglo lineal interno de 2048 píxeles. El manual no nombra el sensor. El control es por el puerto serie de Camera Link (9600 baud, 8N1) con comandos de texto que responden `<ok>` (Manual Cobra §2.2–2.3, p. 8–9).
- **Placa.** La NI PCIe-1433 transfiere por DMA a la memoria de la PC (PCIe-1433 p. 2-6). El archivo de cámara (`.icd`, NI MAX) fija la geometría: el grabber entrega **bloques** de 100 líneas × 2048 píxeles. Es la granularidad mínima de lectura (limitación conocida, ver [arquitectura](arquitectura.md#temas-abiertos)).
- **pylablib 1.4.3.** Guarda los bloques en un *ring buffer* en RAM. Lo que no se lee a tiempo se sobrescribe.
- **Tiempos.** Un bloque dura 100 × `ltm`: 2,5 ms con el `ltm` mínimo de 25 µs y 6,55 s con 65 535 µs. La profundidad de bit baja de 12 a 10 bit al subir el *line rate* (Manual Cobra, Tabla 1).

### Propósito

Que el usuario conecte y ajuste el espectrómetro, y que la vista en vivo y las mediciones reciban líneas fechadas y con pérdidas contadas, con el equipo real o con el simulador.

### Alcance

- **Depende de:** ningún módulo; solo de `hfoct.errors.HfoctError`.
- **Lo usan** (ver [arquitectura](arquitectura.md#módulos)):
  - Procesamiento, solo los tipos `Frame` y `SpectrometerInfo`;
  - Visualización, con una reserva preemptible y `read_latest()`;
  - Adquisición, con una reserva exclusiva, `apply_settings()`, `read_lines()` y `read_available()`;
  - la Aplicación, que aloja `SpectrometerPanel`, guarda las preferencias y llama a `shutdown()`.
- **Modos:** `CobraDriver` (equipo real) o `SimulatedDriver` (`--sim`), detrás del mismo `Protocol`.
- **Fuera de alcance:** k, FFT y picos (Procesamiento); guardar datos (Adquisición); disparo externo (`ats 1`); gfa-lib (solo se documenta el mapeo para un adaptador futuro).

#### Entregables

| Entregable | Alcance |
|------------|---------|
| 1 | Listar, conectar (`init`) y desconectar, con Cobra y simulador. `SensorSettings` validado y aplicado con la secuencia del manual. Calibración desde JSON. Reservas con preempción. `open_stream()` + `read_latest()` y `read_lines(N)`, con tiempos por línea y líneas perdidas. `FrameStream.status()` con `lost_lines_total` y `skipped_lines_total`. Panel, excepciones y `logging` |
| 2 | `read_available()` público, para puntos más largos que el presupuesto de memoria, y `StreamStatus` completo: `unread_frames`, `fill_ratio`, `hold_time_s` y `grabber_lost_frames`. Verificación de parámetros por consulta. Cargar la calibración desde el panel. Aviso de saturación con el fondo de escala verificado |
| 3 | Resultados de la caracterización con hardware ([temas abiertos](#temas-abiertos)): deriva del reloj y período real de línea, `LOST_FRAMES` |

### Definiciones y Acrónimos

Los términos comunes (línea, bloque, `Frame`, *line time*, reserva) están en el [glosario](arquitectura.md#glosario).

| Término | Definición |
|---------|------------|
| `L` | Líneas por bloque (`SpectrometerInfo.lines_per_frame`). Se lee del grabber al conectar, no se fija en el código |
| Ring | Arreglo circular de `n_slots` bloques en RAM donde escribe el DMA |
| Stream | Adquisición continua del grabber sobre el ring, abierta dentro de una reserva (`FrameStream`) |
| Escaneo | Estado `lsc 1` del sensor: genera una línea cada `ltm` |
| Línea perdida | Línea que el grabber adquirió pero se sobrescribió en el ring antes de leerse (`Frame.lost_lines`) |
| Línea descartada | Línea que `read_latest()` saltea a propósito para entregar el bloque más nuevo |
| Ancla temporal | Instante estimado, en `perf_counter`, del comienzo de la línea 0 de un stream ([A6](#a6-reconstrucción-de-tiempos)) |
| ICD | Archivo de cámara de NI-IMAQ (`.icd`), editado en NI MAX |

## Diseño Detallado

### Funciones

| Título | Descripción | Motivación |
|--------|-------------|------------|
| Listar cámaras | Ver las interfaces IMAQ disponibles (`img0`, …) o `sim` | Elegir el equipo |
| Conectar y desconectar | Abrir el grabber, identificar el equipo, `init`, aplicar parámetros y escanear | Dejar el equipo listo con parámetros conocidos |
| Ajustar parámetros | Editar `gain`, `offset`, `int` y `ltm`, ver *line rate*, profundidad de bit y período de bloque, y aplicar | Adaptar la señal y la velocidad a la muestra |
| Ver el eje λ | Exponer `wavelength_nm` desde una calibración con fuente y fecha | Graficar y procesar contra λ |
| Leer en continuo | Recibir el bloque más reciente, descartando los viejos | Vista en vivo sin cola |
| Leer N líneas | Recibir exactamente N líneas consecutivas, con su instante y sus pérdidas | Un punto de medición |
| Leer un stream largo | Vaciar el ring a medida que se llena (entregable 2) | Puntos que no caben en memoria |
| Compartir el equipo | Reservar, preemptar y bloquear parámetros | Que la vista en vivo y la medición no se pisen |
| Simular | Usar `--sim` con la misma interfaz | Desarrollar y probar sin laboratorio |

### Flujo normal

```mermaid
flowchart TD
    inicio([Inicio]) --> listar[Listar cámaras]
    listar --> conectar[Conectar: identificar, init, configurar, lsc 1, calibración]
    conectar --> libre{¿Quién reserva?}
    libre -->|Vista en vivo| vivo[Reserva preemptible + stream LIVE]
    vivo --> latest[read_latest en bucle]
    latest -->|preemptionRequested| liberar_v[Cierra stream y libera]
    libre -->|Medición| medir[Reserva exclusiva con lock_settings]
    liberar_v --> medir
    medir --> aplicar[apply_settings por punto]
    aplicar --> leer[read_lines N o read_available]
    leer -->|otro punto| aplicar
    leer -->|fin| liberar_m[Libera: ownerChanged None]
    liberar_m --> libre
    libre -->|Desconectar| desconectar[lsc 0 y cerrar grabber]
    desconectar --> fin([Fin])
```

Aclaraciones:

- **Hilos.** Conectar, desconectar y aplicar los pedidos del panel corren en el hilo de E/S de `SpectrometerSession`. Las lecturas corren en el hilo del dueño de la reserva (`LiveViewSession`, `AcquisitionSession`). Todo acceso al driver toma el *lock* del driver, de a una llamada por vez ([A5](#a5-lectura-del-ring)).
- **Escaneo continuo.** Mientras está conectado, el sensor escanea (`lsc 1`). Se detiene solo para cambiar parámetros y al desconectar. El grabber, en cambio, solo adquiere mientras hay un stream abierto.
- **Cambios desde el panel durante la vista en vivo.** Se aplican entre dos lecturas y reinician el stream, así ningún `Frame` mezcla configuraciones:

```mermaid
sequenceDiagram
    participant P as SpectrometerPanel
    participant S as SpectrometerSession (hilo E/S)
    participant C as SpectrometerController
    participant V as Hilo de la vista
    P->>S: request_settings(nuevo)
    S->>C: apply_requested(nuevo)
    Note over C: toma el lock del driver
    C->>C: stop grabber, lsc 0, comandos, lsc 1, start grabber
    Note over C: generation += 1, ancla nueva
    C-->>S: settingsChanged(aplicado)
    V->>C: read_latest()
    C-->>V: Frame con settings = aplicado
```

### Estructura Interna

| Capa | Tecnología | Responsabilidad | Clases |
|------|------------|-----------------|--------|
| View | PySide6 `QWidget` | Panel de conexión y parámetros | `SpectrometerPanel` |
| ViewModel | PySide6 `QObject` con `Signal` | Estado observable, hilo de E/S y traducción de eventos a señales | `SpectrometerSession`, `_IoWorker` |
| Model | Python puro (`dataclass`, numpy, `threading`) | Tipos, validación, calibración, arbitraje, lectura del ring y tiempos | `SensorSettings`, `SpectrometerInfo`, `Frame`, `Calibration`, `SpectrometerController`, `SpectrometerReservation`, `FrameStream`, `LineClock` |
| Infraestructura | pylablib `IMAQ`, puerto serie Camera Link | Comandos al Cobra y acceso al ring | `SpectrometerDriver` (`Protocol`), `CobraDriver`, `SimulatedDriver`, `GrabberPort` (`Protocol`) |

```mermaid
classDiagram
    direction LR
    SpectrometerPanel --> SpectrometerSession
    SpectrometerSession --> SpectrometerController
    SpectrometerController --> SpectrometerDriver
    SpectrometerController ..> SpectrometerReservation : crea
    SpectrometerReservation ..> FrameStream : crea
    CobraDriver ..|> SpectrometerDriver
    SimulatedDriver ..|> SpectrometerDriver
    CobraDriver --> GrabberPort
    <<View>> SpectrometerPanel
    <<ViewModel>> SpectrometerSession
    <<Model>> SpectrometerController
    <<Model>> SpectrometerReservation
    <<Model>> FrameStream
    <<Protocol>> SpectrometerDriver
    <<Protocol>> GrabberPort
```

Los métodos de cada clase están en [Interfaces Internas](#interfaces-internas).

- **`SpectrometerController` no importa Qt.** Contiene el arbitraje y la lectura, y bloquea en el hilo que lo llama. `SpectrometerSession` lo envuelve: agrega el hilo de E/S y convierte sus avisos (*callbacks*) en señales. Así el arbitraje se prueba sin `QApplication`, y un script de `scripts/` puede medir sin interfaz.
- **`GrabberPort`** es el subconjunto de `pylablib.devices.IMAQ.IMAQCamera` que usa `CobraDriver`. Permite probar la secuencia de comandos con un grabber falso.
- **`SpectrometerReservation` y `FrameStream`** son objetos de Python sin Qt. Sus métodos los llama solo el hilo del dueño. El hilo de E/S puede reiniciar el stream, siempre con el *lock* del driver tomado ([A3](#a3-aplicar-parámetros), paso 6, y [A5](#a5-lectura-del-ring)).

#### Estructura de archivos y carpetas

```text
src/hfoct/spectrometer/
├── __init__.py                 API pública (lo listado en Interfaces Internas)
├── errors.py                   Excepciones del módulo                         (Model)
├── settings.py                 SensorSettings, límites, profundidad de bit    (Model)
├── calibration.py              Calibration, carga y validación del JSON       (Model)
├── types.py                    SpectrometerInfo, Frame, StreamStatus, DeviceIdentity, RawBlock (Model)
├── timing.py                   LineClock: ancla y tiempos por línea           (Model)
├── controller.py               SpectrometerController, SpectrometerReservation, FrameStream (Model)
├── preferences.py              SpectrometerPreferences                        (Model)
├── driver.py                   SpectrometerDriver y GrabberPort (Protocol)    (Infraestructura)
├── cobra.py                    CobraDriver y secuencias de comandos           (Infraestructura)
├── simulation.py               SimulationModel, SimulatedDriver, VirtualClock, Fault (Infraestructura)
├── session.py                  SpectrometerSession, _IoWorker                 (ViewModel)
├── panel.py                    SpectrometerPanel                              (View)
└── data/default_calibration.json
tests/spectrometer/
├── conftest.py, helpers.py     Reloj virtual, simulador, controlador conectado, listener que registra
├── test_settings.py            Rangos, regla int/ltm, profundidad de bit
├── test_calibration.py         Carga, monotonía, valores verificados
├── test_timing.py              Ancla por mínima latencia, huecos
├── test_cobra_commands.py      Orden de comandos y respuestas, con FakeGrabber
├── test_controller.py          Reservas, preempción, ring, pérdidas (SimulatedDriver + VirtualClock)
├── test_simulation.py          Señal cos(k·OPD), saturación, semántica del ring, reglas y fallas
├── test_preferences.py         to_dict()/from_dict()
├── qt_helpers.py               Registro de señales, simulador con compuerta (pytest-qt)
├── test_session.py             Señales y hilo de E/S (pytest-qt)
├── test_panel.py               Habilitación de controles, validación y «Aplicar» (pytest-qt)
└── test_hardware.py            @pytest.mark.hardware: caracterización de los temas abiertos
```

#### Pautas de implementación

- **pylablib se importa solo dentro de `cobra.py`, y al usarse.** Así el simulador corre en una PC sin NI-IMAQ.
- **Disciplina de *locks*.** El *lock* del driver (`threading.RLock`) se toma por paso de lectura (`poll()`, `read()` y la verificación posterior, [A5](#a5-lectura-del-ring)) y nunca más de 0,1 s mientras se espera un bloque: `poll()` se llama con `timeout_s ≤ 0,1 s`. El de arbitraje (`threading.Condition`) nunca se toma mientras se tiene el del driver. Los *listeners* se llaman sin ningún *lock* tomado.
- **Nada se corrige en silencio.** Un valor fuera de rango lanza `InvalidSettingsError`. No se recorta ni se ajusta otro parámetro, como hace el código actual.
- **Los tiempos de espera derivan de `ltm`**, con `frame_timeout_s = max(1 s, 3 · L · ltm)`. Las esperas se hacen de a 0,1 s como máximo, para atender la preempción y la cancelación.
- **Cada constante de hardware cita su fuente** en un comentario (manual y página).
- **Los arreglos de `Frame` son `uint16` (cuentas), contiguos y de solo lectura.** No se convierten a `float`: eso lo hace Procesamiento.

### Estructuras de Datos

#### Tipos en memoria

Todos son `dataclass(frozen=True)`, como fija la [arquitectura](arquitectura.md#tipos-compartidos) (diagrama de clases incluido). Los campos de la arquitectura no cambian; esta SDS agrega los marcados con *(nuevo)* y el tipo `StreamStatus`. `Frame` y `SpectrometerInfo` contienen arreglos, así que se declaran con `eq=False`: el `==` de un dataclass con `ndarray` lanza un error. `SensorSettings` solo tiene enteros y compara por valor.

| Campo | Tipo | Descripción |
|-------|------|-------------|
| `SensorSettings.line_rate_hz` | `float` (propiedad) | `1e6 / line_time_us` |
| `SensorSettings.bit_depth` | `int` (propiedad) | 12, 11 o 10 según [A2](#a2-profundidad-de-bit) |
| `SensorSettings.block_period_s(L)` | método | `L · line_time_us · 1e-6` |
| `SensorSettings.read_duration_s(n_lines, L)` | método | `ceil(n_lines / L) · L · line_time_us · 1e-6`. Sirve a Adquisición para estimar la duración |
| `SpectrometerInfo.lines_per_frame` *(nuevo)* | `int` | `L`, leído del grabber (100 hoy) |
| `SpectrometerInfo.calibration_source` *(nuevo)* | `str` | Origen de la calibración, para guardarlo con los datos |
| `SpectrometerInfo.calibration_date` *(nuevo)* | `str \| None` | Fecha ISO 8601 de la calibración, si se conoce |
| `SpectrometerInfo.bits_per_pixel` *(nuevo)* | `int` | `IMG_ATTR_BITSPERPIXEL` del grabber (12 esperado, Manual Cobra §2.2) |
| `SpectrometerInfo.grabber_serial` *(nuevo)* | `str \| None` | Número de serie de la placa (`get_device_info()`), o `None` en el simulador |
| `SpectrometerInfo.max_read_lines` *(nuevo)* | `int` | Máximo de líneas de un `read_lines()` según el presupuesto de A7. Es el mismo valor que `SpectrometerReservation.max_read_lines`, para que Adquisición planifique sin reservar |
| `Frame.lines` | `ndarray (n_lines, n_pixels)`, `uint16` | Cuentas del ADC. Contiguo, de solo lectura |
| `Frame.line_times_s` | `ndarray (n_lines,)`, `float64` | Fin del período de cada línea en `perf_counter`, reconstruido ([A6](#a6-reconstrucción-de-tiempos)) |
| `Frame.lost_lines` | `int` | Líneas perdidas entre el `Frame` anterior del mismo stream y la última línea de este, incluidos los huecos internos de un `read_available()` |
| `Frame.sequence` | `int` | Correlativo del `Frame` dentro de su stream, desde 0. Sigue creciendo tras un reinicio por cambio de parámetros |
| `StreamStatus` | `dataclass` | `lines_per_frame`, `buffer_frames`, `hold_time_s`, `acquired_frames`, `unread_frames`, `fill_ratio`, `lost_lines_total`, `skipped_lines_total` y `grabber_lost_frames` |
| `StreamStatus.hold_time_s` | `float` | Retención del ring: `buffer_frames · L · ltm` |
| `StreamStatus.fill_ratio` | `float` | `unread_frames / buffer_frames`. Cerca de 1 anticipa pérdidas |
| `StreamStatus.skipped_lines_total` | `int` | Líneas descartadas a propósito por `read_latest()` |
| `StreamStatus.grabber_lost_frames` | `int` | Incremento de `IMG_ATTR_LOST_FRAMES` desde el inicio. Se informa aparte (ver [temas abiertos](#temas-abiertos)) |

Tipos internos, que no se reexportan:

| Tipo | Campos | Uso |
|------|--------|-----|
| `DeviceIdentity` | `camera_id`, `model`, `n_pixels`, `lines_per_frame`, `bits_per_pixel`, `bytes_per_pixel`, `grabber_serial` | Lo devuelve `driver.open()` |
| `RawBlock` | `first_frame: int`, `lines: ndarray (k·L, P) uint16` | Lo devuelve `driver.read()` |

Constantes de `settings.py`:

| Constante | Valor | Fuente |
|-----------|-------|--------|
| `N_PIXELS` | 2048 | Arreglo lineal de 2048 píxeles (Manual Cobra §1.1 y Tabla 1). Agregada en F1a |
| `GAIN_RANGE` | 0 a 255 | Manual Cobra §2.3, p. 8 |
| `OFFSET_RANGE` | 0 a 255 | Manual Cobra §2.3, p. 8 |
| `INTEGRATION_TIME_RANGE_US` | 1 a 32 767 | Manual Cobra §2.3, p. 9 |
| `LINE_TIME_RANGE_US` | 25 a 65 535 | Medido en el laboratorio: con menos de 25 µs el equipo da error. El manual dice 22 (§2.3, p. 9) |
| `MIN_DEAD_TIME_US` | 2, es decir `int ≤ ltm − 2` | «al menos 2 µs menos que el *line time*» (Manual Cobra §2.3, p. 9), como fija la arquitectura |
| `MAX_LINE_RATE_HZ` | 40 000, es decir `1e6 / 25` | Derivado del `ltm` mínimo medido. La Tabla 1 del manual especifica 45 000 |
| `DEFAULT_SETTINGS` | `gain` 187, `offset` 255, `int` 90, `ltm` 100 | Secuencia de ejemplo, Manual Cobra §1.4, p. 6 |

#### Calibración

Un JSON por espectrómetro. Se carga al conectar, en este orden: el archivo que indique la preferencia `calibration_path`, si existe; si no, `hfoct/spectrometer/data/default_calibration.json`. Si se usa el archivo por defecto, se registra un aviso y el panel muestra «Calibración sin fuente».

```json
{
  "format_version": 1,
  "model": "Cobra SRC",
  "coefficients_nm": [794.223, 0.0462979, -2.60004e-6, -1.48385e-11],
  "source": "Constantes de src/WasatchAPI.py; origen sin documentar",
  "date": null,
  "spectrometer_serial": null
}
```

`Calibration` (Model): `coefficients_nm: tuple[float, ...]` en potencias crecientes del índice de píxel, `source: str`, `date: str | None`, `spectrometer_serial: str | None`, `model: str | None`, `is_default: bool` (no se guarda en el JSON ni participa de `==`; el panel lo usa para «Calibración sin fuente»), `wavelength_nm(n_pixels) -> ndarray`, `validate(n_pixels)`, `to_dict()` y `from_dict()`. La carga es `load_calibration(path: str | Path | None = None, *, n_pixels: int = 2048) -> Calibration`: con `None` usa el archivo por defecto, valida la monotonía sobre `n_pixels` píxeles, y ante un JSON ilegible o inválido lanza `CalibrationError`. `connect()` acepta una `Calibration`, una ruta o `None`.

#### Preferencias

`SpectrometerPreferences`, con `to_dict()` y `from_dict()`, es la sección que este módulo aporta al JSON de la Aplicación ([arquitectura](arquitectura.md#persistencia)): `camera_id: str | None`, `settings: SensorSettings` y `calibration_path: str | None`. Si `from_dict()` recibe parámetros inválidos, lanza `InvalidSettingsError`, y la Aplicación descarta la sección con un aviso.

### Algoritmos

#### A1. Validación de `SensorSettings`

Se valida en `__post_init__`: no puede existir un `SensorSettings` inválido. `InvalidSettingsError.violations` lista todos los incumplimientos en español, para mostrarlos juntos en el panel.

| Regla | Condición |
|-------|-----------|
| Rangos | Los de la tabla de constantes, todos `int` |
| Integración contra *line time* | `integration_time_us ≤ line_time_us − 2` |

#### A2. Profundidad de bit

Tabla 1 del manual: 12 bit hasta 12 000 líneas/s, 11 bit hasta 24 000 y 10 bit hasta 45 000. Con `ltm` entero en µs y el mínimo medido de 25 µs:

| `ltm` (µs) | *Line rate* (líneas/s) | `bit_depth` |
|------------|------------------------|-------------|
| ≥ 84 | ≤ 11 905 | 12 |
| 42 a 83 | 12 048 a 23 810 | 11 |
| 25 a 41 | 24 390 a 40 000 | 10 |

Si los valores de 10 y 11 bit llegan alineados al bit menos o al más significativo, no está documentado. Hasta verificarlo, no se calcula el fondo de escala ([temas abiertos](#temas-abiertos)).

#### A3. Aplicar parámetros

El manual exige `lsc 0` antes de cambiar `int`, `gain` u `offset`, y fijar `ltm` y `ats` sin escanear (Manual Cobra §1.4 y §2.3; Getting Started p. 11–12). Con el *lock* del driver tomado:

1. Si hay un stream abierto, se detiene el grabber.
2. Se envía `lsc 0`.
3. Se envían `gain` y `offset`, solo si cambian.
4. Para `int` y `ltm`: si cambian los dos y `ltm` nuevo ≥ `ltm` actual, primero `ltm` y luego `int`; si `ltm` baja, primero `int` y luego `ltm`. Si cambia uno solo, se envía ese.
5. Se envía `lsc 1`.
6. Si había un stream, se reinicia el grabber, con índices y ancla nuevos (`generation += 1`).

El orden del paso 4 mantiene la regla `int ≤ ltm − 2` en el estado intermedio:

- si `ltm` sube: `int_viejo ≤ ltm_viejo − 2 ≤ ltm_nuevo − 2`;
- si `ltm` baja: `int_nuevo ≤ ltm_nuevo − 2 < ltm_viejo − 2`.

**Estado desconocido.** Al conectar y al restaurar no se conocen los registros del equipo (`configure(None, destino)`): se envían todos los campos, y `int` pasa por el pivote `int 1`, que cumple la regla con cualquier `ltm` ≥ 25 µs: `lsc 0`, `gain`, `offset`, `int 1`, `ltm`, `int`, `lsc 1`. Si el destino ya tiene `int` = 1, se omite el pivote.

**Sin cambios.** Si los parámetros pedidos son los vigentes, no se envía nada ni se reinicia el stream.

El plan de comandos es una función pura (`configuration_commands()` en `driver.py`) que comparten `CobraDriver` y el simulador.

**Cada comando.** Se vacía el puerto (`serial_flush`), se escribe `"<cmd> <valor>\r"` y se lee una línea con un tiempo máximo de 2 s.

- Contiene `<err>`: `CommandRejectedError`.
- Contiene `<ok>`: correcto.
- Otra respuesta o sin respuesta: `CommunicationError`.

**Si falla a mitad de la secuencia,** el driver lanza en el primer comando que falla y el controlador intenta una vez restaurar los últimos parámetros buenos con `configure(None, último_bueno)`, que envía todos los campos y luego `lsc 1`. Si la restauración funciona, se relanza el error original, los parámetros quedan como estaban y el stream, si lo había, se reinicia con ellos. Si no, el estado pasa a `FAULTED` y el error original lleva una nota (`add_note`) que lo dice.

#### A4. Conexión

Sigue el orden del Manual Cobra §1.4:

1. `IMAQCamera(camera_id)`.
2. Se envía `\r`; la respuesta es el modelo, por ejemplo `Cobra SRC` (paso 9). Si no responde, el modelo queda como `"Cobra (sin identificar)"`, con un aviso.
3. `init` (debe preceder a cualquier otro comando), `lsc 0` y `ats 0`.
4. Se leen del grabber `get_data_dimensions()`, que con la indexación por defecto de pylablib (`"rct"`: filas, columnas) da (`L`, `P`), y los atributos `BITSPERPIXEL`, `BYTESPERPIXEL`, `FRAMEWAIT_MSEC` y `get_device_info()`. Se registran. Los datos del código anterior lo confirman: sus bloques tienen forma `(n, 100, 2048)`.
   - Si `P ≠ 2048` o `BYTESPERPIXEL ≠ 2`, el controlador lanza `SpectrometerError` («archivo de cámara inesperado») y cierra. Con otro tamaño, pylablib no entregaría `uint16`.
   - Si `FRAMEWAIT_MSEC` < 500, se avisa, como advierte pylablib (`IMAQ.py:108`). Al iniciar un stream, si el bloque dura más que `FRAMEWAIT_MSEC`, también se avisa (H6).
5. Se aplican todos los parámetros con [A3](#a3-aplicar-parámetros) (`configure(None, settings)`), sin stream abierto.
6. Se carga y valida la calibración y se arma `SpectrometerInfo`. Si la calibración pedida es ilegible o inválida, se usa la por defecto y los *listeners* reciben `on_warning`.

Los pasos 1 a 4 son `driver.open()`; el 5 y el 6, del controlador. Si algo falla, se cierra el driver y el estado vuelve a `DISCONNECTED`. Si llega un `shutdown()` mientras se conecta, `connect()` lo detecta al terminar, cierra y lanza `RuntimeError`.

Desconectar: cerrar el stream, `lsc 0` y `close()`. Es idempotente y registra los errores sin relanzarlos.

#### A5. Lectura del ring

Cada stream guarda: `n_slots` (tamaño real del ring), `last` (último bloque entregado, −1 al inicio), `generation` y un `LineClock`. El driver informa `m`, los bloques completos desde el inicio, a través de `poll()`.

- **Margen de una ranura.** El bloque `m` se está escribiendo en la ranura del bloque `m − n_slots`. Por eso, el primer bloque seguro es `oldest = max(0, m − n_slots + 1)`. pylablib usa `m − n_slots` (`camera.py:863`), así que se pide el rango explícito.
- **Verificación posterior a la copia.** Tras copiar los bloques `[f, e)`, se vuelve a leer `m'`. Los bloques `j < m' − n_slots + 1` pudieron sobrescribirse durante la copia: se quitan del principio y se cuentan como perdidos.
- **Reinicio concurrente.** El estado del stream (`n_slots`, `last`, `generation` y el ancla) solo cambia con el *lock* del driver tomado. Cada paso de lectura (`poll()`, `read()` y el `poll(0)` de la verificación) corre con el *lock* tomado, así que el hilo de E/S solo puede reiniciar el stream entre dos pasos; aun así, cada paso guarda `g = generation` al obtener `m`, y si tras `read()` resulta `generation ≠ g` (un reinicio reentrante), descarta lo copiado y vuelve a esperar en el ring nuevo, con `last = −1`. Un reinicio en medio de `read_lines()` no puede ocurrir, porque los pedidos del panel esperan; si ocurriera, sería `CommunicationError`.
- **`read_latest()`.** Se espera hasta que `m − 1 > last`, consultando de a 0,1 s como máximo y revisando la preempción. Luego:
  - `perdidas = max(0, oldest − (last + 1)) · L`;
  - `descartadas = (m − 1 − max(last + 1, oldest)) · L`;
  - se copia el bloque `m − 1` y `last = m − 1`;
  - si la verificación posterior muestra que el bloque se sobrescribió durante la copia, se cuenta como perdido y se espera el siguiente. Las pérdidas pendientes se suman al `lost_lines` del próximo `Frame` entregado.
  - Con el `timeout_s` por defecto, un reinicio recalcula el tiempo máximo con los parámetros nuevos; un `timeout_s` explícito conserva su plazo.
- **`read_available(max_lines)`.** Copia `[max(last + 1, oldest), min(m, f + max_lines / L))`, en orden. No hay descartes: todo lo que falta son pérdidas.
- **`read_lines(N)`.**
  1. Abre un stream temporal con el perfil `MEASUREMENT`. Si la reserva ya tiene un stream abierto, lanza `ReservationError`.
  2. Reserva `out = empty((ceil(N / L) · L, P), uint16)` y lo llena con lecturas como las de `read_available()`, de a 64 bloques como máximo por `read()` (acota el tiempo con el *lock* tomado), revisando `cancel` y la preempción y llamando a `progress` tras cada copia, sin *locks* tomados.
  3. Cierra el stream y devuelve las primeras N líneas.
  - Si hubo pérdidas y `allow_loss=False`, lanza `LinesLostError`.
  - Con `allow_loss=True`, sigue leyendo hasta juntar N líneas **reales**: nunca rellena. Los huecos quedan a la vista en `line_times_s`, que salta donde faltan líneas, y en `Frame.lost_lines`.
  - El plazo `frame_timeout_s` se renueva con cada copia. Si en ese plazo llegan bloques pero se pierden todos (la lectura no alcanza al grabber), el `ReadTimeoutError` lo dice.
  - Mientras corre, los pedidos del panel esperan a que termine, así no se mezclan configuraciones.
- **pylablib.** Se usa `set_frame_format("chunks")` y `read_multiple_images(rng=(f, e), missing_frame="skip", return_rng=True)`, y se concatena en `out`.
  - pylablib ya copia cada bloque (`IMAQ.py:543`), así que marcar el arreglo como de solo lectura no cuesta otra copia.
  - pylablib cuenta como `skipped` también lo descartado a propósito (`camera.py:873`). Por eso las pérdidas se calculan con índices propios.

#### A6. Reconstrucción de tiempos

No hay marca de tiempo por línea en el hardware. El disparo interno genera una línea cada `ltm` (Manual Cobra §2.3, `ats`), así que el tiempo se modela con el índice de línea:

```text
T = line_time_us · 1e-6        L = lines_per_frame        n = k·L + i   (bloque k, línea i)
t(n) = â + (n + 1) · T                     fin del período de la línea n
â = min_j ( d_j − m_j · L · T )            sobre cada observación j del stream
```

`d_j` es el `perf_counter()` tomado apenas `poll()` ve que `m` aumentó.

- Como el bloque `m_j − 1` terminó antes de verse, `a ≤ d_j − m_j·L·T`. El mínimo es la cota más ajustada; su error es la menor latencia observada.
- Los huecos por pérdidas quedan bien fechados, porque el tiempo depende del índice y no del momento de la lectura.
- Un reinicio del stream crea un ancla nueva.
- Los `Frame` ya entregados no se corrigen, porque son inmutables.
- No se corrige la deriva entre el reloj de la cámara y el del host ([temas abiertos](#temas-abiertos)).

#### A7. Dimensionado del ring

```text
bytes_por_bloque = L · P · B             (B = BYTESPERPIXEL, 2 esperado → 409 600 B)
n_slots = clamp(ceil(buffer_s / (L·T)), mínimo, floor(presupuesto / bytes_por_bloque))
retención_s = n_slots · L · T
```

pylablib recorta `nframes` en silencio al máximo de buffers del driver (`IMAQ.py:468`). Por eso `driver.start_acquisition()` devuelve el tamaño real, y si es menor que el pedido se registra un aviso.

El `ceil` se calcula en enteros (µs), para que 0,25 s con bloques de 2,5 ms den exactamente 100 bloques. Si el mínimo y el presupuesto se contradicen, gana el presupuesto. `open_stream(buffer_s=…)` reemplaza la retención del perfil.

| Perfil | `buffer_s` | Mínimo | Presupuesto | `ltm` 25 µs | `ltm` 100 µs |
|--------|-----------|--------|-------------|-------------|--------------|
| `LIVE` | 0,25 | 8 | 64 MiB | 100 bloques, 41 MB | 25 bloques, 10 MB |
| `MEASUREMENT` | 5 | 8 | 1 GiB | 2 000 bloques, 0,82 GB, 5 s | 500 bloques, 0,2 GB, 5 s |

Con `ltm` = 25 µs y 2 B/px, el host recibe 164 MB/s. Es menos de lo que admite un enlace PCIe x4 (la 1433 es x4; un enlace x1 da hasta 200 MB/s, PCIe-1433 p. 2-6 y G-3). La salida de `read_lines()` tiene su propio presupuesto, de 2 GiB por defecto: `max_read_lines = 2 GiB / (P · 2) = 524 288` líneas, es decir 52 s a 10 kHz.

#### A8. Calibración

`λ(p) = Σ c_j · p^j`, con `p = 0 … P−1` (`numpy.polynomial.polynomial.polyval`). `validate()` exige coeficientes finitos y `dλ/dp > 0` en todos los píxeles; si no se cumple, lanza `CalibrationError`. Los coeficientes actuales dan:

- λ(0) = 794,22 nm y λ(2047) = 877,97 nm;
- `dλ/dp` de 0,0463 a 0,0355 nm/px, con media de 0,0409.

Eso coincide con el **Cobra SRC** (800–880 nm y 0,04 nm/px, Tabla 1) y no con el HRC (770–930 nm y 0,078 nm/px).

#### A9. Simulador

- **Reloj.** Se inyecta: `perf_counter` por defecto, o `VirtualClock` en las pruebas (`now()`, `sleep()`, que avanza el tiempo en lugar de esperar, y `advance()`). Con `t0` en `start_acquisition`, `m = floor((clock() − t0) / (L·T))`. El ring tiene la misma semántica que IMAQ: lo que no se lee se sobrescribe, y `read()` todavía entrega el bloque `m − n_slots`, como pylablib. Los bloques se generan recién al leerse. `poll()` duerme hasta el próximo bloque, así que con `VirtualClock` las pruebas no esperan y los tiempos reconstruidos son exactos.
- **Señal.** `I_n(p) = base + A · (int / 90 µs) · S(k_p) · [1 + V·cos(k_p · OPD(t_n))] + ruido`, con:
  - `k_p = 2π / λ_p` y `S` una gaussiana en k, de semiancho a 1/e de 0,3·Δk (FWHM de 0,50·Δk, como en el simulador anterior);
  - `OPD(t) = OPD₀ − β·sin(2πft)`, con los valores del simulador actual (300 µm, 50 µm y 0,4 Hz), que son parámetros de prueba y no datos del equipo. `t` es el instante del reloj en que termina la línea `n`, `t0 + (n + 1)·T`;
  - por defecto `base` = 100 cuentas, `A` = 1800 cuentas, `V` = 0,8 y un ruido gaussiano de 5 cuentas (0 lo desactiva);
  - el resultado se redondea a `uint16` y se recorta a `[0, 2^bit_depth − 1]`, para emular la saturación.
- **OPD de referencia.** `SimulationModel.opd_nm(t)` da la OPD real en cada instante: con `VirtualClock`, `opd_nm(frame.line_times_s)` es la OPD con que se generó cada línea, para que Procesamiento la use como referencia. `SimulationModel.counts(line_times_s, …)` genera líneas sin driver, para las notebooks y el benchmark.
- **Lo que no modela.** `gain` y `offset`, porque su efecto en el equipo no está documentado ([temas abiertos](#temas-abiertos)).
- **Reglas del manual.** Un comando antes de `init`, configurar mientras escanea o con la adquisición en marcha, o romper `int ≤ ltm − 2` en cualquier estado intermedio lanza `AssertionError`, para detectar errores del controlador en las pruebas. Los registros emulados arrancan en los valores de Getting Started p. 11.
- **Inyección de fallas.** `inject(fault)` con `Fault.command_err(n, after=k)` (`<err>` en `n` comandos tras `k` buenos; los anteriores quedan aplicados, como en el equipo), `Fault.serial_timeout(n, after=k)`, `Fault.stall()` (deja de producir bloques hasta `clear_faults()`, y luego sigue desde el mismo bloque), `Fault.overwrite(n)` (el próximo `read()` encuentra sus primeros `n` bloques sobrescritos) y `Fault.grabber_lost(n)`. `inject()` y `clear_faults()` se pueden llamar desde otro hilo.
- **Parámetros de prueba.** `max_buffer_frames` emula el recorte del ring de pylablib, `copy_s_per_block` hace que cada copia tarde en el reloj (para probar la verificación posterior a la copia) y `max_poll_timeout_s` registra el mayor `timeout_s` pedido a `poll()`.

#### A10. Verificación del código actual

| Código actual | Valor verificado (fuente) | ¿Coincide? | Acción |
|---------------|---------------------------|------------|--------|
| Docstrings: sensor «Awaiba Dragster» | El manual habla de un *internal line scan array* sin nombrarlo (Manual Cobra §1.1) | No verificable | Se quita la mención. Tema abierto |
| `gain`: ganancia inversa de −6 a 20 dB, un registro mayor da menos ganancia | Solo «Sets the sensor gain. Range is 0 to 255» (§2.3) | Sin fuente | Se documenta solo el rango. Tema abierto |
| `offset`: valores bajos suben la línea de base | Solo «Sets the sensor offset. Range is 0 to 255» (§2.3) | Sin fuente | Igual que `gain` |
| Rangos `gain` y `offset` de 0 a 255 | 0 a 255 (§2.3) | Sí | Se mantienen |
| `int` de 1 a 32 767 (el docstring dice 0) | 1 a 32 767 µs (§2.3) | Parcial | 1 a 32 767 |
| `ltm` mínimo de 25 µs en la API y 22 en la GUI | El manual da 22 a 65 535 µs (§2.3), pero en el laboratorio el equipo da error con menos de 25 µs | API sí; GUI no | 25 (`LINE_TIME_RANGE_US`). La API recortaba a 25 en silencio, así que es probable que nunca se haya aplicado 22 |
| `int > ltm` ajusta `ltm = int + 2`, y viceversa | `int` al menos 2 µs menor que `ltm` (§2.3) | No | Se valida sin ajustar, con `int ≤ ltm − 2` |
| Recorta en silencio los valores fuera de rango | — | — | `InvalidSettingsError` |
| Cambia parámetros con el sensor escaneando | `lsc 0` antes de `int`, `gain` y `offset`; `ltm` y `ats` sin escanear (§1.4, §2.3) | No | Secuencia de [A3](#a3-aplicar-parámetros) |
| Ignora la respuesta del equipo y la imprime | Responde `<ok>`, y `srst` puede responder `<err>` (§2.3) | No | Se valida la respuesta; `logging` |
| Valores por defecto: `gain` 194, `offset` 255, `int` 90, `ltm` 100 | Ejemplo: 187, 255, 90 y 100 (§1.4). Getting Started p. 11: 100, 0, 90 y 100 | `gain` no | `DEFAULT_SETTINGS` del §1.4; las preferencias conservan el valor del laboratorio |
| Constantes de calibración fijas, sin fuente | Dan 794,2–878,0 nm, monótonas, 0,041 nm/px: Cobra SRC (Tabla 1). gfa-lib lo llama `CobraHRC2048` | Plausible | JSON con fuente y fecha. Tema abierto |
| `snap()` devuelve ceros sin cámara | — | — | `NotConnectedError` |
| `snap()` = `grab(1)`: prepara, inicia y detiene una adquisición por llamada (`camera.py:644`) | Los bloques no quedan contiguos y hay costo fijo por llamada | No | Stream persistente sobre el ring |
| `acquire()` usa `mode="sequence"` como si fuera una secuencia fija | En pylablib, `"sequence"` es el ring continuo (`imgRingSetup`) y `"snap"` la secuencia fija (`IMAQ.py:456`) | No | Ring con lectura continua ([A5](#a5-lectura-del-ring)) |
| `acquire()` pide `nframes` buffers | pylablib los recorta en silencio al máximo del driver (`IMAQ.py:468`): se pierden datos sin aviso | No | Se compara el tamaño real y se drena |
| `acquire()`: si `rng` es `None`, sigue de largo y falla | — | — | `ReadTimeoutError` explícito |
| `nframes = 1 + int(t / (100·ltm))` | 100 es la altura de la ventana del ICD (PCIe-1433 p. 2-5). El `+1` agrega un bloque si `t` es múltiplo exacto | No | `L` se lee del grabber; `ceil(N / L)` |
| Envuelve todo error en `ValueError` | La arquitectura pide jerarquía y `from` | No | [Excepciones](#excepciones) |
| GUI: `frame_end = perf_counter()` tomado después de `zoom_fft` (`gui.py:98`) | Suma la latencia de cálculo a todos los tiempos | No | Ancla por mínima latencia ([A6](#a6-reconstrucción-de-tiempos)) |
| GUI: `setattr` desde el hilo de la interfaz mientras el worker hace `snap()` | La arquitectura pide serializar con un *lock* | No | *Lock* del driver |
| Simulador: hereda de `WasatchAPI`; los *setters* fallan sin cámara | — | No | `SimulatedDriver` implementa el `Protocol` completo |
| Simulador: `float64` sin límite, generado sin ritmo | El equipo entrega cuentas enteras a ritmo `L·ltm` | No | `uint16` con saturación y reloj de línea |
| Doc. adquisición: «8 bits per port» | «12-bits per port with interleaved pixels» (§2.2) | No | Se registra |
| Doc. adquisición: líneas empaquetadas de 2560 a 3072 B | pylablib usa `<u{BYTESPERPIXEL}>` (`IMAQ.py:527`), probablemente 2 B/px, 4096 B por línea | No | `B` se lee del grabber. Tema abierto |
| Doc. adquisición: un *frame* del ring es una línea | Una ranura del ring es un bloque de `L` líneas | No | Se usa la fórmula de [A7](#a7-dimensionado-del-ring) |
| Doc. adquisición: FIFO de «~200 Mb/s», y 115 MB/s estaría por debajo | 200 MB/s es el límite de un enlace x1 (PCIe-1433 p. 2-6, G-3). 115 MB/s son 920 Mb/s | No | Se registra |

### Manejo de Errores y Tolerancia a Fallos

| Situación | Comportamiento |
|-----------|----------------|
| No hay cámaras | `camerasChanged([])`; el panel deshabilita «Conectar» |
| Falla al abrir el grabber (error IMAQ) | `CommunicationError` desde el original; estado `DISCONNECTED`; `errorOccurred`. El mensaje recuerda que el equipo tarda 30 s en arrancar (Manual Cobra, Tabla 6) |
| `init` o un parámetro responde `<err>` | `CommandRejectedError`, con el comando en el mensaje; restauración según [A3](#a3-aplicar-parámetros) |
| No responde por serie | `CommunicationError`; si la restauración falla, `FAULTED` |
| Parámetros inválidos | `InvalidSettingsError` sincrónico, con `violations` |
| `request_settings` con `settings_locked` | `SettingsLockedError` sincrónico. Si el bloqueo llega con un pedido ya en cola, el pedido se descarta con un aviso |
| `reserve` con un dueño no preemptible o un pedido pendiente | `SpectrometerBusyError` |
| La vista no libera a tiempo | `ReservationTimeoutError` (subclase de `SpectrometerBusyError`). Se retira el pedido; la marca de preempción se mantiene hasta que la vista libere |
| Lectura en una reserva preemptada | `PreemptedError` en menos de 0,1 s. El dueño cierra y libera |
| No llega un bloque en `frame_timeout_s` | `ReadTimeoutError`. El stream sigue abierto y se puede reintentar |
| Ring sobrescrito | `Frame.lost_lines > 0`, con aviso en el registro. `read_lines(allow_loss=False)` lanza `LinesLostError` |
| `LOST_FRAMES` del grabber aumenta | Se registra y se informa en `StreamStatus.grabber_lost_frames`. No se suma a `lost_lines` hasta verificar su semántica |
| Error IMAQ en una lectura (por ejemplo, desborde de FIFO) | `CommunicationError` desde el original. El dueño decide si reabre el stream |
| Ring menor que el pedido | Aviso en el registro; `StreamStatus.hold_time_s` muestra la retención real |
| `read_lines` supera `max_read_lines` o `n_lines ≤ 0` | `ReadRequestError` antes de empezar |
| Cancelación de `read_lines` | `ReadCancelledError` en menos de 0,1 s; el stream temporal se cierra |
| Uso de una reserva o stream ya liberados, o invalidados por `shutdown()` | `ReservationError` |
| Calibración inválida o ilegible | `CalibrationError` al conectar: el equipo queda conectado con la calibración por defecto y se avisa con `errorOccurred` |
| Desconectar con una medición en curso | `SpectrometerBusyError` sincrónico; el panel ya tiene el botón deshabilitado |
| Lectura de menos de 100 líneas | **Limitación conocida**: el mínimo es un bloque ([temas abiertos](#temas-abiertos)) |

### Gestión de Estado

`SpectrometerSession` expone `state` (`stateChanged`) para la conexión y `owner` (`ownerChanged`) para el arbitraje.

```mermaid
stateDiagram-v2
    [*] --> DISCONNECTED
    DISCONNECTED --> CONNECTING: connect_camera()
    CONNECTING --> CONNECTED: conectado
    CONNECTING --> DISCONNECTED: error
    CONNECTED --> FAULTED: error sin recuperación
    CONNECTED --> DISCONNECTING: disconnect_camera()
    FAULTED --> DISCONNECTING: disconnect_camera()
    DISCONNECTING --> DISCONNECTED
```

| Estado | Descripción |
|--------|-------------|
| `DISCONNECTED` | Sin grabber abierto. Se pueden editar parámetros, que se aplican al conectar |
| `CONNECTING` | El hilo de E/S abre, inicializa y configura |
| `CONNECTED` | Escaneando; se puede reservar |
| `FAULTED` | El estado del equipo es incierto: reservas y lecturas lanzan `CommunicationError`. Solo se puede desconectar |
| `DISCONNECTING` | Se preempta la vista, `lsc 0` y cierre |

```mermaid
stateDiagram-v2
    [*] --> Libre
    Libre --> Preemptible: reserve(preemptible=True)
    Libre --> Exclusiva: reserve(preemptible=False)
    Preemptible --> Preemptando: reserve(preemptible=False)
    Preemptando --> Exclusiva: el dueño libera
    Preemptando --> Preemptible: timeout del pedido
    Preemptible --> Libre: release()
    Exclusiva --> Libre: release()
```

Reglas de transición:

- **Reservar** solo en `CONNECTED`; en otro estado, `NotConnectedError`. Hay una reserva activa y, como máximo, un pedido pendiente.
- **En `Preemptando`,** la marca `preemption_requested` de la reserva activa se enciende, se emite `preemptionRequested(owner)` y toda lectura de esa reserva lanza `PreemptedError`.
- **Traspaso.** Si al liberar hay un pedido pendiente, la reserva pasa directamente a ese pedido y se emite solo `ownerChanged(nuevo_dueño)`, sin un `None` intermedio. Así la vista en vivo no intenta reservar en el medio.
- **`settings_locked`** es verdadero mientras la reserva activa tiene `lock_settings=True`.
- **Pedido del panel en curso.** Una reserva se concede recién cuando termina el pedido del panel que se está aplicando, así un `lock_settings` nunca convive con un cambio del panel.
- **Desconectar** usa internamente una reserva exclusiva (dueño `"spectrometer"`), que se admite también en `FAULTED`: preempta a la vista y falla si hay una medición.

### Registro de Decisiones

| Decisión | Motivación |
|----------|------------|
| `SpectrometerController` sin Qt, envuelto por `SpectrometerSession` | Probar el arbitraje sin `QApplication` y medir desde scripts. Alternativa descartada: todo en la sesión |
| El `Protocol` del driver opera a nivel de equipo; `GrabberPort` es aparte | El simulador no emula el puerto serie, y la secuencia de comandos se prueba con un grabber falso |
| Validar sin recortar ni ajustar otro parámetro | Los efectos ocultos del código actual cambian la medición sin aviso |
| `int ≤ ltm − 2`, la regla del manual | La arquitectura se corrigió para coincidir con el manual («al menos 2 µs menos», §2.3). `test_hardware.py` prueba el borde con el equipo |
| `ltm` mínimo de 25 µs, medido en el laboratorio. Decidido por el usuario el 2026-11-27 | El manual admite 22 µs (§2.3), pero con menos de 25 el equipo da error. Con 25 µs el *line rate* máximo es de 40 000 líneas/s, dentro de las 45 000 de la Tabla 1: por eso ya no hay `within_rate_spec` ni aviso de «fuera de especificación» |
| `lsc 0` antes de cada cambio y reinicio del stream | Lo exige el manual, y garantiza que un `Frame` no mezcle configuraciones |
| Escaneo continuo mientras está conectado | Es lo que hace hoy el laboratorio y evita posibles transitorios al arrancar. Alternativa: escanear solo con un stream abierto |
| Stream persistente sobre el ring, sin `snap()` | Bloques contiguos y sin costo de preparación por lectura |
| Margen de una ranura y verificación posterior a la copia | Evita leer una ranura que el DMA está escribiendo |
| Tiempos por índice de línea con ancla de mínima latencia | Más preciso que fechar al leer, y fecha bien los huecos |
| `lost_lines` cuenta solo las sobrescrituras; los descartes de `read_latest()` van a `StreamStatus` | Respeta la definición de `Frame.lost_lines` de la [arquitectura](arquitectura.md#del-espectrómetro): líneas sobrescritas en el ring antes de leerse |
| `read_lines(allow_loss=False)` por defecto | Una medición con huecos debe ser una decisión explícita de Adquisición |
| Pedidos del panel aplicados por el hilo de E/S con el *lock*, y diferidos durante `read_lines()` | Se aplican aunque el dueño no esté leyendo, sin mezclar configuraciones |
| Preempción por marca en la reserva, además de la señal | El bucle del dueño no atiende eventos de Qt mientras lee |
| Calibración en JSON con fuente y fecha | Hoy está fija en el código, sin origen |
| `DEFAULT_SETTINGS` según el §1.4 del manual | Valor con fuente. El laboratorio conserva su `gain` 194 por las preferencias |
| Panel con botón «Aplicar» | Editar `int` y `ltm` pasa por estados intermedios inválidos |
| Conexión automática al arrancar solo con `--sim`; con el equipo real, nunca. Decidido por el usuario el 2026-11-27 | Conectar ocupa el equipo real. Con el simulador no hay nada que ocupar, y ahorra un paso en el desarrollo |
| Verificar parámetros por consulta (`gain` sin argumento): **Pendiente** para el entregable 2 | El formato de la respuesta no está documentado |
| `Frame`, `RawBlock` y `SpectrometerInfo` validan sus arreglos al crearse (forma; `uint16` y contiguo para las cuentas; `float64` para los tiempos) y lanzan `ValueError` o `TypeError` sin convertir. `Frame` agrega las propiedades `n_lines` y `n_pixels`. Implementado en F0 | Un arreglo mal formado falla donde se produce y no en Procesamiento. No se convierte para no copiar ni ocultar un error del driver |
| Con el estado del equipo desconocido (`configure(None, …)`: conexión y restauración), `int` pasa por el pivote `int 1`. Decidido en F1a | Tras `init` o tras una secuencia cortada no se sabe si el `ltm` del equipo es el viejo o el nuevo, y ningún orden de `int` y `ltm` garantiza `int ≤ ltm − 2` en el estado intermedio. `int 1` cumple la regla con cualquier `ltm` ≥ 25. Cuesta un comando. Alternativa descartada: el orden del ejemplo del manual, que puede violar la regla si el equipo la valida (H2) |
| La restauración de A3 la hace el controlador con `configure(None, último_bueno)`; el driver lanza en el primer comando que falla. Decidido en F1a | Un solo lugar para los dos drivers: el simulador, con fallas por comando que dejan aplicados los anteriores, prueba la misma restauración que el Cobra. La secuencia de restauración que llega al puerto serie se prueba con `CobraDriver` y el grabber falso |
| `get_data_dimensions()` da (`L`, `P`), no (`P`, `L`). Corregido en F1a | Con la indexación por defecto de pylablib (`"rct"`) devuelve (filas, columnas), y los `.npz` de `data/` guardan bloques `(n, 100, 2048)` |
| `BYTESPERPIXEL ≠ 2` es un archivo de cámara inesperado, como `P ≠ 2048`. Decidido en F1a | pylablib arma el `dtype` con `BYTESPERPIXEL` (`IMAQ.py:527`) y `Frame` exige `uint16`. Es mejor fallar al conectar que en la primera lectura |
| El `Protocol` del driver suma la propiedad `clock`, y `poll()` vuelve en el acto si `m` creció desde la llamada anterior; `poll(0)` lee `m` sin esperar. Decidido en F1a | El ancla y los plazos deben medirse en el reloj con que el driver produce los bloques: así el simulador con `VirtualClock` da tiempos exactos y pruebas que no dependen del reloj real. Volver en el acto evita sumar un bloque de latencia cuando llegaron bloques entre dos consultas |
| El *lock* del driver se toma por paso de lectura (`poll`, `read` y el `poll(0)` posterior), no por llamada; `read_lines()` copia de a 64 bloques como máximo. Decidido en F1a | Un paso atómico impide que el ring cambie entre `poll()` y `read()`. La espera sigue acotada a 0,1 s, y la copia, a unos 26 MB. La verificación de `generation` se mantiene para un reinicio reentrante |
| Aplicar los parámetros vigentes no hace nada, y una reserva se concede recién cuando termina un pedido del panel en curso. Decidido en F1a | Evita reiniciar el stream sin motivo, y que una reserva con `lock_settings` conviva con un cambio del panel empezado antes |
| `StreamStatus` del entregable 1 llena también `acquired_frames`, `unread_frames`, `fill_ratio` y `grabber_lost_frames`, con lo que vio la última lectura. Decidido en F1a | `status()` no bloquea, así que no llama al driver. Leer `LOST_FRAMES` una vez por `Frame` cuesta poco y permite avisar en el registro desde el entregable 1 |
| En A7, si el mínimo y el presupuesto se contradicen, gana el presupuesto, y el `ceil` se calcula en µs enteros. Decidido en F1a | El presupuesto protege la memoria. Con `float`, 0,25 s / 2,5 ms puede dar 101 bloques en lugar de 100 |
| `SpectrometerController` suma `shutdown()`, el context manager, `remove_listener()`, `max_read_lines` y el aviso `on_warning`; `SpectrometerListener` documenta los métodos. Decidido en F1a | `shutdown()` necesita invalidar reservas, algo que solo el controlador puede hacer; la sesión lo envuelve. `on_warning` lleva a la sesión el reemplazo de una calibración inválida, que la tabla de errores pide avisar |
| Si en `frame_timeout_s` llegan bloques pero se pierden todos, el `ReadTimeoutError` lo dice. Decidido en F1a | Una lectura que nunca alcanza al grabber (copia tan lenta como la adquisición, ring chico) no debe esperar para siempre, pero el mensaje «no llegó un bloque» sería falso |
| El paquete reexporta además `VirtualClock`, `Fault`, `FaultKind`, `GrabberPort` y `SpectrometerListener`. Decidido en F1a | Las pruebas de Adquisición y Visualización usan el reloj virtual y la inyección de fallas, y solo pueden importar la API pública |
| `SpectrometerSession` y `SpectrometerPanel` se reexportan con importación diferida (PEP 562). Decidido en F3a | `processor.py` importa `Frame` del paquete: una importación directa haría cargar PySide6 (y QtWidgets) al Model de Procesamiento y a las notebooks. Es la misma regla que con pylablib |
| La sesión reutiliza `SpectrometerController.State`, y sus propiedades leen el controlador (salvo `cameras` y `error_message`); el *listener* y el worker de E/S emiten las señales desde el hilo donde ocurre el cambio. Decidido en F3a | Un solo estado verdadero. Las señales con conexión encolada llegan a la interfaz en orden; una propiedad puede adelantarse a su señal, nunca atrasarse |
| `request_settings()` desconectada guarda el pedido y emite `settingsChanged` en el acto; la conexión lee `settings` al ejecutarse, y un pedido hecho con una conexión ya encolada se aplica además después de ella. Decidido en F3a | Así el último pedido gana también entre `connect_camera()` y el momento en que el hilo de E/S conecta |
| Un pedido en cola se descarta cuando se concede una reserva con `lock_settings` (en `on_settings_locked`), y también si `apply_requested()` lanza `SettingsLockedError`. El aviso llega por `errorOccurred`, seguido de `settingsChanged` con lo vigente para que el panel vuelva a esos valores. Decidido en F3a | Descartar en el momento del bloqueo no depende de cuándo el hilo de E/S atienda la cola: el pedido no se aplica después de la medición |
| `disconnect_camera()` rechaza en el acto solo con `settings_locked`; otro dueño no preemptible se informa por `errorOccurred` cuando el controlador lanza `SpectrometerBusyError`. Decidido en F3a | El controlador no expone si la reserva activa es preemptible; `lock_settings` identifica a la medición, que es el caso del panel |
| El *listener* y el worker de E/S guardan una referencia débil a la sesión. Decidido en F3a | Con referencias fuertes la sesión queda en un ciclo, y el recolector cíclico puede liberarla desde otro hilo: borrar un `QObject` fuera de su hilo cerró el proceso con una violación de acceso en las pruebas |
| La sesión agrega las propiedades `controller` y `calibration` (con *setter*), y el constructor acepta un controlador ya armado, `settings` y `calibration`. Decidido en F3a | La Aplicación pasa los parámetros y la calibración de las preferencias; Visualización puede registrar un *listener* propio para `on_preemption_requested` sin pasar por el hilo de la interfaz |

### Temas abiertos

- [ ] **Lecturas de menos de 100 líneas.**
  - **Limitación conocida**, sin fecha.
  - Candidatos a evaluar: la altura de la ventana de adquisición en el ICD o en NI MAX, y el ROI vertical (`set_roi`, `get_roi_limits()`), que la 1433 soporta como segundo nivel de selección (PCIe-1433 p. 2-5).
- [ ] **Sensor y semántica de `gain` y `offset`.** Pedir a Wasatch el modelo del sensor con el número de serie, y medir las cuentas en oscuridad y con luz contra cada registro. Antes del entregable 2.
- [x] **`ltm` = 22 µs.** Resuelto el 2026-11-27: el mínimo real del equipo es 25 µs, medido en el laboratorio (`LINE_TIME_RANGE_US`, en [Tipos en memoria](#tipos-en-memoria)). El exceso de las tomas pedidas a 22 µs, 31,1 µs por línea contra 25 µs aplicados, sigue en «Período real de línea y deriva».
- [ ] **Alineación de bits a 10 y 11 bit, y fondo de escala.** Necesario para avisar saturación. Antes del entregable 2.
- [ ] **Geometría del ICD.** Confirmar `L` = 100, `BYTESPERPIXEL` = 2 y la cantidad de *taps*. Con 1 *tap* y un reloj de 85 MHz (PCIe-1433 p. A-2), el límite es de unas 41 500 líneas/s, apenas por encima de las 40 000 de `ltm` = 25 µs, lo que podría explicar ese mínimo; la Tabla 2-1 admite 12 bit × 2 *taps* en Base. Se registra en la primera conexión; antes de cerrar el entregable 1.
- [ ] **Primer bloque tras iniciar el stream o tras `lsc 1`.** Verificar que es válido. Si no, se descartan `discard_first_frames` bloques (0 por defecto). Antes de cerrar el entregable 1.
- [ ] **`FRAMEWAIT_MSEC` con *line times* largos.** Con `ltm` > 40 ms, un bloque tarda más de 4 s, el valor que muestra la guía de NI MAX. Probar con `ltm` = 65 535 µs. Entregable 1.
- [ ] **Semántica de `LOST_FRAMES`.** Si las pérdidas del grabber cuentan en `FRAME_COUNT`, sumarlas a `lost_lines`. Entregable 2.
- [ ] **Período real de línea y deriva** del reloj de la cámara contra `perf_counter`. Medir la pendiente de `d_j − m_j·L·T` en una corrida larga y, si importa, corregir el ancla. A6 supone que el período es `ltm`, pero los datos actuales lo ponen en duda: hay un exceso de ≈ 0,27 ms por bloque en `measured_time_ms.npy`, y `acq_1000.npz` midió 25,6 µs por línea contra 250 µs pedidos, y las tomas pedidas a 22 µs, probablemente aplicadas a 25 µs, dieron 31,1 µs por línea (ver `adquisicion.md`). Antes de la primera medición publicable.
- [ ] **Fuente de la calibración.** Wasatch entrega archivos de calibración por instrumento (Getting Started p. 6 y 8). Buscarlos en el USB del equipo o pedirlos con el número de serie. Antes de la primera medición publicable.
- [x] **Convención de la señal del simulador** (`cos(k·OPD)`). Resuelto: coincide con [A1 de procesamiento.md](procesamiento.md#a1-eje-k-y-remuestreo), y los parámetros del simulador ya son OPD (verificación #11 de esa SDS). La prueba cruzada, que recupera la OPD simulada, va en `tests/processing/test_processor.py`.
- [ ] **Ranura PCIe.** Confirmar que la placa trabaja a x4, porque 164 MB/s está cerca del límite x1 (200 MB/s).

## Diseño de Interfaces

### Interfaces Internas

Se reexportan en `hfoct/spectrometer/__init__.py`:

- `SpectrometerSession`, `SpectrometerPanel` (F3a);
- `SpectrometerController`, `SpectrometerListener`, `SpectrometerReservation`, `FrameStream`, `StreamProfile`;
- `SensorSettings`, `DEFAULT_SETTINGS`, `SpectrometerInfo`, `Frame`, `StreamStatus`;
- `Calibration`, `load_calibration`, `SpectrometerPreferences`;
- `SpectrometerDriver`, `GrabberPort`, `CobraDriver`, `SimulatedDriver`, `SimulationModel`, `VirtualClock`, `Fault`, `FaultKind` (las pruebas de los otros módulos usan el reloj virtual y la inyección de fallas);
- las excepciones.

Importar el paquete no importa pylablib ni Qt: `SpectrometerSession` y `SpectrometerPanel` se importan en el primer acceso (PEP 562), así el Model y las notebooks no cargan PySide6.

#### Propiedades de `SpectrometerSession`

| Propiedad | Tipo | Señal | Descripción |
|-----------|------|-------|-------------|
| `state` | `SpectrometerSession.State` | `stateChanged` | Ver [Gestión de Estado](#gestión-de-estado) |
| `cameras` | `list[str]` | `camerasChanged` | Resultado del último `refresh_cameras()` |
| `info` | `SpectrometerInfo \| None` | `infoChanged` | Equipo conectado; `None` si está desconectado |
| `settings` | `SensorSettings` | `settingsChanged` | Conectado: los efectivamente aplicados. Desconectado: los que se aplicarán al conectar |
| `owner` | `str \| None` | `ownerChanged` | Dueño de la reserva activa (`"live_view"`, `"acquisition"`, `"spectrometer"`) |
| `settings_locked` | `bool` | `settingsLockedChanged` | Hay una reserva activa con `lock_settings` |
| `error_message` | `str` | `errorOccurred` | Último error o aviso, en español |
| `calibration` | `Calibration \| str \| Path \| None` | — | Calibración que usa la próxima conexión (la de las preferencias); se puede reemplazar. Agregada en F3a |
| `controller` | `SpectrometerController` | — | El controlador envuelto, para registrar *listeners* propios y para diagnóstico. Agregada en F3a |

El constructor es `SpectrometerSession(driver, *, settings=DEFAULT_SETTINGS, calibration=None, parent=None)`: `driver` puede ser un `SpectrometerDriver` o un `SpectrometerController` ya armado, y `settings` son los que se aplican al conectar. Hay que llamar a `shutdown()` antes de descartar la sesión, porque detiene el hilo de E/S.

#### Métodos de `SpectrometerSession`

| Método | Hilo | Propósito | Errores |
|--------|------|-----------|---------|
| `refresh_cameras() -> None` | GUI, no bloquea | Lista las cámaras en el hilo de E/S | Error → `errorOccurred` |
| `connect_camera(camera_id: str) -> None` | GUI, no bloquea | [A4](#a4-conexión) con `settings` y `calibration`, leídos cuando el hilo de E/S ejecuta la conexión | Fuera de `DISCONNECTED`, o con una conexión ya encolada → `RuntimeError`; fallas → `errorOccurred` |
| `disconnect_camera() -> None` | GUI, no bloquea | Preempta a la vista, `lsc 0` y cierra. Desconectada, no hace nada | Reserva con `lock_settings` activa → `SpectrometerBusyError`; otro dueño no preemptible → `errorOccurred`; en `CONNECTING` o `DISCONNECTING` → `RuntimeError` |
| `request_settings(settings: SensorSettings) -> None` | GUI, no bloquea | Conectada, encola el pedido; gana el último, y se aplica según [A3](#a3-aplicar-parámetros). Desconectada, lo guarda para la conexión y emite `settingsChanged` en el acto | `SettingsLockedError`; fallas → `errorOccurred` y `settingsChanged` con lo vigente |
| `reserve(owner: str, *, preemptible: bool = False, lock_settings: bool = False, timeout_s: float = 5.0) -> SpectrometerReservation` | Trabajo; bloquea hasta `timeout_s` | Concede la reserva y preempta si corresponde | `NotConnectedError`, `SpectrometerBusyError`, `ReservationTimeoutError`; desde el hilo GUI → `RuntimeError` |
| `load_calibration(path: str) -> None` (entregable 2) | GUI, no bloquea | Valida, guarda la ruta y emite `infoChanged` | `CalibrationError` → `errorOccurred` |
| `shutdown(timeout_s: float = 5.0) -> None` | GUI; bloquea hasta `timeout_s` | Al cerrar: preempta, espera las reservas, desconecta y detiene el hilo de E/S. Si vence `timeout_s` con una reserva activa, la invalida (sus lecturas lanzan `ReservationError`) y desconecta igual | — |

#### Señales de `SpectrometerSession`

| Señal | Argumentos | Descripción |
|-------|------------|-------------|
| `stateChanged` | `State` | Cambio de estado de conexión |
| `camerasChanged` | `list` | Nueva lista de cámaras |
| `infoChanged` | `object` (`SpectrometerInfo \| None`) | Conexión, desconexión o nueva calibración. `ProcessingSession` reconstruye su `Processor` |
| `settingsChanged` | `object` (`SensorSettings`) | Parámetros efectivamente aplicados |
| `ownerChanged` | `object` (`str \| None`) | Se concedió o liberó una reserva |
| `preemptionRequested` | `str` | Se pide al dueño indicado que libere |
| `settingsLockedChanged` | `bool` | Cambió el bloqueo de parámetros |
| `errorOccurred` | `str` | Error de una operación del hilo de E/S, o aviso para el usuario: calibración reemplazada por la por defecto (`on_warning`) y pedido del panel descartado por el bloqueo |

Las señales se emiten desde el hilo donde ocurre el cambio; Qt las encola hacia los receptores de la interfaz.

#### `SpectrometerReservation`

Se usa como context manager, en el hilo de trabajo del dueño. Sus propiedades no bloquean: `owner`, `preemptible`, `lock_settings`, `active`, `preemption_requested`, `info`, `settings` y `max_read_lines`.

| Método | Bloquea | Propósito | Errores |
|--------|---------|-----------|---------|
| `apply_settings(settings: SensorSettings) -> SensorSettings` | Sí, decenas de ms | [A3](#a3-aplicar-parámetros); devuelve lo aplicado y emite `settingsChanged` | Sin `lock_settings` → `ReservationError`; `InvalidSettingsError`, `CommandRejectedError`, `CommunicationError` |
| `open_stream(profile: StreamProfile = StreamProfile.LIVE, *, buffer_s: float \| None = None) -> FrameStream` | Sí, al iniciar | Inicia el grabber con el ring de [A7](#a7-dimensionado-del-ring) | Ya hay un stream → `ReservationError`; `CommunicationError` |
| `read_lines(n_lines: int, *, frame_timeout_s: float \| None = None, cancel: threading.Event \| None = None, progress: Callable[[int], None] \| None = None, allow_loss: bool = False) -> Frame` | Sí, unos `read_duration_s` | N líneas consecutivas desde ahora ([A5](#a5-lectura-del-ring)). `progress` recibe las líneas leídas | `ReadRequestError`, `ReadTimeoutError`, `ReadCancelledError`, `LinesLostError`, `PreemptedError`, `CommunicationError` |
| `release() -> None` | Breve | Cierra el stream, libera y emite `ownerChanged`. Es idempotente | — |

#### `FrameStream`

Es un context manager que solo usa el hilo dueño. Propiedades: `lines_per_frame`, `buffer_frames`, `hold_time_s`, `settings`, `generation` y `closed`.

| Método | Bloquea | Propósito | Errores |
|--------|---------|-----------|---------|
| `read_latest(timeout_s: float \| None = None, cancel: threading.Event \| None = None) -> Frame` | Hasta el próximo bloque | Bloque más nuevo, con `L` líneas; descarta los anteriores. Un `ReadTimeoutError` con un `timeout_s` menor que el período de bloque es el uso normal de un bucle por turnos: se registra en nivel `DEBUG` | `ReadTimeoutError`, `ReadCancelledError`, `PreemptedError`, `ReservationError`, `CommunicationError` |
| `read_available(timeout_s: float \| None = None, max_lines: int \| None = None, cancel: threading.Event \| None = None) -> Frame` (entregable 2) | Hasta tener al menos un bloque | Vacía el ring en orden: `k·L` líneas. Es el `read_stream` de `adquisicion_tiempo_memoria.md` | Igual que `read_latest` |
| `status() -> StreamStatus` | No | Contadores (`lost_lines_total`, `skipped_lines_total`) desde el entregable 1. Ya en el 1, sin llamar al driver, `acquired_frames`, `unread_frames`, `fill_ratio` y `grabber_lost_frames` son los que vio la última lectura (`LOST_FRAMES` se lee una vez por `Frame` entregado); su versión exacta es del 2 | — |
| `close() -> None` | Breve | Detiene el grabber. Es idempotente | — |

Uso típico en la vista en vivo:

```python
with session.reserve("live_view", preemptible=True) as reservation:
    with reservation.open_stream(StreamProfile.LIVE) as stream:
        while running:
            try:
                frame = stream.read_latest()
            except PreemptedError:
                break  # libera al salir del with; se retoma con ownerChanged(None)
            emit_to_processing(frame)
```

#### `SpectrometerController` (sin Qt)

Ofrece la misma reserva que la sesión, más `list_cameras()`, `connect(camera_id, settings=DEFAULT_SETTINGS, calibration=None) -> SpectrometerInfo`, `disconnect(timeout_s=5.0)`, `apply_requested(settings) -> SensorSettings`, `shutdown(timeout_s=5.0)`, `add_listener(listener)` y `remove_listener(listener)`. Todos bloquean en el hilo que los llama. Propiedades: `state` (`SpectrometerController.State`, con los estados de [Gestión de Estado](#gestión-de-estado); la sesión lo reutiliza), `info`, `settings` (`None` desconectado), `owner`, `settings_locked`, `max_read_lines` y `driver`.

- **`shutdown()`** preempta, espera a la reserva activa hasta `timeout_s`, la invalida si no libera (sus lecturas lanzan `ReservationError`), desconecta y rechaza cualquier uso posterior. `SpectrometerSession.shutdown()` lo envuelve. El controlador es además un context manager que llama a `shutdown()` al salir, para los scripts.
- **El *listener*** es cualquier objeto con algunos de estos métodos: `on_state`, `on_info`, `on_settings`, `on_owner`, `on_preemption_requested`, `on_settings_locked` y `on_warning` (mensaje en español; hoy, la calibración inválida que se reemplazó por la por defecto). `SpectrometerListener` los documenta con implementaciones vacías. Se llaman desde el hilo donde ocurre el cambio y sin *locks* tomados; un error en un *listener* se registra y no se propaga.

#### `Protocol` del driver

`SpectrometerDriver` no es seguro entre hilos: el controlador lo llama siempre con el *lock* del driver tomado.

| Método | Contrato | `CobraDriver` (pylablib 1.4.3) | `SimulatedDriver` |
|--------|----------|--------------------------------|-------------------|
| `clock` (propiedad) -> `Clock` | Reloj en que se observan los bloques; el controlador toma de él los `d_j` de [A6](#a6-reconstrucción-de-tiempos) y sus plazos | `perf_counter` | El inyectado: `perf_counter` o `VirtualClock` |
| `list_cameras() -> list[str]` | Interfaces disponibles | `IMAQ.list_cameras()` | `["sim"]` |
| `open(camera_id: str) -> DeviceIdentity` | Abre, identifica e `init`, sin aplicar parámetros | `IMAQCamera(id)`, `\r`, `init`, `lsc 0`, `ats 0`, atributos de [A4](#a4-conexión) | Identidad fija: `Cobra SRC (simulado)`, `L` = 100, `P` = 2048 |
| `close() -> None` | Idempotente; registra los errores y no los lanza | `stop/clear_acquisition`, `lsc 0`, `close()` | Reinicia el estado |
| `configure(current: SensorSettings \| None, target: SensorSettings) -> SensorSettings` | Requiere el grabber detenido. Pasos 2 a 5 de [A3](#a3-aplicar-parámetros) con `configuration_commands()`; `None` envía todo, con el pivote `int 1`. Lanza en el primer comando que falla; la restauración es del controlador | `serial_flush`, `serial_write`, `serial_readline` | Aplica los comandos a registros emulados, con las reglas del manual y las fallas inyectadas |
| `start_acquisition(buffer_frames: int) -> int` | Ring nuevo, índices desde 0; devuelve el tamaño real | `setup_acquisition("sequence", n)`, `set_frame_format("chunks")`, `start_acquisition()`, `get_frames_status().buffer_size` | `t0 = clock()`; recorta a `max_buffer_frames` |
| `stop_acquisition() -> None` | Idempotente | `stop_acquisition()`, `clear_acquisition()` | — |
| `poll(timeout_s: float) -> int` | Devuelve `m`. Si `m` creció desde la llamada anterior, vuelve en el acto; si no, espera hasta `timeout_s` por un bloque nuevo. No lanza por timeout. `poll(0)` lee `m` sin esperar (verificación posterior a la copia). El controlador la llama con `timeout_s ≤ 0,1 s` | `get_frames_status().acquired` y, si no creció, `wait_for_frame(since="now", timeout=…)` capturando `IMAQTimeoutError` | `sleep` del reloj hasta el próximo bloque |
| `read(first: int, stop: int) -> RawBlock` | Bloques `[first, stop)` que sigan en el ring; `first_frame` puede ser mayor que `first` | `read_multiple_images(rng, missing_frame="skip", return_rng=True)`; los *chunks* `(n, L, P)` se apilan en `(n·L, P)` | Genera [A9](#a9-simulador) |
| `grabber_lost_frames() -> int` | Acumulado desde el inicio | `get_grabber_attribute_value("LOST_FRAMES", 0)` | Contador de la falla inyectada |

`GrabberPort` incluye `serial_write`, `serial_readline`, `serial_flush`, `setup_acquisition`, `set_frame_format`, `start_acquisition`, `stop_acquisition`, `clear_acquisition`, `wait_for_frame`, `get_frames_status`, `read_multiple_images`, `get_data_dimensions`, `get_grabber_attribute_value`, `get_device_info` y `close`, más los atributos de clase `Error` y `TimeoutError` (`IMAQError` e `IMAQTimeoutError`), para capturar los errores sin importar pylablib.

`CobraDriver(*, open_grabber=None, list_grabbers=None, command_timeout_s=2.0)`: por defecto abre `IMAQCamera` y lista con `IMAQ.list_cameras()`; las pruebas le pasan un grabber falso. La propiedad `grabber` expone el grabber abierto, solo para diagnóstico (`test_hardware.py`). `SimulatedDriver(model=None, *, clock=None, seed=None, lines_per_frame=100, max_buffer_frames=…, copy_s_per_block=0.0)`.

#### Excepciones

Todas derivan de `SpectrometerError(HfoctError)` y, al envolver, usan `raise … from error`.

| Excepción | Base | Cuándo |
|-----------|------|--------|
| `NotConnectedError` | `SpectrometerError` | Reservar sin conexión |
| `SpectrometerBusyError` | `SpectrometerError` | Dueño no preemptible, o pedido pendiente |
| `ReservationTimeoutError` | `SpectrometerBusyError` | La preempción no se completó a tiempo |
| `ReservationError` | `SpectrometerError` | Uso indebido de la reserva: liberada, sin `lock_settings` o con un stream ya abierto |
| `PreemptedError` | `SpectrometerError` | Lectura de una reserva preemptada |
| `InvalidSettingsError` | `SpectrometerError`, `ValueError` | [A1](#a1-validación-de-sensorsettings); tiene `violations: tuple[str, ...]` |
| `SettingsLockedError` | `SpectrometerError` | Pedido del panel con `settings_locked` |
| `ReadTimeoutError` | `SpectrometerError` | No llegó un bloque en `frame_timeout_s` |
| `ReadCancelledError` | `SpectrometerError` | Se activó `cancel` |
| `LinesLostError` | `SpectrometerError` | Pérdidas con `allow_loss=False`; tiene `lost_lines` |
| `ReadRequestError` | `SpectrometerError`, `ValueError` | `n_lines` inválido o mayor que `max_read_lines` |
| `CommunicationError` | `SpectrometerError` | Error IMAQ o serie, o estado `FAULTED` |
| `CommandRejectedError` | `CommunicationError` | Respuesta `<err>`; tiene `command` |
| `CalibrationError` | `SpectrometerError` | JSON ilegible o eje no monótono |

### Interfaces Externas

| Sistema | Relación | Implicación |
|---------|----------|-------------|
| NI-IMAQ + pylablib 1.4.3 | `CobraDriver` usa el ring (`"sequence"`), el formato `"chunks"`, el puerto serie y los atributos | Fijar la versión. La semántica de `"sequence"`, el recorte de `nframes` y los contadores de [A5](#a5-lectura-del-ring) dependen de ella |
| Cobra 2048 por puerto serie | Comandos `init`, `gain`, `offset`, `int`, `ltm`, `ats` y `lsc`; respuesta `<ok>` o `<err>` (§2.3). `srst` no se usa | `serial_readline` corta en el terminador del ICD (`IMAQ.py:387`), que debe ser `\n` |
| Archivo de cámara (ICD) en NI MAX | Define `L`, los *taps*, los bits por píxel y `FRAMEWAIT_MSEC` | Verificar y registrar al conectar ([temas abiertos](#temas-abiertos)) |
| Procesamiento | Usa `Frame` y `SpectrometerInfo.wavelength_nm`; sigue `infoChanged` | `lines` en `uint16`: la conversión a `float` es suya |
| Visualización | Reserva preemptible, `open_stream(LIVE)`, `read_latest()`; escucha `preemptionRequested` y `ownerChanged` | El ritmo máximo es un bloque por `L·ltm`: de 0,15 a 400 bloques/s |
| Adquisición | Reserva exclusiva con `lock_settings`, `apply_settings()`, `read_lines()`, `read_available()`, `read_duration_s()`, `max_read_lines`; guarda `SpectrometerInfo` y `Frame.settings` | Para `n_lines > max_read_lines`, usar `read_available()` (entregable 2) |
| Aplicación | Compone `SimulatedDriver` o `CobraDriver`; aloja el panel; persiste `SpectrometerPreferences`; llama a `shutdown()`; traduce `owner` para la barra de estado | Pasar la ruta de configuración del usuario a `load_calibration` |
| Scripts | `SpectrometerController(CobraDriver())` sin Qt | Misma API de reserva |
| gfa-lib (futuro) | Un adaptador `gfalib.interface.Spectrometer` sobre el controlador | `open()` → `connect(list_cameras()[0])`, devolviendo `bool`; `close()` → `disconnect()`; `set_exposure_time(µs)` → `apply_settings` con `int`; `read()` → `(wavelength_nm, read_latest().lines)`; `acquire(t_us)` → `read_lines(ceil(t_us / ltm))` |

### Interfaces de Usuario

#### Panel del espectrómetro

Va en el panel izquierdo de la [ventana principal](arquitectura.md#ventana-principal) y está siempre visible.

```text
┌ Espectrómetro ─────────────────┐
│ Cámara  [img0        ▾] [Act.] │
│ [ Conectar ]                   │
│ ● Conectado · Cobra SRC        │
│ Ganancia         [ 187 ]       │
│ Offset           [ 255 ]       │
│ T. integr. µs    [  90 ]       │
│ T. línea µs      [ 100 ]       │
│ 10,0 kHz · 12 bit · bloque 10 ms│
│ (!) int debe ser ≤ ltm − 2     │
│ [ Aplicar ]                    │
│ Calibración: sin fuente (!)    │
│ En uso por: vista en vivo      │
└────────────────────────────────┘
```

| Control | Acción |
|---------|--------|
| Lista «Cámara» y «Act.» | `refresh_cameras()`; se llena con `camerasChanged` |
| «Conectar» / «Desconectar» | `connect_camera(id)` o `disconnect_camera()`. Se deshabilita en `CONNECTING`, `DISCONNECTING` y con una medición activa |
| Indicador de estado | Muestra `state` y `info.model`. En `FAULTED`, «Error: reconectar» |
| Cuatro campos numéricos | Editan un borrador. Sus rangos son los de A1; se deshabilitan con `settings_locked` |
| Línea de derivados | `line_rate_hz`, `bit_depth` y `block_period_s(L)` del borrador |
| Mensaje de validación | `InvalidSettingsError.violations` del borrador |
| «Aplicar» (o Enter) | `request_settings(borrador)`. Los campos vuelven a los valores aplicados con `settingsChanged` |
| «Calibración» | `info.calibration_source` y `calibration_date`. En el entregable 2, un botón para `load_calibration()` |
| «En uso por» | `owner`, traducido: `live_view` → «vista en vivo», `acquisition` → «medición», `spectrometer` → «desconexión»; libre, «—» |

Detalles de la implementación (F3a):

- La lista «Cámara» y «Act.» solo se habilitan desconectado, y «Conectar» necesita una cámara en la lista: la Aplicación llama a `refresh_cameras()` al arrancar.
- Los campos se deshabilitan también en `FAULTED`. «Aplicar» se habilita solo si el borrador es válido y distinto de `settings`.
- «Calibración sin fuente» se detecta comparando la fuente y los coeficientes de `info` con la calibración empaquetada, porque `SpectrometerInfo` no lleva `is_default`.
- La línea de derivados usa coma decimal: «10 kHz · 12 bit · bloque 10 ms», «15,3 Hz · 12 bit · bloque 6,55 s». Antes de conectar usa `L` = 100.
