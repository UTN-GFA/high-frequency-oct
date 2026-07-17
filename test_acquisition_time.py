import numpy as np
from src.WasatchAPI import WasatchAPI

api = WasatchAPI()
api.select_camera(api.list_cameras()[0])

measured_time_ms = np.empty((5, 3), dtype=object)

for i in range(1, 6):
    line_time_μs = 25 * i
    total_time_s = 60

    api.integration_time = line_time_μs - 3
    api.line_time = line_time_μs

    frame_time_μs = line_time_μs * 100
    npoints = int((total_time_s * 3) ** (1 / 3) /
                  (frame_time_μs * 1e-6))

    index = np.arange(npoints)
    set_time_μs = ((index * frame_time_μs) ** 2).astype(int)

    for j in range(3):
        for k in range(npoints):
            measured_time_ms[i, j] = np.zeros(npoints)
            _, measured_time_ms[i, j][k] = api.acquire(set_time_μs[k])

np.save("data/set_time_ms.npy", set_time_μs * 1e-3)
np.save("data/measured_time_ms.npy", measured_time_ms)
