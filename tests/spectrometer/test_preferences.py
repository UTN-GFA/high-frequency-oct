"""Tests of SpectrometerPreferences: round trip, defaults and invalid sections."""

import json

import pytest

from hfoct.spectrometer import (
    DEFAULT_SETTINGS,
    InvalidSettingsError,
    SensorSettings,
    SpectrometerPreferences,
)


def test_defaults() -> None:
    """No camera, the manual settings and the default calibration."""
    preferences = SpectrometerPreferences()
    assert preferences.camera_id is None
    assert preferences.settings == DEFAULT_SETTINGS
    assert preferences.calibration_path is None


def test_round_trip_through_json() -> None:
    """to_dict() is JSON and from_dict() rebuilds the same preferences."""
    preferences = SpectrometerPreferences(
        camera_id="img0",
        settings=SensorSettings(194, 255, 90, 100),
        calibration_path="C:/calibracion.json",
    )
    data = json.loads(json.dumps(preferences.to_dict()))
    assert data["settings"] == {
        "gain": 194,
        "offset": 255,
        "integration_time_us": 90,
        "line_time_us": 100,
    }
    assert SpectrometerPreferences.from_dict(data) == preferences


def test_missing_keys_take_the_defaults() -> None:
    """A section of an older version still loads."""
    assert SpectrometerPreferences.from_dict({}) == SpectrometerPreferences()


@pytest.mark.parametrize(
    "data",
    [
        [],
        {"camera_id": 3},
        {"calibration_path": ["a"]},
        {"settings": "fast"},
        {"settings": {"gain": 1}},
        {
            "settings": {
                "gain": 0,
                "offset": 0,
                "integration_time_us": 99,
                "line_time_us": 100,
            }
        },
    ],
)
def test_invalid_sections(data: object) -> None:
    """Invalid sections raise InvalidSettingsError listing what is wrong."""
    with pytest.raises(InvalidSettingsError) as excinfo:
        SpectrometerPreferences.from_dict(data)
    assert excinfo.value.violations
    assert isinstance(excinfo.value, ValueError)
