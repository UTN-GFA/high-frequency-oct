"""Render a PNG snapshot of the *Vista en vivo* tab for documentation.

Runs ``LiveView`` offscreen with ``SimulatedDriver``, sets the analysis band
around the simulated reflector (200–400 µm) so the signal, transform and peak
trace are clearly visible, waits a few seconds for frames and stats to build
up, and saves the screenshot to ``docs/wiki/img/live_view.png``.
"""

import gc
import logging
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_FONT_DIR = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
if _FONT_DIR.is_dir():
    os.environ.setdefault("QT_QPA_FONTDIR", str(_FONT_DIR))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from hfoct.live_view import LiveView, LiveViewConfig, LiveViewSession  # noqa: E402
from hfoct.processing import ProcessingConfig, ProcessingSession  # noqa: E402
from hfoct.spectrometer import SimulatedDriver, SpectrometerSession  # noqa: E402

logger = logging.getLogger(__name__)

OUTPUT_PATH = Path("docs/wiki/img/live_view.png")
WARMUP_MS = 3000
BAND_MIN_NM = 200_000.0
BAND_MAX_NM = 400_000.0
LENGTH_OPD = 2048
WINDOW_WIDTH = 1280
WINDOW_HEIGHT = 860


def main() -> int:
    """Capture ``LiveView`` to :data:`OUTPUT_PATH`.

    Returns:
        Process exit code.

    """
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    app = QApplication.instance() or QApplication([])
    gc.disable()
    spectrometer = SpectrometerSession(SimulatedDriver(seed=1))
    processing = ProcessingSession(
        spectrometer,
        ProcessingConfig(
            min_opd_nm=BAND_MIN_NM,
            max_opd_nm=BAND_MAX_NM,
            length_opd=LENGTH_OPD,
        ),
    )
    live = LiveViewSession(spectrometer, processing, LiveViewConfig())
    view = LiveView(live)
    view.resize(WINDOW_WIDTH, WINDOW_HEIGHT)
    view.show()

    def on_state(state: object) -> None:
        if state is SpectrometerSession.State.CONNECTED:
            live.start()
            QTimer.singleShot(WARMUP_MS, app.quit)

    spectrometer.stateChanged.connect(on_state)
    spectrometer.connect_camera("sim")
    app.exec()

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    view.grab().save(str(OUTPUT_PATH))
    logger.info("Guardado: %s", OUTPUT_PATH.resolve())

    live.shutdown()
    spectrometer.shutdown()
    view.close()
    gc.enable()
    gc.collect()
    return 0


if __name__ == "__main__":
    sys.exit(main())
