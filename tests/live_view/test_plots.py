"""Contract tests for every registered LivePlot in PLOT_TYPES."""

import gc
import weakref
from dataclasses import replace

import numpy as np
import pytest
from pytestqt.qtbot import QtBot

from hfoct.live_view import (
    PLOT_OPTIONS,
    PLOT_TYPES,
    EdgeSummary,
    FrameTiming,
    LineChoice,
    LiveFrame,
    PeakTraceOptions,
    RawOptions,
    TransformOptions,
)
from hfoct.live_view.plots import (
    LivePlot,
    PeakTracePlot,
    RawSpectrumPlot,
    TransformPlot,
    options_form,
)
from hfoct.processing import ProcessingConfig, Processor
from tests.live_view.conftest import make_frame, make_live


def _edge_and_nan_frame(processor: Processor, *, edge_index: int) -> LiveFrame:
    frame = make_frame(n_lines=10)
    processed = processor.process(frame)
    n_lines = frame.n_lines
    opd_nm = processed.opd_nm
    spectra = np.ones((n_lines, processed.resolved.length_opd), dtype=np.float64)
    peak_index = np.full(n_lines, edge_index, dtype=np.int32)
    peak_opd = np.full(n_lines, float(opd_nm[edge_index]), dtype=np.float64)
    # Mix a NaN peak on the first line.
    peak_opd[0] = np.nan
    modified = replace(
        processed,
        spectra=spectra,
        peak_index=peak_index,
        peak_opd_nm=peak_opd,
    )
    return LiveFrame(
        processed=modified,
        wavelength_nm=processor.axis.wavelength_nm,
        mean_counts=np.ones(frame.n_pixels, dtype=np.float64),
        mean_spectrum=np.ones(processed.resolved.length_opd, dtype=np.float64),
        mean_peak_index=edge_index,
        edges=EdgeSummary(
            lower=n_lines - 1 if edge_index == 0 else 0,
            upper=n_lines - 1 if edge_index > 0 else 0,
            valid=n_lines - 1,
        ),
        skipped_lines=0,
        timing=FrameTiming(1.0, 1.0, 1.001, 1.002),
    )


@pytest.mark.parametrize("kind", sorted(PLOT_TYPES))
def test_plot_contract(
    qtbot: QtBot, processor: Processor, kind: str
) -> None:
    """Every registered plot satisfies the LivePlot contract."""
    plot_cls: type[LivePlot] = PLOT_TYPES[kind]
    options_cls = plot_cls.options_type
    assert PLOT_OPTIONS[kind] is options_cls
    options = options_cls()
    assert options_cls.from_dict(options.to_dict()) == options

    form = options_form(options)
    qtbot.addWidget(form)
    assert form.options() == options

    plot = plot_cls(options)
    plot.on_resolved(None)
    plot.on_resolved(processor.resolved)

    # 0-line frame, NaN peak, lower-edge peak, upper-edge peak, normal frame.
    empty = make_live(processor, make_frame(n_lines=0))
    plot.update(empty)
    plot.update(_edge_and_nan_frame(processor, edge_index=0))
    plot.update(
        _edge_and_nan_frame(processor, edge_index=processor.resolved.length_opd - 1)
    )

    frame = make_live(processor, make_frame(t0_s=200.0))
    ref = weakref.ref(frame)
    plot.update(frame)
    del frame
    gc.collect()
    assert ref() is None

    plot.set_paused("Pausada")
    assert plot.item.opacity() < 1.0
    plot.set_paused(None)
    assert plot.item.opacity() == 1.0

    plot.clear()


def test_raw_and_transform_options(
    qtbot: QtBot, processor: Processor, wavelength_nm: np.ndarray
) -> None:
    """Raw and Transform support MEAN/LAST, band marks and DC floor line."""
    raw_plot = RawSpectrumPlot(RawOptions(line=LineChoice.MEAN))
    raw_plot.update(make_live(processor))
    raw_plot.set_options(RawOptions(line=LineChoice.LAST))
    raw_plot.update(make_live(processor))

    # Below DC floor -> DC floor line visible when show_band_marks=True.
    dc_proc = Processor(
        wavelength_nm, ProcessingConfig(min_opd_nm=1000.0, length_opd=256)
    )
    tr_plot = TransformPlot(
        TransformOptions(line=LineChoice.MEAN, show_band_marks=True)
    )
    tr_plot.on_resolved(dc_proc.resolved)
    tr_plot.update(_edge_and_nan_frame(dc_proc, edge_index=0))
    assert tr_plot.marker_on_edge
    assert tr_plot._dc_line.isVisible()  # noqa: SLF001

    tr_plot.set_options(TransformOptions(show_band_marks=False))
    assert not tr_plot._dc_line.isVisible()  # noqa: SLF001


def test_peak_trace_downsampling_keeps_nan_cuts(
    qtbot: QtBot, processor: Processor, wavelength_nm: np.ndarray
) -> None:
    """PeakTracePlot draws lines with peak downsampling and NaN cuts across gaps."""
    plot = PeakTracePlot(PeakTraceOptions(window_s=10.0, show_edge_peaks=True))
    assert plot.curve.opts["downsampleMethod"] == "peak"
    assert plot.curve.opts["autoDownsample"]

    f1 = make_live(processor, make_frame(t0_s=100.0))
    # Gap of 2 seconds -> NaN cut.
    f2 = make_live(processor, make_frame(t0_s=102.0))
    # Different resolved -> NaN cut and mark.
    other_proc = Processor(wavelength_nm, ProcessingConfig(length_opd=128))
    f3 = make_live(other_proc, make_frame(t0_s=102.05))

    plot.update(f1)
    plot.update(f2)
    plot.update(f3)

    x_data, y_data = plot.curve.getData()
    assert x_data is not None and y_data is not None
    assert np.isnan(y_data).sum() >= 2
    assert plot.curve.opts["connect"] == "finite"
