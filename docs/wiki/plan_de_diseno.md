---
title: Plan de diseño modular
status: Borrador
date: 2026-11-26
version: 0.1
---

# Plan de diseño modular de high-frequency-oct

Este plan describe cómo producir, con agentes, una Especificación de Diseño de Software (SDS) por módulo en `docs/wiki/`, siguiendo `template.md` adaptado a Python. Cubre **solo el diseño**: la implementación se planifica después, a partir de las SDS aprobadas.

- [Módulos](#módulos)
- [Decisiones a confirmar](#decisiones-a-confirmar)
- [Fases](#fases)
- [Reglas comunes para los agentes](#reglas-comunes-para-los-agentes)
- [Encargos por módulo](#encargos-por-módulo)
- [Fuera de alcance](#fuera-de-alcance)

---

## Módulos

| Módulo | Responsabilidad | Depende de | Documento |
|--------|-----------------|------------|-----------|
| Espectrómetro | Comunicarse con el Wasatch Cobra 2048 por la placa NI PCIe-1433: conexión, parámetros del sensor, lectura de frames. Incluye el simulador | — | `espectrometro.md` |
| Procesamiento *(nuevo)* | Calcular la transformada a partir de la señal cruda: eje λ→k, remuestreo, `zoom_fft` y picos. Model en Python puro, sin Qt ni hardware, más una sesión que guarda la configuración vigente | Espectrómetro (solo tipos) | `procesamiento.md` |
| Visualización | Graficar en tiempo real con tasa de refresco, banda de análisis y gráficos configurables | Espectrómetro, Procesamiento | `visualizacion.md` |
| Adquisición | Configurar y ejecutar mediciones y barridos de `line_time`, y guardar lo que se elija | Espectrómetro, Procesamiento | `adquisicion.md` |
| Aplicación | Ventana principal que aloja los módulos y arbitra el acceso al espectrómetro | Todos | Sección de `arquitectura.md` (sin SDS propia) |

```mermaid
flowchart BT
    esp[Espectrómetro]
    proc[Procesamiento]
    vis[Visualización]
    adq[Adquisición]
    app[Aplicación]
    vis --> esp
    vis --> proc
    adq --> esp
    adq --> proc
    app --> vis
    app --> adq
    app --> esp
```

**Por qué un módulo de Procesamiento.** La configuración de `zoom_fft` (banda y `length_opd`) la usan tanto la vista en vivo como la medición, que tiene que guardar la señal transformada y los picos. Si el procesamiento viviera en Visualización, Adquisición dependería de la interfaz gráfica. Si viviera en Espectrómetro, se repetiría la mezcla de hardware y cálculo que tiene hoy `WasatchAPI`. Separarlo además permite que las notebooks usen exactamente el mismo cálculo que la aplicación.

## Decisiones a confirmar

Estas decisiones condicionan los cuatro documentos. **Confirmadas el 2026-11-26** y registradas en [arquitectura.md](arquitectura.md#registro-de-decisiones).

| # | Decisión | Alternativa descartada |
|---|--------------------|-------------|
| 1 | Agregar **Procesamiento** como cuarto módulo | Repartir el cálculo entre Espectrómetro y Visualización |
| 2 | Vista con **PySide6 QtWidgets + pyqtgraph**, como el `gui.py` actual | QML, como en la plantilla original (más trabajo, sin ganancia acá) |
| 3 | **Adaptar `template.md` a Python en el mismo archivo** | Mantener la plantilla C++ y crear `template_py.md` |
| 4 | Código, identificadores y docstrings en **inglés**; textos de la interfaz y wiki en **español** (como hoy) | Todo en español |
| 5 | Las SDS describen el **diseño objetivo**. El código actual es un insumo, no una restricción | Documentar el código existente tal cual |

## Fases

```mermaid
flowchart LR
    f0[Fase 0<br/>Bases comunes<br/>sesión principal] --> c0{Revisión<br/>tuya}
    c0 --> f1[Fase 1<br/>Espectrómetro + Procesamiento<br/>2 agentes en paralelo]
    f1 --> f2[Fase 2<br/>Visualización + Adquisición<br/>2 agentes en paralelo]
    f2 --> f3[Fase 3<br/>Revisión cruzada<br/>1 agente]
    f3 --> f4[Fase 4<br/>Correcciones y<br/>temas abiertos]
```

### Fase 0: bases comunes (sesión principal, sin agentes)

**Estado:** hecha y revisada el 2026-11-26.

Esta fase define los contratos entre módulos. Por eso la hace la sesión principal y no un agente: si cada agente inventara sus propios tipos, los cuatro documentos no encajarían.

1. **Adaptar `template.md` a Python.**

   | Plantilla C++ | Versión Python |
   |---------------|----------------|
   | View en QML | `QWidget` de PySide6 + pyqtgraph |
   | ViewModel `QObject` expuesto a QML | `QObject` de PySide6 con `Signal` (`<Modulo>Session`) |
   | Model en C++ puro | Python puro (`dataclass`, numpy), sin importar Qt |
   | `Q_PROPERTY` con `NOTIFY` | Propiedad de Python + `Signal` `<propiedad>Changed` |
   | Métodos `Q_INVOKABLE` | Métodos públicos o `Slot` |
   | Par `.h`/`.cpp` por clase | Un `.py` por capa del módulo |
   | `tst_*.cpp` | `tests/<modulo>/test_*.py` con pytest |
   | `qsTr()`, íconos y licencia | Se quitan |
   | Tablas SQL (diagrama ER) | Archivos de datos y metadatos |

2. **Escribir `docs/wiki/arquitectura.md`.** Cumple el rol del `ods.md` que la plantilla menciona y que no existe. Contiene:
   - los módulos, sus responsabilidades y la regla de dependencias (solo hacia abajo);
   - los **tipos compartidos**: `SensorSettings`, `Frame` (líneas × píxeles, tiempos por línea, `line_time`, líneas perdidas), `ProcessingConfig` y `ProcessedFrame`, con unidades;
   - el **acceso exclusivo al espectrómetro**: un solo dueño a la vez (vista en vivo o medición) y quién lo arbitra;
   - el **modelo de hilos**: hardware y cálculo fuera del hilo de la interfaz, comunicación solo por `Signal`;
   - la estructura de carpetas `src/hfoct/<modulo>/` y la ventana principal (panel del espectrómetro con pestañas *Vista en vivo* y *Medición*);
   - la persistencia de preferencias y el glosario común (frame, línea, *line time*, OPD, banda de análisis, barrido, punto de barrido).

3. **Revisión tuya** de la plantilla adaptada y de `arquitectura.md` antes de lanzar agentes.

### Fase 1: módulos base (2 agentes en paralelo)

**Estado:** hecha el 2026-11-26. Sus hallazgos se incorporaron a `arquitectura.md`.

Los agentes de Espectrómetro y Procesamiento trabajan en paralelo porque no dependen entre sí.

### Fase 2: módulos de usuario (2 agentes en paralelo)

**Estado:** hecha el 2026-11-26. Sus hallazgos se incorporaron a las demás SDS y a `arquitectura.md`.

Los agentes de Visualización y Adquisición trabajan en paralelo y leen las SDS de la fase 1. Hacerlo en dos tandas cuesta algo más de espera, pero estos dos módulos consumen interfaces ya especificadas en lugar de suponerlas.

### Fase 3: revisión cruzada (1 agente)

**Estado:** hecha el 2026-11-27. La lista única de temas abiertos está en [temas_abiertos.md](temas_abiertos.md).

Un agente revisor, que solo lee, verifica:

- que cada interfaz consumida exista en la SDS que la expone, con los mismos nombres, tipos y unidades (nm, µm, µs);
- que estén todas las secciones de la plantilla;
- que estén cubiertos los requisitos de la [lista de encargos](#encargos-por-módulo);
- que el glosario sea consistente con `arquitectura.md`.

Entrega un informe con las inconsistencias y una lista única de temas abiertos, cada uno con su módulo y una recomendación.

### Fase 4: correcciones y temas abiertos

**Estado:** hecha el 2026-11-27. El agente revisor aplicó las correcciones de su informe en `arquitectura.md` y en las cuatro SDS. El usuario decidió D1 a D8 el mismo día ([temas_abiertos.md](temas_abiertos.md#decididas-el-2026-11-27)), y `arquitectura.md` y las cuatro SDS pasaron a *Revisado* (versión 0.2).

La sesión principal aplica las correcciones del informe. Después tú decides los temas abiertos, y las SDS pasan de *Borrador* a *Revisado*.

## Reglas comunes para los agentes

- Leer `template.md`, `arquitectura.md` y los insumos de su encargo antes de escribir.
- Escribir **solo su archivo** de `docs/wiki/`. No modificar código ni otros documentos.
- **El código actual no es referencia de corrección.** Puede tener errores y va a dejar de funcionar cuando se migre, así que no hay que mantener compatibilidad con él. Cada fórmula se verifica con una derivación propia y cada límite con el manual. Las diferencias se registran en una tabla de verificación dentro de *Algoritmos*, con estas columnas: código actual, valor verificado, ¿coincide?, acción.
- **No usar las notas de teoría** (`docs/teoria/`, borradas), porque contienen errores.
- No inventar datos de hardware. Todo límite o tiempo se cita del manual o de `docs/adquisicion_tiempo_memoria.md`. Lo que no esté documentado va a *Temas abiertos*.
- Lo que el agente no pueda decidir va al *Registro de Decisiones* como **Pendiente**, con una recomendación. No se deja implícito.
- Una sección que no aplica queda con «No aplica» y una línea de motivo; no se borra.
- Dividir el trabajo en **entregables**: el entregable 1 es lo mínimo que un compañero necesita para medir.
- Preferir tablas y diagramas mermaid a la prosa. Extensión orientativa: 300 a 500 líneas.
- Al terminar, reportar: archivo escrito, decisiones tomadas, temas abiertos e inconsistencias encontradas con `arquitectura.md`.

## Encargos por módulo

### Espectrómetro (`espectrometro.md`)

**Insumos:**

- la parte de hardware de `src/WasatchAPI.py` y `src/simulator.py`;
- `docs/adquisicion_tiempo_memoria.md` y los dos manuales PDF de `docs/`;
- `test_acquisition_time.py` y `test_continous_acquisition.py` (uso real);
- solo como referencia, `gfalib/device/spectrometer/CobraHRC2048.py` y `gfalib/interface/spectrometer.py` de gfa-lib, para que un cambio futuro a gfalib sea simple.

**Debe cubrir:**

- listar, conectar e inicializar (`init`) y desconectar la cámara;
- los parámetros `gain`, `offset`, `int`, `ltm` y `lsc`, con sus rangos, la regla `int ≤ ltm − 2 µs` y la profundidad de bit según el *line rate*;
- dos modos de lectura:
  - continuo, con frames de 100 líneas para la vista en vivo;
  - por secuencia de N líneas, para las mediciones;
  
  en ambos, con tiempos por línea y conteo de líneas perdidas;
- la calibración píxel→λ: dónde viven las constantes y cómo se expone el eje λ;
- el simulador como otra implementación de la misma interfaz;
- el acceso exclusivo con reservas preemptibles y la seguridad entre hilos, como fija `arquitectura.md`. Para mediciones largas, cubrir la lectura continua del *ring buffer* (`read_stream`), porque el buffer se sobrescribe si no se lee a tiempo;
- el panel de conexión y parámetros que usa la ventana principal.

**Problemas conocidos del código actual que el diseño debe resolver o verificar:**

- los docstrings hablan de un sensor *Awaiba Dragster*. Hay que verificar en el manual qué sensor usa el Cobra 2048 y si los rangos y la semántica de `gain` y `offset` corresponden a ese sensor;
- el `line_time` mínimo es 25 µs en la API y 22 µs en la GUI y el manual. Hay que establecer cuál vale y por qué;
- las constantes de calibración están fijas en el código, sin fuente ni fecha;
- en `acquire`, si `rng` es `None` la ejecución no retorna y falla más adelante;
- se usa `print` en lugar de `logging`;
- todo error se envuelve en `ValueError`, lo que pierde el tipo original;
- `snap()` devuelve ceros si no hay cámara, lo que enmascara errores.

**Fuera de su alcance:** k, FFT y picos, que corresponden a Procesamiento.

### Procesamiento (`procesamiento.md`)

**Insumos:**

- las propiedades de λ, k y OPD de `src/WasatchAPI.py`, junto con `zoom_fft`, `peak_opd(s)` y `line_timestamps`;
- `tests/test_zoom_fft.py`, `zoom_fft.ipynb` y `notebooks/frequency_analysis*.py`.

Las fórmulas del código actual se tratan como hipótesis. Hay que derivar de nuevo, como mínimo:

- el eje k y el remuestreo;
- la relación entre la frecuencia de la DFT y la OPD;
- la profundidad máxima (el código usa `π / (2·dk)`; verificar si corresponde a OPD o a profundidad, que es la mitad de la OPD en reflexión);
- la resolución axial (el código usa `2π / Δk`; verificar contra la forma del espectro de la fuente);
- el rechazo de DC;
- el setter de `axial_resolution`, que en realidad fija `length_opd`.

**Debe cubrir:**

- un Model en Python puro, sin Qt ni hardware, testeable de forma aislada, y una `ProcessingSession` delgada que guarda la configuración vigente y reconstruye el `Processor` cuando cambian la configuración o el eje λ;
- `ProcessingConfig`:
  - **banda de análisis** (`min_opd`, `max_opd`), **discretización en profundidad** (`length_opd`) y factor de rechazo de DC;
  - valores derivados: resolución axial, profundidad máxima y nm por bin;
  - validaciones: ancho de banda mayor o igual a la resolución axial y `max_opd` menor o igual a la profundidad máxima;
- el pipeline vectorizado por frame: remuestreo a k uniforme, `zoom_fft`, módulo y picos;
- **precálculo** de todo lo que depende solo de la configuración (interpolación, objeto `scipy.signal.ZoomFFT`) y su invalidación cuando cambia la configuración;
- un presupuesto de rendimiento: tiempo de un frame de 100 líneas frente al período de refresco, con un benchmark propuesto;
- un mismo cálculo para la vista en vivo, el guardado y las notebooks, para que den los mismos resultados;
- como temas abiertos: ventaneo (Hann), resta de fondo, pico con interpolación subpíxel y detección de varios picos.

### Visualización (`visualizacion.md`)

**Insumos:**

- `src/gui.py`, `docs/gui_preview.png`, `tests/test_gui.py` y `capture_gui.py`;
- las SDS de Espectrómetro y Procesamiento.

**Debe cubrir:**

- un bucle en vivo con **tasa de refresco configurable** (adquirir, procesar y graficar) en un hilo aparte:
  - si el cálculo no llega a tiempo, se descartan frames en lugar de acumular una cola;
  - se muestran los fps reales junto a los objetivo;
- la edición de `ProcessingConfig` (**rango de `zoom_fft`** y **`length_opd`**), con la información derivada a la vista (nm/bin, resolución axial);
- **gráficos intercambiables**:
  - como mínimo, los tres actuales: señal cruda vs λ, |FFT| vs OPD y pico vs tiempo;
  - una interfaz común por gráfico, para agregar otros sin tocar el resto (candidatos: B-scan o cascada, espectrograma del pico);
  - la posibilidad de elegir qué gráficos se muestran y cómo se disponen;
- opciones por gráfico: autoescala, ventana temporal y línea mostrada (la última o el promedio del frame);
- la relación con Adquisición, sin conocerla: la vista reserva el espectrómetro como preemptible, se pausa ante `preemptionRequested` y se reanuda cuando se libera. Mostrar la medición en curso queda como tema abierto;
- los estados y las transiciones.

### Adquisición (`adquisicion.md`)

**Insumos:**

- `test_acquisition_time.py` y `test_continous_acquisition.py`;
- `notebooks/frequency_analysis*.py` y `notebooks/acquisition_time_analysis.ipynb`, para ver cómo se consumen los datos;
- `docs/adquisicion_tiempo_memoria.md` y los nombres de archivo de `data/`;
- las SDS de Espectrómetro y Procesamiento.

**Debe cubrir:**

- la **configuración del barrido de `line_time`**:
  - se define con una lista explícita, o por frecuencia × líneas por período como en los scripts actuales (`line_time = 1e6 / (f · lpp)`);
  - se elige una regla para el tiempo de integración, la duración o cantidad de líneas por punto y las repeticiones;
  - se valida contra los límites del sensor y se avisa cuando hay que redondear a µs enteros;
- **qué guardar**, con selección por casillas: señal cruda, señal transformada, picos, tiempos por línea y configuración. Antes de empezar se estiman el tamaño en disco y la duración;
- los **metadatos**:
  - los parámetros del sensor efectivamente aplicados, no los pedidos;
  - `ProcessingConfig`, la calibración, la fecha, el operador y una descripción;
  - el commit de git del software;
- el **formato y la estructura de carpetas**:
  - una carpeta por medición;
  - se comparan npz, HDF5 y netCDF vía xarray (que ya es dependencia) con tres criterios: leerse con una línea desde una notebook, incluir metadatos y tamaño en disco;
  - una función `load_measurement()` para las notebooks;
- la **ejecución**:
  - se muestra el progreso y se puede cancelar;
  - ante un error en un punto, se define si reintentar, saltear o abortar;
  - se escribe en disco punto por punto, para no perder lo ya medido;
- guardar y cargar **presets** de barrido (JSON);
- los estados y las pantallas: configuración, progreso y resumen.

## Fuera de alcance

- La implementación y la migración del código actual a `src/hfoct/`.
- El orden general del repositorio (los datos en git, los scripts sueltos de la raíz, el README). Se planifica junto con la implementación.
