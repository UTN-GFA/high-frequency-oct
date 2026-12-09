"""Ejemplo: medir con el simulador y leer con ``load_measurement()``."""

# %% [markdown]
# # Ejemplo: medir con el simulador y leer con `load_measurement()`
#
# Mide un barrido corto con el simulador en una carpeta temporal y lo abre como
# se abre una medición real. Con el equipo, la medición se hace con
# `scripts/measure.py` o desde la aplicación, y solo cambia la carpeta:
#
# ```python
# m = load_measurement(r"D:\hfoct-datos\2026-11-26_153012_barrido-espejo")
# ```

# %%
import dataclasses
import tempfile
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

from hfoct.acquisition import (
    FixedIntegration,
    FrequencyGrid,
    MeasurementConfig,
    MeasurementRunner,
    load_measurement,
)
from hfoct.processing import ProcessingConfig, Processor
from hfoct.spectrometer import SimulatedDriver, SpectrometerController

"""Ejemplo: medir con el simulador y leer con ``load_measurement()``."""

# %% [markdown]
# ## 1. Medir con el simulador
#
# El simulador mueve la OPD como `300 µm − 50 µm · sin(2π · 0,4 Hz · t)`. El
# listener «tapa el brazo» apagando las franjas mientras se capturan los
# fondos, uno por cada combinación de parámetros del barrido.


# %%
class TaparBrazo:
    """Apaga las franjas del simulador mientras se capturan los fondos."""

    def __init__(self, driver: SimulatedDriver) -> None:
        """Guardar el driver y su modelo original."""
        self.driver, self.model = driver, driver.model

    def ask(self, message: str) -> bool:
        """Apagar las franjas al tapar y restaurarlas al destapar."""
        print(message)
        tapado = message.startswith("Tapa")
        visibility = 0.0 if tapado else self.model.visibility
        self.driver.model = dataclasses.replace(self.model, visibility=visibility)
        return True


carpeta_datos = Path(tempfile.mkdtemp(prefix="hfoct-ejemplo-"))
driver = SimulatedDriver(seed=0)
config = MeasurementConfig(
    name="ejemplo",
    sweep=FrequencyGrid((100.0, 500.0, 1000.0), (16.0,)),
    integration=FixedIntegration(20),
    repetitions=2,
)
with SpectrometerController(driver) as controller:
    info = controller.connect("sim")
    processor = Processor(info.wavelength_nm, ProcessingConfig())
    summary = MeasurementRunner(
        controller, carpeta_datos, listener=TaparBrazo(driver)
    ).run(config, processor=processor)
print(summary.status, summary.folder)

"""Ejemplo: medir con el simulador y leer con ``load_measurement()``."""

# %% [markdown]
# ## 2. Abrir la medición
#
# `load_measurement()` lee el manifiesto y los atributos de cada toma; los
# arreglos se leen recién al pedirlos.

# %%
m = load_measurement(summary.folder)
print(m)
print("Estado:", m.status, "· tomas:", m.n_takes)
take = m.take(2)
print(
    {
        k: take.attrs[k]
        for k in ("frequency_hz", "line_time_us_requested", "line_time_us")
    }
)

"""Ejemplo: medir con el simulador y leer con ``load_measurement()``."""

# %% [markdown]
# ## 3. Vista `xarray` en grilla
#
# Los tiempos salen de `line_times_s` (s desde el inicio, con el `ltm`
# aplicado): no hay que armar el eje a mano.

# %%
ds = m.to_xarray(("line_times_s", "peak_opd_nm"), grid=True)
print(ds)

fig, ax = plt.subplots()
for frequency in ds.frequency_hz.values:
    point = ds.sel(
        frequency_hz=frequency, lines_per_period_requested=16.0, repetition=0
    )
    ax.plot(
        point.line_times_s * 1e3,
        point.peak_opd_nm / 1e3,
        ".",
        label=f"{frequency:g} Hz",
    )
ax.set_xlabel("t desde el inicio (ms)")
ax.set_ylabel("OPD del pico (µm)")
ax.legend()

"""Ejemplo: medir con el simulador y leer con ``load_measurement()``."""

# %% [markdown]
# ## 4. Comparar con la OPD del simulador y reprocesar
#
# Para la hora del reloj del equipo se suma `perf_counter_at_start_s`. El
# reproceso usa el fondo de cada toma.

# %%
t_reloj = take.line_times_s + m.perf_counter_at_start_s
error_nm = take.peak_opd_nm - driver.model.opd_nm(t_reloj)
print(f"Error máximo del pico: {np.abs(error_nm).max() / 1e3:.2f} µm")

picos = m.processor(2).peaks_from_lines(take.raw)
print("Mismos picos que en la medición:", np.allclose(picos.opd_nm, take.peak_opd_nm))
