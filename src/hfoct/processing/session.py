"""ViewModel of the processing: the configuration and ``Processor`` in force.

:class:`ProcessingSession` lives in the interface thread and has no workers.
It follows the λ axis of the connected spectrometer (``info`` and
``infoChanged``), rebuilds an immutable ``Processor`` on every change of the
configuration, the axis or the reference background, and publishes it with
``processorChanged`` so the workers pick it up from their next frame.
"""

import enum
import functools
import logging
from dataclasses import replace
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import ArrayLike
from PySide6.QtCore import QObject, QTimer, Signal, Slot

from hfoct.processing.background import BackgroundReference
from hfoct.processing.config import ProcessingConfig, ResolvedConfig
from hfoct.processing.errors import (
    ProcessingConfigError,
    ProcessingError,
    ProcessingInputError,
)
from hfoct.processing.processor import Processor
from hfoct.spectrometer import SpectrometerInfo

if TYPE_CHECKING:
    from hfoct.spectrometer import SpectrometerSession

logger = logging.getLogger(__name__)

BAND_RESET_MESSAGE = (
    "La banda no es válida para el equipo conectado; se restableció la banda completa."
)
BACKGROUND_CLEARED_MESSAGE = (
    "Se borró el fondo de referencia; la resta de fondo quedó desactivada."
)
NO_AXIS_MESSAGE = "No se puede procesar con el eje λ del equipo conectado: {error}"
MISSING_BACKGROUND_MESSAGE = "Falta capturar el fondo de referencia"


