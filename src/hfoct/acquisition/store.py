"""Measurement folder on disk: manifest, take files and backgrounds (A8).

Layout::

    <data_root>/2026-11-26_153012_barrido-espejo/
    ├── measurement.json    manifest, rewritten atomically after each take
    ├── measurement.log     log of the measurement
    ├── background.h5       backgrounds, one group per key
    └── takes/
        └── t00000.h5       one take per file, committed by renaming

Every file is written as ``*.partial`` (or ``*.tmp``) and renamed with
``os.replace``: a file with its final name is complete. The rename is retried
when Windows answers ``PermissionError`` (OneDrive, antivirus, an open
notebook). h5py is imported only here and in ``loading.py``.
"""

import json
import logging
import math
import os
import re
import time
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

import h5py
import numpy as np

from hfoct.acquisition.errors import StorageError
from hfoct.processing import BackgroundReference

logger = logging.getLogger(__name__)

FORMAT = "hfoct.measurement"
FORMAT_VERSION = 1
MANIFEST_NAME = "measurement.json"
LOG_NAME = "measurement.log"
BACKGROUND_NAME = "background.h5"
TAKES_DIR = "takes"
PARTIAL_SUFFIX = ".partial"
TMP_SUFFIX = ".tmp"
MAX_SLUG_LENGTH = 40
DEFAULT_SLUG = "medicion"
RENAME_RETRIES = 5
RENAME_DELAY_S = 0.2
LOG_FORMAT = "%(asctime)s %(levelname)-8s %(threadName)s %(name)s: %(message)s"


def take_file_name(index: int) -> str:
    """Return the file name of a take.

    Args:
        index: Take index (execution order).

    Returns:
        ``"tNNNNN.h5"``.

    """
    return f"t{index:05d}.h5"


def background_group(key: int) -> str:
    """Return the group of a background in ``background.h5``.

    Args:
        key: Background key.

    Returns:
        ``"bNN"``.

    """
    return f"b{key:02d}"


def slugify(name: str) -> str:
    """Return the slug of a measurement name for its folder.

    Args:
        name: Free name.

    Returns:
        Lower case ``[a-z0-9-]``, without accents, at most 40 characters;
        ``"medicion"`` if nothing is left.

    """
    ascii_name = (
        unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    )
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")
    slug = slug[:MAX_SLUG_LENGTH].strip("-")
    return slug or DEFAULT_SLUG


