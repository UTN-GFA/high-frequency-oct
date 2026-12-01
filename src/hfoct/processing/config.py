"""User configuration of the transform and its resolution against an axis.

``ProcessingConfig`` holds the user's intent, with ``None`` meaning
"automatic". ``ProcessingConfig.resolve(axis)`` fills the ``None`` values,
checks the band against the axis and computes the derived values that the view
shows and the acquisition saves (``ResolvedConfig``).
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass, fields
from typing import Any, Self

import numpy as np

from hfoct.processing.axis import SpectralAxis
from hfoct.processing.errors import ProcessingConfigError

MAX_LENGTH_OPD = 32_768
"""Largest ``length_opd``; bounds the transient memory of the CZT (C3)."""
MIN_LENGTH_OPD = 2
BACKGROUND_MODES: tuple[str, ...] = ("none", "reference", "frame_mean")
"""Accepted values of ``ProcessingConfig.background_mode``."""

# Gaussian source of FWHM Δλ at λ0: FWHM of the PSF in OPD = (4·ln2/π)·λ0²/Δλ.
_GAUSSIAN_FWHM_FACTOR = 4.0 * math.log(2.0) / math.pi
# Tolerance when rounding (max − min)/step up, so an exact quotient that comes
# out as 18000.000000000004 still gives 18 000 bins.
_CEIL_RTOL = 1e-9


def _is_real_number(value: object) -> bool:
    return isinstance(value, (int, float, np.integer, np.floating)) and not isinstance(
        value, (bool, np.bool_)
    )


def _is_integer(value: object) -> bool:
    return isinstance(value, (int, np.integer)) and not isinstance(
        value, (bool, np.bool_)
    )


def _as_optional_float(name: str, value: object) -> float | None:
    if value is None:
        return None
    if not _is_real_number(value):
        msg = f"{name} debe ser un número o None (se recibió {value!r})"
        raise ProcessingConfigError(msg, field=name)
    return float(value)  # type: ignore[arg-type]


def gaussian_resolution_nm(source_fwhm_nm: float, center_wavelength_nm: float) -> float:
    """FWHM in OPD of the PSF of a Gaussian source (A4).

    Args:
        source_fwhm_nm: FWHM of the source spectrum in wavelength.
        center_wavelength_nm: Center wavelength ``λ0``.

    Returns:
        ``(4·ln2/π)·λ0²/Δλ``, in nm of OPD.

    """
    return _GAUSSIAN_FWHM_FACTOR * center_wavelength_nm**2 / source_fwhm_nm


def _readonly(array: np.ndarray) -> np.ndarray:
    array.flags.writeable = False
    return array


@dataclass(frozen=True)
class ProcessingConfig:
    """User configuration of the transform, validated on creation.

    ``None`` means "automatic" and is resolved against the axis by
    :meth:`resolve`. Numbers are stored as ``float`` (``length_opd`` as
    ``int``), so equal configurations compare equal.

    Attributes:
        min_opd_nm: Lower edge of the analysis band. ``None`` uses the DC floor
            (``dc_rejection_factor × axial resolution``).
        max_opd_nm: Upper edge of the band, excluded. ``None`` uses the
            largest OPD without aliasing of the axis.
        length_opd: Bins of the band, 2 to ``MAX_LENGTH_OPD``. ``None`` uses
            ``n_pixels``.
        dc_rejection_factor: DC floor in multiples of the axial resolution
            (FWHM), at least 0.
        source_fwhm_nm: FWHM of the source spectrum in wavelength, Gaussian
            model. ``None`` uses the resolution limited by the detector.
        background_mode: Background subtracted before the transform:
            ``"none"``, ``"reference"`` (a ``BackgroundReference``) or
            ``"frame_mean"`` (mean per pixel in windows of 100 lines).

    """

    min_opd_nm: float | None = None
    max_opd_nm: float | None = None
    length_opd: int | None = None
    dc_rejection_factor: float = 2.0
    source_fwhm_nm: float | None = None
    background_mode: str = "none"

    def __post_init__(self) -> None:
        """Validate what does not depend on the axis (C1–C4, C8).

        Raises:
            ProcessingConfigError: If a field has an invalid type or value.

        """
        min_opd = _as_optional_float("min_opd_nm", self.min_opd_nm)
        max_opd = _as_optional_float("max_opd_nm", self.max_opd_nm)
        source_fwhm = _as_optional_float("source_fwhm_nm", self.source_fwhm_nm)
        factor = _as_optional_float("dc_rejection_factor", self.dc_rejection_factor)

        if min_opd is not None and not (math.isfinite(min_opd) and min_opd >= 0):
            msg = f"La OPD mínima debe ser finita y ≥ 0 (se recibió {min_opd})"
            raise ProcessingConfigError(msg, field="min_opd_nm")
        if max_opd is not None and not (math.isfinite(max_opd) and max_opd > 0):
            msg = f"La OPD máxima debe ser finita y > 0 (se recibió {max_opd})"
            raise ProcessingConfigError(msg, field="max_opd_nm")
        if min_opd is not None and max_opd is not None and min_opd >= max_opd:
            msg = (
                f"La OPD mínima ({min_opd} nm) debe ser menor que la máxima "
                f"({max_opd} nm)"
            )
            raise ProcessingConfigError(msg, field="max_opd_nm")

        length = self.length_opd
        if length is not None:
            if not _is_integer(length):
                msg = f"length_opd debe ser un entero o None (se recibió {length!r})"
                raise ProcessingConfigError(msg, field="length_opd")
            length = int(length)
            if not MIN_LENGTH_OPD <= length <= MAX_LENGTH_OPD:
                msg = (
                    f"La cantidad de bins debe estar entre {MIN_LENGTH_OPD} y "
                    f"{MAX_LENGTH_OPD} (se recibió {length})"
                )
                raise ProcessingConfigError(msg, field="length_opd")

        if factor is None or not (math.isfinite(factor) and factor >= 0):
            msg = (
                "El factor de rechazo de DC debe ser finito y ≥ 0 "
                f"(se recibió {factor})"
            )
            raise ProcessingConfigError(msg, field="dc_rejection_factor")
        if source_fwhm is not None and not (
            math.isfinite(source_fwhm) and source_fwhm > 0
        ):
            msg = (
                f"El FWHM de la fuente debe ser finito y > 0 (se recibió {source_fwhm})"
            )
            raise ProcessingConfigError(msg, field="source_fwhm_nm")

        if self.background_mode not in BACKGROUND_MODES:
            msg = (
                f"Modo de fondo desconocido {self.background_mode!r}; debe ser "
                + ", ".join(repr(mode) for mode in BACKGROUND_MODES)
            )
            raise ProcessingConfigError(msg, field="background_mode")

        object.__setattr__(self, "min_opd_nm", min_opd)
        object.__setattr__(self, "max_opd_nm", max_opd)
        object.__setattr__(self, "length_opd", length)
        object.__setattr__(self, "dc_rejection_factor", factor)
        object.__setattr__(self, "source_fwhm_nm", source_fwhm)

    @classmethod
    def with_opd_step(
        cls,
        opd_step_nm: float,
        min_opd_nm: float,
        max_opd_nm: float,
        **others: Any,
    ) -> Self:
        """Build a configuration from an OPD step instead of a bin count.

        Replaces the old ``axial_resolution`` setter. The band must be explicit,
        and ``length_opd = ceil((max − min) / step)``, so the real step is at
        most the requested one.

        Args:
            opd_step_nm: Requested nm per bin, finite and > 0.
            min_opd_nm: Lower edge of the band.
            max_opd_nm: Upper edge of the band, excluded.
            **others: Other ``ProcessingConfig`` fields, except ``length_opd``.

        Returns:
            The configuration.

        Raises:
            ProcessingConfigError: If the step or the band are invalid, or the
                resulting ``length_opd`` is out of range (C1–C4, C8).

        """
        if "length_opd" in others:
            msg = "with_opd_step() calcula length_opd: no se puede pasar también"
            raise ProcessingConfigError(msg, field="length_opd")
        if min_opd_nm is None or max_opd_nm is None:
            msg = "Para fijar el paso de OPD hay que dar la banda completa"
            field = "min_opd_nm" if min_opd_nm is None else "max_opd_nm"
            raise ProcessingConfigError(msg, field=field)
        step = _as_optional_float("length_opd", opd_step_nm)
        if step is None or not (math.isfinite(step) and step > 0):
            msg = f"El paso de OPD debe ser finito y > 0 (se recibió {opd_step_nm!r})"
            raise ProcessingConfigError(msg, field="length_opd")
        # Validate the band first, so its errors win over the length ones.
        band = cls(min_opd_nm=min_opd_nm, max_opd_nm=max_opd_nm)
        ratio = (band.max_opd_nm - band.min_opd_nm) / step  # type: ignore[operator]
        nearest = round(ratio)
        length = (
            nearest if abs(ratio - nearest) <= _CEIL_RTOL * ratio else math.ceil(ratio)
        )
        return cls(
            min_opd_nm=band.min_opd_nm,
            max_opd_nm=band.max_opd_nm,
            length_opd=int(length),
            **others,
        )

    def resolve(self, axis: SpectralAxis) -> "ResolvedConfig":
        """Fill the automatic values against an axis and compute derived values.

        Args:
            axis: Wavenumber axis of the spectrometer.

        Returns:
            The concrete configuration, its derived values and its warnings
            (W1, W2).

        Raises:
            ProcessingConfigError: If the band exceeds the largest OPD without
                aliasing (C5) or is narrower than the axial resolution (C6).

        """
        resolution = axis.detector_resolution_nm
        if self.source_fwhm_nm is not None:
            resolution = max(
                resolution,
                gaussian_resolution_nm(self.source_fwhm_nm, axis.center_wavelength_nm),
            )
        dc_floor = self.dc_rejection_factor * resolution
        min_opd = dc_floor if self.min_opd_nm is None else self.min_opd_nm
        max_opd = axis.max_opd_limit_nm if self.max_opd_nm is None else self.max_opd_nm

        if max_opd > axis.max_opd_limit_nm:
            msg = (
                "Supera la OPD máxima sin aliasing "
                f"({axis.max_opd_limit_nm / 1e6:.2f} mm)"
            )
            raise ProcessingConfigError(msg, field="max_opd_nm")
        if max_opd - min_opd < resolution:
            msg = (
                f"La banda ({min_opd / 1e3:.1f}–{max_opd / 1e3:.1f} µm) es más "
                f"angosta que la resolución axial ({resolution / 1e3:.2f} µm)"
            )
            raise ProcessingConfigError(msg, field="min_opd_nm")

        length = self.length_opd if self.length_opd is not None else axis.n_k
        length = min(max(length, MIN_LENGTH_OPD), MAX_LENGTH_OPD)
        step = (max_opd - min_opd) / length
        opd = min_opd + step * np.arange(length, dtype=np.float64)

        warnings = []
        if step > resolution / 2:
            warnings.append(
                f"El paso de OPD ({step / 1e3:.2f} µm por bin) supera la mitad de "
                f"la resolución axial ({resolution / 1e3:.2f} µm): los picos pueden "
                "quedar entre bins"
            )
        if min_opd < dc_floor:
            warnings.append(
                f"La OPD mínima ({min_opd / 1e3:.1f} µm) está por debajo del piso "
                f"de DC ({dc_floor / 1e3:.1f} µm): la banda incluye el lóbulo de DC"
            )
        return ResolvedConfig(
            config=self,
            min_opd_nm=min_opd,
            max_opd_nm=max_opd,
            length_opd=length,
            opd_step_nm=step,
            opd_nm=_readonly(opd),
            axial_resolution_nm=resolution,
            dc_floor_nm=dc_floor,
            max_opd_limit_nm=axis.max_opd_limit_nm,
            max_depth_nm=axis.max_depth_nm,
            natural_bin_nm=axis.natural_bin_nm,
            warnings=tuple(warnings),
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the fields as a JSON-ready dictionary.

        Returns:
            One key per field, with the same names.

        """
        return {field.name: getattr(self, field.name) for field in fields(self)}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        """Build a configuration from :meth:`to_dict` output.

        Missing keys take their default value.

        Args:
            data: Mapping with some or all of the field names.

        Returns:
            The validated configuration.

        Raises:
            ProcessingConfigError: If ``data`` is not a mapping, has unknown
                keys or values of an invalid type or range (C7).

        """
        if not isinstance(data, Mapping):
            msg = f"La configuración debe ser un diccionario, no {type(data).__name__}"
            raise ProcessingConfigError(msg, field="")
        known = {field.name for field in fields(cls)}
        unknown = sorted(set(data) - known, key=str)
        if unknown:
            msg = "Claves desconocidas en la configuración: " + ", ".join(
                map(str, unknown)
            )
            raise ProcessingConfigError(msg, field=str(unknown[0]))
        background_mode = data.get("background_mode", "none")
        if not isinstance(background_mode, str):
            msg = f"background_mode debe ser un texto (se recibió {background_mode!r})"
            raise ProcessingConfigError(msg, field="background_mode")
        return cls(**data)


