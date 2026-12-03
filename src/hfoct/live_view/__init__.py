"""Live view: read, process and plot the newest block, continuously.

Other modules import only what is re-exported here. The Model (configuration,
plot options, frames, stats and notices) imports without Qt; the sessions,
the views and the plots are imported on first access (PEP 562), so importing
this package never loads PySide6 or pyqtgraph.
"""

from typing import TYPE_CHECKING, Any

from hfoct.live_view.buffers import PeakTraceBuffer, TraceWindow, YRangeTracker
from hfoct.live_view.config import (
    DEFAULT_PLOTS,
    MAX_COLS,
    MAX_ROWS,
    LiveViewConfig,
    PlotSlot,
)
from hfoct.live_view.draft import ProcessingDraft
from hfoct.live_view.errors import LiveViewConfigError, LiveViewError
from hfoct.live_view.frames import EdgeSummary, FrameTiming, LiveFrame, make_live_frame
from hfoct.live_view.monitor import (
    LiveMonitor,
    LiveStats,
    Notice,
    NoticeAction,
    NoticeKind,
    RateLimit,
    Severity,
    build_notices,
)
from hfoct.live_view.pacing import BackgroundCapture, CaptureProgress, Pacer
from hfoct.live_view.plot_options import (
    PLOT_OPTIONS,
    LineChoice,
    PeakTraceOptions,
    PlotOptions,
    RawOptions,
    TransformOptions,
)

if TYPE_CHECKING:
    from hfoct.live_view.editor import ProcessingEditor
    from hfoct.live_view.plots import PLOT_TYPES, LivePlot, register_plot
    from hfoct.live_view.session import LiveViewSession
    from hfoct.live_view.view import LiveView

# Qt classes, imported on first access: name -> module.
_LAZY = {
    "LiveViewSession": "hfoct.live_view.session",
    "ProcessingEditor": "hfoct.live_view.editor",
    "LiveView": "hfoct.live_view.view",
    "LivePlot": "hfoct.live_view.plots",
    "PLOT_TYPES": "hfoct.live_view.plots",
    "register_plot": "hfoct.live_view.plots",
}


def __getattr__(name: str) -> Any:  # noqa: ANN401
    """Import the Qt classes on first access.

    Raises:
        AttributeError: If ``name`` is not part of the package.

    """
    module = _LAZY.get(name)
    if module is None:
        msg = f"module {__name__!r} has no attribute {name!r}"
        raise AttributeError(msg)
    import importlib  # noqa: PLC0415

    value = getattr(importlib.import_module(module), name)
    globals()[name] = value
    return value


__all__ = [
    "DEFAULT_PLOTS",
    "MAX_COLS",
    "MAX_ROWS",
    "PLOT_OPTIONS",
    "PLOT_TYPES",
    "BackgroundCapture",
    "CaptureProgress",
    "EdgeSummary",
    "FrameTiming",
    "LineChoice",
    "LiveFrame",
    "LiveMonitor",
    "LivePlot",
    "LiveStats",
    "LiveView",
    "LiveViewConfig",
    "LiveViewConfigError",
    "LiveViewError",
    "LiveViewSession",
    "Notice",
    "NoticeAction",
    "NoticeKind",
    "Pacer",
    "PeakTraceBuffer",
    "PeakTraceOptions",
    "PlotOptions",
    "PlotSlot",
    "ProcessingDraft",
    "ProcessingEditor",
    "RateLimit",
    "RawOptions",
    "Severity",
    "TraceWindow",
    "TransformOptions",
    "YRangeTracker",
    "build_notices",
    "make_live_frame",
    "register_plot",
]
