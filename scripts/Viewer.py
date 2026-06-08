"""Real-time signal viewer for OCT spectrometer data.

Provides a PyQtGraph-based GUI that displays raw spectral signal and
computed optical path differences (OPD) in real time. The viewer runs
in a separate process so the terminal remains accessible.

Typical usage::

    from scripts.Viewer import launch_viewer
    from scripts.Spectrometer import Spectrometer

    spec = Spectrometer(400, 800, 2048)
    launch_viewer("my_module", "snap_function", spec)

Or with a connected WasatchAPI::

    from scripts.Viewer import launch_viewer_from_api
    launch_viewer_from_api(api, spec)

Or run directly with mock data::

    uv run python -m scripts.Viewer
"""

from __future__ import annotations

import importlib
import multiprocessing
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QThread, Signal, Slot
from PySide6.QtWidgets import QHBoxLayout, QMainWindow, QWidget

from scripts.Spectrometer import Spectrometer

if TYPE_CHECKING:
    from scripts.WasatchAPI import WasatchAPI


class AcqThread(QThread):
    """Background thread that continuously acquires spectral frames.

    Emits ``data_ready`` with each new frame for the UI to consume.

    Attributes:
        data_ready: Signal emitted with each acquired frame as a 1-D
            numpy array.

    """

    data_ready = Signal(np.ndarray)

    def __init__(
        self,
        snap_fn: Callable[[], np.ndarray],
        interval_ms: int = 50,
        parent: QWidget | None = None,
    ):
        """Initialize the acquisition thread.

        Args:
            snap_fn: Callable returning a 1-D numpy array per frame.
            interval_ms: Minimum milliseconds between acquisitions.
            parent: Optional Qt parent.

        """
        super().__init__(parent)
        self._snap_fn = snap_fn
        self._interval_ms = interval_ms
        self._running = False

    def run(self):
        """Execute the acquisition loop."""
        self._running = True
        while self._running:
            start = time.perf_counter()
            try:
                frame = self._snap_fn()
            except Exception:
                continue
            self.data_ready.emit(frame)
            elapsed_ms = (time.perf_counter() - start) * 1000
            remaining = self._interval_ms - elapsed_ms
            if remaining > 0:
                self.msleep(int(remaining))

    def stop(self):
        """Request the acquisition loop to stop."""
        self._running = False
        self.wait()


class RealtimeViewer(QMainWindow):
    """Main window displaying real-time raw signal and OPD spectrum.

    Contains two side-by-side plot widgets:

    - **Left**: Raw spectral signal (wavelength in nm vs. pixel value).
    - **Right**: Optical path difference spectrum computed from the
      raw signal via the provided ``Spectrometer``.

    Attributes:
        snap_fn: Callable returning a 1-D numpy array per frame.
        spectrometer: Spectrometer instance for OPD and wavelength
            computation.

    """

    def __init__(
        self,
        snap_fn: Callable[[], np.ndarray],
        spectrometer: Spectrometer,
        interval_ms: int = 50,
        parent: QWidget | None = None,
    ):
        """Initialize the viewer window.

        Args:
            snap_fn: Callable returning a 1-D numpy array per frame.
            spectrometer: Spectrometer instance for OPD and wavelength
                computation.
            interval_ms: Minimum milliseconds between frame updates.
            parent: Optional Qt parent widget.

        """
        super().__init__(parent)
        self.snap_fn = snap_fn
        self.spectrometer = spectrometer

        self.setWindowTitle("OCT Real-Time Viewer")
        self.resize(1200, 500)

        self._setup_plots()
        self._thread = AcqThread(snap_fn=snap_fn, interval_ms=interval_ms, parent=self)
        self._thread.data_ready.connect(self._on_data)

        self._wavelengths_nm = self.spectrometer.wavelengths * 1e9
        self._opd_x = np.linspace(
            self.spectrometer.min_opd * 1e3,
            self.spectrometer.max_opd * 1e3,
            self.spectrometer.num_pixels,
        )

        self._last_time = time.perf_counter()
        self._frame_count = 0

    def _setup_plots(self):
        """Create and configure the two plot widgets."""
        pg.setConfigOptions(antialias=True)

        central = QWidget()
        layout = QHBoxLayout(central)

        self._signal_plot = pg.PlotWidget(title="Raw Signal")
        self._signal_plot.setLabel("bottom", "Wavelength (nm)")
        self._signal_plot.setLabel("left", "Intensity")
        self._signal_curve = self._signal_plot.plot(pen="y")

        self._opd_plot = pg.PlotWidget(title="OPD Spectrum")
        self._opd_plot.setLabel("bottom", "OPD (mm)")
        self._opd_plot.setLabel("left", "Magnitude")
        self._opd_curve = self._opd_plot.plot(pen="c")

        layout.addWidget(self._signal_plot)
        layout.addWidget(self._opd_plot)
        self.setCentralWidget(central)

    @Slot(np.ndarray)
    def _on_data(self, frame: np.ndarray):
        """Handle a new frame from the acquisition thread.

        Args:
            frame: Raw spectral data, shape (num_pixels,).

        """
        self._signal_curve.setData(self._wavelengths_nm, frame)

        opd = self.spectrometer.optical_path_differences(frame)
        self._opd_curve.setData(self._opd_x, opd)

        self._frame_count += 1
        now = time.perf_counter()
        elapsed = now - self._last_time
        if elapsed >= 1.0:
            fps = self._frame_count / elapsed
            self.statusBar().showMessage(f"FPS: {fps:.1f}")  # type: ignore
            self._frame_count = 0
            self._last_time = now

    def start(self):
        """Start the acquisition thread."""
        self._thread.start()

    def stop(self):
        """Stop the acquisition thread."""
        self._thread.stop()

    def closeEvent(self, event):
        """Handle window close by stopping the acquisition thread."""
        self._thread.stop()
        super().closeEvent(event)


