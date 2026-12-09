"""Peak of every line against time: a line with ``NaN`` cuts, never a scatter."""

import numpy as np
import pyqtgraph as pg

from hfoct.live_view.buffers import PeakTraceBuffer, TraceWindow
from hfoct.live_view.frames import LiveFrame
from hfoct.live_view.plot_options import PeakTraceOptions
from hfoct.live_view.plots.base import EDGE_PEN, MARK_PEN, LivePlot, register_plot
from hfoct.live_view.units import NM_PER_UM

US_TO_S = 1e-6


@register_plot
class PeakTracePlot(LivePlot):
    """OPD of the peak of each drawn line, over the last ``window_s`` seconds (A6).

    Drawn with ``connect="finite"``, peak downsampling and clipping to the
    view. The edge peaks go to a red series, or are omitted. A change of the
    processing configuration cuts the line and leaves a dashed mark.
    """

    kind = "peak_trace"
    title = "Pico de cada línea"
    options_type = PeakTraceOptions

    def __init__(self, options: PeakTraceOptions, *, antialias: bool = False) -> None:
        """Create the plot with its two series and its buffer.

        Args:
            options: Options of the plot.
            antialias: Draw the curves with antialiasing.

        """
        super().__init__(options, antialias=antialias)
        self._item.setLabel("bottom", "Tiempo (s)")
        self._item.setLabel("left", "OPD del pico (µm)")
        self._buffer = PeakTraceBuffer()
        self._main = self._curve()
        self._edges = self._curve(EDGE_PEN)
        for curve in (self._main, self._edges):
            curve.setDownsampling(auto=True, method="peak")
        self._marks: list[pg.InfiniteLine] = []
        self._apply_window()

    @property
    def buffer(self) -> PeakTraceBuffer:
        """History of the trace (Model)."""
        return self._buffer

    @property
    def curve(self) -> pg.PlotDataItem:
        """Main series."""
        return self._main

    def _options_changed(self) -> None:
        self._apply_window()

    def _apply_window(self) -> None:
        options: PeakTraceOptions = self._options  # type: ignore[assignment]
        self._item.enableAutoRange(axis="x", enable=False)
        self._item.setXRange(-options.window_s, 0.0, padding=0)
        self._edges.setVisible(options.show_edge_peaks)

    def update(self, frame: LiveFrame) -> None:
        """Append the peaks of the frame and redraw the window.

        Args:
            frame: Frame accepted by the session.

        """
        processed = frame.processed
        raw = processed.frame
        last = processed.resolved.length_opd - 1
        index = processed.peak_index
        edge = np.isfinite(processed.peak_opd_nm) & ((index == 0) | (index == last))
        self._buffer.append(
            raw.line_times_s,
            processed.peak_opd_nm,
            edge,
            line_period_s=raw.settings.line_time_us * US_TO_S,
            token=processed.resolved,
        )
        self._draw()

    def _draw(self) -> None:
        options: PeakTraceOptions = self._options  # type: ignore[assignment]
        window: TraceWindow = self._buffer.window(options.window_s)
        main = window.opd_nm / NM_PER_UM
        self._main.setData(window.t_s, main, connect="finite")
        edges = window.edge_opd_nm / NM_PER_UM
        if options.show_edge_peaks:
            self._edges.setData(window.t_s, edges, connect="finite")
            self._autoscale(main, edges)
        else:
            self._edges.setData([], [])
            self._autoscale(main)
        self._draw_marks(window.marks_s)

    def _draw_marks(self, marks_s: tuple[float, ...]) -> None:
        while len(self._marks) < len(marks_s):
            line = pg.InfiniteLine(angle=90, pen=MARK_PEN, movable=False)
            self._item.addItem(line)
            self._marks.append(line)
        for i, line in enumerate(self._marks):
            if i < len(marks_s):
                line.setPos(marks_s[i])
                line.setVisible(True)
            else:
                line.setVisible(False)

    def clear(self) -> None:
        """Empty the trace and its history."""
        self._buffer.clear()
        self._main.setData([], [])
        self._edges.setData([], [])
        self._draw_marks(())
        self._yrange.reset()
