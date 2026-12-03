r"""Reading a saved measurement from a notebook: ``load_measurement()`` (A8).

Every read opens the HDF5 file, reads and closes it, so no file stays open on
Windows. Arrays are read only when asked for.

Example::

    from hfoct.acquisition import load_measurement
    m = load_measurement(r"D:\hfoct-datos\2026-11-26_153012_barrido-espejo")
    ds = m.to_xarray(("raw", "line_times_s", "peak_opd_nm"), grid=True)
    peaks = m.processor(0).peaks_from_lines(m.take(0).raw)
"""

import json
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import h5py
import numpy as np

from hfoct.acquisition.errors import MeasurementFormatError
from hfoct.acquisition.store import (
    BACKGROUND_NAME,
    FORMAT,
    FORMAT_VERSION,
    MANIFEST_NAME,
    TAKES_DIR,
    background_group,
)
from hfoct.processing import BackgroundReference, ProcessingConfig, Processor
from hfoct.spectrometer import SensorSettings

if TYPE_CHECKING:
    import xarray as xr

INTERRUPTED = "interrupted"
"""``status`` of a measurement whose manifest was left as ``running``."""
_SETTINGS_FIELDS = ("gain", "offset", "integration_time_us", "line_time_us")
_PER_LINE_DIMS: dict[str, tuple[str, ...]] = {
    "raw": ("line", "pixel"),
    "line_times_s": ("line",),
    "spectra": ("line", "opd"),
    "peak_opd_nm": ("line",),
    "peak_amplitude": ("line",),
    "peak_index": ("line",),
}
_TAKE_COORDS = (
    "take_index",
    "point_index",
    "repetition",
    "line_time_us",
    "line_time_us_requested",
    "integration_time_us",
    "frequency_hz",
    "lines_per_period",
    "lines_per_period_requested",
    "bit_depth",
)


def _python(value: object) -> object:
    if isinstance(value, bytes):
        return value.decode("utf-8")
    if isinstance(value, np.generic):
        return value.item()
    return value


def _read_attrs(path: Path) -> dict[str, Any]:
    try:
        with h5py.File(path, "r") as file:
            return {key: _python(value) for key, value in file.attrs.items()}
    except OSError as error:
        msg = f"No se pudo leer {path}: {error}"
        raise MeasurementFormatError(msg) from error


@dataclass(frozen=True, eq=False)
class TakeData:
    """One saved take; its arrays are read from disk when asked for.

    Attributes:
        path: The take file.
        attrs: Root attributes (see the SDS), as Python scalars.
        settings: Applied sensor settings.

    """

    path: Path
    attrs: Mapping[str, Any]
    settings: SensorSettings

    @classmethod
    def open(cls, path: Path) -> "TakeData":
        """Read the attributes of a take file.

        Args:
            path: ``takes/tNNNNN.h5``.

        Returns:
            The take, without its arrays.

        Raises:
            MeasurementFormatError: If the file is unreadable or of another
                format version.

        """
        attrs = _read_attrs(path)
        if attrs.get("format_version") != FORMAT_VERSION:
            msg = f"{path.name}: versión de formato {attrs.get('format_version')!r}"
            raise MeasurementFormatError(msg)
        try:
            settings = SensorSettings(*(int(attrs[name]) for name in _SETTINGS_FIELDS))
        except (KeyError, ValueError) as error:
            msg = f"{path.name}: parámetros del sensor inválidos ({error})"
            raise MeasurementFormatError(msg) from error
        return cls(path, attrs, settings)

    @property
    def index(self) -> int:
        """Take index (execution order) in the measurement."""
        return int(self.attrs["take_index"])

    @property
    def n_lines(self) -> int:
        """Lines of the take."""
        return int(self.attrs["n_lines"])

    def datasets(self) -> tuple[str, ...]:
        """Return the names of the datasets saved in the file.

        Returns:
            The dataset names.

        """
        with h5py.File(self.path, "r") as file:
            return tuple(file.keys())

    def read(self, name: str, rows: slice | None = None) -> np.ndarray | None:
        """Read a dataset, or some of its rows.

        Args:
            name: Dataset name, such as ``"raw"``.
            rows: Rows to read; all by default. Large takes can be read by
                parts.

        Returns:
            The array, or ``None`` if it was not saved.

        """
        with h5py.File(self.path, "r") as file:
            if name not in file:
                return None
            dataset = file[name]
            return dataset[()] if rows is None else dataset[rows]

    @property
    def raw(self) -> np.ndarray | None:
        """Raw counts, ``(n_lines, n_pixels)`` ``uint16``, or ``None``."""
        return self.read("raw")

    @property
    def line_times_s(self) -> np.ndarray | None:
        """End of each line, in s since ``perf_counter_at_start_s``."""
        return self.read("line_times_s")

    @property
    def spectra(self) -> np.ndarray | None:
        """Transform, ``(n_lines, length_opd)``, or ``None``."""
        return self.read("spectra")

    @property
    def peak_opd_nm(self) -> np.ndarray | None:
        """OPD of the peak of each line, in nm, or ``None``."""
        return self.read("peak_opd_nm")

    @property
    def peak_amplitude(self) -> np.ndarray | None:
        """Amplitude of the peak of each line, in counts, or ``None``."""
        return self.read("peak_amplitude")

    @property
    def peak_index(self) -> np.ndarray | None:
        """Bin of the peak of each line, or ``None``."""
        return self.read("peak_index")

    @property
    def rate_obs_t_s(self) -> np.ndarray | None:
        """Times of the rate observations, in s since the start (A7)."""
        return self.read("rate_obs_t_s")

    @property
    def rate_obs_lines(self) -> np.ndarray | None:
        """Lines read at each rate observation (A7)."""
        return self.read("rate_obs_lines")


