from src.WasatchAPI import WasatchAPI

api = WasatchAPI()
api.select_camera(api.list_cameras()[0])
api.gain = 194
api.offset = 255
api.integration_time = 1

frequency_hz = 2000

sweep = [16]

for lines_per_period in sweep:
    api.line_time = int(1e6 / (frequency_hz * lines_per_period))
    acquisition_time = api.line_time * 100 * 4 - 1
    api.acquire(acquisition_time,
                filename=f"acq_{frequency_hz}hz_{api.line_time}us")
api.close_camera()

# uv add spyder-kernels --trusted-host pypi.org --trusted-host files.pythonhosted.org --trusted-host pypi.python.org
