from scripts.Spectrometer import Spectrometer
from scripts.Plotter import plot_live

api = Spectrometer(500, 1000, 2048)
plot_live(api)
