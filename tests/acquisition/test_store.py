"""Hdf5Store: folder names, atomic writes and rename retries."""

import json
import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from hfoct.acquisition import (
    Hdf5Store,
    MeasurementRunner,
    RunStatus,
    StorageError,
    TakeStatus,
    load_measurement,
)
from hfoct.acquisition.store import json_ready, replace_with_retries, slugify
from tests.acquisition.conftest import quick_config

STARTED = datetime(2026, 11, 26, 15, 30, 12, tzinfo=UTC)


@pytest.mark.parametrize(
    ("name", "slug"),
    [
        ("Barrido espejo", "barrido-espejo"),
        ("  Ñandú / 1000 Hz  ", "nandu-1000-hz"),
        ("???", "medicion"),
        ("a" * 60, "a" * 40),
    ],
)
def test_slugify(name: str, slug: str) -> None:
    """Slugs are [a-z0-9-], without accents, at most 40 characters."""
    assert slugify(name) == slug


def test_folders_are_never_reused(tmp_path: Path) -> None:
    """The same name and second give -2, -3."""
    names = []
    for _ in range(3):
        store = Hdf5Store(tmp_path)
        names.append(store.create("Barrido espejo", STARTED).name)
    assert names == [
        "2026-11-26_153012_barrido-espejo",
        "2026-11-26_153012_barrido-espejo-2",
        "2026-11-26_153012_barrido-espejo-3",
    ]
    assert (tmp_path / names[0] / "takes").is_dir()


def test_take_is_partial_until_commit(tmp_path: Path) -> None:
    """A take has its final name only after commit; discard removes it."""
    store = Hdf5Store(tmp_path)
    folder = store.create("x", STARTED)
    writer = store.open_take(0, chunk_lines=100, compression="none", gzip_level=1)
    writer.write("raw", np.zeros((200, 8), dtype=np.uint16), compress=True)
    writer.set_attrs({"take_index": 0})
    assert [p.name for p in (folder / "takes").iterdir()] == ["t00000.h5.partial"]
    assert writer.commit() == "takes/t00000.h5"
    assert [p.name for p in (folder / "takes").iterdir()] == ["t00000.h5"]
    assert store.bytes_written == (folder / "takes" / "t00000.h5").stat().st_size
    other = store.open_take(1, chunk_lines=100, compression="gzip", gzip_level=1)
    other.write("raw", np.zeros((200, 8), dtype=np.uint16), compress=True)
    other.discard()
    other.discard()
    assert [p.name for p in (folder / "takes").iterdir()] == ["t00000.h5"]


def test_manifest_is_atomic_json(tmp_path: Path) -> None:
    """NaN becomes null, numpy scalars become Python; no .tmp is left."""
    store = Hdf5Store(tmp_path)
    folder = store.create("x", STARTED)
    store.write_manifest({"a": float("nan"), "b": np.int64(3), "c": (1, 2)})
    data = json.loads((folder / "measurement.json").read_text(encoding="utf-8"))
    assert data == {"a": None, "b": 3, "c": [1, 2]}
    assert sorted(p.name for p in folder.iterdir()) == ["measurement.json", "takes"]
    assert json_ready(np.array([1.0, np.inf])) == [1.0, None]


def test_rename_retries_on_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A locked file is retried; after the retries it is a StorageError."""
    source, target = tmp_path / "a.partial", tmp_path / "a"
    source.write_text("x", encoding="utf-8")
    real_replace = os.replace
    failures = {"left": 2}

    def flaky(src: object, dst: object) -> None:
        if failures["left"] > 0:
            failures["left"] -= 1
            raise PermissionError("bloqueado")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", flaky)
    replace_with_retries(source, target, retries=5, delay_s=0.0)
    assert target.read_text(encoding="utf-8") == "x"
    failures["left"] = 10
    target.rename(source)
    with pytest.raises(StorageError, match="reintentos"):
        replace_with_retries(source, target, retries=3, delay_s=0.0)


def test_locked_take_fails_the_measurement(
    make_runner: Callable[..., MeasurementRunner], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A take that cannot be renamed ends the measurement as FAILED."""
    real_replace = os.replace

    def locked(src: object, dst: object) -> None:
        if str(src).endswith(".h5.partial") and "takes" in str(src):
            raise PermissionError("bloqueado")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", locked)
    summary = make_runner().run(quick_config())
    assert summary.status is RunStatus.FAILED
    assert summary.takes[0].status is TakeStatus.FAILED
    assert summary.folder is not None
    assert list((summary.folder / "takes").iterdir()) == []
    m = load_measurement(summary.folder)
    assert m.status == "failed"
    assert m.n_takes == 0


def test_store_errors_before_the_folder(tmp_path: Path) -> None:
    """Writing without a folder is a StorageError."""
    store = Hdf5Store(tmp_path)
    with pytest.raises(StorageError):
        store.write_manifest({})
    blocker = tmp_path / "file"
    blocker.write_text("", encoding="utf-8")
    with pytest.raises(StorageError):
        Hdf5Store(blocker).create("x", STARTED)