class ProcessingSession(QObject):
    """Configuration, reference background and ``Processor`` in force.

    Every rebuild emits ``backgroundChanged`` (if the background changed),
    then ``configChanged`` (if the configuration changed), then
    ``processorChanged``, then ``stateChanged`` (if the state changed) and
    finally ``errorOccurred`` for each message (S1, S2, S4).

    Signals:
        configChanged(object): The configuration changed (``ProcessingConfig``),
            including the S1 fallback and the S4 switch to ``"none"``.
        processorChanged(object): New ``Processor``, or ``None`` in
            ``NO_AXIS``. Workers connect with a queued connection.
        backgroundChanged(object): The reference background was captured,
            replaced or cleared (``BackgroundReference | None``).
        stateChanged(State): The state changed.
        errorOccurred(str): Message for the user, in Spanish (S1, S2, S4).

    """

    class State(enum.Enum):
        """Whether there is a ``Processor`` for the current axis."""

        NO_AXIS = "no_axis"
        """No spectrometer, or an unusable axis: no ``Processor``."""
        READY = "ready"
        """A ``Processor`` for the configuration and the axis in force."""

    configChanged = Signal(object)
    processorChanged = Signal(object)
    backgroundChanged = Signal(object)
    stateChanged = Signal(object)
    errorOccurred = Signal(str)

    def __init__(
        self,
        spectrometer: "SpectrometerSession | None" = None,
        config: ProcessingConfig | None = None,
        parent: QObject | None = None,
    ) -> None:
        """Create the session and follow the λ axis of ``spectrometer``.

        If ``spectrometer`` is already connected, the ``Processor`` is built
        at once. The background is never persisted, so a ``config`` with
        ``background_mode="reference"`` starts as ``"none"`` (S4). The
        messages of the construction (S1, S2, S4) are kept in
        ``error_message`` and emitted with ``errorOccurred`` once the event
        loop runs, so the receivers connected right after construction get
        them.

        Args:
            spectrometer: Session whose ``info`` and ``infoChanged`` give the
                axis. ``None`` for tests, which use ``set_wavelength_axis()``.
            config: Initial configuration, for example from the preferences;
                ``None`` uses ``ProcessingConfig()``.
            parent: Qt parent.

        Raises:
            TypeError: If ``config`` is not a ``ProcessingConfig``.

        """
        super().__init__(parent)
        config = ProcessingConfig() if config is None else config
        _check_config(config)
        self._config = config
        self._background: BackgroundReference | None = None
        self._processor: Processor | None = None
        self._wavelength: np.ndarray | None = None
        self._error_message = ""

        messages: list[str] = []
        if config.background_mode == "reference":
            self._config = replace(config, background_mode="none")
            messages.append(BACKGROUND_CLEARED_MESSAGE)
            logger.warning("Arranque con background_mode='reference' sin fondo (S4)")
        if spectrometer is not None:
            spectrometer.infoChanged.connect(self._on_info_changed)
            info = spectrometer.info
            if info is not None:
                wavelength = _as_axis(info.wavelength_nm)
                config, processor, more = _build(wavelength, self._config, None)
                self._config, self._processor = config, processor
                self._wavelength = wavelength if processor is not None else None
                messages += more
        for message in messages:
            self._error_message = message
            QTimer.singleShot(
                0, self, functools.partial(self.errorOccurred.emit, message)
            )

    # -- properties ------------------------------------------------------------

    @property
    def state(self) -> "ProcessingSession.State":
        """``READY`` if there is a ``Processor``; otherwise ``NO_AXIS``."""
        if self._processor is None:
            return self.State.NO_AXIS
        return self.State.READY

    @property
    def config(self) -> ProcessingConfig:
        """Configuration in force, with its ``None`` values."""
        return self._config

    @property
    def processor(self) -> Processor | None:
        """``Processor`` in force; ``None`` in ``NO_AXIS``."""
        return self._processor

    @property
    def resolved(self) -> ResolvedConfig | None:
        """Shortcut to ``processor.resolved``; ``None`` in ``NO_AXIS``."""
        processor = self._processor
        return processor.resolved if processor is not None else None

    @property
    def background(self) -> BackgroundReference | None:
        """Reference background in force."""
        return self._background

    @property
    def error_message(self) -> str:
        """Last message sent with ``errorOccurred``."""
        return self._error_message

    # -- actions -------------------------------------------------------------------

    def set_config(self, config: ProcessingConfig) -> None:
        """Validate, rebuild the ``Processor`` and publish (S3).

        Does nothing if ``config`` equals the configuration in force. In
        ``NO_AXIS`` it only stores the configuration (validated without the
        axis, C1–C4, C8, and against the background, C9).

        Args:
            config: New configuration.

        Raises:
            TypeError: If ``config`` is not a ``ProcessingConfig``.
            ProcessingConfigError: If it is invalid for the axis (C5, C6) or
                asks for ``"reference"`` without a background (C9). Nothing
                changes.

        """
        _check_config(config)
        if config == self._config:
            return
        if config.background_mode == "reference" and self._background is None:
            raise ProcessingConfigError(
                MISSING_BACKGROUND_MESSAGE, field="background_mode"
            )
        processor = None
        if self._wavelength is not None:
            processor = Processor(self._wavelength, config, self._background)
        self._publish(config, self._background, processor, [])

    def preview(self, config: ProcessingConfig) -> ResolvedConfig | None:
        """Resolve ``config`` against the current axis without applying it.

        C9 is not checked: the background changes neither the band nor the
        derived values.

        Args:
            config: Configuration to try.

        Returns:
            The derived values and warnings, or ``None`` in ``NO_AXIS``.

        Raises:
            TypeError: If ``config`` is not a ``ProcessingConfig``.
            ProcessingConfigError: If the band does not fit the axis (C5, C6).

        """
        _check_config(config)
        processor = self._processor
        if processor is None:
            return None
        return config.resolve(processor.axis)

    def reset_band(self) -> None:
        """Go back to the automatic band (``min_opd_nm = max_opd_nm = None``)."""
        self.set_config(replace(self._config, min_opd_nm=None, max_opd_nm=None))

    def set_background(self, reference: BackgroundReference | None) -> None:
        """Replace or clear the reference background.

        With ``background_mode="reference"``, the ``Processor`` is rebuilt.
        Clearing it in that mode switches to ``"none"`` (S4).

        Args:
            reference: New background, captured with
                ``BackgroundReference.from_lines()``, or ``None`` to clear it.

        Raises:
            TypeError: If ``reference`` is not a ``BackgroundReference``.
            ProcessingInputError: If ``counts`` does not have ``n_pixels``
                values of the current axis.

        """
        if reference is None:
            if self._background is None:
                return
            config, messages = _clear_background(self._config)
            processor = self._processor
            if config is not self._config:  # it was "reference": S4
                processor, more = self._rebuild_for(config, None)
                messages += more
            self._publish(config, None, processor, messages)
            return
        if not isinstance(reference, BackgroundReference):
            msg = (
                f"reference must be BackgroundReference, got {type(reference).__name__}"
            )
            raise TypeError(msg)
        if reference is self._background:
            return
        wavelength = self._wavelength
        if wavelength is not None and reference.n_pixels != wavelength.size:
            msg = (
                f"El fondo tiene {reference.n_pixels} píxeles y el equipo "
                f"{wavelength.size}: hay que capturarlo de nuevo"
            )
            raise ProcessingInputError(msg)
        processor = self._processor
        if wavelength is not None and self._config.background_mode == "reference":
            processor = Processor(wavelength, self._config, reference)
        self._publish(self._config, reference, processor, [])

    @Slot(object)
    def set_wavelength_axis(self, wavelength_nm: ArrayLike | None) -> None:
        """Follow a new λ axis: rebuild, or go to ``NO_AXIS`` with ``None``.

        The session calls it on ``infoChanged``; it is public for the tests.
        A background of another length is cleared (S4). If the configuration
        does not fit the axis, the band is reset (S1); if not even that works,
        the state is ``NO_AXIS`` (S2). Errors arrive by ``errorOccurred``.

        Args:
            wavelength_nm: Calibrated wavelength of each pixel, increasing, or
                ``None`` without spectrometer.

        """
        self._follow_axis(wavelength_nm, camera_id=None)

    # -- internals -----------------------------------------------------------------

    @Slot(object)
    def _on_info_changed(self, info: SpectrometerInfo | None) -> None:
        if info is None:
            self._follow_axis(None, camera_id=None)
        else:
            self._follow_axis(info.wavelength_nm, camera_id=info.camera_id)

    def _follow_axis(
        self, wavelength_nm: ArrayLike | None, *, camera_id: str | None
    ) -> None:
        config, background = self._config, self._background
        if wavelength_nm is None:
            # Disconnected: the background stays for a reconnection.
            self._wavelength = None
            self._publish(config, background, None, [])
            return
        wavelength = _as_axis(wavelength_nm)
        messages: list[str] = []
        if background is not None and (
            background.n_pixels != wavelength.size
            or (camera_id is not None and background.camera_id != camera_id)
        ):
            logger.info("Equipo nuevo: se borra el fondo de %s", background.camera_id)
            config, messages = _clear_background(config)
            background = None
        config, processor, more = _build(wavelength, config, background)
        self._wavelength = wavelength if processor is not None else None
        self._publish(config, background, processor, messages + more)

    def _rebuild_for(
        self, config: ProcessingConfig, background: BackgroundReference | None
    ) -> tuple[Processor | None, list[str]]:
        if self._wavelength is None:
            return None, []
        try:
            return Processor(self._wavelength, config, background), []
        except ProcessingError as error:
            logger.exception("No se pudo reconstruir el Processor")
            self._wavelength = None
            return None, [NO_AXIS_MESSAGE.format(error=error)]

    def _publish(
        self,
        config: ProcessingConfig,
        background: BackgroundReference | None,
        processor: Processor | None,
        messages: list[str],
    ) -> None:
        old_config, old_background = self._config, self._background
        old_processor, old_state = self._processor, self.state
        self._config, self._background, self._processor = config, background, processor
        if processor is not None and processor is not old_processor:
            logger.debug("Processor nuevo: %s", processor.resolved.to_dict())
        if background is not old_background:
            self.backgroundChanged.emit(background)
        if config != old_config:
            self.configChanged.emit(config)
        if processor is not old_processor:
            self.processorChanged.emit(processor)
        if self.state is not old_state:
            self.stateChanged.emit(self.state)
        for message in messages:
            self._error_message = message
            self.errorOccurred.emit(message)


