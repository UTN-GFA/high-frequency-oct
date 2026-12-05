---
title: Visita 2 al laboratorio
status: Borrador
date: 2026-12-04
version: 0.1
---

# Visita 2 al laboratorio

Guía paso a paso para la segunda visita, según el [plan de implementación](plan_de_implementacion.md#visitas-al-laboratorio). Al terminarla se cierra el **Entregable 1** con la aplicación gráfica completa (`hfoct`) probada sobre el equipo real, la tasa real de la *Vista en vivo* medida en la PC del laboratorio y el modelo de costos ajustado. Los Id (H1, H13, H15, H17) son los de [temas_abiertos.md](temas_abiertos.md#verificaciones-con-hardware-en-el-laboratorio).

**Duración estimada:** de 1,5 a 2 horas. Los pasos 1 a 4 son imprescindibles. El paso 5 (barrido de OPD conocidas con espejo y platina) se hace si la platina micrométrica está disponible.

**Regla general:** si algo falla, no lo corrijas en el lugar. Copia el error completo, saca una captura de la ventana y guarda el archivo de registro (paso 6), y sigue con el paso siguiente.

---

## 0. Antes de ir

- [ ] Llevar el código actualizado de `impl/e1` (o `master`, si ya se fusionó el PR #1) a la PC del laboratorio:
  - **con git:** `git fetch` y `git switch impl/e1` (o `git pull`);
  - **copiando la carpeta:** sin `.venv/` ni `.claude/`.
  - **alternativa con instalador:** si compilaste el instalador de Windows con el workflow de Nuitka, llevar `hfoct-<versión>-setup.exe` e instalarlo (no requiere permisos de administrador).
- [ ] Confirmar que la visita 1 dejó funcionando el Cobra 2048 con `hfoct` en esa PC (y que cualquier ajuste derivado de la visita 1 ya está aplicado).
- [ ] Preparar el espejo sobre el parlante (para los pasos 2–4) y, si está disponible, el espejo sobre la platina micrométrica (para el paso 5).

## 1. Actualizar el entorno y arrancar la aplicación (≈ 10 min)

Desde una consola de PowerShell en la carpeta del repositorio (agregar `--system-certs` a `uv` si la red o el antivirus devuelven error de certificado):

```powershell
uv sync
uv run pytest
```

- [ ] Todas las pruebas pasan (con las de hardware deseleccionadas).

Con el Cobra 2048 encendido desde hace al menos 30 s, abrir la aplicación gráfica:

```powershell
uv run hfoct
```

(Si usás la versión instalada con Nuitka, abrir **hfoct** desde el menú Inicio.)

- [ ] La ventana principal abre sin conectarse sola al equipo (**D6**).
- [ ] En el panel izquierdo (*Espectrómetro*), el desplegable lista la cámara real (por ejemplo, `img0`).
- [ ] Pulsar **Conectar**. El estado pasa a conectado y muestra el modelo y la geometría (`100 × 2048`).
- [ ] Cerrar y volver a abrir `hfoct` una vez al final o ahora: verificar que recuerda la cámara y las preferencias sin conectarse automáticamente.

## 2. Tasa real de la Vista en vivo y presupuesto de dibujo (H1, ≈ 20 min)

Con la pestaña **Vista en vivo** seleccionada, la PC enchufada y sin programas pesados abiertos:

1. Ajustar los parámetros del espectrómetro a un ritmo cómodo, por ejemplo `ltm = 100 µs` (`int = 90 µs`, 10 000 líneas/s, límite de hardware = 100 Hz de bloques).
2. Capturar un fondo desde el panel de procesamiento (**Capturar fondo…** con el brazo de muestra tapado, y luego destaparlo) y verificar que aparece el pico del espejo en el espectro de OPD y en la barra superior (`Pico … µm (prof. …)`).
3. Probar la **tasa objetivo** a **20 Hz**, **30 Hz** y **60 Hz** dejando estabilizar unos 15–20 s en cada caso. En la barra de rendimiento superior (`Real … Hz · proc. … ms (p95 …) · dibujo … ms · edad … ms · cobertura … %`) anotar los valores para cada combinación:

| `length_opd` | Tasa objetivo | `Real` (Hz) | `proc.` mediana / p95 (ms) | `dibujo` (ms) | `edad` (ms) | Aviso en barra |
|---:|---:|---:|---:|---:|---:|---|
| 2048 | 20 Hz | | | | | |
| 2048 | 30 Hz | | | | | |
| 2048 | 60 Hz | | | | | |
| 18 000 | 20 Hz | | | | | |
| 18 000 | 30 Hz | | | | | |

- [ ] **H1 / G1:** verificar si a 20 Hz con `length_opd = 2048` se alcanza la tasa objetivo sin avisos y con `dibujo ≤ 15 ms`.
- [ ] Probar bajar `ltm` a `25 µs` (`int = 23 µs`, 40 000 líneas/s) con `length_opd = 2048` a 20 Hz y anotar `Real`, `proc.`, `dibujo` y si aparecen pérdidas de líneas.
- [ ] Dejar los valores anotados para decidir si la tasa por defecto sigue en 20 Hz.

## 3. Medición completa desde la interfaz gráfica (≈ 30 min)

El objetivo es probar el ciclo completo con la **Vista en vivo corriendo** al iniciar la medición (preempción y reanudación automática).

1. Con la **Vista en vivo** en marcha (`RUNNING`), cambiar a la pestaña **Medición**.
2. Elegir una carpeta de datos local (por ejemplo, `D:\hfoct-datos`, fuera de OneDrive).
3. Cargar o configurar un barrido equivalente a `barrido-rapido` (pocas frecuencias, duración corta) y revisar el resumen del plan antes de lanzar:
   - [ ] Anotar la **duración estimada** y el **tamaño estimado** que muestra la interfaz.
4. Pulsar **Iniciar medición**:
   - [ ] La barra de estado indica que la propiedad del espectrómetro pasó a `medición` (la *Vista en vivo* queda pausada por preempción).
   - [ ] La interfaz pide **tapar el brazo de muestra** para capturar el fondo de cada combinación de parámetros, y luego **destaparlo**.
   - [ ] El progreso avanza toma por toma sin trabar la ventana.
   - [ ] Al terminar, la interfaz muestra el resumen (carpeta creada, tomas guardadas, líneas perdidas, avisos de ritmo) y la **Vista en vivo se reanuda sola** al volver a su pestaña.
5. Si el barrido rápido salió bien, repetir con un barrido más largo (equivalente a `barrido-espejo`, 13 frecuencias) y probar **Cancelar** una medición de prueba en curso (o cerrar la ventana con una medición activa y cancelar el cierre) para verificar que la cancelación termina prolijamente la toma actual.
6. Verificar la carpeta creada desde PowerShell:

```powershell
uv run python -c "from hfoct.acquisition import load_measurement as L; import sys; m = L(sys.argv[1]); print(m.status, m.n_takes); print((m.to_xarray(('peak_opd_nm',), grid=True).peak_opd_nm.median(dim='line') / 1e3).round(1).values)" "D:\hfoct-datos\<carpeta de la medición>"
```

- [ ] `m.status` es `completed`, `m.n_takes` coincide con el plan y la mediana de los picos coincide con la OPD del espejo (no pegada al piso de DC ≈ 20 µm).
- [ ] Abrir [notebooks/ejemplo_load_measurement.py](../../notebooks/ejemplo_load_measurement.py) (o correrlo con `uv run python`) apuntando a la carpeta creada y confirmar que carga sin errores.

## 4. Ajuste del modelo de costos (`CostModel`, H15, ≈ 15 min)

Con las mediciones del paso 3 (el barrido rápido y el barrido largo), comparar los valores **estimados** del plan contra los **reales** registrados en `manifest.json` y en el tamaño real en disco de la carpeta:

```powershell
uv run python -c "import json, pathlib, sys; p = pathlib.Path(sys.argv[1]); m = json.loads((p / 'manifest.json').read_text(encoding='utf-8')); files = list(p.rglob('*')); size_mb = sum(f.stat().st_size for f in files if f.is_file()) / 1e6; print('Tamaño real (MB):', round(size_mb, 2)); print('Estado:', m.get('status'), 'Tomas:', len(m.get('takes', []))); print('Duración real (s):', m.get('elapsed_s'))" "D:\hfoct-datos\<carpeta de la medición>"
```

- [ ] **H15:** anotar para cada barrido:
  - duración estimada vs. duración real (`elapsed_s`);
  - tamaño estimado vs. tamaño real en disco (MB);
  - si apareció algún aviso de «ritmo fuera de tolerancia» en `manifest.json` o en el resumen.

Con esas diferencias se ajustan `apply_s`, `stream_start_s`, el overhead de archivo HDF5 (`FILE_OVERHEAD_BYTES`) y la latencia de 5 ms del criterio de ritmo en `hfoct.acquisition`.

## 5. Opcional: verificación de OPD conocidas y roll-off con espejo (H17 y H13, ≈ 30 min)

Solo si la platina micrométrica está montada y calibrada:

1. Colocar el espejo en una posición inicial cercana a OPD baja (por ejemplo, ~0,2–0,5 mm, verificando en la *Vista en vivo* que el pico esté bien separado del piso de DC).
2. Recorrer entre 6 y 10 posiciones conocidas con la platina hasta cerca del borde útil (≈ 6,0–6,5 mm de OPD; recordar que **OPD = 2 × desplazamiento del espejo** en aire).
3. En cada posición, anotar la posición de la platina (en mm) y tomar una medición corta (por ejemplo, 1 toma de 1 000 líneas con `ltm = 100 µs`, guardando picos y espectro) o anotar el `Pico` y la amplitud en la *Vista en vivo*:

| Posición platina (mm) | ΔOPD esperado (mm) | `peak_opd_nm` medido (µm) | Amplitud pico (dB) | Carpeta / nota |
|---:|---:|---:|---:|---|
| | 0,000 | | | referencia |
| | | | | |
| | | | | |
| | | | | |
| | | | | |
| | | | | |

- [ ] **H17:** verificar que la pendiente `Δpeak_opd_nm / (2 · Δx_platina)` sea ≈ 1 (confirma el eje de OPD y el remuestreo en $k$ con el equipo real, D1).
- [ ] **H13:** anotar la caída de amplitud en dB entre ~0,5 mm y ~6,0 mm (sirve para fijar la OPD útil real y decidir si hace falta interpolación cúbica en E2, M7).

## 6. Qué traer de vuelta

- [ ] La tabla completa de rendimiento de la *Vista en vivo* (paso 2, **H1**).
- [ ] La comparación estimado vs. real de duración y tamaño, junto con los `manifest.json` de los barridos del paso 3 (**H15**).
- [ ] Al menos una carpeta de medición completa generada desde la interfaz gráfica.
- [ ] Si se hizo el paso 5, la tabla y las carpetas del barrido con la platina (**H17** y **H13**).
- [ ] El archivo de registro: `%LOCALAPPDATA%\hfoct\logs\hfoct.log`.
- [ ] Capturas de pantalla o el texto completo de cualquier aviso o error que haya aparecido.

Con estos resultados se ajusta `CostModel`, se confirman los valores por defecto de la *Vista en vivo*, se cierran H1, H15 (y opcionalmente H13/H17) en [temas_abiertos.md](temas_abiertos.md), y queda cerrado el Entregable 1.
