
import matplotlib.pyplot as plt
import numpy as np
from src.WasatchAPI import WasatchAPI

api = WasatchAPI()
api.select_camera(api.list_cameras()[0])
# api.min_opd = 0.5 * 1e6
# api.max_opd = 0.9 * 1e6
api.integration_time = 1

initial_line_time = 25

factor = 1  # 1, 4, 40, 400, 4000, 40000
frequency = 40000 / factor

api.line_time = initial_line_time * factor
acquisition_time = api.line_time * 100 * 8 - 1
api.acquire(acquisition_time, filename=f"acq_{frequency}")

# frames, measured_time_ms = api.acquire(10000-1, save_data=True)
# spectrum = api.zoom_fft(frames[0, 0, :])

# plt.plot(api.wavenumber, frames[0, 0, :])
# plt.show()
# plt.plot(api.opd, spectrum)
# plt.show()
