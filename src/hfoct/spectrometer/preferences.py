"""Section of the application preferences that belongs to the spectrometer."""

from dataclasses import dataclass, fields
from typing import Any

from hfoct.spectrometer.errors import InvalidSettingsError
from hfoct.spectrometer.settings import DEFAULT_SETTINGS, SensorSettings

_SETTINGS_KEYS = tuple(f.name for f in fields(SensorSettings))


def _optional_str(data: dict[str, Any], key: str, violations: list[str]) -> str | None:
    value = data.get(key)
    if value is not None and not isinstance(value, str):
        violations.append(f"{key} debe ser un texto o null (se recibió {value!r})")
        return None
    return value


@dataclass(frozen=True)
class SpectrometerPreferences:
    """What the application remembers about the spectrometer between runs.

    Attributes:
        camera_id: Last camera used, or ``None``.
        settings: Sensor settings to apply when connecting.
        calibration_path: Calibration JSON to load when connecting, or ``None``
            for the packaged default.

    """

    camera_id: str | None = None
    settings: SensorSettings = DEFAULT_SETTINGS
    calibration_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary.

        Returns:
            A dictionary that :meth:`from_dict` accepts.

        """
        return {
            "camera_id": self.camera_id,
            "settings": {key: getattr(self.settings, key) for key in _SETTINGS_KEYS},
            "calibration_path": self.calibration_path,
        }

    @classmethod
    def from_dict(cls, data: object) -> "SpectrometerPreferences":
        """Build the preferences from :meth:`to_dict` output.

        Missing keys take their default value, so a section written by an
        older version still loads.

        Args:
            data: The parsed JSON section.

        Returns:
            The preferences.

        Raises:
            InvalidSettingsError: If the section is not an object, a field has
                the wrong type, or the sensor settings are invalid. The
                application discards the section with a warning.

        """
        if not isinstance(data, dict):
            msg = (
                f"la sección del espectrómetro debe ser un objeto (se recibió {data!r})"
            )
            raise InvalidSettingsError([msg])
        violations: list[str] = []
        camera_id = _optional_str(data, "camera_id", violations)
        calibration_path = _optional_str(data, "calibration_path", violations)
        raw_settings = data.get("settings")
        settings = DEFAULT_SETTINGS
        if raw_settings is not None:
            if not isinstance(raw_settings, dict):
                violations.append(
                    f"settings debe ser un objeto (se recibió {raw_settings!r})"
                )
            else:
                missing = [key for key in _SETTINGS_KEYS if key not in raw_settings]
                if missing:
                    violations.append(
                        f"faltan parámetros del sensor: {', '.join(missing)}"
                    )
                else:
                    try:
                        settings = SensorSettings(
                            **{key: raw_settings[key] for key in _SETTINGS_KEYS}
                        )
                    except InvalidSettingsError as error:
                        violations.extend(error.violations)
        if violations:
            raise InvalidSettingsError(violations)
        return cls(
            camera_id=camera_id, settings=settings, calibration_path=calibration_path
        )
