"""Transform against OPD, with the peak marker and the band marks."""

import numpy as np
import pyqtgraph as pg

from hfoct.live_view.frames import LiveFrame
from hfoct.live_view.plot_options import LineChoice, TransformOptions
from hfoct.live_view.plots.base import (
    EDGE_BRUSH,
    MARK_PEN,
    PEAK_BRUSH,
    LivePlot,
    register_plot,
)
from hfoct.live_view.units import NM_PER_UM
from hfoct.processing import ResolvedConfig


@register_plot
class TransformPlot(LivePlot):
    """``spectra[-1]`` or ``mean_spectrum`` against ``opd_nm`` in µm (A7).

    The marker sits on the peak of the same curve; it turns red when the peak
    is on the edge of the band. Always uses the ``opd_nm`` of the frame.
    """

    kind = "transform"
    title = "Transformada (OPD)"
    options_type = TransformOptions

    def __init__(self, options: TransformOptions, *, antialias: bool = False) -> None:
        """Create the plot with its curve, marker and DC floor line.

        Args:
            options: Options of the plot.
            antialias: Draw the curve with antialiasing.

        """
        super().__init__(options, antialias=antialias)
        self._item.setLabel("bottom", "OPD (µm)")
        self._item.setLabel("left", "Amplitud (cuentas)")
        self._curve_item = self._curve()
        self._marker = pg.ScatterPlotItem(size=9, pen=None, brush=PEAK_BRUSH)
        self._item.addItem(self._marker)
        self._dc_line = pg.InfiniteLine(angle=90, pen=MARK_PEN, movable=False)
        self._dc_line.setVisible(False)
        self._item.addItem(self._dc_line)
        self._marker_on_edge = False
        self._resolved: ResolvedConfig | None = None
        self._x_range: tuple[float, float] | None = None

    @property
    def marker_on_edge(self) -> bool:
        """Whether the marker shows a peak on the edge (warning colour)."""
        return self._marker_on_edge

    def on_resolved(self, resolved: ResolvedConfig | None) -> None:
        """Fix the x range to the band and place the DC floor line.

        Args:
            resolved: Configuration in force.

        """
        self._resolved = resolved
        self._x_range = None
        self._apply_band()

    def _options_changed(self) -> None:
        self._x_range = None
        self._apply_band()

    def _apply_band(self) -> None:
        resolved = self._resolved
        options: TransformOptions = self._options  # type: ignore[assignment]
        marks = options.show_band_marks and resolved is not None
        self._item.enableAutoRange(axis="x", enable=not marks)
        if not marks or resolved is None:
            self._dc_line.setVisible(False)
            return
        x_range = (resolved.min_opd_nm / NM_PER_UM, resolved.max_opd_nm / NM_PER_UM)
        if x_range != self._x_range:
            self._x_range = x_range
            self._item.setXRange(*x_range, padding=0)
        includes_dc = resolved.min_opd_nm < resolved.dc_floor_nm
        self._dc_line.setPos(resolved.dc_floor_nm / NM_PER_UM)
        self._dc_line.setVisible(includes_dc)

    def update(self, frame: LiveFrame) -> None:
        """Draw the chosen line and its peak.

        Args:
            frame: Frame accepted by the session.

        """
        options: TransformOptions = self._options  # type: ignore[assignment]
        processed = frame.processed
        x = processed.opd_nm / NM_PER_UM
        if options.line is LineChoice.MEAN or not processed.spectra.shape[0]:
            y = frame.mean_spectrum
            index = frame.mean_peak_index
        else:
            y = processed.spectra[-1]
            finite = np.isfinite(processed.peak_opd_nm[-1])
            index = int(processed.peak_index[-1]) if finite else -1
        self._curve_item.setData(x, y)
        if 0 <= index < y.size and np.isfinite(y[index]):
            edge = index in {0, y.size - 1}
            self._marker_on_edge = edge
            self._marker.setData(
                [x[index]], [y[index]], brush=EDGE_BRUSH if edge else PEAK_BRUSH
            )
        else:
            self._marker_on_edge = False
            self._marker.setData([], [])
        if self._resolved is not frame.resolved:
            self.on_resolved(frame.resolved)
        self._autoscale(np.asarray(y, dtype=np.float64))

    def clear(self) -> None:
        """Remove the curve and the marker."""
        self._curve_item.setData([], [])
        self._marker.setData([], [])
        self._marker_on_edge = False
        self._yrange.reset()
