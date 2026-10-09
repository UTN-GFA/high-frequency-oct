from src.WasatchAPI import WasatchAPI

api = WasatchAPI()
api.select_camera(api.list_cameras()[0])
api.gain = 207
api.offset = 0
api.integration_time = 38

frequency_hz = 100

sweep = [16, 32, 64, 125, 250]

for lines_per_period in sweep:
    api.line_time = int(1e6 / (frequency_hz * lines_per_period))
    acquisition_time = api.line_time * 100 * 8 - 1
    api.acquire(acquisition_time,
                filename=f"acq_{frequency_hz}hz_{api.line_time}us")
api.close_camera()

# uv add spyder-kernels --trusted-host pypi.org --trusted-host files.pythonhosted.org --trusted-host pypi.python.org
