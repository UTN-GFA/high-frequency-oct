---
title: Visita 1 al laboratorio
status: Borrador
date: 2026-12-03
version: 0.1
---

# Visita 1 al laboratorio

Guía paso a paso para la primera visita, según el [plan de implementación](plan_de_implementacion.md#visitas-al-laboratorio). Al terminarla, `CobraDriver` queda probado contra el equipo real y se hace la **primera medición real por script**. Los Id (H1, H2…) son los de [temas_abiertos.md](temas_abiertos.md#verificaciones-con-hardware-en-el-laboratorio).

**Duración estimada:** de 1,5 a 2 horas. Los pasos 1 a 6 son imprescindibles. El 7 (período real de línea) y el 8 (calibración) se hacen si sobra tiempo.

**Regla general:** si algo falla, no lo corrijas en el lugar. Copia el error completo y el archivo de registro (paso 9), y sigue con el paso siguiente.

---

## 0. Antes de ir

- [ ] Que el código llegue a la PC del laboratorio, por una de dos vías:
  - **con git**, si la PC tiene acceso a GitHub: subir la rama `impl/e1` y, en el laboratorio, `git fetch` y `git switch impl/e1`;
  - **copiando la carpeta** del repositorio (por ejemplo, con un pendrive), sin `.venv/` ni `.claude/`.
- [ ] Confirmar que la PC del laboratorio tiene `uv` instalado. Si no, instalarlo antes de ir o llevar el instalador.
- [ ] Preparar el montaje del espejo sobre el parlante, como en las mediciones de `frequency_analysis_2.py`.

## 1. Preparar la PC (≈ 15 min)

Desde una consola de PowerShell, en la carpeta del repositorio:

```powershell
uv sync
```

Si falla con un error de certificado («UnknownIssuer»), repetir agregando `--system-certs`. Lo mismo vale para todos los comandos `uv` de esta guía.

```powershell
uv run pytest
```

- [ ] Todas las pruebas pasan, con unas 17 deseleccionadas (las de hardware). Esto confirma que Python 3.14, PySide6, h5py y pylablib funcionan en esa PC.

```powershell
Get-CimInstance Win32_ComputerSystem | Select-Object TotalPhysicalMemory; Get-CimInstance Win32_Processor | Select-Object Name
```

- [ ] **H16:** anotar la RAM y el procesador. Con menos de 16 GB, avisar: hay que bajar el presupuesto de `read_lines()` a 1 GiB.

## 2. Revisar la placa en NI MAX (≈ 10 min)

Abrir NI MAX, ir a la interfaz de la cámara (`img0`) y anotar o sacar captura de:

- [ ] **H4:** el archivo de cámara (ICD) y su altura en líneas (se espera 100), los bits por píxel, la cantidad de *taps* y el reloj.
- [ ] **H4:** el ancho del enlace PCIe de la placa (se espera x4). Puede figurar en NI MAX o en el Administrador de dispositivos.
- [ ] **H6:** el valor de `FRAMEWAIT_MSEC` (tiempo máximo de espera de un frame).

## 3. Benchmark de procesamiento (≈ 5 min)

```powershell
uv run python scripts/bench_processing.py --check
```

- [ ] **H1:** copiar la salida completa. Se espera una mediana ≤ 25 ms con `length_opd` = 2048, y que `--check` termine sin error. Hacerlo con la PC enchufada y sin otros programas pesados abiertos.

## 4. Pruebas con el equipo (≈ 20 min)

Con el Cobra encendido desde hace al menos 30 s:

```powershell
uv run pytest -m hardware tests/spectrometer/test_hardware.py -o log_cli=true --log-cli-level=INFO -k "not line_period"
```

Si la cámara no es la primera de la lista, fijar la interfaz antes con `$env:HFOCT_CAMERA = "img0"`.

Estas pruebas cubren:

- **identificación y archivo de cámara (H4):** que el equipo responda su modelo y que la geometría sea 100 × 2048 a 2 B/px;
- **comandos:** que `gain`, `offset`, `int`, `ltm` y `lsc` respondan `<ok>`, con el tiempo de `connect()` y de `apply_settings()` (para H15);
- **borde de la integración (H2):** `int = ltm − 2` con varios `ltm`, desde 25 µs;
- **tasa máxima:** pérdidas a 40 000 líneas/s;
- **primer bloque (H5):** el primer bloque al iniciar la lectura y después de `lsc 1`;
- **`ltm` largo (H6):** lectura con `ltm` = 65 535 µs, donde un bloque tarda 6,6 s.

- [ ] Copiar **todas las líneas que empiezan con `MEDIDO`** y el resumen final de pytest (cuáles pasaron y cuáles fallaron).
- [ ] Si una prueba falla, copiar su error completo.

Las pruebas dejan el equipo con los parámetros por defecto del manual (`gain` 187, `offset` 255, `int` 90, `ltm` 100).

## 5. Velocidad de escritura en el disco de datos (≈ 5 min)

Elegir la carpeta donde van a quedar las mediciones (idealmente en un disco local, no en OneDrive). Por ejemplo, `D:\hfoct-datos`.

```powershell
uv run python scripts/measure.py barrido-rapido --sim --yes --data-root D:\hfoct-datos
```

- [ ] **H14:** anotar la duración y el tamaño del resumen final. Se esperan unos 22 MB en pocos segundos.

## 6. Primera medición real por script (≈ 30 min)

Con el espejo sobre el parlante en posición:

```powershell
uv run python scripts/measure.py barrido-rapido --data-root D:\hfoct-datos
```

El script:

1. muestra el plan, con las tomas, los avisos y la estimación de duración y tamaño, y pide confirmación;
2. pide **tapar el brazo de muestra** para capturar un fondo por cada combinación de parámetros, y después **destaparlo**;
3. mide las tomas y muestra el resumen con la carpeta creada.

- [ ] Anotar el resumen: tomas guardadas, líneas perdidas, **avisos de ritmo** («ritmo fuera de tolerancia») y la duración y el tamaño reales contra los estimados (H15).
- [ ] Si `barrido-rapido` funciona, repetir con el barrido completo, `barrido-espejo` (13 frecuencias).
- [ ] Verificar la medición desde Python:

```powershell
uv run python -c "from hfoct.acquisition import load_measurement as L; import sys; m = L(sys.argv[1]); print(m.status, m.n_takes); print((m.to_xarray(('peak_opd_nm',), grid=True).peak_opd_nm.median(dim='line') / 1e3).round(1).values)" "D:\hfoct-datos\<carpeta de la medición>"
```

- [ ] El comando muestra la mediana de los picos de cada toma, en µm. Tiene que quedar cerca de la OPD del espejo, no pegada al borde inferior de la banda (≈ 20 µm). Si queda en el borde, anotarlo: la resta de fondo no está funcionando con el equipo real.

## 7. Opcional: período real de línea (H3, ≈ 10 min)

```powershell
uv run pytest -m hardware tests/spectrometer/test_hardware.py -o log_cli=true --log-cli-level=INFO -k line_period
```

- [ ] Copiar las líneas `MEDIDO`. Sirven para explicar los 31,1 µs por línea observados en las mediciones viejas a 25 µs.

## 8. Opcional: calibración (H11)

- [ ] Buscar en el pendrive o en los archivos que vinieron con el Cobra un archivo de calibración de Wasatch (coeficientes píxel→λ con el número de serie). Si aparece, traer una copia.
- [ ] Anotar el número de serie del espectrómetro.

## 9. Qué traer de vuelta

- [ ] Las líneas `MEDIDO` y los resúmenes de pytest de los pasos 4 y 7.
- [ ] La salida del benchmark (paso 3).
- [ ] Las capturas de NI MAX (paso 2) y los datos de la PC (paso 1).
- [ ] El archivo de registro: `%LOCALAPPDATA%\hfoct\logs\hfoct.log`.
- [ ] Las carpetas de medición del paso 6, o al menos una.
- [ ] Cualquier error completo que haya aparecido.

Con eso se corrigen el driver y los valores por defecto antes de la interfaz, y se actualizan [temas_abiertos.md](temas_abiertos.md) y las SDS.
