"""Tests of LiveViewConfig, PlotSlot and the plot options (Model, without Qt)."""

import json
import logging
import subprocess
import sys

import pytest

from hfoct.live_view import (
    DEFAULT_PLOTS,
    PLOT_OPTIONS,
    LineChoice,
    LiveViewConfig,
    LiveViewConfigError,
    PeakTraceOptions,
    PlotSlot,
    RawOptions,
    TransformOptions,
)


def test_defaults() -> None:
    """20 Hz, the three plots in one column, no antialiasing, 10 blocks."""
    config = LiveViewConfig()
    assert config.refresh_rate_hz == 20.0
    assert config.plots == DEFAULT_PLOTS
    assert [slot.kind for slot in config.visible_plots()] == [
        "raw",
        "transform",
        "peak_trace",
    ]
    assert not config.antialias
    assert not config.start_on_connect
    assert config.capture_blocks == 10


def test_round_trip_through_json() -> None:
    """to_dict() → JSON → from_dict() gives an equal configuration."""
    config = LiveViewConfig(
        refresh_rate_hz=7.5,
        plots=(
            PlotSlot(
                "t",
                "transform",
                row=0,
                options=TransformOptions(line=LineChoice.MEAN),
            ),
            PlotSlot("p", "peak_trace", row=1, options=PeakTraceOptions(window_s=12.0)),
            PlotSlot("r", "raw", visible=False),
        ),
        antialias=True,
        start_on_connect=True,
        capture_blocks=25,
    )
    data = json.loads(json.dumps(config.to_dict()))
    assert data["format_version"] == 1
    assert LiveViewConfig.from_dict(data) == config


def test_missing_keys_take_defaults() -> None:
    """An empty dictionary is the default configuration."""
    assert LiveViewConfig.from_dict({}) == LiveViewConfig()


def test_unknown_kind_is_skipped(caplog: pytest.LogCaptureFixture) -> None:
    """A slot of a plot removed from the code is skipped with a warning."""
    data = LiveViewConfig().to_dict()
    data["plots"].append({"slot_id": "w", "kind": "waterfall", "row": 3})
    with caplog.at_level(logging.WARNING):
        config = LiveViewConfig.from_dict(data)
    assert [slot.slot_id for slot in config.plots] == [s.slot_id for s in DEFAULT_PLOTS]
    assert "waterfall" in caplog.text


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"refresh_rate_hz": 0.05}, "refresh_rate_hz"),
        ({"refresh_rate_hz": 61}, "refresh_rate_hz"),
        ({"refresh_rate_hz": "20"}, "refresh_rate_hz"),
        ({"refresh_rate_hz": float("nan")}, "refresh_rate_hz"),
        ({"capture_blocks": 0}, "capture_blocks"),
        ({"capture_blocks": 101}, "capture_blocks"),
        ({"capture_blocks": 2.5}, "capture_blocks"),
        ({"antialias": 1}, "antialias"),
        ({"format_version": 2}, "format_version"),
        ({"colour": "red"}, "colour"),
        ({"plots": "raw"}, "plots"),
    ],
)
def test_invalid_config(change: dict, field: str) -> None:
    """Invalid values raise LiveViewConfigError with the field."""
    data = LiveViewConfig().to_dict() | change
    with pytest.raises(LiveViewConfigError) as error:
        LiveViewConfig.from_dict(data)
    assert error.value.field == field


def test_invalid_mapping() -> None:
    """from_dict() of something else than a mapping raises."""
    with pytest.raises(LiveViewConfigError):
        LiveViewConfig.from_dict([1, 2])  # type: ignore[arg-type]


def test_duplicate_ids_and_overlap() -> None:
    """slot_id must be unique, and visible slots cannot overlap."""
    with pytest.raises(LiveViewConfigError, match="slot_id"):
        LiveViewConfig(plots=(PlotSlot("a", "raw"), PlotSlot("a", "raw", row=1)))
    with pytest.raises(LiveViewConfigError, match="superpone"):
        LiveViewConfig(plots=(PlotSlot("a", "raw"), PlotSlot("b", "transform")))
    # Hidden slots do not take cells.
    LiveViewConfig(plots=(PlotSlot("a", "raw"), PlotSlot("b", "raw", visible=False)))


@pytest.mark.parametrize(
    "kwargs",
    [
        {"kind": "waterfall"},
        {"row": 4},
        {"col": 3},
        {"row": 3, "row_span": 2},
        {"slot_id": ""},
        {"visible": "yes"},
        {"options": TransformOptions()},
    ],
)
def test_invalid_slot(kwargs: dict) -> None:
    """Kind, grid position, spans and options are checked."""
    values = {"slot_id": "a", "kind": "raw"} | kwargs
    with pytest.raises(LiveViewConfigError):
        PlotSlot(**values)


def test_slot_gets_default_options() -> None:
    """A slot without options gets the defaults of its kind."""
    assert PlotSlot("a", "peak_trace").options == PeakTraceOptions()


def test_with_plot_options() -> None:
    """with_plot_options() changes one slot and checks the kind."""
    config = LiveViewConfig()
    new = config.with_plot_options("raw-1", RawOptions(line=LineChoice.MEAN))
    assert new.slot("raw-1").options.line is LineChoice.MEAN
    with pytest.raises(LiveViewConfigError):
        config.with_plot_options("raw-1", PeakTraceOptions())
    with pytest.raises(LiveViewConfigError):
        config.with_plot_options("nope", RawOptions())


@pytest.mark.parametrize("kind", sorted(PLOT_OPTIONS))
def test_options_round_trip(kind: str) -> None:
    """Every registered options type goes to a dict and back."""
    options = PLOT_OPTIONS[kind]()
    assert type(options).from_dict(options.to_dict()) == options


@pytest.mark.parametrize(
    "data",
    [
        {"window_s": 0.1},
        {"window_s": 61},
        {"window_s": "5"},
        {"show_edge_peaks": 1},
        {"autoscale_y": None},
        {"zoom": 2},
    ],
)
def test_invalid_trace_options(data: dict) -> None:
    """Ranges and types of the options come from the field metadata."""
    with pytest.raises(LiveViewConfigError):
        PeakTraceOptions.from_dict(data)


def test_line_choice_from_value() -> None:
    """Enum fields accept their value, as stored in JSON."""
    assert RawOptions.from_dict({"line": "mean"}).line is LineChoice.MEAN
    with pytest.raises(LiveViewConfigError):
        RawOptions.from_dict({"line": "first"})
    assert LineChoice.LAST.label == "Última línea"


def test_model_does_not_import_qt() -> None:
    """Importing hfoct.live_view and using the Model leaves PySide6 unloaded."""
    code = (
        "import sys, hfoct.live_view as lv;"
        "lv.LiveViewConfig.from_dict(lv.LiveViewConfig().to_dict());"
        "print('PySide6' in sys.modules, 'pyqtgraph' in sys.modules)"
    )
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.split() == ["False", "False"]
