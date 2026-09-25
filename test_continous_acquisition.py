from src.WasatchAPI import WasatchAPI

api = WasatchAPI()
api.select_camera(api.list_cameras()[0])
api.gain = 208
api.offset = 0
api.integration_time = 10

frequency_hz = 10000

lines_per_period = 4

api.line_time = int(1e6 / frequency_hz / lines_per_period)
acquisition_time = api.line_time * 100 * 8 - 1
api.acquire(acquisition_time, filename=f"acq_{frequency_hz}")
api.close_camera()

# uv add jupyterlab --trusted-host pypi.org --trusted-host files.pythonhosted.org --trusted-host pypi.python.org
