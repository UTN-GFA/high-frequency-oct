"""View of the processing: band, discretization, derived values and background.

The panel shows the draft of :class:`ProcessingEditor`, converts µm to nm at
the edge and calls the editor and session methods. It holds no logic of its
own beyond turning the fields into a ``ProcessingDraft``.
"""

import logging
from datetime import datetime

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from hfoct.live_view.config import MAX_CAPTURE_BLOCKS, MIN_CAPTURE_BLOCKS
from hfoct.live_view.draft import ProcessingDraft
from hfoct.live_view.errors import LiveViewError
from hfoct.live_view.pacing import CaptureProgress
from hfoct.live_view.session import LiveViewSession
from hfoct.live_view.units import NM_PER_UM, format_number, um
from hfoct.processing import MAX_LENGTH_OPD, BackgroundReference, ResolvedConfig

logger = logging.getLogger(__name__)

MODE_ITEMS = (
    ("none", "Sin resta", ""),
    (
        "reference",
        "Referencia",
        "Resta el fondo capturado con el brazo de muestra tapado",
    ),
    (
        "frame_mean",
        "Media por bloque",
        "Resta la media de cada bloque de 100 líneas. Solo si el reflector se "
        "mueve dentro del bloque; con el espejo quieto borra la señal",
    ),
)
NO_AXIS_TEXT = "Conecta el espectrómetro para ver los valores derivados"
ERROR_STYLE = "border: 1px solid #d32f2f;"
MAX_OPD_UM = 100_000.0
CAPTURED_TEXT = "Fondo capturado. Destapa el brazo de muestra."


def _spin(decimals: int, maximum: float, suffix: str = "") -> QDoubleSpinBox:
    spin = QDoubleSpinBox()
    spin.setDecimals(decimals)
    spin.setRange(0.0, maximum)
    spin.setSuffix(suffix)
    spin.setKeyboardTracking(True)
    return spin


def background_text(reference: BackgroundReference | None) -> str:
    """Describe the background in force for the panel.

    Args:
        reference: Background in force, or ``None``.

    Returns:
        For example ``"Fondo: 14:32 · 1000 líneas · int 90 µs · ltm 100 µs ·
        sim"``.

    """
    if reference is None:
        return "Fondo: sin capturar"
    try:
        when = datetime.fromisoformat(reference.captured_at).strftime("%H:%M")
    except ValueError:
        when = reference.captured_at
    settings = reference.settings
    return (
        f"Fondo: {when} · {format_number(reference.n_lines)} líneas · "
        f"int {settings.integration_time_us} µs · ltm {settings.line_time_us} µs · "
        f"{reference.camera_id}"
    )


def derived_lines(preview: ResolvedConfig) -> list[str]:
    """Derived values of a resolved configuration, as the panel shows them.

    Args:
        preview: Resolved draft.

    Returns:
        One text per line.

    """
    return [
        f"Paso: {format_number(preview.opd_step_nm, 1)} nm/bin "
        f"({format_number(preview.length_opd)} bins)",
        f"Resolución axial (FWHM): {um(preview.axial_resolution_nm, 2)} µm",
        f"OPD máxima: {um(preview.max_opd_limit_nm, 0)} µm "
        f"(prof. {um(preview.max_depth_nm, 0)} µm)",
        f"Bin natural {um(preview.natural_bin_nm, 2)} µm · piso de DC "
        f"{um(preview.dc_floor_nm, 1)} µm",
    ]


