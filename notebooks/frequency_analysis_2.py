# -*- coding: utf-8 -*-
"""
Created on Fri Sep 11 15:14:46 2026

@author: Usr
"""

# %% Librerías
import matplotlib.pyplot as plt
import numpy as np

from scipy.interpolate import interp1d
from scipy.signal import zoom_fft
from src.WasatchAPI import WasatchAPI


# %% Inicialización
api = WasatchAPI()
<< << << < HEAD
api.min_opd = 2.8 * 1e6
api.max_opd = 3.8 * 1e6
== == == =
api.opd_min = 1 * 1e6
api.opd_max = 3 * 1e6
>>>>>> > b1b7bf819768eb1113e83466940a7f30c88624c0

integration_time_us = 10
frequency_hz = np.array([1, 10, 100])
lines_per_period = np.array([16, 32, 64, 125, 250])

line_time_us = 1e6 / (frequency_hz.reshape(-1, 1) *
                      lines_per_period.reshape(1, -1))

npixels = 2048
nlines = 100 * 8

acquisition_time_us = line_time_us * nlines

nfreqs = len(frequency_hz)
nsweeps = len(lines_per_period)

time = np.zeros((nfreqs, nsweeps, nlines))
for i in range(nfreqs):
    for j in range(nsweeps):
        time[i, j, :] = np.arange(
            acquisition_time_us[i, j], step=line_time_us[i, j])

# %% Cargar datos
intensities = np.zeros((nfreqs, nsweeps, nlines, npixels))
for i, f in enumerate(frequency_hz):
    for j, l in enumerate(line_time_us[i, :]):
        intensities[i, j, :] = np.load(
            f"data/acq_{f}hz_{int(l)}us.npz")["frames"].reshape(-1, npixels)

# %% Calcular espectro y picos


def czt(api: WasatchAPI, signal, axis=-1) -> np.ndarray:
    """Compute the optical path difference (OPD) spectrum from irradiance.

    Resamples the interferogram onto a uniform wavenumber grid and applies
    ``scipy.signal.zoom_fft`` to extract the OPD spectrum over the analysed
    band ``[min_opd, max_opd)``.

    """
    signal_eqspaced = interp1d(
        api.wavenumber, np.flip(np.asarray(signal), axis=-1),
    )(api.wavenumber_us)

    fs = 1.0 / api.wavenumber_step
    spectrum = np.abs(
        zoom_fft(
            signal_eqspaced,
            [api.opd_min / (2 * np.pi), api.opd_max / (2 * np.pi)],
            api.opd_length,
            fs=fs,
            endpoint=False,
            axis=axis
        )
    )

    return spectrum


specters = czt(api, intensities, axis=-1)
peaks = np.argmax(specters, axis=-1)
opds = api.opd[peaks]
intensity_peaks = np.max(specters, axis=-1)

# %%
i = 2
j = 4
f = frequency_hz[i]
l = line_time_us[i, j]

Y, X = np.meshgrid(api.opd, time[i, j, :])
Z = specters[i, j]

plt.title(f"Freq={f}Hz, Gain=207, Offset=0, Int=23, Ltm={l}")
# plt.contourf(X, Y, Z, levels=, cmap='RdBu')
plt.pcolormesh(X, Y, Z)
plt.plot(time[i, j, :], opds[i, j, :], ".", c="red")
plt.colorbar(label='Intensity')
plt.xlabel('Time [us]')
plt.ylabel('OPD [nm]')
plt.show()

# %%
diff = np.diff(api.opd)

# %%
fft = np.abs(np.fft.fft(opds[i, :]))
plt.plot(fft)
