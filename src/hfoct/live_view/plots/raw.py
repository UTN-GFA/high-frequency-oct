"""Raw signal against wavelength."""

import numpy as np

from hfoct.live_view.frames import LiveFrame
from hfoct.live_view.plot_options import LineChoice, RawOptions
from hfoct.live_view.plots.base import LivePlot, register_plot


@register_plot
class RawSpectrumPlot(LivePlot):
    """Counts of the last line, or the mean of the frame, against λ (A7)."""

    kind = "raw"
    title = "Señal cruda"
    options_type = RawOptions

    def __init__(self, options: RawOptions, *, antialias: bool = False) -> None:
        """Create the plot with its curve and axes.

        Args:
            options: Options of the plot.
            antialias: Draw the curve with antialiasing.

        """
        super().__init__(options, antialias=antialias)
        self._item.setLabel("bottom", "λ (nm)")
        self._item.setLabel("left", "Cuentas")
        self._curve_item = self._curve()
        self._x_range: tuple[float, float] | None = None

    def update(self, frame: LiveFrame) -> None:
        """Draw the chosen line against λ.

        Args:
            frame: Frame accepted by the session.

        """
        options: RawOptions = self._options  # type: ignore[assignment]
        lines = frame.frame.lines
        if options.line is LineChoice.MEAN or not lines.shape[0]:
            y = frame.mean_counts
        else:
            y = lines[-1]
        x = frame.wavelength_nm
        self._curve_item.setData(x, y)
        if x.size and self._x_range != (x[0], x[-1]):
            self._x_range = (float(x[0]), float(x[-1]))
            self._item.setXRange(*self._x_range, padding=0)
        self._autoscale(np.asarray(y, dtype=np.float64))

    def clear(self) -> None:
        """Remove the curve data."""
        self._curve_item.setData([], [])
        self._yrange.reset()
