# -*- coding: utf-8 -*-
"""
Created on Fri Sep 11 15:14:46 2026

@author: Usr
"""

#%% Librerías
import matplotlib.pyplot as plt
import numpy as np

from scipy.interpolate import interp1d
from scipy.signal import zoom_fft
from src.WasatchAPI import WasatchAPI


#%% Inicialización
api = WasatchAPI()
api.min_opd = 1.5 * 1e6
api.max_opd = 8 * 1e6

integration_time_us = 10
frequency_hz = 1000
lines_per_period = np.array([4, 10, 20, 40])

line_time_us = 1e6 / frequency_hz / lines_per_period
acquisition_time_us = line_time_us * 100 * 8

time = np.zeros((5, 800))
for i, t in enumerate(acquisition_time_us):
    time[i] = np.arange(t, step=line_time_us[i])

#%% Cargar datos
intensities = np.zeros((5, 800, 2048))
for i, l in enumerate(line_time_us):
    intensities[i,:,:] = np.load(f"data/acq_{frequency_hz}hz_{int(l)}us.npz")["frames"].reshape(-1, 2048)

#%% Calcular espectro y picos
def czt(api: WasatchAPI, signal, axis=-1) -> np.ndarray:
    """Compute the optical path difference (OPD) spectrum from irradiance.

    Resamples the interferogram onto a uniform wavenumber grid and applies
    ``scipy.signal.zoom_fft`` to extract the OPD spectrum over the analysed
    band ``[min_opd, max_opd)``.

    """
    signal_eqspaced = interp1d(
        api.wavenumber, np.flip(np.asarray(signal), axis=-1),
    )(api.wavenumber_eqspaced)

    fs = 1.0 / api.wavenumber_step
    spectrum = np.abs(
        zoom_fft(
            signal_eqspaced,
            [api.min_opd / (2 * np.pi), api.max_opd / (2 * np.pi)],
            api.length_opd,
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

#%% Gráficos
for i, f in enumerate(frequency):
    #sc = plt.scatter(time[i,:], opds[i,:], c=intensity_peaks[i,:], cmap='viridis')
    #plt.colorbar(sc, label='Intensity')
    
    Y, X = np.meshgrid(api.opd, time[i,:])
    Z = specters[i]
    
    plt.title(f"Freq. {f} Hz, Gain=208, Offset=0, Int=5, Ltm=25")
    plt.contourf(X, Y, Z, cmap='RdBu')
    plt.colorbar(label='Intensity')
    plt.xlabel('Time [us]')
    plt.ylabel('OPD [nm]')
    plt.show()

#%%
i = 3
l = line_time_us[i]

Y, X = np.meshgrid(api.opd, time[i,:])
Z = specters[i]

plt.title(f"Freq. 1000 Hz, Gain=207, Offset=0, Int=10, Ltm={l}")
#plt.contourf(X, Y, Z, levels=, cmap='RdBu')
plt.pcolormesh(X, Y, Z)
plt.plot(time[i,:], opds[i,:],".-", c="red")
plt.colorbar(label='Intensity')
plt.xlabel('Time [us]')
plt.ylabel('OPD [nm]')
plt.show()

#%%
diff = np.diff(api.opd)

#%%
fft = np.abs(np.fft.fft(opds[i,:]))
plt.plot(fft)
