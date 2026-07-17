from src.Spectrometer import Spectrometer
from src.Plotter import plot_live

api = Spectrometer(500, 1000, 2048)
plot_live(api)