@dataclass(frozen=True, eq=False)
class ResolvedConfig:
    """Concrete configuration for an axis plus its derived values.

    It is what the view shows and what the acquisition saves. Compare
    instances with ``is``: a ``ProcessedFrame`` carries the one it was computed
    with.

    Attributes:
        config: Source configuration, with its ``None`` values.
        min_opd_nm: Concrete lower edge of the band.
        max_opd_nm: Concrete upper edge of the band, excluded.
        length_opd: Concrete number of bins.
        opd_step_nm: nm per bin, ``(max − min) / length_opd``.
        opd_nm: OPD of each bin, ``min + opd_step_nm·arange(length_opd)``,
            read-only.
        axial_resolution_nm: FWHM of the PSF in OPD (A4).
        dc_floor_nm: ``dc_rejection_factor × axial_resolution_nm``.
        max_opd_limit_nm: Largest OPD without aliasing, from the axis.
        max_depth_nm: ``max_opd_limit_nm / 2``, from the axis.
        natural_bin_nm: OPD bin of a plain DFT, from the axis.
        warnings: Spanish warnings (W1, W2).

    """

    config: ProcessingConfig
    min_opd_nm: float
    max_opd_nm: float
    length_opd: int
    opd_step_nm: float
    opd_nm: np.ndarray
    axial_resolution_nm: float
    dc_floor_nm: float
    max_opd_limit_nm: float
    max_depth_nm: float
    natural_bin_nm: float
    warnings: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        """Return the scalars and the source configuration, without ``opd_nm``.

        Returns:
            JSON-ready dictionary; ``config`` is ``config.to_dict()`` and
            ``warnings`` a list. ``opd_nm`` is rebuilt from the band and the
            length.

        """
        data: dict[str, Any] = {"config": self.config.to_dict()}
        for field in fields(self):
            if field.name in {"config", "opd_nm"}:
                continue
            value = getattr(self, field.name)
            data[field.name] = list(value) if field.name == "warnings" else value
        return data
