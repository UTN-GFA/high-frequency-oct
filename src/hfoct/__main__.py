"""Command line entry point: ``hfoct [--sim]`` or ``python -m hfoct [--sim]``."""

import argparse
import gc
import logging
import sys
from collections.abc import Sequence

from hfoct import __version__
from hfoct.app.log_setup import configure_logging

logger = logging.getLogger(__name__)

APP_NAME = "hfoct"
DEFAULT_WIDTH = 1280
DEFAULT_HEIGHT = 860
GC_INTERVAL_S = 1.0


def build_parser() -> argparse.ArgumentParser:
    """Return the command line parser.

    Returns:
        The parser, with ``--sim`` and ``--version``.

    """
    parser = argparse.ArgumentParser(
        prog="hfoct",
        description="Medición de OCT de dominio de Fourier en el tiempo.",
    )
    parser.add_argument(
        "--sim",
        action="store_true",
        help="usar el simulador en lugar del espectrómetro real",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the application.

    Args:
        argv: Command line arguments without the program name. ``None`` reads
            ``sys.argv``.

    Returns:
        The process exit code.

    """
    args = build_parser().parse_args(argv)
    log_file = configure_logging()
    mode = "simulador" if args.sim else "equipo real"
    logger.info("hfoct %s (%s); registro en %s", __version__, mode, log_file)

    from pyqtgraph.util.garbage_collector import GarbageCollector  # noqa: PLC0415
    from PySide6.QtWidgets import QApplication  # noqa: PLC0415

    from hfoct.app import MainWindow  # noqa: PLC0415
    from hfoct.spectrometer import CobraDriver, SimulatedDriver  # noqa: PLC0415

    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)

    gc_guard = GarbageCollector(interval=GC_INTERVAL_S, debug=False)
    try:
        driver = SimulatedDriver() if args.sim else CobraDriver()
        window = MainWindow(driver, sim=args.sim)
        window.resize(DEFAULT_WIDTH, DEFAULT_HEIGHT)
        window.show()
        return int(app.exec())
    finally:
        gc_guard.timer.stop()
        gc.enable()
        gc.collect()


if __name__ == "__main__":
    raise SystemExit(main())
