"""Driver for the Awaiba Dragster spectrometer via IMAQ camera interface.

Wraps pylablib's IMAQ interface to control sensor parameters (gain,
offset, integration time, line time) and acquire spectral data.
"""

import time
from datetime import datetime
from pathlib import Path

import numpy as np
from pylablib.devices import IMAQ

from .Spectrometer import Spectrometer


class WasatchAPI(Spectrometer):
    """API for controlling the Awaiba Dragster spectrometer.

    Communicates with the spectrometer hardware over IMAQ serial commands
    to configure sensor parameters and acquire raw spectral frames.

    Attributes:
        camera: Active IMAQ camera instance, or None before selection.
        _pixel_array: Pixel index array (0..2047).
        _calibration_constants: Polynomial coefficients mapping pixel
            index to wavelength in nanometers.

    """

    def __init__(self):
        """Initialize WasatchAPI with default sensor parameters."""
        super().__init__(770, 930, 2048)
        self.camera: IMAQ.IMAQCamera | None = None
        self._camera_id: str | None = None
        self._pixel_array: np.ndarray = np.arange(2048)
        self._calibration_constants: np.ndarray = np.array(
            [7.94223e2, 4.62979e-2, -2.60004e-6, -1.48385e-11]
        )
        self._gain: int = 194
        self._offset: int = 255
        self._integration_time: int = 90
        self._line_time: int = 100
        self._camera_on: bool = False

    @property
    def camera_id(self) -> str | None:
        """Identifier of the connected camera.

        Returns:
            Camera identifier string, or None if not connected.

        """
        return self._camera_id

    @camera_id.setter
    def camera_id(self, camera_id: str):
        self.select_camera(camera_id)

    @property
    def wavelength(self) -> np.ndarray:
        """Calibrated wavelength for each pixel.

        Applies the polynomial calibration constants to the pixel array.

        Returns:
            Wavelength array in nanometers, shape (2048,).

        """
        return np.polynomial.polynomial.polyval(
            self._pixel_array, self._calibration_constants
        )

    @property
    def gain(self) -> int:
        """ADC analog gain setting.

        The Awaiba Dragster sensor uses an inverse ADC gain (analog gain
        for step size of ADC) from -6 to 20 dB. A higher register value
        produces lower gain; firmware may invert this behavior.

        Returns:
            Current gain value (0--255, default 194).

        """
        return self._gain

    @gain.setter
    def gain(self, gain: int):
        """Set ADC analog gain.

        Args:
            gain: Gain value (0--255).

        """
        self._setter("gain", "gain", gain)

    @property
    def offset(self) -> int:
        """ADC black level offset.

        Lower values increase the baseline level; higher values lower it
        closer to black.

        Returns:
            Current offset value (0--255, default 255).

        """
        return self._offset

    @offset.setter
    def offset(self, offset: int):
        """Set ADC black level offset.

        Args:
            offset: Offset value (0--255).

        """
        self._setter("offset", "offset", offset)

    @property
    def integration_time(self) -> int:
        """Sensor integration (collection) time in microseconds.

        The signal is sampled and held for readout after integration.
        Must be at least 2 µs less than the line time.

        Returns:
            Current integration time (0--32767, default 90).

        """
        return self._integration_time

    @integration_time.setter
    def integration_time(self, integration_time_µs: int):
        """Set integration time.

        Args:
            integration_time: Integration time in microseconds (0--32767).

        """
        self._setter("int", "integration_time", integration_time_µs)

    @property
    def line_time(self) -> int:
        """Line period including transfer/reset overhead.

        Determines the maximum achievable line rate in microseconds.

        Returns:
            Current line time (22--65535, default 100).

        """
        return self._line_time

    @line_time.setter
    def line_time(self, line_time_µs: int):
        """Set line time.

        Args:
            line_time: Line time value (22--65535).

        """
        self._setter("ltm", "line_time", line_time_µs)

    @property
    def camera_on(self) -> int:
        return self._camera_on

    @camera_on.setter
    def camera_on(self, camera_on: bool):
        lsc: int = 1 if camera_on else 0
        self._setter("lsc", "camera_on", lsc)

    def _setter(self, key: str, parameter: str, value: int):
        """Send parameter command to hardware and update local cache.

        Args:
            key: Hardware command key (e.g. 'gain', 'int', 'ltm').
            parameter: Internal attribute name without leading underscore.
            value: Value to set.

        Raises:
            ValueError: If the hardware command fails.

        """
        try:
            self.set_parameter(key, value)
            self.__setattr__(f"_{parameter}", value)
        except Exception as e:
            raise ValueError(f"Error setting parameter: {e}")

    def list_cameras(self):
        """List available IMAQ cameras.

        Returns:
            List of camera identifiers.

        """
        return IMAQ.list_cameras()

    def message_camera(self, message: str):
        """Send a serial message to the camera and print the response.

        Args:
            message: Raw serial command string.

        Raises:
            ValueError: If no camera is selected.

        """
        if self.camera is None:
            raise ValueError("No camera selected")

        self.camera.serial_write(message)
        print(f"API: {message}\n Wasatch: {self.camera.serial_readline()}")

    def set_parameter(self, parameter: str, value: int):
        """Set a hardware parameter via serial command.

        Args:
            parameter: Parameter command key.
            value: Integer value to set.

        Raises:
            ValueError: If no camera is selected.

        """
        if self.camera is None:
            raise ValueError("No camera selected")

        self.message_camera(f"{parameter} {value}\r")

    def select_camera(self, camera_id: str):
        """Open a camera connection and apply stored settings.

        Closes any previously open camera before connecting. Sends
        ``init`` command and pushes current gain, offset, integration
        time, and line time to the hardware.

        Args:
            camera_id: IMAQ camera identifier string.

        Raises:
            ValueError: If the camera cannot be opened.

        """
        if self.camera is not None:
            self.camera.close()

        try:
            self.camera = IMAQ.IMAQCamera(camera_id)
            self._camera_id = camera_id
            self.message_camera("init\r")
            print(f"Using camera {camera_id}")
            self.gain = self._gain
            self.offset = self._offset
            self.integration_time = self._integration_time
            self.line_time = self._line_time
            self.camera_on = True
        except Exception as e:
            raise ValueError(f"Error selecting camera: {e}")

    def close_camera(self):
        """Close the active camera connection.

        Raises:
            ValueError: If no camera is selected.

        """
        if self.camera is None:
            raise ValueError("No camera selected")

        self.camera.close()
        self._camera_id = None

    def snap(self) -> np.ndarray:
        """Acquire a single spectral frame.

        Enables line-scan mode, grabs one frame, then disables
        line-scan mode.

        Returns:
            1-D array of irradiance values, shape (2048,).

        """
        if self.camera is None:
            return super().snap()

        if not self.camera_on:
            self.camera_on = True

        self.lines = np.array(self.camera.snap())
        self.frame = self.lines[0, :]

        return self.frame

    def acquire(self,
                acquisition_time: int,
                save_data: bool = True,
                filename: str | None = None) -> tuple[np.ndarray, float]:
        """Acquire multiple frames over a given duration.

        Calculates the number of frames from the acquisition time and
        the current line time, then performs a sequence acquisition.
        Records a timestamp for each frame using ``time.perf_counter()``.

        Args:
            acquisition_time: Total acquisition time in microseconds.
                Converted to frames as
                ``acquisition_time / (100 * line_time)``.

        Returns:
            Tuple of (acquisition, acquisition_time) where:
                - acquisition: 2-D array of shape (nframes, 2048).
                - acquisition_time: measured time in miliseconds.

        Raises:
            ValueError: If no camera is selected.

        """
        if self.camera is None:
            raise ValueError("No camera selected")

        # acquisition_time = frames * frame_time = frames * 100 * line_time
        nframes = 1 + int(acquisition_time / (100 * self.line_time))

        if not self.camera_on:
            self.camera_on = True

        self.camera.setup_acquisition(mode="sequence", nframes=nframes)
        self.camera.start_acquisition()
        _start_time = time.perf_counter()
        self.camera.wait_for_frame(since="lastread", nframes=nframes,
                                   timeout=(None, 5.0))  # type: ignore
        self.signal = np.vstack(self.camera.read_multiple_images())
        _stop_time = time.perf_counter()
        self.camera.stop_acquisition()

        self.acquisition_time = (_stop_time - _start_time) * 1e3

        if save_data:
            if filename is None:
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                filename = f"acquisition_{timestamp}"

            filepath = Path(f"data/{filename}.npy")
            np.savez(filepath, signal=self.signal,
                     acquisition_time=self.acquisition_time)

        return self.signal, self.acquisition_time