class ProcessingPanel(QWidget):
    """Band, discretization and derived values, plus the background box.

    Signals:
        captureRequested(): The user asked to capture the background.

    """

    captureRequested = Signal()

    def __init__(self, session: LiveViewSession, parent: QWidget | None = None) -> None:
        """Build the fields and follow the editor.

        Args:
            session: Live view session; the panel edits ``session.editor``.
            parent: Qt parent.

        """
        super().__init__(parent)
        self._session = session
        self._editor = session.editor
        self._updating = False
        self._exact: dict[QDoubleSpinBox, tuple[float, float]] = {}

        self.min_box = _spin(2, MAX_OPD_UM)
        self.min_auto = QCheckBox("auto (piso DC)")
        self.max_box = _spin(2, MAX_OPD_UM)
        self.max_auto = QCheckBox("auto")
        self.bins_radio = QRadioButton("bins")
        self.step_radio = QRadioButton("paso")
        self._mode_group = QButtonGroup(self)
        self._mode_group.addButton(self.bins_radio)
        self._mode_group.addButton(self.step_radio)
        self.bins_box = QSpinBox()
        self.bins_box.setRange(2, MAX_LENGTH_OPD)
        self.bins_auto = QCheckBox("auto")
        self.step_box = _spin(1, 1e7)
        self.step_box.setMinimum(0.1)
        self.dc_box = _spin(2, 100.0)
        self.dc_box.setSingleStep(0.5)
        self.fwhm_box = _spin(1, 1000.0)
        self.fwhm_auto = QCheckBox("auto")
        self.advanced_button = QToolButton()
        self.advanced_button.setText("▸ Avanzado")
        self.advanced_button.setCheckable(True)
        self.advanced_button.setAutoRaise(True)

        self.derived_label = QLabel()
        self.derived_label.setWordWrap(True)
        self.warnings_label = QLabel()
        self.warnings_label.setWordWrap(True)
        self.warnings_label.setStyleSheet("color: #ef6c00;")
        self.issue_label = QLabel()
        self.issue_label.setWordWrap(True)
        self.issue_label.setStyleSheet("color: #d32f2f;")
        self.message_label = QLabel()
        self.message_label.setWordWrap(True)
        self.apply_button = QPushButton("Aplicar")
        self.revert_button = QPushButton("Revertir")
        self.reset_band_button = QPushButton("Banda completa")

        self.background_box = BackgroundBox(session, self)
        self._layout_fields()
        self._connect()
        self._show_draft(self._editor.draft)
        self._show_preview()

    # -- layout --------------------------------------------------------------------

    def _layout_fields(self) -> None:
        band = QFormLayout()
        band.addRow("Mínima µm", _row(self.min_box, self.min_auto))
        band.addRow("Máxima µm", _row(self.max_box, self.max_auto))
        band.addRow("Discretización", _row(self.bins_radio, self.step_radio))
        band.addRow("Bins", _row(self.bins_box, self.bins_auto))
        band.addRow("Paso nm", self.step_box)
        self._advanced = QWidget()
        advanced = QFormLayout(self._advanced)
        advanced.setContentsMargins(0, 0, 0, 0)
        advanced.addRow("Factor DC", self.dc_box)
        advanced.addRow("FWHM fuente nm", _row(self.fwhm_box, self.fwhm_auto))
        self._advanced.setVisible(False)
        group = QGroupBox("Banda de análisis (OPD)")
        group_layout = QVBoxLayout(group)
        group_layout.addLayout(band)
        group_layout.addWidget(self.advanced_button)
        group_layout.addWidget(self._advanced)
        derived = QGroupBox("Derivados")
        derived_layout = QVBoxLayout(derived)
        derived_layout.addWidget(self.derived_label)
        derived_layout.addWidget(self.warnings_label)
        buttons = QHBoxLayout()
        for button in (self.apply_button, self.revert_button, self.reset_band_button):
            buttons.addWidget(button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(group)
        layout.addWidget(derived)
        layout.addWidget(self.issue_label)
        layout.addWidget(self.message_label)
        layout.addLayout(buttons)
        layout.addWidget(self.background_box)
        layout.addStretch(1)

    def _connect(self) -> None:
        for spin in (
            self.min_box,
            self.max_box,
            self.step_box,
            self.dc_box,
            self.fwhm_box,
        ):
            spin.valueChanged.connect(self._on_field_edited)
        self.bins_box.valueChanged.connect(self._on_field_edited)
        for box in (self.min_auto, self.max_auto, self.bins_auto, self.fwhm_auto):
            box.toggled.connect(self._on_field_edited)
        self.step_radio.toggled.connect(self._on_mode_toggled)
        self.advanced_button.toggled.connect(self._on_advanced_toggled)
        self.apply_button.clicked.connect(self._editor.apply)
        self.revert_button.clicked.connect(self._editor.revert)
        self.reset_band_button.clicked.connect(self._editor.reset_band)
        self.background_box.capture_button.clicked.connect(self.captureRequested)
        self._editor.draftChanged.connect(self._show_draft)
        self._editor.previewChanged.connect(self._on_preview_changed)
        self._editor.messageChanged.connect(self.message_label.setText)

    # -- actions -----------------------------------------------------------------------

    def focus_band(self, *, upper: bool = False) -> None:
        """Focus the minimum (or maximum) OPD field, for the «Editar la banda» notice.

        Args:
            upper: Focus the maximum instead of the minimum.

        """
        auto, box = (
            (self.max_auto, self.max_box) if upper else (self.min_auto, self.min_box)
        )
        auto.setChecked(False)
        box.setFocus()
        box.selectAll()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        """Apply the draft on Enter."""
        if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            if self.apply_button.isEnabled():
                self._editor.apply()
            return
        super().keyPressEvent(event)

    # -- editor -> fields -----------------------------------------------------------

    @Slot(object)
    def _show_draft(self, draft: ProcessingDraft) -> None:
        self._updating = True
        try:
            preview = self._editor.preview or self._editor.resolved
            self._set_optional(
                self.min_box, self.min_auto, draft.min_opd_nm, preview, "min"
            )
            self._set_optional(
                self.max_box, self.max_auto, draft.max_opd_nm, preview, "max"
            )
            step = draft.discretization == "step"
            self.step_radio.setChecked(step)
            self.bins_radio.setChecked(not step)
            self.bins_auto.setChecked(draft.length_opd is None)
            if draft.length_opd is not None:
                self.bins_box.setValue(draft.length_opd)
            elif preview is not None:
                self.bins_box.setValue(preview.length_opd)
            if draft.opd_step_nm is not None:
                self.step_box.setValue(draft.opd_step_nm)
            elif preview is not None:
                self.step_box.setValue(preview.opd_step_nm)
            self.dc_box.setValue(draft.dc_rejection_factor)
            self.fwhm_auto.setChecked(draft.source_fwhm_nm is None)
            if draft.source_fwhm_nm is not None:
                self.fwhm_box.setValue(draft.source_fwhm_nm)
            self._enable_fields()
        finally:
            self._updating = False

    def _set_optional(
        self,
        box: QDoubleSpinBox,
        auto: QCheckBox,
        value_nm: float | None,
        preview: ResolvedConfig | None,
        edge: str,
    ) -> None:
        auto.setChecked(value_nm is None)
        if value_nm is not None:
            self._set_um(box, value_nm)
        elif preview is not None:
            shown = preview.min_opd_nm if edge == "min" else preview.max_opd_nm
            self._set_um(box, shown)

    def _enable_fields(self) -> None:
        step = self.step_radio.isChecked()
        self.min_auto.setEnabled(not step)
        self.max_auto.setEnabled(not step)
        self.min_box.setEnabled(step or not self.min_auto.isChecked())
        self.max_box.setEnabled(step or not self.max_auto.isChecked())
        self.bins_box.setEnabled(not step and not self.bins_auto.isChecked())
        self.bins_auto.setEnabled(not step)
        self.step_box.setEnabled(step)
        self.fwhm_box.setEnabled(not self.fwhm_auto.isChecked())
        preview = self._editor.preview
        if preview is not None:
            self.max_box.setMaximum(max(preview.max_opd_limit_nm / NM_PER_UM, 1.0))

    @Slot(object)
    def _on_preview_changed(self, _preview: object) -> None:
        self._show_preview()

    def _show_preview(self) -> None:
        editor = self._editor
        preview = editor.preview
        if preview is not None:
            self.derived_label.setText("\n".join(derived_lines(preview)))
            self.warnings_label.setText("\n".join(f"(!) {w}" for w in preview.warnings))
            self._updating = True
            try:  # the automatic fields show the resolved values
                if self.min_auto.isChecked() and self.min_auto.isEnabled():
                    self._set_um(self.min_box, preview.min_opd_nm)
                if self.max_auto.isChecked() and self.max_auto.isEnabled():
                    self._set_um(self.max_box, preview.max_opd_nm)
                if self.bins_auto.isChecked() and self.bins_auto.isEnabled():
                    self.bins_box.setValue(preview.length_opd)
                self._enable_fields()
            finally:
                self._updating = False
        else:
            self.derived_label.setText(
                NO_AXIS_TEXT if editor.resolved is None and editor.issue is None else ""
            )
            self.warnings_label.setText("")
        self._show_issue()
        dirty = editor.dirty
        font = self.apply_button.font()
        font.setBold(dirty)
        self.apply_button.setFont(font)
        self.apply_button.setEnabled(editor.issue is None and dirty)

    def _issue_widget(self, field: str) -> QWidget | None:
        step = self.step_radio.isChecked()
        return {
            "min_opd_nm": self.min_box,
            "max_opd_nm": self.max_box,
            "length_opd": self.step_box if step else self.bins_box,
            "opd_step_nm": self.step_box,
            "dc_rejection_factor": self.dc_box,
            "source_fwhm_nm": self.fwhm_box,
            "background_mode": self.background_box.mode_box,
        }.get(field)

    def _show_issue(self) -> None:
        issue = self._editor.issue
        marked = self._issue_widget(issue[0]) if issue is not None else None
        for widget in (
            self.min_box,
            self.max_box,
            self.bins_box,
            self.step_box,
            self.dc_box,
            self.fwhm_box,
            self.background_box.mode_box,
        ):
            widget.setStyleSheet(ERROR_STYLE if widget is marked else "")
        self.issue_label.setText(issue[1] if issue is not None else "")

    # -- fields -> editor -----------------------------------------------------------

    @Slot()
    def _on_field_edited(self, *_args: object) -> None:
        if self._updating:
            return
        self._enable_fields()
        self._editor.edit(self.draft_from_fields())

    @Slot(bool)
    def _on_mode_toggled(self, step: bool) -> None:
        if self._updating:
            return
        if step:
            # The band becomes explicit with the resolved values.
            preview = self._editor.preview or self._editor.resolved
            self._updating = True
            try:
                self.min_auto.setChecked(False)
                self.max_auto.setChecked(False)
                if preview is not None:
                    self.step_box.setValue(preview.opd_step_nm)
            finally:
                self._updating = False
        self._on_field_edited()

    @Slot(bool)
    def _on_advanced_toggled(self, shown: bool) -> None:
        self._advanced.setVisible(shown)
        self.advanced_button.setText("▾ Avanzado" if shown else "▸ Avanzado")

    def _set_um(self, box: QDoubleSpinBox, value_nm: float) -> None:
        """Show a value in µm, remembering the exact nm behind the rounding."""
        box.setValue(value_nm / NM_PER_UM)
        self._exact[box] = (box.value(), value_nm)

    def _nm(self, box: QDoubleSpinBox) -> float:
        """Read a µm field in nm; an untouched field gives back its exact value.

        The field rounds to 0.01 µm: the automatic maximum (the OPD without
        aliasing) rounded up would fail C5 once made explicit.
        """
        shown, exact = self._exact.get(box, (None, 0.0))
        value = box.value()
        return exact if value == shown else value * NM_PER_UM

    def draft_from_fields(self) -> ProcessingDraft:
        """Read the fields into a draft, in nm.

        Returns:
            The draft; «auto» fields are ``None``.

        """
        step = self.step_radio.isChecked()
        min_auto = self.min_auto.isChecked() and not step
        max_auto = self.max_auto.isChecked() and not step
        return ProcessingDraft(
            min_opd_nm=None if min_auto else self._nm(self.min_box),
            max_opd_nm=None if max_auto else self._nm(self.max_box),
            discretization="step" if step else "bins",
            length_opd=None if self.bins_auto.isChecked() else self.bins_box.value(),
            opd_step_nm=self.step_box.value() if step else None,
            dc_rejection_factor=self.dc_box.value(),
            source_fwhm_nm=None
            if self.fwhm_auto.isChecked()
            else self.fwhm_box.value(),
        )


def _row(*widgets: QWidget) -> QWidget:
    container = QWidget()
    layout = QHBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    for widget in widgets:
        layout.addWidget(widget)
    layout.addStretch(1)
    return container


class BackgroundBox(QGroupBox):
    """Background subtraction: mode, background in force, capture and clear."""

    def __init__(self, session: LiveViewSession, parent: QWidget | None = None) -> None:
        """Build the controls and follow the session.

        Args:
            session: Live view session.
            parent: Qt parent.

        """
        super().__init__("Resta de fondo", parent)
        self._session = session
        self._editor = session.editor
        self._updating = False
        self.mode_box = QComboBox()
        for mode, label, description in MODE_ITEMS:
            self.mode_box.addItem(label, mode)
            if description:
                index = self.mode_box.count() - 1
                self.mode_box.setItemData(
                    index, description, Qt.ItemDataRole.ToolTipRole
                )
        self.background_label = QLabel()
        self.background_label.setWordWrap(True)
        self.capture_button = QPushButton("Capturar fondo…")
        self.clear_button = QPushButton("Borrar")
        form = QFormLayout()
        form.addRow("Modo", self.mode_box)
        buttons = QHBoxLayout()
        buttons.addWidget(self.capture_button)
        buttons.addWidget(self.clear_button)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.background_label)
        layout.addLayout(buttons)
        self.mode_box.currentIndexChanged.connect(self._on_mode_chosen)
        self.clear_button.clicked.connect(session.clear_background)
        processing = session.processing
        processing.configChanged.connect(self._refresh)
        processing.backgroundChanged.connect(self._refresh)
        session.stateChanged.connect(self._refresh)
        session.spectrometer.settingsChanged.connect(self._refresh)
        self._refresh()

    @Slot()
    def _refresh(self, *_args: object) -> None:
        processing = self._session.processing
        background = processing.background
        self._updating = True
        try:
            model = self.mode_box.model()
            reference_index = self.mode_box.findData("reference")
            model.item(reference_index).setEnabled(background is not None)
            self.mode_box.setCurrentIndex(
                self.mode_box.findData(processing.config.background_mode)
            )
        finally:
            self._updating = False
        text = background_text(background)
        settings = self._session.spectrometer.settings
        if background is not None and not background.matches(settings):
            text += " (desactualizado)"
        self.background_label.setText(text)
        running = self._session.state is LiveViewSession.State.RUNNING
        self.capture_button.setEnabled(running)
        self.clear_button.setEnabled(background is not None)

    @Slot(int)
    def _on_mode_chosen(self, index: int) -> None:
        if self._updating or index < 0:
            return
        self._editor.set_background_mode(self.mode_box.itemData(index))
        self._refresh()


