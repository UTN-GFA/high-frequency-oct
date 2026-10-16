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

api.min_opd = 1.95 * 1e6
api.max_opd = 2.00 * 1e6
api.axial_resolution = .01 * 1e3

integration_time_us = 10
frequency_hz = np.array([1, 10, 100, 500, 1000])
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

# % Cargar datos
intensities = np.zeros((nfreqs, nsweeps, nlines, npixels))
for i, f in enumerate(frequency_hz):
    for j, l in enumerate(line_time_us[i, :]):
        intensities[i, j, :] = np.load(
            f"data/acq_{f}hz_{max(int(l), 25)}us.npz")["frames"].reshape(-1, npixels)

# % Calcular espectro y picos
specters = api.zoom_fft(intensities, axis=-1)
peaks = np.argmax(specters, axis=-1)
opds = api.opd[peaks]
intensity_peaks = np.max(specters, axis=-1)

# %
i = 3
j = 1
f = frequency_hz[i]
l = max(line_time_us[i, j], 25)

Y, X = np.meshgrid(api.opd, time[i, j, :])
Z = specters[i, j]

plt.clf()
plt.title(f"Freq={f}Hz, Gain=208, Offset=0, Int=40, Ltm={max(l, 25)}, fs={1e6/l}Hz")
# plt.contourf(X, Y, Z, levels=, cmap='RdBu')
plt.pcolormesh(X, Y, Z)
plt.plot(time[i, j, :], opds[i, j, :], ".", c="red")
#plt.ylim(1.9e6, 2.1e6)
plt.colorbar(label='Intensity')
plt.xlabel('Time [us]')
plt.ylabel('OPD [nm]')
plt.show()

# %%
np.diff(api.opd)

# %%
fft = np.abs(np.fft.fft(opds[i, :]))
plt.plot(fft)