def _viewer_process(  # noqa: PLR0913
    module_name: str,
    fn_name: str,
    min_wavelength_nm: float,
    max_wavelength_nm: float,
    num_pixels: int,
    interval_ms: int,
):
    """Target function for the viewer subprocess.

    Imports the snap function, creates the Spectrometer and viewer,
    then runs the Qt event loop.

    Args:
        module_name: Dotted module path containing the snap function.
        fn_name: Name of the snap function in that module.
        min_wavelength_nm: Spectrometer minimum wavelength in nm.
        max_wavelength_nm: Spectrometer maximum wavelength in nm.
        num_pixels: Number of spectrometer pixels.
        interval_ms: Minimum milliseconds between frame updates.

    """
    import sys  # noqa: PLC0415

    from PySide6.QtWidgets import QApplication  # noqa: PLC0415

    mod = importlib.import_module(module_name)
    snap_fn = getattr(mod, fn_name)
    spec = Spectrometer(min_wavelength_nm, max_wavelength_nm, num_pixels)

    app = QApplication(sys.argv)
    viewer = RealtimeViewer(snap_fn=snap_fn, spectrometer=spec, interval_ms=interval_ms)
    viewer.show()
    viewer.start()
    app.exec()


def launch_viewer(
    module_name: str,
    fn_name: str,
    spectrometer: Spectrometer,
    interval_ms: int = 50,
) -> multiprocessing.Process:
    """Launch the real-time viewer in a separate process.

    The main terminal returns immediately. The viewer runs in a
    child process with its own Qt event loop.

    Args:
        module_name: Dotted module path containing the snap function
            (e.g. ``"scripts.WasatchAPI"``).
        fn_name: Name of the callable in that module that returns a
            1-D numpy array (e.g. ``"snap"``).
        spectrometer: Spectrometer instance used for OPD computation.
            Only the numeric parameters are passed to the subprocess.
        interval_ms: Minimum milliseconds between frame updates.

    Returns:
        The spawned ``Process`` handle. Call ``process.terminate()``
        to stop the viewer from the main terminal.

    """
    proc = multiprocessing.Process(
        target=_viewer_process,
        args=(
            module_name,
            fn_name,
            spectrometer.min_wavelength * 1e9,
            spectrometer.max_wavelength * 1e9,
            spectrometer.num_pixels,
            interval_ms,
        ),
        daemon=True,
    )
    proc.start()
    return proc


