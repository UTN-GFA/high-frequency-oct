import numpy as np
from scripts.WasatchAPI import WasatchAPI
api = WasatchAPI()
api.select_camera(api.list_cameras()[0])

n = 1000

index = np.arange(n)
set_time_s = (index * 0.01) ** 2
set_time_us = 1 + (set_time_s * 1000).astype(int)
measured_time_s = np.zeros(n)

for i in range(n):
    _, measured_time_s[i] = api.acquire(set_time_us[i])

np.save("data/set_time_s.npy", set_time_s)
np.save("data/measured_time_s.npy", measured_time_s)