class CaptureDialog(QDialog):
    """Background capture: cover the arm, choose the blocks, capture.

    Signals:
        captured(): The capture ended and the background was set.

    """

    captured = Signal()

    def __init__(self, session: LiveViewSession, parent: QWidget | None = None) -> None:
        """Build the dialog with the blocks of ``session.config``.

        Args:
            session: Live view session.
            parent: Qt parent.

        """
        super().__init__(parent)
        self.setWindowTitle("Captura del fondo")
        self._session = session
        self._started = False
        self._before: BackgroundReference | None = None
        self.blocks_box = QSpinBox()
        self.blocks_box.setRange(MIN_CAPTURE_BLOCKS, MAX_CAPTURE_BLOCKS)
        self.blocks_box.setValue(session.config.capture_blocks)
        self.estimate_label = QLabel()
        self.activate_box = QCheckBox("Activar la resta con este fondo")
        self.activate_box.setChecked(True)
        self.progress = QProgressBar()
        self.progress.setFormat("%v/%m")
        self.progress.setVisible(False)
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #d32f2f;")
        self.capture_button = QPushButton("Capturar")
        self.cancel_button = QPushButton("Cancelar")
        blocks = QHBoxLayout()
        blocks.addWidget(QLabel("2. Bloques a promediar"))
        blocks.addWidget(self.blocks_box)
        blocks.addWidget(self.estimate_label, 1)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.capture_button)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("1. Tapa el brazo de muestra."))
        layout.addLayout(blocks)
        layout.addWidget(self.activate_box)
        layout.addWidget(self.progress)
        layout.addWidget(self.error_label)
        layout.addLayout(buttons)
        self.blocks_box.valueChanged.connect(self._update_estimate)
        self.capture_button.clicked.connect(self.start_capture)
        self.cancel_button.clicked.connect(self.reject)
        session.captureChanged.connect(self._on_capture_changed)
        self._update_estimate()

    @Slot()
    def _update_estimate(self, *_args: object) -> None:
        n = self.blocks_box.value()
        stats = self._session.stats
        frame = self._session.last_frame
        lines = n * (frame.n_lines if frame is not None else 100)
        text = f"({format_number(lines)} líneas"
        if stats is not None and stats.achieved_hz:
            text += (
                f", unos {format_number(n / stats.achieved_hz, 1)} s a la tasa actual"
            )
        self.estimate_label.setText(text + ")")

    @Slot()
    def start_capture(self) -> None:
        """Start the capture with ``capture_background()``."""
        try:
            self._session.capture_background(
                self.blocks_box.value(), activate=self.activate_box.isChecked()
            )
        except LiveViewError as error:
            self.error_label.setText(str(error))
            return
        self._started = True
        self._before = self._session.processing.background
        self.error_label.setText("")
        self.capture_button.setEnabled(False)
        self.blocks_box.setEnabled(False)
        self.progress.setVisible(True)

    @Slot(object)
    def _on_capture_changed(self, progress: CaptureProgress | None) -> None:
        if not self._started:
            return
        if progress is not None:
            self.progress.setRange(0, progress.total)
            self.progress.setValue(progress.done)
            if progress.restarted:
                self.error_label.setText(
                    "Cambiaron los parámetros del sensor: la captura empezó de nuevo."
                )
            return
        self._started = False
        background = self._session.processing.background
        if background is not None and background is not self._before:
            self.captured.emit()
            self.accept()
        else:
            self.capture_button.setEnabled(True)
            self.blocks_box.setEnabled(True)
            self.error_label.setText(
                self._session.error_message or "La captura se canceló."
            )

    def reject(self) -> None:
        """Cancel the capture in progress and close."""
        if self._started:
            self._started = False
            self._session.cancel_capture()
        super().reject()

    def done(self, result: int) -> None:
        """Stop following the session when the dialog closes.

        Args:
            result: Dialog result.

        """
        try:
            self._session.captureChanged.disconnect(self._on_capture_changed)
        except RuntimeError, TypeError:
            logger.debug("captureChanged ya desconectada")
        super().done(result)
