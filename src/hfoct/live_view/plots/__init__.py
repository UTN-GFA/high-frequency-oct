"""Plots of the live view: the ``LivePlot`` interface and its registry.

Importing this package registers the three plots of the first deliverable in
``PLOT_TYPES``. Adding a plot is an options class in the Model
(``PLOT_OPTIONS``), a ``LivePlot`` subclass decorated with
:func:`register_plot` and, if it keeps history, a buffer in the Model.
"""

from hfoct.live_view.plots.base import (
    PLOT_TYPES,
    LivePlot,
    OptionsForm,
    options_form,
    register_plot,
)
from hfoct.live_view.plots.peak_trace import PeakTracePlot
from hfoct.live_view.plots.raw import RawSpectrumPlot
from hfoct.live_view.plots.transform import TransformPlot

__all__ = [
    "PLOT_TYPES",
    "LivePlot",
    "OptionsForm",
    "PeakTracePlot",
    "RawSpectrumPlot",
    "TransformPlot",
    "options_form",
    "register_plot",
]