def _same(value: object, wanted: object) -> bool:
    if isinstance(value, float) or isinstance(wanted, float):
        try:
            a, b = float(value), float(wanted)  # type: ignore[arg-type]
        except TypeError, ValueError:
            return False
        if math.isnan(a) and math.isnan(b):
            return True
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)
    return value == wanted


class Measurement:
    """A measurement folder opened with :func:`load_measurement`.

    ``take(i)``, ``background(i)``, ``processor(i)`` and ``select()`` use the
    position ``i`` in :attr:`takes` (the saved takes). It equals the take
    index when no take was skipped; :attr:`TakeData.index` always has it.

    Attributes:
        path: The folder.
        meta: The manifest (``measurement.json``).
        status: ``completed``, ``stopped``, ``cancelled``, ``aborted``,
            ``failed``, or ``interrupted`` if the measurement was cut.
        takes: Saved takes, in execution order.

    """

    def __init__(
        self,
        path: Path,
        meta: Mapping[str, Any],
        status: str,
        takes: Sequence[TakeData],
    ) -> None:
        """Create the object; use :func:`load_measurement` instead.

        Args:
            path: The folder.
            meta: The manifest.
            status: Status, with ``interrupted`` for a cut measurement.
            takes: Saved takes.

        """
        self.path = path
        self.meta = meta
        self.status = status
        self.takes: tuple[TakeData, ...] = tuple(takes)
        wavelength = np.asarray(meta["spectrometer"]["wavelength_nm"], dtype=np.float64)
        wavelength.flags.writeable = False
        self._wavelength = wavelength

    def __repr__(self) -> str:
        """Return a short description."""
        return (
            f"Measurement({self.meta.get('name')!r}, status={self.status!r}, "
            f"n_takes={self.n_takes}, path={str(self.path)!r})"
        )

    @property
    def wavelength_nm(self) -> np.ndarray:
        """Calibrated wavelength of each pixel, in nm, read-only."""
        return self._wavelength

    @property
    def n_takes(self) -> int:
        """Number of saved takes."""
        return len(self.takes)

    @property
    def perf_counter_at_start_s(self) -> float:
        """``perf_counter`` at the start; add it to ``line_times_s`` for clock time."""
        return float(self.meta["perf_counter_at_start_s"])

    def take(self, i: int) -> TakeData:
        """Return the saved take at position ``i``.

        Args:
            i: Position in :attr:`takes`.

        Returns:
            The take.

        """
        return self.takes[i]

    @property
    def opd_nm(self) -> np.ndarray | None:
        """OPD of each bin, rebuilt from ``resolved``; ``None`` without processing."""
        resolved = self.meta.get("processing", {}).get("resolved")
        if not resolved:
            return None
        return resolved["min_opd_nm"] + resolved["opd_step_nm"] * np.arange(
            resolved["length_opd"], dtype=np.float64
        )

    def _background_by_key(self, key: int) -> BackgroundReference:
        path = self.path / BACKGROUND_NAME
        try:
            with h5py.File(path, "r") as file:
                group = file[background_group(key)]
                attrs = {k: _python(v) for k, v in group.attrs.items()}
                counts = group["counts"][()]
        except (OSError, KeyError) as error:
            msg = f"No se pudo leer el fondo {background_group(key)} de {path}: {error}"
            raise MeasurementFormatError(msg) from error
        settings = SensorSettings(*(int(attrs[name]) for name in _SETTINGS_FIELDS))
        return BackgroundReference(
            counts=counts,
            n_lines=int(attrs["n_lines"]),
            settings=settings,
            camera_id=str(attrs["camera_id"]),
            captured_at=str(attrs["captured_at"]),
        )

    def background(self, take: int) -> BackgroundReference | None:
        """Return the background used by a take.

        Args:
            take: Position in :attr:`takes`.

        Returns:
            The background, or ``None`` if the take had none.

        Raises:
            MeasurementFormatError: If ``background.h5`` is missing or
                unreadable.

        """
        key = int(self.take(take).attrs.get("background_key", -1))
        return None if key < 0 else self._background_by_key(key)

    def processor(self, take: int | None = None) -> Processor:
        """Rebuild the ``Processor`` of the measurement, with its background.

        Args:
            take: Position of the take whose background to use. ``None`` works
                if the measurement has one background or none.

        Returns:
            ``Processor(wavelength_nm, config, background)``.

        Raises:
            ValueError: If the measurement has no processing configuration, or
                ``take`` is ``None`` with several backgrounds.

        """
        config_dict = self.meta.get("processing", {}).get("config")
        if config_dict is None:
            msg = "La medición no tiene configuración de procesamiento"
            raise ValueError(msg)
        config = ProcessingConfig.from_dict(config_dict)
        if take is not None:
            background = self.background(take)
        else:
            keys = [int(entry["key"]) for entry in self.meta.get("backgrounds", [])]
            if len(keys) > 1:
                msg = f"La medición tiene {len(keys)} fondos: indicar la toma"
                raise ValueError(msg)
            background = self._background_by_key(keys[0]) if keys else None
        return Processor(self.wavelength_nm, config, background)

    def select(self, **coords: object) -> list[int]:
        """Return the positions of the takes whose attributes match.

        Floats are compared with a relative tolerance of 1e-9.

        Args:
            **coords: Attribute values, such as ``frequency_hz=1000`` or
                ``repetition=0``.

        Returns:
            Positions in :attr:`takes`.

        Raises:
            KeyError: If an attribute does not exist.

        """
        positions = []
        for position, take in enumerate(self.takes):
            for name, wanted in coords.items():
                if name not in take.attrs:
                    msg = f"Las tomas no tienen el atributo {name!r}"
                    raise KeyError(msg)
                if not _same(take.attrs[name], wanted):
                    break
            else:
                positions.append(position)
        return positions

    def to_xarray(
        self,
        variables: Iterable[str] = ("raw", "line_times_s", "peak_opd_nm"),
        *,
        takes: Sequence[int] | None = None,
        grid: bool = False,
    ) -> "xr.Dataset":
        """Return the takes as an ``xarray.Dataset``.

        Dimensions ``take``, ``line``, ``pixel`` and ``opd``; coordinates
        ``wavelength_nm``, ``opd_nm`` and, per take, ``take_index``,
        ``point_index``, ``repetition``, ``line_time_us``,
        ``line_time_us_requested``, ``integration_time_us``, ``frequency_hz``,
        ``lines_per_period``, ``lines_per_period_requested`` and ``bit_depth``.

        Args:
            variables: Per-line datasets: ``raw``, ``line_times_s``,
                ``spectra``, ``peak_opd_nm``, ``peak_amplitude`` and
                ``peak_index``.
            takes: Positions of the takes; all by default.
            grid: Reorganize ``take`` into ``(frequency_hz,
                lines_per_period_requested, repetition)``, or into
                ``(line_time_us_requested, repetition)`` with an explicit list.

        Returns:
            The dataset; the arrays are read into memory.

        Raises:
            ValueError: If a variable is unknown or was not saved, the takes
                have different numbers of lines (use ``take(i)``), there are
                no takes, or ``grid`` finds repeated points.

        """
        import xarray as xr  # noqa: PLC0415 (slow import, only when used)

        names = tuple(variables)
        unknown = [name for name in names if name not in _PER_LINE_DIMS]
        if unknown:
            msg = f"Variables desconocidas {unknown}; válidas: {list(_PER_LINE_DIMS)}"
            raise ValueError(msg)
        positions = list(range(self.n_takes)) if takes is None else list(takes)
        if not positions:
            msg = "No hay tomas para armar el Dataset"
            raise ValueError(msg)
        selected = [self.take(i) for i in positions]
        lengths = sorted({t.n_lines for t in selected})
        if len(lengths) > 1:
            msg = (
                f"Las tomas tienen distinta cantidad de líneas ({lengths}): "
                "usar take(i)"
            )
            raise ValueError(msg)
        data_vars = {}
        for name in names:
            arrays = []
            for take in selected:
                array = take.read(name)
                if array is None:
                    msg = f"{name} no se guardó en la toma {take.index}"
                    raise ValueError(msg)
                arrays.append(array)
            data_vars[name] = (("take", *_PER_LINE_DIMS[name]), np.stack(arrays))
        coords: dict[str, Any] = {
            name: ("take", np.asarray([t.attrs[name] for t in selected]))
            for name in _TAKE_COORDS
        }
        dims = {d for name in names for d in _PER_LINE_DIMS[name]}
        if "pixel" in dims:
            coords["wavelength_nm"] = ("pixel", self.wavelength_nm)
        if "opd" in dims and self.opd_nm is not None:
            coords["opd_nm"] = ("opd", self.opd_nm)
        dataset = xr.Dataset(
            data_vars,
            coords=coords,
            attrs={
                "name": str(self.meta.get("name", "")),
                "measurement_id": str(self.meta.get("measurement_id", "")),
                "status": self.status,
                "started_at": str(self.meta.get("started_at", "")),
                "folder": str(self.path),
            },
        )
        if grid:
            dataset = _to_grid(dataset)
        return dataset


