"""load_measurement(): views, xarray, selection and recovery of cut measurements."""

import json
import shutil
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest

from hfoct.acquisition import (
    BackgroundOptions,
    ExplicitLineTimes,
    FixedDuration,
    FixedIntegration,
    FixedLines,
    FrequencyGrid,
    MeasurementFormatError,
    MeasurementRunner,
    SaveOptions,
    load_measurement,
)
from hfoct.processing import Processor
from tests.acquisition.conftest import quick_config

Make = Callable[..., MeasurementRunner]


@pytest.fixture
def grid_folder(make_runner: Make, processor: Processor) -> Path:
    """Two frequencies × two lpp × two repetitions, with peaks and backgrounds."""
    config = quick_config(
        sweep=FrequencyGrid((500.0, 1000.0), (8.0, 16.0)),
        integration=FixedIntegration(20),
        repetitions=2,
        order="interleaved",
        save=SaveOptions(),
        background=BackgroundOptions(capture=True, lines=100),
    )
    summary = make_runner().run(config, processor=processor)
    assert summary.folder is not None
    return summary.folder


def test_to_xarray_grid(grid_folder: Path) -> None:
    """grid=True gives (frequency_hz, lines_per_period_requested, repetition, …)."""
    m = load_measurement(grid_folder)
    flat = m.to_xarray()
    assert dict(flat.sizes) == {"take": 8, "line": 200, "pixel": 2048}
    assert flat["raw"].dtype == np.uint16
    assert list(flat["take_index"].values) == list(range(8))
    ds = m.to_xarray(("line_times_s", "peak_opd_nm", "raw"), grid=True)
    assert ds["peak_opd_nm"].dims == (
        "frequency_hz",
        "lines_per_period_requested",
        "repetition",
        "line",
    )
    assert ds["raw"].dims[-2:] == ("line", "pixel")
    assert list(ds["frequency_hz"].values) == [500.0, 1000.0]
    assert list(ds["lines_per_period_requested"].values) == [8.0, 16.0]
    # 1000 Hz × 16 → 62.5 µs requested, 63 µs applied.
    point = ds.sel(frequency_hz=1000.0, lines_per_period_requested=16.0, repetition=1)
    assert int(point["line_time_us"]) == 63
    i = m.select(frequency_hz=1000, lines_per_period_requested=16, repetition=1)
    assert len(i) == 1
    np.testing.assert_array_equal(point["line_times_s"], m.take(i[0]).line_times_s)
    assert "wavelength_nm" in ds.coords
    assert ds.attrs["status"] == "completed"


def test_to_xarray_spectra_and_errors(make_runner: Make, processor: Processor) -> None:
    """The opd coordinate; missing variables and different lengths are errors."""
    config = quick_config(save=SaveOptions(spectra=True))
    folder = make_runner().run(config, processor=processor).folder
    m = load_measurement(folder)
    ds = m.to_xarray(("spectra",))
    assert ds["spectra"].dims == ("take", "line", "opd")
    np.testing.assert_allclose(ds["opd_nm"].values, processor.opd_nm)
    with pytest.raises(ValueError, match="desconocidas"):
        m.to_xarray(("rate_obs_t_s",))
    folder = make_runner().run(quick_config(length=FixedDuration(0.02))).folder
    m = load_measurement(folder)
    assert [t.n_lines for t in m.takes] == [200, 100]
    with pytest.raises(ValueError, match="distinta cantidad"):
        m.to_xarray(("line_times_s",))
    assert m.to_xarray(("line_times_s",), takes=[1]).sizes["line"] == 100
    with pytest.raises(ValueError, match="no se guardó"):
        m.to_xarray(("peak_opd_nm",), takes=[0])