def json_ready(value: object) -> object:
    """Convert a value to plain JSON: numpy scalars to Python, NaN to ``None``.

    Args:
        value: Nested dictionaries, lists, tuples and scalars.

    Returns:
        The same structure with JSON types only.

    """
    if isinstance(value, Mapping):
        return {str(k): json_ready(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [json_ready(v) for v in value]
    if isinstance(value, np.ndarray):
        return json_ready(value.tolist())
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def replace_with_retries(
    source: Path,
    target: Path,
    *,
    retries: int = RENAME_RETRIES,
    delay_s: float = RENAME_DELAY_S,
) -> None:
    """Rename ``source`` to ``target`` with ``os.replace``, retrying on Windows locks.

    Args:
        source: Temporary file.
        target: Final name.
        retries: Retries after a ``PermissionError``.
        delay_s: Wait between retries.

    Raises:
        StorageError: If it still fails after the retries, or with another
            ``OSError``.

    """
    for attempt in range(retries + 1):
        try:
            os.replace(source, target)  # noqa: PTH105 (atomic on Windows too)
        except PermissionError as error:
            if attempt == retries:
                msg = f"No se pudo renombrar {source.name} tras {retries} reintentos"
                raise StorageError(msg) from error
            logger.warning(
                "Renombrar %s falló (%s); reintento %d de %d",
                source.name,
                error,
                attempt + 1,
                retries,
            )
            time.sleep(delay_s)
        except OSError as error:
            msg = f"No se pudo renombrar {source.name}: {error}"
            raise StorageError(msg) from error
        else:
            return


@dataclass(frozen=True, eq=False)
class BackgroundEntry:
    """A background to save in ``background.h5``.

    Attributes:
        key: Background key (index of ``plan.distinct_settings``).
        reference: The background.
        origin: ``"captured"`` or ``"session"``.
        lines: Captured lines, ``(n_lines, n_pixels)`` ``uint16``, or ``None``.

    """

    key: int
    reference: BackgroundReference
    origin: str
    lines: np.ndarray | None = None


class TakeWriter(Protocol):
    """Writes one take file; obtained from :meth:`MeasurementStore.open_take`."""

    def write(self, name: str, data: np.ndarray, *, compress: bool = False) -> None:
        """Write a whole dataset."""
        ...

    def create(
        self, name: str, shape: tuple[int, ...], dtype: str, *, compress: bool = False
    ) -> None:
        """Create a dataset to fill by rows with :meth:`write_rows`."""
        ...

    def write_rows(self, name: str, start: int, data: np.ndarray) -> None:
        """Write rows ``start:start + len(data)`` of a created dataset."""
        ...

    def set_attrs(self, attrs: Mapping[str, Any]) -> None:
        """Set scalar attributes of the root."""
        ...

    def delete(self, name: str) -> None:
        """Remove a dataset if it exists."""
        ...

    def commit(self) -> str:
        """Close and confirm the file; return its path relative to the folder."""
        ...

    def discard(self) -> None:
        """Close and delete the unconfirmed file. Idempotent."""
        ...


class MeasurementStore(Protocol):
    """Where a measurement is written. ``Hdf5Store`` is the implementation."""

    @property
    def folder(self) -> Path | None:
        """Folder of the measurement, once created."""
        ...

    @property
    def bytes_written(self) -> int:
        """Bytes of the confirmed files."""
        ...

    def create(self, name: str, started_at: datetime) -> Path:
        """Create the folder of a new measurement."""
        ...

    def log_handler(self) -> logging.Handler | None:
        """Return a handler that writes the measurement log, if any."""
        ...

    def write_manifest(self, manifest: Mapping[str, Any]) -> None:
        """Rewrite the manifest atomically."""
        ...

    def write_backgrounds(
        self,
        entries: Sequence[BackgroundEntry],
        attrs: Mapping[str, Any],
    ) -> str:
        """Write the backgrounds; return the file relative to the folder."""
        ...

    def open_take(
        self,
        index: int,
        *,
        chunk_lines: int,
        compression: str,
        gzip_level: int,
    ) -> TakeWriter:
        """Start writing a take file."""
        ...


class _Hdf5TakeWriter:
    """``TakeWriter`` over an ``h5py.File`` opened on ``tNNNNN.h5.partial``."""

    def __init__(  # noqa: PLR0913
        self,
        store: "Hdf5Store",
        final: Path,
        *,
        chunk_lines: int,
        compression: str,
        gzip_level: int,
    ) -> None:
        self._store = store
        self._final = final
        self._partial = final.with_name(final.name + PARTIAL_SUFFIX)
        self._chunk_lines = chunk_lines
        self._compression = compression
        self._gzip_level = gzip_level
        try:
            self._file: h5py.File | None = h5py.File(self._partial, "w")
        except OSError as error:
            msg = f"No se pudo crear {self._partial.name}: {error}"
            raise StorageError(msg) from error

    def _h5(self) -> h5py.File:
        if self._file is None:
            msg = "El archivo de la toma ya se cerró"
            raise StorageError(msg)
        return self._file

    def _options(self, shape: tuple[int, ...], *, compress: bool) -> dict[str, Any]:
        options: dict[str, Any] = {}
        if len(shape) == 2 and shape[0] > 0:  # noqa: PLR2004
            options["chunks"] = (min(self._chunk_lines, shape[0]), shape[1])
            if compress and self._compression == "gzip":
                options.update(
                    compression="gzip",
                    compression_opts=self._gzip_level,
                    shuffle=True,
                )
        return options

    def write(self, name: str, data: np.ndarray, *, compress: bool = False) -> None:
        try:
            self._h5().create_dataset(
                name, data=data, **self._options(data.shape, compress=compress)
            )
        except OSError as error:
            msg = f"No se pudo escribir {name} en {self._partial.name}: {error}"
            raise StorageError(msg) from error

    def create(
        self, name: str, shape: tuple[int, ...], dtype: str, *, compress: bool = False
    ) -> None:
        try:
            self._h5().create_dataset(
                name,
                shape=shape,
                dtype=dtype,
                **self._options(shape, compress=compress),
            )
        except OSError as error:
            msg = f"No se pudo crear {name} en {self._partial.name}: {error}"
            raise StorageError(msg) from error

    def write_rows(self, name: str, start: int, data: np.ndarray) -> None:
        try:
            self._h5()[name][start : start + data.shape[0]] = data
        except OSError as error:
            msg = f"No se pudo escribir {name} en {self._partial.name}: {error}"
            raise StorageError(msg) from error

    def set_attrs(self, attrs: Mapping[str, Any]) -> None:
        attributes = self._h5().attrs
        for key, value in attrs.items():
            attributes[key] = value

    def delete(self, name: str) -> None:
        file = self._h5()
        if name in file:
            del file[name]

    def commit(self) -> str:
        file = self._h5()
        try:
            file.close()
        except OSError as error:
            msg = f"No se pudo cerrar {self._partial.name}: {error}"
            raise StorageError(msg) from error
        finally:
            self._file = None
        replace_with_retries(
            self._partial,
            self._final,
            retries=self._store.rename_retries,
            delay_s=self._store.rename_delay_s,
        )
        self._store._add_bytes(self._final.stat().st_size)
        return self._final.relative_to(self._store._require_folder()).as_posix()

    def discard(self) -> None:
        file, self._file = self._file, None
        if file is not None:
            try:
                file.close()
            except OSError:
                logger.exception("No se pudo cerrar %s", self._partial.name)
        try:
            self._partial.unlink(missing_ok=True)
        except OSError:
            logger.warning("No se pudo borrar %s", self._partial.name)


class Hdf5Store:
    """``MeasurementStore`` that writes the folder of A8 with h5py.

    Attributes:
        data_root: Folder where measurement folders are created.
        rename_retries: Retries of a rename after ``PermissionError``.
        rename_delay_s: Wait between those retries.

    """

    def __init__(
        self,
        data_root: str | Path,
        *,
        rename_retries: int = RENAME_RETRIES,
        rename_delay_s: float = RENAME_DELAY_S,
    ) -> None:
        """Create a store; the folder is created by :meth:`create`.

        Args:
            data_root: Folder of the measurements.
            rename_retries: Retries of a rename after ``PermissionError``.
            rename_delay_s: Wait between those retries.

        """
        self.data_root = Path(data_root)
        self.rename_retries = rename_retries
        self.rename_delay_s = rename_delay_s
        self._folder: Path | None = None
        self._take_bytes = 0
        self._background_bytes = 0
        self._manifest_bytes = 0

    @property
    def folder(self) -> Path | None:
        """Folder of the measurement, once created."""
        return self._folder

    @property
    def bytes_written(self) -> int:
        """Bytes of the confirmed takes, the backgrounds and the manifest."""
        return self._take_bytes + self._background_bytes + self._manifest_bytes

    def _require_folder(self) -> Path:
        if self._folder is None:
            msg = "La carpeta de la medición todavía no existe"
            raise StorageError(msg)
        return self._folder

    def _add_bytes(self, size: int) -> None:
        self._take_bytes += size

    def create(self, name: str, started_at: datetime) -> Path:
        """Create ``<data_root>/<fecha_hora>_<slug>`` and ``takes/``.

        An existing folder is never reused: ``-2``, ``-3``, … are appended.

        Args:
            name: Measurement name; its slug goes into the folder name.
            started_at: Local start time.

        Returns:
            The new folder.

        Raises:
            StorageError: If the folder cannot be created.

        """
        base = f"{started_at:%Y-%m-%d_%H%M%S}_{slugify(name)}"
        try:
            self.data_root.mkdir(parents=True, exist_ok=True)
            for suffix in range(1, 10_000):
                candidate = self.data_root / (
                    base if suffix == 1 else f"{base}-{suffix}"
                )
                try:
                    candidate.mkdir()
                except FileExistsError:
                    continue
                (candidate / TAKES_DIR).mkdir()
                self._folder = candidate
                logger.info("Carpeta de la medición: %s", candidate)
                return candidate
        except OSError as error:
            msg = (
                f"No se pudo crear la carpeta de la medición en {self.data_root}: "
                f"{error}"
            )
            raise StorageError(msg) from error
        msg = f"Demasiadas carpetas llamadas {base} en {self.data_root}"
        raise StorageError(msg)

    def log_handler(self) -> logging.Handler:
        """Return a ``FileHandler`` on ``measurement.log``, in UTF-8.

        Returns:
            The handler; the caller adds it to a logger and closes it.

        Raises:
            StorageError: If the log file cannot be opened.

        """
        path = self._require_folder() / LOG_NAME
        try:
            handler = logging.FileHandler(path, encoding="utf-8")
        except OSError as error:
            msg = f"No se pudo abrir {path.name}: {error}"
            raise StorageError(msg) from error
        handler.setFormatter(logging.Formatter(LOG_FORMAT))
        handler.setLevel(logging.INFO)
        return handler

    def write_manifest(self, manifest: Mapping[str, Any]) -> None:
        """Write ``measurement.json.tmp``, flush it and rename it.

        Args:
            manifest: The manifest; NaN becomes ``null``.

        Raises:
            StorageError: If writing or renaming fails.

        """
        folder = self._require_folder()
        tmp = folder / (MANIFEST_NAME + TMP_SUFFIX)
        text = json.dumps(json_ready(manifest), ensure_ascii=False, indent=1)
        try:
            with tmp.open("w", encoding="utf-8") as file:
                file.write(text)
                file.flush()
                os.fsync(file.fileno())
        except OSError as error:
            msg = f"No se pudo escribir {tmp.name}: {error}"
            raise StorageError(msg) from error
        replace_with_retries(
            tmp,
            folder / MANIFEST_NAME,
            retries=self.rename_retries,
            delay_s=self.rename_delay_s,
        )
        self._manifest_bytes = len(text.encode("utf-8"))

    def write_backgrounds(
        self,
        entries: Sequence[BackgroundEntry],
        attrs: Mapping[str, Any],
    ) -> str:
        """Write ``background.h5`` with one group ``/bNN`` per background.

        Args:
            entries: The backgrounds.
            attrs: Root attributes (``format_version``, ``measurement_id``).

        Returns:
            ``"background.h5"``.

        Raises:
            StorageError: If writing or renaming fails.

        """
        folder = self._require_folder()
        final = folder / BACKGROUND_NAME
        partial = final.with_name(final.name + PARTIAL_SUFFIX)
        try:
            with h5py.File(partial, "w") as file:
                for key, value in attrs.items():
                    file.attrs[key] = value
                for entry in entries:
                    group = file.create_group(background_group(entry.key))
                    reference = entry.reference
                    group.attrs["key"] = entry.key
                    group.attrs["origin"] = entry.origin
                    group.attrs["n_lines"] = reference.n_lines
                    group.attrs["camera_id"] = reference.camera_id
                    group.attrs["captured_at"] = reference.captured_at
                    for name in (
                        "gain",
                        "offset",
                        "integration_time_us",
                        "line_time_us",
                    ):
                        group.attrs[name] = getattr(reference.settings, name)
                    group.create_dataset("counts", data=reference.counts)
                    if entry.lines is not None:
                        group.create_dataset("lines", data=entry.lines)
        except OSError as error:
            msg = f"No se pudo escribir {partial.name}: {error}"
            raise StorageError(msg) from error
        replace_with_retries(
            partial, final, retries=self.rename_retries, delay_s=self.rename_delay_s
        )
        self._background_bytes = final.stat().st_size
        return BACKGROUND_NAME

    def open_take(
        self,
        index: int,
        *,
        chunk_lines: int,
        compression: str,
        gzip_level: int,
    ) -> TakeWriter:
        """Start writing ``takes/tNNNNN.h5.partial``.

        Args:
            index: Take index.
            chunk_lines: Rows of each HDF5 chunk (``L``).
            compression: ``"none"`` or ``"gzip"``.
            gzip_level: gzip level, 1 to 9.

        Returns:
            The writer; call ``commit()`` or ``discard()``.

        Raises:
            StorageError: If the file cannot be created.

        """
        final = self._require_folder() / TAKES_DIR / take_file_name(index)
        return _Hdf5TakeWriter(
            self,
            final,
            chunk_lines=chunk_lines,
            compression=compression,
            gzip_level=gzip_level,
        )
