from src.WasatchAPI import WasatchAPI

api = WasatchAPI()
api.select_camera(api.list_cameras()[0])
api.integration_time = 20

frequency_hz = 10000

periods_per_frame = 500

api.line_time = int(periods_per_frame / frequency_hz * 1e6)
acquisition_time = api.line_time * 100 * 8 - 1
api.acquire(acquisition_time, filename=f"acq_{frequency_hz}")
api.close_camera()
