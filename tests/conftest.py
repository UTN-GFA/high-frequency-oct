"""Shared configuration of the test suite.

Qt must be told to use the windowless platform plugin before any Qt module is
imported, so the environment variable is set at collection time.
"""

import gc
import os
from collections.abc import Iterator

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(autouse=True)
def collect_in_main_thread() -> Iterator[None]:
    """Run the cyclic garbage collector only in the interface thread.

    Qt and pyqtgraph objects live in reference cycles; if Python's cyclic GC
    frees them in a worker QThread, Windows crashes with an access violation
    (0xC0000005). The Application does the same in F4.
    """
    gc.collect()
    gc.disable()
    yield
    gc.enable()
    gc.collect()