def test_explicit_grid_and_select(make_runner: Make) -> None:
    """An explicit list grids on the requested line time; select by attributes."""
    config = quick_config(sweep=ExplicitLineTimes((100.0, 62.5)), repetitions=2)
    m = load_measurement(make_runner().run(config).folder)
    ds = m.to_xarray(("line_times_s",), grid=True)
    assert ds["line_times_s"].dims == ("line_time_us_requested", "repetition", "line")
    assert m.select(line_time_us=63) == [2, 3]
    assert m.select(line_time_us_requested=62.5, repetition=0) == [2]
    assert m.select(frequency_hz=float("nan")) == [0, 1, 2, 3]
    with pytest.raises(KeyError):
        m.select(colour=1)
    duplicated = quick_config(sweep=ExplicitLineTimes((100.0, 100.0)))
    m = load_measurement(make_runner().run(duplicated).folder)
    with pytest.raises(ValueError, match="repetidos"):
        m.to_xarray(("line_times_s",), grid=True)


def test_processor_and_backgrounds(grid_folder: Path) -> None:
    """Each take has the background of its settings; several need a take."""
    m = load_measurement(grid_folder)
    with pytest.raises(ValueError, match="fondos"):
        m.processor()
    for i in range(m.n_takes):
        background = m.background(i)
        assert background is not None
        assert background.settings == m.take(i).settings
    # 500 Hz × 16 and 1000 Hz × 8 are both 125 µs: one shared background.
    assert len(m.meta["backgrounds"]) == 3
    assert (
        m.take(m.select(frequency_hz=500, lines_per_period_requested=16)[0]).attrs[
            "background_key"
        ]
        == m.take(m.select(frequency_hz=1000, lines_per_period_requested=8)[0]).attrs[
            "background_key"
        ]
    )
    redone = m.processor(5).peaks_from_lines(m.take(5).raw)
    np.testing.assert_allclose(redone.opd_nm, m.take(5).peak_opd_nm)


def test_partial_read(grid_folder: Path) -> None:
    """Rows can be read by parts."""
    take = load_measurement(grid_folder).take(0)
    part = take.read("raw", slice(100, 150))
    assert part is not None and part.shape == (50, 2048)
    full = take.raw
    assert full is not None
    np.testing.assert_array_equal(part, full[100:150])
    assert take.read("no-existe") is None


def test_interrupted_measurement(grid_folder: Path) -> None:
    """A manifest left as running is rebuilt from takes/*.h5, ignoring .partial."""
    manifest_path = grid_folder / "measurement.json"
    meta = json.loads(manifest_path.read_text(encoding="utf-8"))
    meta.update(status="running", takes=meta["takes"][:2], summary=None)
    manifest_path.write_text(json.dumps(meta), encoding="utf-8")
    takes = grid_folder / "takes"
    (takes / "t00007.h5").unlink()
    shutil.copy(takes / "t00006.h5", takes / "t00007.h5.partial")
    m = load_measurement(grid_folder)
    assert m.status == "interrupted"
    assert m.n_takes == 7
    assert [t.index for t in m.takes] == list(range(7))
    assert m.take(6).raw is not None


def test_format_errors(grid_folder: Path, tmp_path: Path) -> None:
    """Missing manifest, other version or missing take files."""
    with pytest.raises(MeasurementFormatError, match=r"measurement\.json"):
        load_measurement(tmp_path)
    (grid_folder / "takes" / "t00003.h5").unlink()
    with pytest.raises(MeasurementFormatError, match="Faltan"):
        load_measurement(grid_folder)
    manifest_path = grid_folder / "measurement.json"
    meta = json.loads(manifest_path.read_text(encoding="utf-8"))
    meta["format_version"] = 2
    manifest_path.write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(MeasurementFormatError, match="Formato"):
        load_measurement(grid_folder)


def test_repr_and_length_rules(make_runner: Make) -> None:
    """The summary line; FixedLines rounding keeps the requested value."""
    config = quick_config(sweep=ExplicitLineTimes((100.0,)), length=FixedLines(150))
    m = load_measurement(make_runner().run(config).folder)
    assert "n_takes=1" in repr(m)
    assert m.take(0).attrs["n_lines_requested"] == 150
    assert m.take(0).n_lines == 200
