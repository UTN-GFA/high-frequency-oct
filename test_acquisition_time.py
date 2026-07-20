import numpy as np
from src.WasatchAPI import WasatchAPI

api = WasatchAPI()
api.select_camera(api.list_cameras()[0])

initial_line_time_μs = 25
num_acquisitions = 256
num_samplings = 5
num_repetitions = 3

measured_time_ms = np.zeros(
    (num_acquisitions, num_samplings, num_repetitions), dtype=float)

for i in range(1, num_samplings + 1):
    line_time_μs = initial_line_time_μs * i

    api.integration_time = line_time_μs - 3
    api.line_time = line_time_μs

    frame_time_μs = line_time_μs * 100

    index = np.arange(1, num_acquisitions + 1, dtype=int)
    set_time_μs = index * frame_time_μs

    for j in range(num_acquisitions):
        for k in range(num_repetitions):
            _, measured_time_ms[j, i - 1, k] = api.acquire(
                set_time_μs[j], save_data=False)
            print(f"measurement {(j, i - 1, k)} completed")

np.save("data/set_time_ms.npy", set_time_μs * 1e-3)
np.save("data/measured_time_ms.npy", measured_time_ms)
