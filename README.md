# high-frequency-oct (`hfoct`)

Aplicación de escritorio y biblioteca en Python para controlar el espectrómetro **Wasatch Photonics Cobra 2048** (conectado por Camera Link a una placa **NI PCIe-1433** vía `pylablib` / NI-IMAQ), visualizar la señal en tiempo real y ejecutar barridos de *line time* para OCT de dominio de Fourier (OCT-FD). Incluye un **simulador físico** para probar y desarrollar sin hardware.

![Vista en vivo de hfoct](docs/wiki/img/live_view.png)

## Requisitos e instalación

- **Python 3.14** o superior.
- **[uv](https://docs.astral.sh/uv/)** para gestionar el entorno virtual y las dependencias.
- Para usar el espectrómetro real: **Windows** con los controladores **NI-IMAQ** instalados y la placa NI PCIe-1433.

Clona el repositorio e instala el paquete en el entorno gestionado por `uv`:

```powershell
uv sync
```

> **Nota en Windows con antivirus corporativo / proxy:** si `uv` falla al validar certificados TLS, agrega `--system-certs` (`uv sync --system-certs`, `uv run --system-certs ...`).

## Cómo arrancar la aplicación

### Con el simulador (sin espectrómetro conectado)

```powershell
uv run hfoct --sim
```

Con `--sim`, la aplicación conecta automáticamente la cámara simulada (`sim`) al iniciar.

### Con el equipo real en el laboratorio

```powershell
uv run hfoct
```

Con el equipo real, selecciona la cámara en el panel izquierdo (*Espectrómetro*) y presiona **Conectar**.

## Uso de la interfaz

La ventana principal tiene tres zonas:

1. **Panel izquierdo — Espectrómetro:**
   - Selecciona la cámara (`img0`, etc.) o actualiza la lista.
   - Configura **Ganancia**, **Offset**, **Tiempo de integración (`µs`)** y **Line time (`µs`)** (validando `int ≤ ltm − 2` y `25 ≤ ltm ≤ 65 535 µs`) y aplica los cambios con **Aplicar** o `Enter`.
   - Muestra el estado de conexión, la calibración vigente, la tasa de líneas, profundidad de bit y quién tiene reservado el equipo.
   - Durante una medición, la edición del panel se bloquea automáticamente.

2. **Pestaña *Vista en vivo*:**
   - **Iniciar / Detener** con tasa objetivo configurable (`0,1` a `60 Hz`, `20 Hz` por defecto) y barra de rendimiento (tasa real, tiempo de procesamiento, dibujo, edad y cobertura).
   - **Panel de procesamiento** (plegable a la derecha): banda de análisis en OPD (`µm` o automático), discretización por cantidad de *bins* o paso en `nm`, valores derivados (paso, resolución axial FWHM, piso de DC, OPD máxima sin aliasing) y **resta de fondo** (`Sin resta`, `Referencia` con captura guiada tras tapar el brazo de muestra, o `Media por bloque`).
   - **Gráficos configurables:** *Señal cruda*, *Transformada (OPD)* y *Pico de cada línea*, con menú de opciones (`⚙`) y selección de visibilidad y orden (**Gráficos…**).
   - Al iniciar una medición, la vista en vivo se pausa automáticamente y se reanuda al terminar.

3. **Pestaña *Medición*:**
   - Define barridos de `line_time` por **Frecuencias × líneas/período** o por **Lista explícita (µs)**, reglas de tiempo de integración, largo (líneas, duración o períodos), repeticiones y opciones de guardado (`raw`, `peaks`, `spectra` en `float32`/`float64`, compresión `gzip` opcional; los tiempos y la configuración se guardan siempre).
   - Muestra la tabla completa del plan con redondeos, avisos (`V1–V19`) y estimaciones de duración y tamaño en disco antes de medir.
   - Permite guardar, cargar, borrar, importar y exportar **presets JSON**, capturar fondos por cada combinación de parámetros del barrido, seguir el progreso toma a toma y detener tras la toma en curso o cancelar en cualquier momento.

## Mediciones desde línea de comandos (sin interfaz)

Para automatizar barridos desde un preset JSON existe `scripts/measure.py`:

```powershell
# Prueba con el simulador sin confirmaciones interactivas
uv run python scripts/measure.py scripts/presets/barrido-rapido.json --sim --yes

# Con el equipo real
uv run python scripts/measure.py scripts/presets/barrido-espejo.json --camera img0 --data-root D:\hfoct-datos
```

## Dónde quedan los datos, preferencias y registros

- **Datos de medición:** por defecto en `~/hfoct-datos/<fecha_hora>_<nombre>/` (configurable en la pestaña *Medición*; nunca dentro del repositorio). Cada carpeta contiene:
  - `measurement.json`: manifiesto con metadatos, versiones, calibración, plan, resumen e índice de tomas.
  - `measurement.log`: registro detallado de esa medición.
  - `background.h5`: fondos capturados o heredados de la sesión.
  - `takes/t00000.h5`, `t00001.h5`, …: una toma por archivo HDF5 escrita de forma atómica (`*.partial` → `.h5`).
- **Preferencias de la aplicación:** `%LOCALAPPDATA%\hfoct\preferences.json` (y presets de medición en `%LOCALAPPDATA%\hfoct\presets\acquisition\`).
- **Registro rotativo general:** `%LOCALAPPDATA%\hfoct\logs\hfoct.log`.

## Cómo leer los datos desde una notebook

Usa `load_measurement()` desde `hfoct.acquisition` (no importa Qt):

```python
from hfoct.acquisition import load_measurement

m = load_measurement(r"D:\hfoct-datos\2026-12-04_153012_barrido-espejo")
ds = m.to_xarray(("raw", "line_times_s", "peak_opd_nm"), grid=True)
t = ds.line_times_s  # segundos desde el inicio, con el ltm efectivamente aplicado

# Reprocesar cada toma con su fondo correspondiente:
for i in range(m.n_takes):
    peaks_i = m.processor(i).peaks_from_lines(m.take(i).raw)
```

Consulta el ejemplo completo ejecutable en [notebooks/ejemplo_load_measurement.py](notebooks/ejemplo_load_measurement.py). Las notebooks y scripts previos de exploración se conservan sin modificar en `notebooks/legacy/`.

## Desarrollo y pruebas

```powershell
# Pruebas unitarias y de integración con el simulador (no requiere hardware)
uv run pytest

# Pruebas que requieren el espectrómetro físico conectado
uv run pytest -m hardware

# Linter
uv run ruff check
```

## Documentación técnica

El diseño completo, las especificaciones de los cuatro módulos y las guías del laboratorio están en `docs/wiki/`:

- [Arquitectura](docs/wiki/arquitectura.md)
- [SDS Espectrómetro](docs/wiki/espectrometro.md)
- [SDS Procesamiento](docs/wiki/procesamiento.md)
- [SDS Visualización](docs/wiki/visualizacion.md)
- [SDS Adquisición](docs/wiki/adquisicion.md)
- [Plan de implementación](docs/wiki/plan_de_implementacion.md) y [Temas abiertos](docs/wiki/temas_abiertos.md)
- [Guía de la visita 1 al laboratorio](docs/wiki/visita_laboratorio_1.md)
