"""Tests of BackgroundReference: averaging, E7, matches and serialization."""

import dataclasses
import json
from datetime import datetime

import numpy as np
import pytest

from hfoct.processing import BackgroundReference, ProcessingInputError
from hfoct.spectrometer import DEFAULT_SETTINGS, SensorSettings

OTHER_SETTINGS = dataclasses.replace(DEFAULT_SETTINGS, integration_time_us=50)


def test_from_lines_averages_every_leading_dimension() -> None:
    """from_lines averages every dimension but the last."""
    rng = np.random.default_rng(1)
    lines = rng.integers(0, 4096, size=(3, 4, 16), dtype=np.uint16)
    background = BackgroundReference.from_lines(
        lines, settings=DEFAULT_SETTINGS, camera_id="sim", n_pixels=16
    )
    np.testing.assert_allclose(background.counts, lines.reshape(-1, 16).mean(axis=0))
    assert background.counts.dtype == np.float64
    assert background.n_lines == 12
    assert background.n_pixels == 16
    assert background.camera_id == "sim"
    assert background.settings == DEFAULT_SETTINGS
    with pytest.raises(ValueError, match="read-only"):
        background.counts[0] = 0.0


def test_from_lines_single_line_and_timestamp() -> None:
    """A 1-D line is one line; captured_at defaults to an aware now."""
    background = BackgroundReference.from_lines(
        [1.0, 2.0, 3.0], settings=DEFAULT_SETTINGS, camera_id="img0"
    )
    assert background.n_lines == 1
    captured = datetime.fromisoformat(background.captured_at)
    assert captured.tzinfo is not None
    fixed = BackgroundReference.from_lines(
        [[1.0, 2.0]],
        settings=DEFAULT_SETTINGS,
        camera_id="img0",
        captured_at="2026-12-01T10:00:00-03:00",
    )
    assert fixed.captured_at == "2026-12-01T10:00:00-03:00"


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(np.zeros((10, 15)), id="wrong-pixels"),
        pytest.param(np.zeros((0, 16)), id="no-lines"),
        pytest.param(np.zeros((2, 0, 16)), id="no-lines-3d"),
        pytest.param(np.zeros((10, 0)), id="no-pixels"),
        pytest.param(np.float64(3.0), id="scalar"),
        pytest.param(np.full((2, 16), np.nan), id="nan"),
        pytest.param(np.full((2, 16), np.inf), id="inf"),
        pytest.param(np.zeros((2, 16), dtype=complex), id="complex"),
        pytest.param(np.array([["a"] * 16]), id="text"),
    ],
)
def test_e7_invalid_lines(lines: np.ndarray) -> None:
    """E7: wrong shape, no lines or non-finite values raise."""
    with pytest.raises(ProcessingInputError):
        BackgroundReference.from_lines(
            lines, settings=DEFAULT_SETTINGS, camera_id="sim", n_pixels=16
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"counts": np.zeros((2, 3))},
        {"counts": np.zeros(0)},
        {"counts": np.array([1.0, np.nan])},
        {"n_lines": 0},
        {"n_lines": 1.5},
        {"settings": {"gain": 1}},
        {"camera_id": 3},
        {"captured_at": None},
    ],
)
def test_constructor_validates(changes: dict) -> None:
    """The constructor rejects invalid fields."""
    fields = {
        "counts": np.ones(4),
        "n_lines": 1,
        "settings": DEFAULT_SETTINGS,
        "camera_id": "sim",
        "captured_at": "2026-12-01T10:00:00+00:00",
    }
    with pytest.raises(ProcessingInputError):
        BackgroundReference(**(fields | changes))


def test_matches() -> None:
    """matches() compares the sensor settings by value."""
    background = BackgroundReference.from_lines(
        np.ones((2, 4)), settings=DEFAULT_SETTINGS, camera_id="sim"
    )
    assert background.matches(SensorSettings(**dataclasses.asdict(DEFAULT_SETTINGS)))
    assert not background.matches(OTHER_SETTINGS)


def test_round_trip_through_json() -> None:
    """to_dict/from_dict survive JSON, and counts may be an array."""
    rng = np.random.default_rng(2)
    background = BackgroundReference.from_lines(
        rng.normal(600, 5, size=(50, 32)),
        settings=OTHER_SETTINGS,
        camera_id="img0",
        captured_at="2026-12-01T10:00:00-03:00",
    )
    data = json.loads(json.dumps(background.to_dict()))
    restored = BackgroundReference.from_dict(data)
    np.testing.assert_array_equal(restored.counts, background.counts)
    assert restored.n_lines == 50
    assert restored.settings == OTHER_SETTINGS
    assert restored.camera_id == "img0"
    assert restored.captured_at == background.captured_at
    # counts may also come as a native array (HDF5).
    data["counts"] = background.counts
    assert BackgroundReference.from_dict(data).n_pixels == 32


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.pop("camera_id"),
        lambda d: d.update(extra=1),
        lambda d: d.update(settings={"gain": 1}),
        lambda d: d.update(settings={**d["settings"], "gain": 999}),
        lambda d: d.update(settings="x"),
        lambda d: d.update(counts=[1.0, None]),
    ],
)
def test_from_dict_errors(mutate: object) -> None:
    """from_dict rejects missing or unknown keys and invalid values."""
    data = BackgroundReference.from_lines(
        np.ones((2, 4)), settings=DEFAULT_SETTINGS, camera_id="sim"
    ).to_dict()
    mutate(data)  # type: ignore[operator]
    with pytest.raises(ProcessingInputError):
        BackgroundReference.from_dict(data)


def test_from_dict_not_a_mapping() -> None:
    """from_dict rejects anything but a mapping."""
    with pytest.raises(ProcessingInputError):
        BackgroundReference.from_dict([1, 2])  # type: ignore[arg-type]
