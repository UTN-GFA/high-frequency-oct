# Cálculos de tiempo y memoria de adquisición — OCT Wasatch Cobra 2048 + NI PCIe-1433

Documento técnico de ingeniería de la adquisición para el espectrómetro Wasatch
Cobra 2048 (controlado vía pylablib `IMAQ` desde la placa NI PCIe-1433).

Fuentes:
- `docs/WP Cobra 2048 User_s Manual.pdf` (Wasatch Photonics, Ver 1.2, Jun 2014).
- `docs/pcie-1433-specs.pdf` (National Instruments, placa NI PCIe-1433).
- `pylablib.devices.IMAQ` (pylablib 1.4.3, docstrings de `setup_acquisition`,
  `read_multiple_images`, `set_frame_format`).

---

## 1. Parámetros de la cámara (manual Cobra 2048)

| Parámetro | Valor | Fuente |
|---|---|---|
| Píxeles espectrales | 2048 | Tabla 1 |
| A-Scan Rate máx. | 45 000 líneas/s | Tabla 1 |
| Line time `ltm` | 22 – 65 535 µs | manual, cmd `ltm` |
| Integration time `int` | 1 – 32 767 µs, `int < ltm − 2 µs` | manual, cmd `int` |
| Interfaz | Camera Link **base** (1 conector), 2048 px | manual §2 |
| Resolución espectral | 0.04 nm/px (SRC) / 0.078 nm/px (HRC) | Tabla 1 |

### 1.1 Profundidad de bit variable con el line time

El manual fija explícitamente la **profundidad de bit en función del line rate**
(no es configurable libremente):

| Line rate (líneas/s) | Line time `ltm` (µs) | Bit depth |
|---|---|---|
| ≤ 12 000 | ≥ 83.3 µs | **12 bit** |
| ≤ 24 000 | ≥ 41.7 µs | **11 bit** |
| ≤ 45 000 | ≥ 22.2 µs | **10 bit** |

Es decir, a mayor frecuencia (line time menor), **menor bit depth**. Esto es
consecuencia del ancho de banda interno del convertidor A/D y del bus Camera
Link base. La relación es decreciente:

```
bit_depth = 12  si  line_rate <= 12 000
bit_depth = 11  si  line_rate <= 24 000
bit_depth = 10  si  line_rate <= 45 000
```

El line time mínimo (22 µs) coincide con el tope de 45 000 líneas/s y 10 bit.

---

## 2. Tamaño de frame y tasa de datos

Un frame (línea espectral) ocupa:

```
bytes_por_frame = 2048 px × (bit_depth / 8) bytes/px
```

| Bit depth | bytes/frame | Notas |
|---|---|---|
| 10 bit | 2048 × 10/8 = 2560 B | empaquetado en 10 bit (1.25 B/px) |
| 11 bit | 2048 × 11/8 = 2816 B | empaquetado (1.375 B/px) |
| 12 bit | 2048 × 12/8 = 3072 B | empaquetado (1.5 B/px) |

> Nota: el manual indica Camera Link base con "8 bits per port, interleaved
> pixels". En la práctica el frame grabber NI-IMAQ entrega frames de 10/11/12
> bit según el modo; el tamaño en memoria corresponde al empaquetado de
> Wasatch. Para estimación conservadora usamos los valores de arriba.

**Tasa de datos (sostenida)** = `line_rate × bytes_por_frame`:

| Line rate | Bit depth | Tasa datos |
|---|---|---|
| 12 000 líneas/s | 12 bit | 12 000 × 3072 = **36.9 MB/s** |
| 24 000 líneas/s | 11 bit | 24 000 × 2816 = **67.6 MB/s** |
| 45 000 líneas/s | 10 bit | 45 000 × 2560 = **115.2 MB/s** |

Estas tasas son cómodas para el bus PCIe y la RAM del host.

---

## 3. Cálculos de tiempo

### 3.1 Tiempo por línea

```
t_line = 1 / line_rate = ltm (µs)   [el line time es el periodo de línea]
```

- Mínimo: `ltm = 22 µs` → 45 454 líneas/s (tope de cámara).
- Máximo: `ltm = 65 535 µs` → 15.3 líneas/s.

### 3.2 Tiempo de adquisición para N líneas

```
T_adq(N) = N × t_line
```

Ejemplo: adquirir 10 000 líneas a 12 000 líneas/s → 0.833 s.

### 3.3 Tiempo de integración vs. line time

El manual impone `int < ltm − 2 µs`. Para OCT, `int` (tiempo de exposición del
pixel) define la integración óptica; `ltm − int` es el retorno/overhead de
línea. Con `ltm = 83.3 µs` (12 000 líneas/s), `int` máx ≈ 81.3 µs.

---

## 4. Cálculos de memoria (buffer de anillo en RAM del host)

