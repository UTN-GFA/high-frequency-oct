---
title: Plan de implementación
status: Borrador
date: 2026-12-01
version: 0.1
---

# Plan de implementación de high-frequency-oct

Este plan lleva el diseño de `docs/wiki/` a código: el **entregable 1 (E1)** de los cuatro módulos, más la Aplicación y la limpieza del repositorio. Al terminarlo, un compañero puede instalar la aplicación, conectar el espectrómetro, ver la señal en vivo y medir un barrido de `line_time` que se guarda en HDF5 y se lee desde una notebook. Los entregables 2 y 3 se planifican después, con los resultados del laboratorio.

- [Resumen](#resumen)
- [Decisiones a confirmar](#decisiones-a-confirmar)
- [Reglas para los agentes](#reglas-para-los-agentes)
- [Fases](#fases)
- [Visitas al laboratorio](#visitas-al-laboratorio)
- [Fuera de alcance](#fuera-de-alcance)

---

## Resumen

```mermaid
flowchart LR
    f0[F0<br/>Base del paquete] --> f1a[F1a<br/>Espectrómetro<br/>Model]
    f0 --> f1b[F1b<br/>Procesamiento<br/>Model]
    f1a --> f2[F2<br/>Adquisición<br/>sin Qt]
    f1b --> f2
    f1a --> f3a[F3a<br/>Sesiones de<br/>Espectrómetro y<br/>Procesamiento]
    f1b --> f3a
    f2 --> lab1{{Visita 1<br/>al laboratorio}}
    f3a --> f3b[F3b<br/>Visualización]
    f3a --> f3c[F3c<br/>Adquisición<br/>con Qt]
    f2 --> f3c
    f3b --> f4[F4<br/>Aplicación]
    f3c --> f4
    f4 --> lab2{{Visita 2<br/>al laboratorio}}
    lab2 --> f5[F5<br/>Limpieza y README]
```

| Fase | Contenido | Tamaño | Agentes | En paralelo con |
|------|-----------|--------|---------|-----------------|
| F0 | Paquete `hfoct`, dependencias, errores, registro, tipos del Espectrómetro, CI | S | 1 | — |
| F1a | Model de Espectrómetro: validación, calibración, controlador, reservas, lectura, simulador, `CobraDriver` | L | 1 | F1b |
| F1b | Model de Procesamiento: eje, configuración, fondo, CZT `complex64`, picos, benchmark | M | 1 | F1a |
| F2 | Adquisición sin Qt: configuración, plan, ejecutor, HDF5, `load_measurement()`, `scripts/measure.py` | L | 1 | F3a |
| F3a | `SpectrometerSession` con su panel, y `ProcessingSession` | M | 1 | F2 |
| F3b | Visualización E1 completa | L | 1 | F3c |
| F3c | `AcquisitionSession` y sus tres pantallas | M | 1 | F3b |
| F4 | Ventana principal, preferencias, cierre asíncrono, pruebas de integración | M | 1 | — |
| F5 | Quitar el código viejo, datos fuera de git, notebooks, README | S | 1 | — |

### Nivel de esfuerzo de cada agente

El nivel de esfuerzo fija cuánto razona el agente antes de actuar. Los niveles más altos son más lentos y más caros, así que se reservan para las fases con concurrencia, numérica delicada o mucha superficie. `max` no se usa: ninguna fase lo justifica.

| Fase | Esfuerzo | Motivo |
|------|----------|--------|
| F0 | `medium` | Trabajo mecánico y acotado, aunque `pyproject.toml` y la CI tienen que quedar bien desde el principio |
| F1a | `xhigh` | La fase más grande y delicada: *locks*, reservas con preempción, aritmética de índices del ring (A5), tiempos reconstruidos (A6) y un driver que no se puede probar contra el equipo hasta la visita 1 |
| F1b | `high` | Numérica con tolerancias: la CZT propia en `complex64` tiene que coincidir con la referencia, y la resta de fondo por bloques tiene casos borde |
| F2 | `high` | Mucha superficie: 20 validaciones, escritura atómica, recuperación y política de errores |
| F3a | `high` | Hilos de Qt y su interacción con el *lock* del controlador |
| F3b | `high` | Worker por turnos, créditos, preempción en ≤ 0,2 s y rendimiento del dibujo |
| F3c | `medium` | Una capa Qt sobre un ejecutor ya probado, más tres pantallas |
| F4 | `high` | Integración de todo, cierre asíncrono y pruebas de punta a punta |
| F5 | `medium` | Borrados y movimientos mecánicos, más un README que tiene que ser claro para quien no conoce el proyecto |

Si un agente se traba o su resultado no pasa la revisión, se reintenta con el nivel siguiente antes de partir la tarea.

**Hitos:**

1. **Fin de F2 + visita 1:** primera medición real **por script**, guardada en HDF5 y leída desde una notebook. Además, se miden con el equipo los datos que los entregables necesitan.
2. **Fin de F4 + visita 2:** la misma medición **desde la interfaz**, con la vista en vivo. Con eso se cierra el E1.

Tu tiempo hace falta en tres momentos: confirmar las [decisiones](#decisiones-a-confirmar), las dos visitas al laboratorio y revisar el resultado de F4.

## Decisiones a confirmar

**Confirmadas el 2026-12-01.**

| # | Decisión | Alternativa descartada |
|---|--------------------|-------------|
| 1 | **Ramas.** Integrar ahora `docs/diseno-modular` en `master` (son solo documentos) y crear desde `master` la rama de integración `impl/e1`. Cada paso trabaja en su propia rama y se integra en `impl/e1` cuando pasa las pruebas. Al final, un PR de `impl/e1` a `master` | Trabajar directamente sobre `docs/diseno-modular` |
| 2 | **Datos actuales** (`data/`, unos 60 `.npz`). En F5 se sacan del control de versiones (`git rm --cached` + `.gitignore`), pero quedan en disco para que los muevas a la carpeta de datos. El historial de git los conserva | Dejarlos en git |
| 3 | **Notebooks actuales.** Se mueven a `notebooks/legacy/` sin actualizarlas, porque no se reprocesan los datos (D2). Una notebook nueva de ejemplo muestra `load_measurement()` | Reescribirlas sobre `hfoct` |
| 4 | **CI.** Un workflow de GitHub Actions en Windows con Python 3.14 que corre ruff y pytest con el simulador (sin hardware) | Solo pruebas locales |
| 5 | **Tus cambios sin commitear.** El agregado de `xarray` a `pyproject.toml` se conserva en F0. El cambio en `src/WasatchAPI.py` (con la línea suelta `central`) se descarta, porque F5 borra `src/` | Commitearlos antes de empezar |

## Reglas para los agentes

- **La especificación es la SDS del módulo**, junto con `arquitectura.md`. El agente lee las dos antes de escribir código, más las SDS de los módulos que consume.
- **Si la implementación se aparta de la SDS**, se actualiza la SDS en la misma rama, con una fila en su *Registro de Decisiones*. Los documentos siguen siendo la referencia.
- **Cada agente toca solo su módulo.** Si necesita cambiar una interfaz de otro módulo, no la cambia: lo reporta, y la sesión principal decide.
- **Hecho significa:**
  - `uv run pytest -m "not hardware"` y `uv run ruff check` pasan;
  - la API pública tiene docstrings en estilo Google;
  - cada funcionalidad tiene al menos una prueba con el simulador;
  - las pruebas de hardware (`@pytest.mark.hardware`) quedan escritas, aunque no se puedan correr.
- **Sin acceso al equipo.** Los agentes nunca intentan conectarse al hardware; eso se hace en las visitas al laboratorio.
- **Integración.** La sesión principal revisa cada rama, la integra en `impl/e1` y corre todas las pruebas antes de lanzar la fase siguiente.

## Fases

### F0: base del paquete

**Contenido:**

- `pyproject.toml`:
  - `build-system` con hatchling y el script `hfoct = "hfoct.__main__:main"`;
  - dependencias `numpy`, `scipy`, `h5py>=3.15` y `xarray` declaradas explícitamente;
  - `pytest-qt` en desarrollo y la marca `hardware`;
  - las reglas de ruff que ya tiene el proyecto.
- El esqueleto de `src/hfoct/` según [arquitectura](arquitectura.md#estructura-del-repositorio), con `errors.py` (`HfoctError`) y la configuración de `logging`.
- Los tipos del Espectrómetro que todos consumen (`SensorSettings` con su validación, `SpectrometerInfo`, `Frame`), con sus pruebas.
- `tests/conftest.py` con `QT_QPA_PLATFORM=offscreen`.
- El workflow de CI (decisión 4).

**Listo cuando:** `uv sync` instala el paquete, `python -c "import hfoct"` funciona y las pruebas de los tipos pasan en CI.

### F1a: Model de Espectrómetro

**Especificación:** [espectrometro.md](espectrometro.md), E1, sin `SpectrometerSession` ni el panel (van en F3a).

**Contenido:**

- calibración en JSON;
- `LineClock` (A6);
- `SpectrometerController` con reservas, preempción y el *lock* del driver;
- `FrameStream` con `read_latest()`, `read_lines()` y `status()` mínimo;
- `SimulatedDriver` con `VirtualClock` e inyección de fallas;
- `CobraDriver` sobre `GrabberPort`.

**Pruebas:**

- la secuencia de comandos (A3, A4) con un grabber falso;
- reservas y preempción con el reloj virtual;
- `test_hardware.py`, escrito para la visita 1.

**Riesgo:** es la fase más grande y la que más depende del hardware. `CobraDriver` queda probado solo contra el grabber falso hasta la visita 1.

### F1b: Model de Procesamiento

**Especificación:** [procesamiento.md](procesamiento.md), E1, sin `ProcessingSession` (va en F3a).

**Contenido:**

- `SpectralAxis`, `ProcessingConfig` y `ResolvedConfig`;
- `BackgroundReference`;
- `Processor`, con la resta de fondo (incluida `frame_mean` por bloques de 100 líneas), el remuestreo precalculado, la CZT propia en `complex64` y los picos;
- `peaks_from_lines()`;
- `scripts/bench_processing.py`.

**Pruebas:**

- la CZT contra `scipy.signal.ZoomFFT` en float64, con un error relativo ≤ 1·10⁻⁵;
- picos de señales sintéticas con una OPD conocida;
- los casos de error C1–C9 y E1–E7.

### F2: Adquisición sin Qt

**Especificación:** [adquisicion.md](adquisicion.md), E1, sin `AcquisitionSession` ni pantallas (van en F3c).

**Contenido:**

- `MeasurementConfig` y la expansión del barrido (A1);
- validación V1–V20 y estimaciones (A2, A3);
- `MeasurementRunner` sobre `SpectrometerController`, con el fondo por parámetros, el procesamiento tras cada toma, la política de errores y la verificación de ritmo;
- escritura atómica en HDF5 (A8);
- `load_measurement()` con `to_xarray()`;
- presets;
- `scripts/measure.py`, que mide un barrido desde un preset JSON, con `--sim` o con el equipo.

**Pruebas:**

- un barrido completo con el simulador, leído después con `load_measurement()`;
- cancelación y reintentos;
- recuperación de una medición cortada (`.partial`);
- una notebook de ejemplo en `notebooks/`.

### F3a: sesiones de Espectrómetro y Procesamiento

**Contenido:**

- `SpectrometerSession` con su hilo de E/S y `SpectrometerPanel`;
- `ProcessingSession` con `set_config()`, `preview()`, `set_background()` y los casos S1–S4.

**Pruebas:** con `pytest-qt` y el simulador: señales, pedidos del panel durante una lectura, y preempción desde otra reserva.

### F3b: Visualización

**Especificación:** [visualizacion.md](visualizacion.md), E1 completo.

**Contenido:**

- `LiveViewSession` con el worker por turnos, el control por créditos y la pausa por preempción (incluido `on_preemption_requested`);
- `LiveStats` y los avisos;
- el panel de procesamiento;
- la captura del fondo;
- la interfaz `LivePlot` con los tres gráficos;
- `LiveViewConfig`;
- `scripts/capture_live_view.py`, con las fuentes cargadas para que la captura no salga con cuadrados.

**Pruebas:** que la preempción libere en ≤ 0,2 s a 0,1 Hz y sin créditos, que se descarten los frames con un `resolved` viejo, y la prueba de contrato de los gráficos registrados.

### F3c: Adquisición con Qt

**Contenido:**

- `AcquisitionSession` sobre el `MeasurementRunner` de F2;
- las pantallas de configuración, progreso y resumen;
- el paso de captura del fondo;
- las preferencias del módulo.

**Pruebas:** un barrido con el simulador desde la sesión: progreso, cancelación y `finished`.

### F4: Aplicación

**Contenido:**

- `hfoct/__main__.py`, que con `--sim` se conecta solo (D6);
- `MainWindow`, con el panel del espectrómetro y las pestañas *Vista en vivo* y *Medición*;
- la barra de estado, con los `errorOccurred` de las cuatro sesiones;
- las preferencias en JSON;
- el registro rotativo;
- el cierre asíncrono.

**Pruebas de integración con el simulador:**

- con la vista en vivo corriendo, iniciar una medición: la vista se pausa, la medición termina y la vista se reanuda;
- cerrar la ventana durante una medición;
- arrancar con preferencias inválidas.

**Listo cuando:** `uv run hfoct --sim` permite hacer todo el flujo, y tú revisas la interfaz.

### F5: limpieza y README

**Contenido:**

- borrar `src/` (el plano), `main.py`, `capture_gui.py`, `cuenta.py` y los `test_*.py` de la raíz;
- los datos fuera de git (decisión 2) y las notebooks a `legacy/` (decisión 3);
- un `README.md` para los compañeros: instalación con `uv`, cómo arrancar la aplicación, cómo hacer una medición y dónde quedan los datos, y cómo leerlos;
- los documentos de `docs/wiki/` actualizados con lo que cambió en la implementación.

**Listo cuando:** el PR de `impl/e1` a `master` pasa CI.

## Visitas al laboratorio

Los Id corresponden a [temas_abiertos.md](temas_abiertos.md#verificaciones-con-hardware-en-el-laboratorio). Para cada visita preparo una lista de pasos con los comandos exactos.

| Visita | Cuándo | Qué se hace | Qué destraba |
|--------|--------|-------------|--------------|
| 1 | Al terminar F2 (F3 puede seguir en paralelo) | Correr `test_hardware.py`: conexión, comandos, borde de la integración (H2), ICD y placa (H4), primer bloque (H5) y `FRAMEWAIT_MSEC` con `ltm` largo (H6). Correr `bench_processing.py` (H1, parte de procesamiento). Instalar h5py y medir la velocidad de escritura (H14). Revisar la RAM (H16). **Primera medición real** con `scripts/measure.py`, con fondo. Si alcanza el tiempo, una corrida larga para el período real de línea (H3). Buscar el archivo de calibración en el USB del equipo (H11) | Corregir `CobraDriver` antes de la interfaz; fijar los valores por defecto de rendimiento y memoria |
| 2 | Al terminar F4 | La medición desde la interfaz, con la vista en vivo. La tasa real de la vista a 20, 30 y 60 Hz (H1). Ajuste del `CostModel` (H15). Si la platina está disponible, un espejo a OPD conocidas (H17, junto con H13) | El cierre del E1 |

## Fuera de alcance

- Los entregables 2 y 3: tomas largas con `read_available()`, procesamiento en línea, gráficos de cascada y espectrograma, interpolación del pico, entre otros. Se planifican con los resultados de las visitas.
- Las verificaciones que piden más tiempo de laboratorio (H7–H10, H12 y H13), salvo que entren en las visitas.
- gfa-lib.
