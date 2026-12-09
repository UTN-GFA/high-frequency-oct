"""Standalone entry point for packaging ``hfoct`` with Nuitka."""

import os
import sys
from pathlib import Path

from hfoct.__main__ import main

EXPECTED_PIXELS = 2048
SMOKE_OUT_ENV = "HFOCT_SMOKE_OUT"


def _run_smoke_test() -> int:
    """Verify bundled data files and runtime imports, including IMAQ.

    Returns:
        Zero when all packaged dependencies load cleanly.

    Raises:
        RuntimeError: If the bundled calibration has an unexpected size.
        ImportError: If ``CobraDriver.list_cameras()`` fails due to a missing
            Python module (such as ``pandas`` or a ``pylablib`` dependency).

    """
    import h5py  # noqa: F401, PLC0415
    import pyqtgraph  # noqa: F401, PLC0415
    import scipy.fft  # noqa: F401, PLC0415
    from PySide6 import QtWidgets  # noqa: F401, PLC0415

    from hfoct import __version__  # noqa: PLC0415
    from hfoct.app import MainWindow  # noqa: F401, PLC0415
    from hfoct.processing import Processor  # noqa: PLC0415
    from hfoct.spectrometer import (  # noqa: PLC0415
        CobraDriver,
        CommunicationError,
        SimulatedDriver,
        load_calibration,
    )

    wavelengths = load_calibration().wavelength_nm()
    if wavelengths.shape != (EXPECTED_PIXELS,):
        msg = f"Unexpected calibration shape: {wavelengths.shape}"
        raise RuntimeError(msg)

    _ = SimulatedDriver()
    _ = Processor(wavelengths)

    try:
        cameras = CobraDriver().list_cameras()
    except CommunicationError as err:
        if isinstance(err.__cause__, ImportError):
            raise err.__cause__ from err
        message = f"smoke-test ok: hfoct {__version__}, IMAQ loaded ({err})"
    else:
        message = f"smoke-test ok: hfoct {__version__}, cameras={cameras}"
    print(message)
    out_path = os.environ.get(SMOKE_OUT_ENV)
    if out_path:
        Path(out_path).write_text(message + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--smoke-test"]:
        raise SystemExit(_run_smoke_test())
    raise SystemExit(main())