def _to_grid(dataset: "xr.Dataset") -> "xr.Dataset":
    frequencies = dataset["frequency_hz"].values
    if np.isnan(frequencies.astype(np.float64)).all():
        index = ["line_time_us_requested", "repetition"]
    else:
        index = ["frequency_hz", "lines_per_period_requested", "repetition"]
    keys = list(zip(*(dataset[name].values.tolist() for name in index), strict=True))
    if len(set(keys)) != len(keys):
        msg = f"Hay puntos repetidos en {index}: no se puede armar la grilla"
        raise ValueError(msg)
    return dataset.set_index(take=index).unstack("take").transpose(*index, ...)


def load_measurement(path: str | Path) -> Measurement:
    """Open a measurement folder.

    Reads the manifest and the attributes of each take; arrays are read when
    asked for. ``*.partial`` files are ignored. If the manifest says
    ``running`` (the measurement was cut), the index is rebuilt from
    ``takes/*.h5`` and the status is ``interrupted``.

    Args:
        path: The measurement folder.

    Returns:
        The measurement.

    Raises:
        MeasurementFormatError: If the manifest is missing, unreadable or of
            another format version, or a take file listed in it is missing.

    """
    folder = Path(path)
    manifest = folder / MANIFEST_NAME
    try:
        meta = json.loads(manifest.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        msg = f"No hay {MANIFEST_NAME} en {folder}"
        raise MeasurementFormatError(msg) from error
    except (OSError, json.JSONDecodeError) as error:
        msg = f"No se pudo leer {manifest}: {error}"
        raise MeasurementFormatError(msg) from error
    if meta.get("format") != FORMAT or meta.get("format_version") != FORMAT_VERSION:
        msg = (
            f"Formato desconocido: {meta.get('format')!r} versión "
            f"{meta.get('format_version')!r} (se esperaba {FORMAT!r} {FORMAT_VERSION})"
        )
        raise MeasurementFormatError(msg)
    status = str(meta.get("status"))
    if status == "running":
        status = INTERRUPTED
        files = sorted((folder / TAKES_DIR).glob("t*.h5"))
        takes = [TakeData.open(f) for f in files]
        measurement_id = meta.get("measurement_id")
        takes = [t for t in takes if t.attrs.get("measurement_id") == measurement_id]
        takes.sort(key=lambda t: t.index)
    else:
        files = [
            folder / entry["file"]
            for entry in meta.get("takes", [])
            if entry.get("file")
        ]
        missing = [f.name for f in files if not f.exists()]
        if missing:
            msg = f"Faltan archivos de toma: {missing}"
            raise MeasurementFormatError(msg)
        takes = [TakeData.open(f) for f in files]
    return Measurement(folder, meta, status, takes)