La NI PCIe-1433 **no tiene frame buffer on-board grande**: usa DMA
scatter-gather que vuelca continuamente a la **memoria del PC** (manual
PCIe-1433, §2: *"continuous image transfers directly to contiguous or
fragmented memory buffers"*). El tamaño se fija en software con
`setup_acquisition(mode="sequence", nframes=N)` — son N ranuras circulares.

### 4.1 Memoria del ring

```
mem_ring = nframes × bytes_por_frame
```

| nframes | 12 bit (3072 B) | 10 bit (2560 B) |
|---|---|---|
| 1 000 | 3.1 MB | 2.5 MB |
| 10 000 | 30.7 MB | 25.6 MB |
| 100 000 | 307 MB | 256 MB |
| 500 000 | 1.5 GB | 1.3 GB |

### 4.2 Tiempo que aguanta el ring antes de sobreescribir

El ring es circular: si no lees, al llenarse empieza a pisar lo antiguo
(pylablib: `get_new_images_range` excluye índices sobreescritos). Holgura:

```
T_hold = mem_ring / tasa_datos = nframes / line_rate
```

| nframes | 12 000 líneas/s | 45 000 líneas/s |
|---|---|---|
| 10 000 | 0.83 s | 0.22 s |
| 100 000 | 8.3 s | 2.2 s |
| 500 000 | 41.7 s | 11.1 s |

**Conclusión:** para "dejar correr y leer después" el límite es `T_hold`.
Para duraciones largas hay que **drenar en vivo** (`read_stream`), no acumular.

---

## 5. Cuellos de botella

### 5.1 Bus / DMA (límite físico de captura)

- Manual PCIe-1433 y pylablib advierten `IMG_ERR_FIFO` si la cámara supera el
  ancho de banda del controlador (~**200 Mb/s** típico en algunos modelos).
- Nuestras tasas máximas (115 MB/s a 45 000 líneas/s) están por **debajo** de
  200 Mb/s → margen amplio en bus. Si subieras bit depth/ROI/velocidad más allá
  del tope de cámara (no posible aquí), aparecería FIFO overflow y la
  adquisición se pararía.
- La captura es **DMA continua sin gaps** entre frames; el "gap" solo aparece
  por overflow de FIFO (productor > bus).

### 5.2 Buffer / RAM (límite de retención)

- `nframes` finito → ring circular. Sobreescritura si el consumidor no lee a
  tiempo. No hay "leer todo al final" para N > nframes.
- Memoria del host finita (tabla 4.1). Un ring de 500 000 frames a 12 bit =
  1.5 GB reservados.

### 5.3 CPU / overhead Python (límite de procesado)

- A >10 kFPS el overhead de manejar 1 frame = 1 objeto Python mata el
  rendimiento. Por eso existe el modo **`"chunks"`** de pylablib
  (`set_frame_format("try_chunks")`): agrupa ~1 MB en arrays 3D, eliminando
  overhead por-frame mientras la tasa total sea manejable (< **600 Mb/s**).
- En nuestro caso (≤115 MB/s) el modo chunks da margen de sobra.

### 5.4 Disco (límite de persistencia a largo plazo)

- Destino de "tiempos largos" = NVMe. A 115 MB/s necesitas escribir
  sostenidamente ~115 MB/s (viable en NVMe, crítico en HDD). Los `.npy` sin
  comprimir ocupan igual que RAM. Recomendado: volcar el espectro OPD
  (`zoom_fft`) comprimido, no el interferograma crudo.

### 5.5 Sincronía / triggering

- Trigger externo controla la *transferencia*, no la adquisición de la cámara.
  Si triggerer y cámara se desincronizan → frames duplicados/perdidos.

---

## 6. Tabla resumen de valores usuales

| Escenario | Line rate | ltm (µs) | Bit depth | Tasa datos | T_hold (100k frames) |
|---|---|---|---|---|---|
| Alta resolución | 12 000 | 83.3 | 12 | 36.9 MB/s | 8.3 s |
| Balanceado | 24 000 | 41.7 | 11 | 67.6 MB/s | 4.2 s |
| Alta velocidad | 45 000 | 22.2 | 10 | 115.2 MB/s | 2.2 s |

Fórmulas:
```
t_line   = 1 / line_rate            [s]
bytes/frame = 2048 × bit_depth / 8  [B]
tasa_datos = line_rate × bytes/frame [B/s]
mem_ring  = nframes × bytes/frame    [B]
T_hold    = nframes / line_rate      [s]
```

---

## 7. Implicación para `WasatchAPI`

- `start_stream(nframes=...)` define el ring; usa `set_frame_format("try_chunks")`
  para alta frecuencia.
- `read_stream()` lee sin parar el stream (ring circular, sin gaps de captura).
- Para adquirir N chunks "antes de leer": requiere `nframes ≥ N + margen`.
  Si N > nframes → imposible (sobreescritura).
- El factor `100` en `acquire()` (bloque por duración) sigue sin justificación
  teórica documentada; pendiente de revisar en los manuales.

> Advertencia: los valores de tasa de datos y FIFO (~200 Mb/s) son los citados
> por NI/pylablib para "some models". Confirmar en la placa física con un test
> de 10 s (`start_stream(nframes=1000)` + esperar + `read_stream().shape`).
