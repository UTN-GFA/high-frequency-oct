"""Pixel to wavelength calibration, loaded from JSON (A8).

``λ(p) = Σ c_j · p^j`` with ``p = 0 … P − 1``. A calibration is valid when its
coefficients are finite and the wavelength grows with the pixel index
(``dλ/dp > 0`` on every pixel).

The default file, ``data/default_calibration.json``, keeps the constants of
the previous code, whose origin is not documented (open topic H11).
"""

import functools
import json
import logging
import math
from dataclasses import dataclass, field
from datetime import datetime
from importlib import resources
from pathlib import Path
from typing import Any

import numpy as np
from numpy.polynomial import polynomial

from hfoct.spectrometer.errors import CalibrationError
from hfoct.spectrometer.settings import N_PIXELS

logger = logging.getLogger(__name__)

FORMAT_VERSION = 1
DEFAULT_CALIBRATION_FILE = "default_calibration.json"
_REQUIRED_KEYS = ("format_version", "coefficients_nm", "source")
_OPTIONAL_KEYS = ("model", "date", "spectrometer_serial")


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _check_optional_str(name: str, value: object) -> None:
    if value is not None and not isinstance(value, str):
        msg = f"{name} debe ser un texto o null (se recibió {value!r})"
        raise CalibrationError(msg)