def _viewer_process_with_camera(
    min_wavelength_nm: float,
    max_wavelength_nm: float,
    num_pixels: int,
    interval_ms: int,
    camera_id: str,
):
    """Target function for viewer subprocess with hardware connection.

    Creates a WasatchAPI instance, connects to the camera, and runs
    the real-time viewer.

    Args:
        min_wavelength_nm: Spectrometer minimum wavelength in nm.
        max_wavelength_nm: Spectrometer maximum wavelength in nm.
        num_pixels: Number of spectrometer pixels.
        interval_ms: Minimum milliseconds between frame updates.
        camera_id: IMAQ camera identifier to connect to.

    """
    import sys  # noqa: PLC0415

    from PySide6.QtWidgets import QApplication  # noqa: PLC0415

    from scripts.WasatchAPI import WasatchAPI  # noqa: PLC0415

    api = WasatchAPI()
    api.select_camera(camera_id)
    spec = Spectrometer(min_wavelength_nm, max_wavelength_nm, num_pixels)

    app = QApplication(sys.argv)
    viewer = RealtimeViewer(
        snap_fn=api.snap, spectrometer=spec, interval_ms=interval_ms
    )
    viewer.show()
    viewer.start()
    app.exec()


def launch_viewer_from_api(
    api: WasatchAPI,
    spectrometer: Spectrometer,
    interval_ms: int = 50,
) -> multiprocessing.Process:
    """Launch the real-time viewer from a connected WasatchAPI instance.

    Spawns a subprocess that reconnects to the same camera and runs the
    viewer. The main terminal returns immediately.

    Args:
        api: Connected WasatchAPI instance (must have called
            ``select_camera`` first).
        spectrometer: Spectrometer instance for OPD computation.
        interval_ms: Minimum milliseconds between frame updates.

    Returns:
        The spawned ``Process`` handle. Call ``process.terminate()``
        to stop the viewer.

    Raises:
        ValueError: If no camera is connected on the api instance.

    """
    if api.camera_id is None:
        raise ValueError("No camera connected. Call api.select_camera() first.")

    proc = multiprocessing.Process(
        target=_viewer_process_with_camera,
        args=(
            spectrometer.min_wavelength * 1e9,
            spectrometer.max_wavelength * 1e9,
            spectrometer.num_pixels,
            interval_ms,
            api.camera_id,
        ),
        daemon=True,
    )
    proc.start()
    return proc


if __name__ == "__main__":
    import argparse
    import importlib
    import os
    import subprocess
    import sys

    parser = argparse.ArgumentParser(description="OCT real-time signal viewer")
    parser.add_argument(
        "--module", type=str, default=None, help="Module containing snap function"
    )
    parser.add_argument(
        "--fn", type=str, default="snap", help="Snap function name (default: snap)"
    )
    parser.add_argument(
        "--min-wavelength", type=float, default=400, help="Min wavelength in nm"
    )
    parser.add_argument(
        "--max-wavelength", type=float, default=800, help="Max wavelength in nm"
    )
    parser.add_argument("--num-pixels", type=int, default=2048, help="Number of pixels")
    parser.add_argument(
        "--interval", type=int, default=50, help="Min ms between frames"
    )
    args = parser.parse_args()

    if "OCT_VIEWER_CHILD" not in os.environ:
        cmd = [sys.executable, "-m", "scripts.Viewer", *sys.argv[1:]]
        env = {**os.environ, "OCT_VIEWER_CHILD": "1"}
        proc = subprocess.Popen(cmd, env=env)
        print(f"Viewer started (PID {proc.pid})")
    else:
        from PySide6.QtWidgets import QApplication

        spec = Spectrometer(args.min_wavelength, args.max_wavelength, args.num_pixels)

        if args.module:
            mod = importlib.import_module(args.module)
            snap_fn = getattr(mod, args.fn)
        else:
            rng = np.random.default_rng()

            def snap_fn() -> np.ndarray:
                """Generate mock spectral data for testing."""
                return rng.normal(1000, 50, spec.num_pixels)

        app = QApplication(sys.argv)
        viewer = RealtimeViewer(
            snap_fn=snap_fn, spectrometer=spec, interval_ms=args.interval
        )
        viewer.show()
        viewer.start()
        app.exec()
