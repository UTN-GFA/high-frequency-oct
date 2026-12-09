"""Tests of the calibration: loading, validation and verified values (A8)."""

import json
import logging
from pathlib import Path

import numpy as np
import pytest

from hfoct.spectrometer import Calibration, CalibrationError, load_calibration

DEFAULT_COEFFICIENTS = (794.223, 0.0462979, -2.60004e-6, -1.48385e-11)


def write_json(path: Path, data: object) -> Path:
    """Write ``data`` as JSON and return the path."""
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def valid_dict(**changes: object) -> dict[str, object]:
    """Return a valid calibration document with some keys replaced."""
    data: dict[str, object] = {
        "format_version": 1,
        "model": "Cobra SRC",
        "coefficients_nm": list(DEFAULT_COEFFICIENTS),
        "source": "prueba",
        "date": "2026-11-27",
        "spectrometer_serial": "WP-0001",
    }
    data.update(changes)
    return data


def test_default_calibration_is_the_previous_constants(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The packaged file keeps the constants of WasatchAPI, without a source."""
    with caplog.at_level(logging.WARNING, logger="hfoct.spectrometer.calibration"):
        calibration = load_calibration()
    assert calibration.coefficients_nm == DEFAULT_COEFFICIENTS
    assert calibration.is_default
    assert "sin documentar" in calibration.source
    assert calibration.date is None
    assert calibration.spectrometer_serial is None
    assert calibration.model == "Cobra SRC"
    assert any("por defecto" in r.getMessage() for r in caplog.records)


def test_default_axis_matches_the_verified_values() -> None:
    """A8: 794.22–877.97 nm, dλ/dp from 0.0463 to 0.0355 with mean 0.0409."""
    wavelength = load_calibration().wavelength_nm(2048)
    assert wavelength.shape == (2048,)
    assert wavelength.dtype == np.float64
    assert wavelength[0] == pytest.approx(794.22, abs=0.005)
    assert wavelength[-1] == pytest.approx(877.97, abs=0.005)
    slope = np.diff(wavelength)
    assert slope[0] == pytest.approx(0.0463, abs=5e-5)
    assert slope[-1] == pytest.approx(0.0355, abs=5e-5)
    assert slope.mean() == pytest.approx(0.0409, abs=5e-5)
    assert np.all(slope > 0)


def test_load_from_file(tmp_path: Path) -> None:
    """A user file loads with its source, date and serial."""
    calibration = load_calibration(write_json(tmp_path / "c.json", valid_dict()))
    assert calibration.source == "prueba"
    assert calibration.date == "2026-11-27"
    assert calibration.spectrometer_serial == "WP-0001"
    assert not calibration.is_default


def test_round_trip(tmp_path: Path) -> None:
    """to_dict() writes what load_calibration() reads back."""
    original = Calibration((800.0, 0.04), source="x", date="2026-01-02T10:00:00")
    loaded = load_calibration(write_json(tmp_path / "c.json", original.to_dict()))
    assert loaded == original


def test_is_default_does_not_take_part_in_equality() -> None:
    """Two calibrations with the same data compare equal."""
    first = Calibration(DEFAULT_COEFFICIENTS, source="s", is_default=True)
    assert first == Calibration(DEFAULT_COEFFICIENTS, source="s")


def test_decreasing_axis_is_rejected(tmp_path: Path) -> None:
    """dλ/dp <= 0 anywhere raises CalibrationError (A8)."""
    decreasing = valid_dict(coefficients_nm=[880.0, -0.04])
    with pytest.raises(CalibrationError, match="creciente"):
        load_calibration(write_json(tmp_path / "c.json", decreasing))


def test_axis_that_turns_back_is_rejected() -> None:
    """A slope that becomes negative within the pixels is rejected too."""
    turning = Calibration((800.0, 0.04, -2e-5), source="s")
    turning.validate(1000)  # the vertex is at pixel 1000
    with pytest.raises(CalibrationError):
        turning.validate(2048)


@pytest.mark.parametrize(
    "coefficients",
    [
        [800.0, float("nan")],
        [800.0, float("inf")],
        [800.0],
        ["800", 0.04],
        [True, 0.04],
    ],
)
def test_invalid_coefficients(coefficients: list[object]) -> None:
    """Coefficients must be at least two finite numbers."""
    with pytest.raises(CalibrationError):
        Calibration(coefficients, source="s")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "changes",
    [
        {"format_version": 2},
        {"source": ""},
        {"source": 3},
        {"date": "27/11/2026"},
        {"spectrometer_serial": 123},
    ],
)
def test_invalid_fields(tmp_path: Path, changes: dict[str, object]) -> None:
    """Unsupported versions and malformed fields raise CalibrationError."""
    with pytest.raises(CalibrationError):
        load_calibration(write_json(tmp_path / "c.json", valid_dict(**changes)))


@pytest.mark.parametrize("key", ["format_version", "coefficients_nm", "source"])
def test_missing_required_key(tmp_path: Path, key: str) -> None:
    """The required keys must be present."""
    data = valid_dict()
    del data[key]
    with pytest.raises(CalibrationError, match=key):
        load_calibration(write_json(tmp_path / "c.json", data))


def test_unreadable_files(tmp_path: Path) -> None:
    """A missing file, invalid JSON or a non-object raise CalibrationError."""
    with pytest.raises(CalibrationError):
        load_calibration(tmp_path / "missing.json")
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    with pytest.raises(CalibrationError):
        load_calibration(broken)
    with pytest.raises(CalibrationError):
        load_calibration(write_json(tmp_path / "list.json", [1, 2]))


def test_error_keeps_the_cause(tmp_path: Path) -> None:
    """The original error is chained with ``from``."""
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    with pytest.raises(CalibrationError) as excinfo:
        load_calibration(broken)
    assert isinstance(excinfo.value.__cause__, json.JSONDecodeError)
