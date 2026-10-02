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
api.min_opd = 2 * 1e6
api.max_opd = 4 * 1e6

integration_time = 20
lines_per_period = 4

frequency = np.array([1., 10., 100., 1000., 10000.])

line_time = 1e6 / frequency / lines_per_period
acquisition_time = line_time * 100 * 8

time = np.zeros((5, 800))
for i, t in enumerate(acquisition_time):
    time[i] = np.arange(t, step=line_time[i])

#%% Cargar datos
intensities = np.zeros((5, 800, 2048))
for i, f in enumerate(frequency):
    intensities[i,:,:] = np.load(f"data/acq_{int(f)}.npz")["frames"].reshape(-1, 2048)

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
i = -2
f = frequency[i]

Y, X = np.meshgrid(api.opd, time[i,:])
Z = specters[i]

plt.title(f"Freq. {f} Hz, Gain=207, Offset=0, Int=10, Ltm=25")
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