@dataclass(frozen=True)
class Calibration:
    """Pixel to wavelength polynomial with its provenance.

    Attributes:
        coefficients_nm: Coefficients in increasing powers of the pixel index,
            in nm.
        source: Where the coefficients come from, saved with the data.
        date: ISO 8601 date of the calibration, if known.
        spectrometer_serial: Serial number of the spectrometer it belongs to.
        model: Spectrometer model named in the file.
        is_default: Whether it was loaded from the packaged default file. It is
            not part of the JSON and does not take part in ``==``.

    """

    coefficients_nm: tuple[float, ...]
    source: str
    date: str | None = None
    spectrometer_serial: str | None = None
    model: str | None = None
    is_default: bool = field(default=False, compare=False)

    def __post_init__(self) -> None:
        """Check the field types and normalize the coefficients to floats.

        Raises:
            CalibrationError: If a field has the wrong type, a coefficient is
                not finite, or the date is not ISO 8601.

        """
        coefficients = self.coefficients_nm
        if isinstance(coefficients, str | bytes) or not hasattr(
            coefficients, "__iter__"
        ):
            msg = "coefficients_nm debe ser una lista de números"
            raise CalibrationError(msg)
        coefficients = tuple(coefficients)
        if len(coefficients) < 2 or not all(_is_number(c) for c in coefficients):  # noqa: PLR2004
            msg = (
                "coefficients_nm debe tener al menos dos números "
                f"(se recibió {list(coefficients)!r})"
            )
            raise CalibrationError(msg)
        if not all(math.isfinite(c) for c in coefficients):
            msg = f"coefficients_nm tiene valores no finitos: {list(coefficients)!r}"
            raise CalibrationError(msg)
        object.__setattr__(
            self, "coefficients_nm", tuple(float(c) for c in coefficients)
        )
        if not isinstance(self.source, str) or not self.source.strip():
            msg = "source debe ser un texto no vacío"
            raise CalibrationError(msg)
        for name in _OPTIONAL_KEYS:
            _check_optional_str(name, getattr(self, name))
        if self.date is not None:
            try:
                datetime.fromisoformat(self.date)
            except ValueError as error:
                msg = f"date debe estar en ISO 8601 (se recibió {self.date!r})"
                raise CalibrationError(msg) from error

    def wavelength_nm(self, n_pixels: int = N_PIXELS) -> np.ndarray:
        """Evaluate the polynomial on every pixel.

        Args:
            n_pixels: Number of spectral pixels (``P``).

        Returns:
            Wavelength of pixels ``0 … P − 1`` in nm, ``float64`` of shape
            ``(n_pixels,)``. It is not validated: call :meth:`validate`.

        """
        pixels = np.arange(n_pixels, dtype=np.float64)
        return polynomial.polyval(pixels, np.asarray(self.coefficients_nm))

    def validate(self, n_pixels: int = N_PIXELS) -> None:
        """Check that the axis is finite and strictly increasing (A8).

        Args:
            n_pixels: Number of spectral pixels (``P``).

        Raises:
            CalibrationError: If a wavelength is not finite or ``dλ/dp <= 0``
                on some pixel.

        """
        wavelength = self.wavelength_nm(n_pixels)
        if not np.all(np.isfinite(wavelength)):
            msg = "La calibración da longitudes de onda no finitas"
            raise CalibrationError(msg)
        pixels = np.arange(n_pixels, dtype=np.float64)
        slope = polynomial.polyval(pixels, polynomial.polyder(self.coefficients_nm))
        decreasing = np.flatnonzero(slope <= 0)
        if decreasing.size or np.any(np.diff(wavelength) <= 0):
            where = int(decreasing[0]) if decreasing.size else "?"
            msg = (
                "La calibración no es creciente: dλ/dp ≤ 0 desde el píxel "
                f"{where} de {n_pixels}"
            )
            raise CalibrationError(msg)

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON representation (``format_version`` 1).

        Returns:
            A dictionary that :meth:`from_dict` accepts.

        """
        return {
            "format_version": FORMAT_VERSION,
            "model": self.model,
            "coefficients_nm": list(self.coefficients_nm),
            "source": self.source,
            "date": self.date,
            "spectrometer_serial": self.spectrometer_serial,
        }

    @classmethod
    def from_dict(cls, data: object, *, is_default: bool = False) -> "Calibration":
        """Build a calibration from its JSON representation.

        Args:
            data: The parsed JSON object.
            is_default: Mark it as the packaged default.

        Returns:
            The calibration. Its axis is not validated: call :meth:`validate`.

        Raises:
            CalibrationError: If keys are missing, the format version is not
                supported, or a field is invalid.

        """
        if not isinstance(data, dict):
            msg = "El archivo de calibración debe contener un objeto JSON"
            raise CalibrationError(msg)
        missing = [key for key in _REQUIRED_KEYS if key not in data]
        if missing:
            msg = f"Faltan campos en la calibración: {', '.join(missing)}"
            raise CalibrationError(msg)
        if data["format_version"] != FORMAT_VERSION:
            msg = (
                f"format_version {data['format_version']!r} no soportado "
                f"(se espera {FORMAT_VERSION})"
            )
            raise CalibrationError(msg)
        unknown = set(data) - set(_REQUIRED_KEYS) - set(_OPTIONAL_KEYS)
        if unknown:
            logger.debug("Campos ignorados en la calibración: %s", sorted(unknown))
        return cls(
            coefficients_nm=data["coefficients_nm"],
            source=data["source"],
            date=data.get("date"),
            spectrometer_serial=data.get("spectrometer_serial"),
            model=data.get("model"),
            is_default=is_default,
        )


@functools.cache
def default_calibration() -> Calibration:
    """Return the packaged default calibration, without logging.

    Returns:
        The calibration of ``data/default_calibration.json``.

    """
    resource = resources.files("hfoct.spectrometer") / "data" / DEFAULT_CALIBRATION_FILE
    data = json.loads(resource.read_text(encoding="utf-8"))
    calibration = Calibration.from_dict(data, is_default=True)
    calibration.validate()
    return calibration


def load_calibration(
    path: str | Path | None = None, *, n_pixels: int = N_PIXELS
) -> Calibration:
    """Load and validate a calibration JSON.

    Args:
        path: File to read. ``None`` reads the packaged default and logs a
            warning, because its origin is not documented.
        n_pixels: Pixels on which the axis must be increasing.

    Returns:
        The validated calibration.

    Raises:
        CalibrationError: If the file cannot be read, is not valid JSON, or
            does not describe an increasing axis.

    """
    if path is None:
        calibration = default_calibration()
        calibration.validate(n_pixels)
        logger.warning(
            "Se usa la calibración por defecto, sin fuente documentada: %s",
            calibration.source,
        )
        return calibration
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        msg = f"No se pudo leer la calibración {path}: {error}"
        raise CalibrationError(msg) from error
    calibration = Calibration.from_dict(data)
    calibration.validate(n_pixels)
    logger.info("Calibración cargada de %s: %s", path, calibration.source)
    return calibration
