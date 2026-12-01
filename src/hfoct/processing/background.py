"""Reference background spectrum, captured with the sample arm blocked (A5)."""

import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Self

import numpy as np
from numpy.typing import ArrayLike

from hfoct.processing.axis import check_real_array
from hfoct.processing.errors import ProcessingInputError
from hfoct.spectrometer import InvalidSettingsError, SensorSettings

_FIELDS = ("counts", "n_lines", "settings", "camera_id", "captured_at")


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat()


@dataclass(frozen=True, eq=False)
class BackgroundReference:
    """Background spectrum per pixel, subtracted with ``background_mode="reference"``.

    It is data, not configuration: ``ProcessingConfig`` only says whether it is
    used. ``counts`` is converted to a read-only ``float64`` copy on creation.

    Attributes:
        counts: Mean per pixel of the captured lines, in counts,
            ``(n_pixels,)`` ``float64``, finite and read-only.
        n_lines: Number of lines averaged, at least 1.
        settings: Sensor settings during the capture.
        camera_id: Spectrometer the background was captured with.
        captured_at: ISO 8601 date and time with time zone.

    """

    counts: np.ndarray
    n_lines: int
    settings: SensorSettings
    camera_id: str
    captured_at: str

    def __post_init__(self) -> None:
        """Validate the fields and freeze a ``float64`` copy of ``counts``.

        Raises:
            ProcessingInputError: If ``counts`` is not a non-empty, finite 1-D
                real array, or another field has the wrong type (E7).

        """
        counts = check_real_array(self.counts, "counts")
        if counts.ndim != 1 or counts.size == 0:
            msg = f"counts debe ser 1-D y no vacío, se recibió la forma {counts.shape}"
            raise ProcessingInputError(msg)
        counts = np.array(counts, dtype=np.float64)
        if not np.isfinite(counts).all():
            msg = "El fondo tiene valores no finitos"
            raise ProcessingInputError(msg)
        counts.flags.writeable = False
        if (
            not isinstance(self.n_lines, (int, np.integer))
            or isinstance(self.n_lines, bool)
            or self.n_lines < 1
        ):
            msg = f"n_lines debe ser un entero ≥ 1 (se recibió {self.n_lines!r})"
            raise ProcessingInputError(msg)
        if not isinstance(self.settings, SensorSettings):
            msg = f"settings debe ser SensorSettings, no {type(self.settings).__name__}"
            raise ProcessingInputError(msg)
        for name in ("camera_id", "captured_at"):
            if not isinstance(getattr(self, name), str):
                msg = f"{name} debe ser un texto"
                raise ProcessingInputError(msg)
        object.__setattr__(self, "counts", counts)
        object.__setattr__(self, "n_lines", int(self.n_lines))

    @property
    def n_pixels(self) -> int:
        """Number of pixels of the background."""
        return self.counts.size

    @classmethod
    def from_lines(
        cls,
        lines: ArrayLike,
        *,
        settings: SensorSettings,
        camera_id: str,
        captured_at: str | None = None,
        n_pixels: int | None = None,
    ) -> Self:
        """Average captured lines into a background.

        Args:
            lines: Counts ``(..., n_pixels)``; every dimension but the last is
                averaged. A 1-D array is a single line.
            settings: Sensor settings during the capture.
            camera_id: Spectrometer the lines come from.
            captured_at: ISO 8601 timestamp; ``None`` uses the current time
                with the local time zone.
            n_pixels: Expected pixels per line. ``None`` accepts any length.

        Returns:
            The background.

        Raises:
            ProcessingInputError: If the shape does not end in ``n_pixels``,
                there are no lines, or a value is not finite (E7).

        """
        array = check_real_array(lines, "lines")
        if array.ndim == 0:
            msg = "lines debe tener al menos una dimensión"
            raise ProcessingInputError(msg)
        if n_pixels is not None and array.shape[-1] != n_pixels:
            msg = f"Las líneas tienen {array.shape[-1]} píxeles y el equipo {n_pixels}"
            raise ProcessingInputError(msg)
        width = array.shape[-1]
        n_lines = array.size // width if width else 0
        if n_lines == 0:
            msg = "No hay líneas para promediar el fondo"
            raise ProcessingInputError(msg)
        rows = array.reshape(n_lines, width)
        counts = rows.mean(axis=0, dtype=np.float64)
        if not np.isfinite(counts).all():
            msg = "Las líneas del fondo tienen valores no finitos"
            raise ProcessingInputError(msg)
        return cls(
            counts=counts,
            n_lines=rows.shape[0],
            settings=settings,
            camera_id=camera_id,
            captured_at=_now_iso() if captured_at is None else captured_at,
        )

    def matches(self, settings: SensorSettings) -> bool:
        """Tell whether the background was captured with these settings.

        The background depends on integration time, gain and offset, and the
        line time changes the bit depth.

        Args:
            settings: Settings of the signal being processed.

        Returns:
            ``settings == self.settings``.

        """
        return settings == self.settings

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-ready dictionary.

        Returns:
            Scalars, ``settings`` as a dictionary and ``counts`` as a list.

        """
        return {
            "counts": self.counts.tolist(),
            "n_lines": self.n_lines,
            "settings": dataclasses.asdict(self.settings),
            "camera_id": self.camera_id,
            "captured_at": self.captured_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build a background from :meth:`to_dict` output.

        ``counts`` may be a list or an array.

        Args:
            data: Mapping with exactly the keys of :meth:`to_dict`.

        Returns:
            The background.

        Raises:
            ProcessingInputError: If keys are missing or unknown, or a value is
                invalid (including the sensor settings).

        """
        if not isinstance(data, Mapping) or set(data) != set(_FIELDS):
            keys = sorted(map(str, data)) if isinstance(data, Mapping) else data
            msg = f"El fondo debe tener las claves {list(_FIELDS)}; se recibió {keys}"
            raise ProcessingInputError(msg)
        settings = data["settings"]
        if not isinstance(settings, SensorSettings):
            if not isinstance(settings, Mapping):
                msg = "settings del fondo debe ser un diccionario"
                raise ProcessingInputError(msg)
            try:
                settings = SensorSettings(**settings)
            except (TypeError, InvalidSettingsError) as error:
                msg = f"Parámetros del sensor del fondo inválidos: {error}"
                raise ProcessingInputError(msg) from error
        return cls(
            counts=np.asarray(data["counts"]),
            n_lines=data["n_lines"],
            settings=settings,
            camera_id=data["camera_id"],
            captured_at=data["captured_at"],
        )