def _check_config(config: object) -> None:
    if not isinstance(config, ProcessingConfig):
        msg = f"config must be ProcessingConfig, got {type(config).__name__}"
        raise TypeError(msg)


def _as_axis(wavelength_nm: ArrayLike) -> np.ndarray:
    wavelength = np.array(wavelength_nm, dtype=np.float64)
    wavelength.flags.writeable = False
    return wavelength


def _clear_background(
    config: ProcessingConfig,
) -> tuple[ProcessingConfig, list[str]]:
    """S4: without a background, ``"reference"`` becomes ``"none"``."""
    if config.background_mode != "reference":
        return config, []
    logger.warning(BACKGROUND_CLEARED_MESSAGE)
    return replace(config, background_mode="none"), [BACKGROUND_CLEARED_MESSAGE]


def _build(
    wavelength: np.ndarray,
    config: ProcessingConfig,
    background: BackgroundReference | None,
) -> tuple[ProcessingConfig, Processor | None, list[str]]:
    """Build a ``Processor`` for a new axis, with the S1 and S2 fallbacks.

    Returns:
        The configuration in force (S1 resets the band), the ``Processor``
        (``None`` in S2) and the messages for the user.

    """
    try:
        return config, Processor(wavelength, config, background), []
    except ProcessingInputError as error:  # E1: unusable axis
        logger.exception("Eje λ inválido")
        return config, None, [NO_AXIS_MESSAGE.format(error=error)]
    except ProcessingConfigError as first_error:
        fallback = replace(config, min_opd_nm=None, max_opd_nm=None)
        if fallback == config:
            logger.exception("Ni la banda completa es válida para el eje")
            return config, None, [NO_AXIS_MESSAGE.format(error=first_error)]
        try:
            processor = Processor(wavelength, fallback, background)
        except ProcessingError as error:
            logger.exception("Ni la banda completa es válida para el eje")
            return config, None, [NO_AXIS_MESSAGE.format(error=error)]
        logger.warning("%s (%s)", BAND_RESET_MESSAGE, first_error)
        return fallback, processor, [BAND_RESET_MESSAGE]
