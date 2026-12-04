"""ViewModel of the processing panel: the draft, its preview and «Aplicar».

``ProcessingEditor`` works in any state of the live view, even without a
spectrometer (then ``preview`` is ``None``). It follows the configuration and
the background of :class:`ProcessingSession`: a draft without changes is
replaced; one with changes is kept, with a message.
"""

import logging
from dataclasses import replace

from PySide6.QtCore import QObject, Signal, Slot

from hfoct.live_view.draft import ProcessingDraft
from hfoct.live_view.errors import LiveViewConfigError
from hfoct.processing import (
    BackgroundReference,
    ProcessingConfig,
    ProcessingConfigError,
    ProcessingSession,
    ResolvedConfig,
)

logger = logging.getLogger(__name__)

EXTERNAL_CHANGE_MESSAGE = "La configuración cambió desde otro lugar"


class ProcessingEditor(QObject):
    """Draft of the processing configuration, with its derived values.

    Signals:
        draftChanged(object): New draft (``ProcessingDraft``).
        previewChanged(object): New ``preview`` (``ResolvedConfig | None``);
            ``issue`` may have changed too.
        backgroundChanged(object): The background in force changed
            (``BackgroundReference | None``).
        messageChanged(str): ``message`` changed.

    """

    draftChanged = Signal(object)
    previewChanged = Signal(object)
    backgroundChanged = Signal(object)
    messageChanged = Signal(str)

    def __init__(
        self, processing: ProcessingSession, parent: QObject | None = None
    ) -> None:
        """Start with a draft equal to the configuration in force.

        Args:
            processing: Session to edit.
            parent: Qt parent.

        """
        super().__init__(parent)
        self._processing = processing
        self._base = processing.config
        self._draft = ProcessingDraft.from_config(processing.config)
        self._preview: ResolvedConfig | None = None
        self._issue: tuple[str, str] | None = None
        self._message = ""
        self._own_change = False
        processing.configChanged.connect(self._on_config_changed)
        processing.backgroundChanged.connect(self._on_background_changed)
        processing.processorChanged.connect(self._on_processor_changed)
        self._update_preview()

    # -- properties ------------------------------------------------------------

    @property
    def draft(self) -> ProcessingDraft:
        """Draft being edited."""
        return self._draft

    @property
    def preview(self) -> ResolvedConfig | None:
        """Derived values and warnings of the draft; ``None`` without axis or error."""
        return self._preview

    @property
    def issue(self) -> tuple[str, str] | None:
        """``(field, message)`` of the validation error of the draft, or ``None``."""
        return self._issue

    @property
    def dirty(self) -> bool:
        """Whether the draft differs from what is applied."""
        try:
            config = self._draft.to_config(self._processing.config.background_mode)
        except ProcessingConfigError, LiveViewConfigError:
            return True
        return config != self._processing.config

    @property
    def background_available(self) -> bool:
        """Whether there is a reference background (the ``reference`` mode needs it)."""
        return self._processing.background is not None

    @property
    def background(self) -> BackgroundReference | None:
        """Reference background in force."""
        return self._processing.background

    @property
    def config(self) -> ProcessingConfig:
        """Configuration in force."""
        return self._processing.config

    @property
    def resolved(self) -> ResolvedConfig | None:
        """Resolved configuration in force."""
        return self._processing.resolved

    @property
    def message(self) -> str:
        """Message for the user, such as an external change of the configuration."""
        return self._message

    # -- actions -------------------------------------------------------------------

    def edit(self, draft: ProcessingDraft) -> None:
        """Store the draft and compute ``preview`` and ``issue``.

        Args:
            draft: New draft.

        """
        self._draft = draft
        self._set_message("")
        self.draftChanged.emit(draft)
        self._update_preview()

    def apply(self) -> None:
        """Apply the draft with the background mode in force.

        On ``ProcessingConfigError`` or ``LiveViewConfigError`` the error is
        kept in ``issue`` and nothing changes.
        """
        processing = self._processing
        try:
            config = self._draft.to_config(processing.config.background_mode)
            self._own_change = True
            processing.set_config(config)
        except (ProcessingConfigError, LiveViewConfigError) as error:
            logger.info("No se aplicó la configuración: %s", error)
            self._issue = (error.field, str(error))
            self.previewChanged.emit(self._preview)
            return
        finally:
            self._own_change = False
        self._set_message("")
        # Keep the mode of the draft, with the values the config resolved to.
        self._reset_draft(processing.config)

    def revert(self) -> None:
        """Make the draft equal to the configuration in force."""
        self._set_message("")
        self._reset_draft(self._processing.config)

    def reset_band(self) -> None:
        """Go back to the automatic band and update the draft."""
        self._own_change = True
        try:
            self._processing.reset_band()
        finally:
            self._own_change = False
        self._draft = replace(
            self._draft,
            min_opd_nm=None,
            max_opd_nm=None,
            discretization="bins",
            opd_step_nm=None,
        )
        self._reset_draft(self._processing.config)

    def set_background_mode(self, mode: str) -> None:
        """Apply a background mode at once, keeping the rest of the configuration.

        Args:
            mode: ``"none"``, ``"reference"`` or ``"frame_mean"``.

        """
        processing = self._processing
        try:
            processing.set_config(replace(processing.config, background_mode=mode))
        except ProcessingConfigError as error:
            logger.info("No se cambió el modo de fondo: %s", error)
            self._issue = (error.field, str(error))
            self.previewChanged.emit(self._preview)

    # -- internals -----------------------------------------------------------------

    def _reset_draft(self, config: ProcessingConfig) -> None:
        self._base = config
        self._draft = ProcessingDraft.from_config(
            config,
            discretization=self._draft.discretization,
            resolved=self._processing.resolved,
        )
        self.draftChanged.emit(self._draft)
        self._update_preview()

    def _set_message(self, message: str) -> None:
        if message != self._message:
            self._message = message
            self.messageChanged.emit(message)

    def _update_preview(self) -> None:
        processing = self._processing
        preview: ResolvedConfig | None = None
        issue: tuple[str, str] | None = None
        try:
            config = self._draft.to_config(processing.config.background_mode)
            preview = processing.preview(config)
        except (ProcessingConfigError, LiveViewConfigError) as error:
            issue = (error.field, str(error))
        self._preview, self._issue = preview, issue
        self.previewChanged.emit(preview)

    @Slot(object)
    def _on_config_changed(self, config: ProcessingConfig) -> None:
        if self._own_change:
            return  # apply(), revert() or reset_band() update the draft themselves
        if _same_but_mode(self._base, config):
            self._base = config  # the draft does not hold the mode
            self._update_preview()
            return
        try:
            unchanged = self._draft.to_config(self._base.background_mode) == self._base
        except ProcessingConfigError, LiveViewConfigError:
            unchanged = False
        if unchanged:
            self._reset_draft(config)
            return
        self._base = config
        self._set_message(EXTERNAL_CHANGE_MESSAGE)
        self._update_preview()

    @Slot(object)
    def _on_background_changed(self, background: BackgroundReference | None) -> None:
        self.backgroundChanged.emit(background)

    @Slot(object)
    def _on_processor_changed(self, _processor: object) -> None:
        self._update_preview()


def _same_but_mode(old: ProcessingConfig, new: ProcessingConfig) -> bool:
    """Whether only ``background_mode`` changed: the draft does not hold it."""
    return replace(old, background_mode=new.background_mode) == new
