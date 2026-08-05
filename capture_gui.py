"""Render a PNG snapshot of the user interface for documentation.

Runs the interface offscreen with the simulator, lets a few seconds of data
accumulate so the rolling OPD trace is populated, then grabs the window.
"""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path  # noqa: E402

from PySide6 import QtCore, QtWidgets  # noqa: E402

from src.gui import MainWindow  # noqa: E402
from src.simulator import SimulatedWasatchAPI  # noqa: E402

OUTPUT_PATH = Path("docs/gui_preview.png")
WARMUP_SECONDS = 4.0


def main() -> int:
    """Capture the interface to :data:`OUTPUT_PATH`.

    Returns:
        Process exit code.

    """
    application = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = MainWindow(SimulatedWasatchAPI())
    window.resize(1180, 820)
    window.show()
    window.run_button.setChecked(True)

    QtCore.QTimer.singleShot(int(WARMUP_SECONDS * 1000), application.quit)
    application.exec()

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    window.grab().save(str(OUTPUT_PATH))
    window.close()
    print(f"guardado: {OUTPUT_PATH.resolve()}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
