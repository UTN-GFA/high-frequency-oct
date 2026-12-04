"""Views of the acquisition: the *Medición* tab and its screens.

:class:`MeasurementView` stacks three screens and picks one by the state of
:class:`AcquisitionSession`: :class:`ConfigView` (configuration, presets and
plan), :class:`ProgressView` (with the :class:`BackgroundPrompt` panel) and
:class:`SummaryView`. The views hold no logic beyond building a
``MeasurementConfig`` from their fields: everything else is a call to the
session. They connect only bound methods, never lambdas that capture
``self``: a reference cycle would leave a ``QObject`` to the cyclic garbage
collector, which may run in any thread.
"""

import dataclasses
import logging
import math
import re
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from hfoct.acquisition.config import (
    ExplicitLineTimes,
    FixedDuration,
    FixedIntegration,
    FixedLines,
    FixedPeriods,
    FractionOfLineTime,
    FrequencyGrid,
    LineTimeMinus,
    MeasurementConfig,
)
from hfoct.acquisition.errors import (
    CONFIG_CODE,
    MeasurementConfigError,
    MeasurementError,
    PlanIssue,
)
from hfoct.acquisition.plan import MeasurementPlan
from hfoct.acquisition.runner import (
    MeasurementPhase,
    MeasurementProgress,
    MeasurementSummary,
    RunStatus,
    TakeResult,
    TakeStatus,
    _free_disk_bytes,
)
from hfoct.acquisition.session import AcquisitionSession
from hfoct.spectrometer import SpectrometerError
from hfoct.spectrometer.settings import INTEGRATION_TIME_RANGE_US, LINE_TIME_RANGE_US

logger = logging.getLogger(__name__)

State = AcquisitionSession.State

MAX_TABLE_ROWS = 2000
"""Rows of the plan table; a longer plan shows a note instead of the rest."""
LONG_TAKE_S = 10.0
"""«Cancelar ahora» asks for confirmation if the take in progress lasts longer."""
MAX_TAKE_SYMBOLS = 60
SECONDS_PER_MINUTE = 60
SECONDS_PER_HOUR = 3600
KB = 1000
NM_PER_MM = 1e6
ERROR_STYLE = "border: 1px solid #b00020;"
ERROR_COLOR = QColor("#f8d7da")
WARNING_COLOR = QColor("#fff3cd")

ROUNDING_TEXT = {
    "nearest": "Al más cercano",
    "down": "Hacia abajo",
    "up": "Hacia arriba",
}
ORDER_TEXT = {"consecutive": "Seguidas", "interleaved": "Intercaladas"}
AFTER_RETRIES_TEXT = {"skip": "saltear", "abort": "abortar"}
COMPRESSION_TEXT = {"none": "Ninguna", "gzip": "gzip"}
INTEGRATION_KINDS = ("fixed", "line_time_minus", "fraction")
INTEGRATION_TEXT = {
    "fixed": "Fija (µs)",
    "line_time_minus": "ltm − margen (µs)",
    "fraction": "Fracción de ltm",
}
LENGTH_KINDS = ("lines", "duration", "periods")
LENGTH_TEXT = {"lines": "Líneas", "duration": "Duración (s)", "periods": "Períodos"}
STATUS_TEXT = {
    RunStatus.COMPLETED: "completa",
    RunStatus.STOPPED: "detenida",
    RunStatus.CANCELLED: "cancelada",
    RunStatus.ABORTED: "abortada",
    RunStatus.FAILED: "fallida",
}
TAKE_STATUS_TEXT = {
    TakeStatus.OK: "ok",
    TakeStatus.OK_WITH_LOSS: "con pérdidas",
    TakeStatus.PROCESSING_FAILED: "falló el procesamiento",
    TakeStatus.SKIPPED: "salteada",
    TakeStatus.FAILED: "fallida",
}
PLAN_COLUMNS = (
    "#",
    "f (Hz)",
    "ltm pedido → aplicado",
    "int (µs)",
    "bit",
    "líneas",
    "rep.",
    "duración",
    "fondo",
)
NO_RAW_QUESTION = (
    "Sin la señal cruda no se podrá reprocesar la medición con otro fondo ni "
    "con otra banda. ¿Medir sin señal cruda?"
)


def ask_user(parent: QWidget | None, title: str, text: str) -> bool:
    """Ask a yes/no question in a modal dialog.

    The tests replace this function to answer without a dialog.

    Args:
        parent: Parent of the dialog.
        title: Title of the dialog.
        text: The question.

    Returns:
        Whether the user answered yes.

    """
    answer = QMessageBox.question(
        parent,
        title,
        text,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes


# -- formatting ----------------------------------------------------------------------


def number_text(value: float, decimals: int = 2) -> str:
    """Format with a decimal comma and without trailing zeros.

    Args:
        value: The number.
        decimals: Maximum decimals.

    Returns:
        For example ``"83,33"`` or ``"400"``.

    """
    text = f"{value:.{decimals}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text.replace(".", ",")


def duration_text(seconds: float) -> str:
    """Format a duration for the user.

    Args:
        seconds: Duration in s.

    Returns:
        ``"0,25 s"`` below 10 s, ``"54 s"`` below a minute, ``"m:ss"`` or
        ``"h:mm:ss"`` above, and ``"—"`` if not finite.

    """
    if not math.isfinite(seconds):
        return "—"
    if seconds < 10:  # noqa: PLR2004
        return f"{number_text(seconds, 2)} s"
    if seconds < SECONDS_PER_MINUTE:
        return f"{round(seconds)} s"
    total = round(seconds)
    hours, rest = divmod(total, SECONDS_PER_HOUR)
    minutes, secs = divmod(rest, SECONDS_PER_MINUTE)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def clock_text(seconds: float) -> str:
    """Format elapsed or remaining time as ``m:ss`` or ``h:mm:ss``.

    Args:
        seconds: Time in s.

    Returns:
        The text; ``"—"`` if not finite.

    """
    if not math.isfinite(seconds):
        return "—"
    total = max(0, round(seconds))
    hours, rest = divmod(total, SECONDS_PER_HOUR)
    minutes, secs = divmod(rest, SECONDS_PER_MINUTE)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def size_text(n_bytes: float) -> str:
    """Format a size in decimal units (kB, MB, GB, TB).

    Args:
        n_bytes: Size in B.

    Returns:
        For example ``"45,3 MB"``.

    """
    value = float(n_bytes)
    for unit in ("B", "kB", "MB", "GB"):
        if abs(value) < KB:
            return f"{number_text(value, 0 if unit == 'B' else 1)} {unit}"
        value /= KB
    return f"{number_text(value, 1)} TB"


def parse_numbers(text: str, field: str) -> tuple[float, ...]:
    """Parse a list of numbers typed by the user.

    Separators are ``;``, spaces and a comma followed by a space; a comma
    between digits is a decimal comma (``"83,33"``).

    Args:
        text: For example ``"1, 5, 10; 20 83,33"``.
        field: Configuration field, for the error.

    Returns:
        The numbers, in order.

    Raises:
        MeasurementConfigError: If a token is not a number, or the list is
            empty.

    """
    tokens = [t for t in re.split(r"[;\s]+", text.replace(", ", " ")) if t]
    tokens = [t.removesuffix(",") for t in tokens]
    values = []
    for token in tokens:
        try:
            values.append(float(token.replace(",", ".")))
        except ValueError:
            message = f"«{token}» no es un número"
            raise MeasurementConfigError(
                message, (PlanIssue(CONFIG_CODE, "error", message, field=field),)
            ) from None
    if not values:
        message = "La lista está vacía"
        raise MeasurementConfigError(
            message, (PlanIssue(CONFIG_CODE, "error", message, field=field),)
        )
    return tuple(values)


def numbers_text(values: tuple[float, ...]) -> str:
    """Inverse of :func:`parse_numbers`: ``"1; 5; 83,33"``.

    Args:
        values: The numbers.

    Returns:
        The text, separated by ``"; "``.

    """
    return "; ".join(number_text(v, 6) for v in values)


def notebook_text(folder: Path | str) -> str:
    """Line to open a measurement in a notebook.

    Args:
        folder: Folder of the measurement.

    Returns:
        ``load_measurement(r"<folder>")``.

    """
    return f'load_measurement(r"{folder}")'


def _issue_text(issue: PlanIssue) -> str:
    mark = "(✗)" if issue.is_error else "(!)"
    return f"{mark} {issue}"


# -- configuration -----------------------------------------------------------------


class ConfigView(QWidget):
    """Configuration screen: presets, fields, plan table, issues and «Iniciar».

    Every edit builds a ``MeasurementConfig`` and calls ``set_config()``; the
    plan comes back by ``planChanged``. A field that the configuration
    rejects is marked with the message of ``MeasurementConfigError.issues``,
    and «Iniciar medición» stays disabled.

    Signals:
        startRequested(): «Iniciar medición» was clicked.

    """

    startRequested = Signal()

    def __init__(
        self, session: AcquisitionSession, parent: QWidget | None = None
    ) -> None:
        """Build the screen and show the draft of the session.

        Args:
            session: The acquisition session.
            parent: Qt parent.

        """
        super().__init__(parent)
        self._session = session
        self._base = session.config
        self._loading = False
        self._applying = False
        self._draft_issues: tuple[PlanIssue, ...] = ()
        self.no_raw_confirmed = False
        self._build_widgets()
        self._build_layout()
        self._connect_signals()
        self._on_presets_changed(session.presets)
        self.data_root_edit.setText(session.data_root)
        self.load_config(session.config)
        self.show_plan(session.plan)

    # -- construction ------------------------------------------------------------

    def _build_widgets(self) -> None:  # noqa: PLR0915
        self.preset_box = QComboBox()
        self.preset_box.setEditable(True)
        self.preset_box.setMinimumContentsLength(16)
        self.preset_box.lineEdit().setPlaceholderText("nombre del preset")
        self.load_preset_button = QPushButton("Cargar")
        self.save_preset_button = QPushButton("Guardar")
        self.delete_preset_button = QPushButton("Borrar")
        self.import_button = QPushButton("Importar…")
        self.export_button = QPushButton("Exportar…")

        self.name_edit = QLineEdit()
        self.operator_edit = QLineEdit()
        self.description_edit = QLineEdit()

        self.grid_radio = QRadioButton("Frecuencias × líneas/período")
        self.list_radio = QRadioButton("Lista (µs)")
        self._sweep_group = QButtonGroup(self)
        self._sweep_group.addButton(self.grid_radio)
        self._sweep_group.addButton(self.list_radio)
        self.frequencies_edit = QLineEdit()
        self.frequencies_edit.setPlaceholderText("1; 5; 10; 1000")
        self.lpp_edit = QLineEdit()
        self.lpp_edit.setPlaceholderText("16")
        self.line_times_edit = QLineEdit()
        self.line_times_edit.setPlaceholderText("25; 100; 1000")
        self.rounding_box = _combo(ROUNDING_TEXT)

        self.integration_kind_box = _combo(INTEGRATION_TEXT)
        self.integration_value = QDoubleSpinBox()
        self.length_kind_box = _combo(LENGTH_TEXT)
        self.length_value = QDoubleSpinBox()
        self.length_value.setRange(0.0, 1e9)
        self.repetitions_box = QSpinBox()
        self.repetitions_box.setRange(1, 1000)
        self.order_box = _combo(ORDER_TEXT)
        self.gain_label = QLabel()
        self.settle_box = QDoubleSpinBox()
        self.settle_box.setRange(0.0, 60.0)
        self.settle_box.setDecimals(2)
        self.settle_box.setSuffix(" s")

        self.raw_check = QCheckBox("Señal cruda")
        self.peaks_check = QCheckBox("Picos")
        self.spectra_check = QCheckBox("Transformada")
        self.spectra_dtype_box = QComboBox()
        self.spectra_dtype_box.addItems(["float32", "float64"])
        self.times_check = QCheckBox("Tiempos")
        self.metadata_check = QCheckBox("Configuración")
        for always in (self.times_check, self.metadata_check):
            always.setChecked(True)
            always.setEnabled(False)
            always.setToolTip("Se guardan siempre")
        self.compression_box = _combo(COMPRESSION_TEXT)
        self.data_root_edit = QLineEdit()
        self.data_root_button = QPushButton("…")
        self.data_root_button.setToolTip("Elegir la carpeta de datos")

        self.band_label = QLabel()
        self.background_check = QCheckBox("Capturar fondo")
        self.retries_box = QSpinBox()
        self.retries_box.setRange(0, 100)
        self.after_retries_box = _combo(AFTER_RETRIES_TEXT)
        self.lost_lines_check = QCheckBox("Aceptar líneas perdidas")

        self.totals_label = QLabel()
        self.totals_label.setWordWrap(True)
        self.plan_table = QTableWidget(0, len(PLAN_COLUMNS))
        self.plan_table.setHorizontalHeaderLabels(list(PLAN_COLUMNS))
        self.plan_table.verticalHeader().setVisible(False)
        self.plan_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.plan_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.plan_table.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        self.issues_list = QListWidget()
        self.issues_list.setMaximumHeight(110)
        self.message_label = QLabel()
        self.message_label.setWordWrap(True)
        self.message_label.setStyleSheet("color: #b00020;")
        self.message_label.setVisible(False)
        self.start_button = QPushButton("Iniciar medición")

    def _build_layout(self) -> None:  # noqa: PLR0915
        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel("Preset"))
        preset_row.addWidget(self.preset_box, 1)
        for button in (
            self.load_preset_button,
            self.save_preset_button,
            self.delete_preset_button,
            self.import_button,
            self.export_button,
        ):
            preset_row.addWidget(button)

        ident_row = QHBoxLayout()
        for text, widget, stretch in (
            ("Nombre", self.name_edit, 1),
            ("Operador", self.operator_edit, 1),
            ("Descripción", self.description_edit, 2),
        ):
            ident_row.addWidget(QLabel(text))
            ident_row.addWidget(widget, stretch)

        sweep_group = QGroupBox("Line time")
        sweep = QFormLayout(sweep_group)
        sweep.addRow(self.grid_radio)
        sweep.addRow("f (Hz)", self.frequencies_edit)
        sweep.addRow("líneas/período", self.lpp_edit)
        sweep.addRow(self.list_radio)
        sweep.addRow("ltm (µs)", self.line_times_edit)
        sweep.addRow("Redondeo", self.rounding_box)

        point_group = QGroupBox("Por punto")
        point = QFormLayout(point_group)
        point.addRow(
            "Integración", _row(self.integration_kind_box, self.integration_value)
        )
        point.addRow("Largo", _row(self.length_kind_box, self.length_value))
        point.addRow("Repeticiones", _row(self.repetitions_box, self.order_box))
        point.addRow(self.gain_label)
        point.addRow("Espera tras cambiar", self.settle_box)

        save_group = QGroupBox("Guardar")
        save = QGridLayout(save_group)
        save.addWidget(self.raw_check, 0, 0)
        save.addWidget(self.peaks_check, 0, 1)
        save.addWidget(self.spectra_check, 1, 0)
        save.addWidget(self.spectra_dtype_box, 1, 1)
        save.addWidget(self.times_check, 2, 0)
        save.addWidget(self.metadata_check, 2, 1)
        save.addWidget(QLabel("Compresión"), 3, 0)
        save.addWidget(self.compression_box, 3, 1)
        save.addWidget(QLabel("Carpeta"), 4, 0)
        save.addWidget(_row(self.data_root_edit, self.data_root_button), 4, 1)

        background_group = QGroupBox("Procesamiento y fondo")
        background = QFormLayout(background_group)
        background.addRow(self.band_label)
        background.addRow(self.background_check)
        background.addRow(
            "Errores: reintentar", _row(self.retries_box, self.after_retries_box)
        )
        background.addRow(self.lost_lines_check)

        groups = QGridLayout()
        groups.addWidget(sweep_group, 0, 0)
        groups.addWidget(point_group, 0, 1)
        groups.addWidget(save_group, 1, 0)
        groups.addWidget(background_group, 1, 1)

        start_row = QHBoxLayout()
        start_row.addWidget(self.message_label, 1)
        start_row.addWidget(self.start_button)

        layout = QVBoxLayout(self)
        layout.addLayout(preset_row)
        layout.addLayout(ident_row)
        layout.addLayout(groups)
        layout.addWidget(self.totals_label)
        layout.addWidget(self.plan_table, 1)
        layout.addWidget(self.issues_list)
        layout.addLayout(start_row)

    def _connect_signals(self) -> None:
        for edit in (
            self.name_edit,
            self.operator_edit,
            self.description_edit,
            self.frequencies_edit,
            self.lpp_edit,
            self.line_times_edit,
        ):
            edit.textEdited.connect(self._on_edited)
        for box in (
            self.rounding_box,
            self.order_box,
            self.spectra_dtype_box,
            self.compression_box,
            self.after_retries_box,
        ):
            box.currentIndexChanged.connect(self._on_edited)
        for spin in (
            self.integration_value,
            self.length_value,
            self.repetitions_box,
            self.settle_box,
            self.retries_box,
        ):
            spin.valueChanged.connect(self._on_edited)
        for check in (
            self.peaks_check,
            self.spectra_check,
            self.background_check,
            self.lost_lines_check,
        ):
            check.toggled.connect(self._on_edited)
        self.grid_radio.toggled.connect(self._on_sweep_kind)
        self.raw_check.toggled.connect(self._on_raw_toggled)
        self.integration_kind_box.currentIndexChanged.connect(self._on_integration_kind)
        self.length_kind_box.currentIndexChanged.connect(self._on_length_kind)
        self.data_root_edit.editingFinished.connect(self._on_data_root_edited)
        self.data_root_button.clicked.connect(self._on_browse_data_root)
        self.load_preset_button.clicked.connect(self.load_selected_preset)
        self.save_preset_button.clicked.connect(self.save_current_preset)
        self.delete_preset_button.clicked.connect(self.delete_selected_preset)
        self.import_button.clicked.connect(self._on_import)
        self.export_button.clicked.connect(self._on_export)
        self.issues_list.itemClicked.connect(self._on_issue_clicked)
        self.start_button.clicked.connect(self._on_start_clicked)
        session = self._session
        session.configChanged.connect(self._on_config_changed)
        session.planChanged.connect(self.show_plan)
        session.presetsChanged.connect(self._on_presets_changed)
        session.dataRootChanged.connect(self.data_root_edit.setText)
        session.stateChanged.connect(self._update_start)

    # -- from the configuration to the fields ---------------------------------------

    def load_config(self, config: MeasurementConfig) -> None:
        """Show a configuration in the fields, without calling the session.

        Args:
            config: The configuration to show.

        """
        self._loading = True
        try:
            self._base = config
            self.name_edit.setText(config.name)
            self.operator_edit.setText(config.operator)
            self.description_edit.setText(config.description)
            sweep = config.sweep
            if isinstance(sweep, FrequencyGrid):
                self.grid_radio.setChecked(True)  # noqa: FBT003
                self.frequencies_edit.setText(numbers_text(sweep.frequencies_hz))
                self.lpp_edit.setText(numbers_text(sweep.lines_per_period))
            else:
                self.list_radio.setChecked(True)  # noqa: FBT003
                self.line_times_edit.setText(numbers_text(sweep.line_times_us))
            _select(self.rounding_box, config.line_time_rounding)
            self._show_integration(config.integration)
            self._show_length(config.length)
            self.repetitions_box.setValue(config.repetitions)
            _select(self.order_box, config.order)
            self.settle_box.setValue(config.settle_s)
            self.gain_label.setText(_gain_text(config))
            save = config.save
            self.raw_check.setChecked(save.raw)
            self.peaks_check.setChecked(save.peaks)
            self.spectra_check.setChecked(save.spectra)
            self.spectra_dtype_box.setCurrentText(save.spectra_dtype)
            _select(self.compression_box, save.compression)
            self.background_check.setChecked(config.background.capture)
            self.retries_box.setValue(config.errors.retries)
            _select(self.after_retries_box, config.errors.after_retries)
            self.lost_lines_check.setChecked(config.errors.accept_lost_lines)
            self._update_sweep_enabled()
        finally:
            self._loading = False
        self.no_raw_confirmed = False
        self._draft_issues = ()
        self._mark_fields(())

    def _show_integration(self, rule: object) -> None:
        box, value = self.integration_kind_box, self.integration_value
        if isinstance(rule, LineTimeMinus):
            _select(box, "line_time_minus")
            _configure_spin(value, 0, 2, LINE_TIME_RANGE_US[1])
            value.setValue(rule.margin_us)
        elif isinstance(rule, FractionOfLineTime):
            _select(box, "fraction")
            _configure_spin(value, 3, 0.001, 0.999)
            value.setValue(rule.fraction)
        else:
            _select(box, "fixed")
            _configure_spin(value, 0, *INTEGRATION_TIME_RANGE_US)
            value.setValue(getattr(rule, "integration_time_us", 1))

    def _show_length(self, rule: object) -> None:
        box, value = self.length_kind_box, self.length_value
        if isinstance(rule, FixedDuration):
            _select(box, "duration")
            _configure_spin(value, 3, 0.001, 1e6)
            value.setValue(rule.duration_s)
        elif isinstance(rule, FixedPeriods):
            _select(box, "periods")
            _configure_spin(value, 2, 0.01, 1e6)
            value.setValue(rule.periods)
        else:
            _select(box, "lines")
            _configure_spin(value, 0, 1, 1e9)
            value.setValue(getattr(rule, "n_lines", 400))

    # -- from the fields to the configuration ---------------------------------------

    def draft(self) -> MeasurementConfig:
        """Build the configuration of the fields.

        Fields without a control (gain, offset, caps, background lines…) keep
        the values of the last configuration loaded.

        Returns:
            The configuration.

        Raises:
            MeasurementConfigError: If a field is invalid; ``issues`` tells
                which.

        """
        base = self._base
        if self.grid_radio.isChecked():
            sweep: ExplicitLineTimes | FrequencyGrid = FrequencyGrid(
                parse_numbers(self.frequencies_edit.text(), "sweep"),
                parse_numbers(self.lpp_edit.text(), "sweep"),
            )
        else:
            sweep = ExplicitLineTimes(
                parse_numbers(self.line_times_edit.text(), "sweep")
            )
        return dataclasses.replace(
            base,
            name=self.name_edit.text(),
            operator=self.operator_edit.text(),
            description=self.description_edit.text(),
            sweep=sweep,
            line_time_rounding=_selected(self.rounding_box),
            integration=self._integration_rule(),
            length=self._length_rule(),
            repetitions=self.repetitions_box.value(),
            order=_selected(self.order_box),
            settle_s=self.settle_box.value(),
            save=dataclasses.replace(
                base.save,
                raw=self.raw_check.isChecked(),
                peaks=self.peaks_check.isChecked(),
                spectra=self.spectra_check.isChecked(),
                spectra_dtype=self.spectra_dtype_box.currentText(),
                compression=_selected(self.compression_box),
            ),
            background=dataclasses.replace(
                base.background, capture=self.background_check.isChecked()
            ),
            errors=dataclasses.replace(
                base.errors,
                retries=self.retries_box.value(),
                after_retries=_selected(self.after_retries_box),
                accept_lost_lines=self.lost_lines_check.isChecked(),
            ),
        )

    def _integration_rule(
        self,
    ) -> FixedIntegration | LineTimeMinus | FractionOfLineTime:
        kind = _selected(self.integration_kind_box)
        value = self.integration_value.value()
        cap = getattr(self._base.integration, "cap_us", None)
        if kind == "line_time_minus":
            return LineTimeMinus(margin_us=round(value), cap_us=cap)
        if kind == "fraction":
            return FractionOfLineTime(fraction=value, cap_us=cap)
        return FixedIntegration(round(value))

    def _length_rule(self) -> FixedLines | FixedDuration | FixedPeriods:
        kind = _selected(self.length_kind_box)
        value = self.length_value.value()
        if kind == "duration":
            return FixedDuration(value)
        if kind == "periods":
            return FixedPeriods(value)
        return FixedLines(round(value))

    def apply_draft(self) -> None:
        """Send the draft to the session, or mark the invalid fields."""
        if self._loading:
            return
        try:
            config = self.draft()
        except MeasurementConfigError as error:
            self._draft_issues = error.issues or (
                PlanIssue(CONFIG_CODE, "error", str(error)),
            )
            self._show_issues(self._session.plan)
            self._update_start()
            return
        self._draft_issues = ()
        if not self._session.editable:
            return
        self._applying = True
        try:
            self._session.set_config(config)
        finally:
            self._applying = False
        self._base = config
        self.gain_label.setText(_gain_text(config))
        self._show_issues(self._session.plan)
        self._update_start()

    # -- plan ------------------------------------------------------------------------

    def show_plan(self, plan: MeasurementPlan) -> None:
        """Show the totals, the table of takes and the issues of a plan.

        Args:
            plan: The plan of the draft.

        """
        estimate = plan.estimate
        totals = (
            f"{len(plan.takes)} tomas · lectura {duration_text(estimate.read_s)} · "
            f"total ≈ {duration_text(estimate.duration_s)} · "
            f"≈ {size_text(estimate.bytes_total)}"
        )
        free = _free_disk_bytes(Path(self._session.data_root))
        if free is not None:
            totals += f" (libres: {size_text(free)})"
        if plan.provisional:
            totals += " · provisional, sin equipo"
        self.totals_label.setText(totals)
        self.band_label.setText(_band_text(plan))
        self.background_check.setText(
            f"Capturar fondo ({len(plan.distinct_settings)} combin.)"
        )
        self._fill_table(plan)
        self._show_issues(plan)
        self._update_start()

    def _fill_table(self, plan: MeasurementPlan) -> None:
        takes = plan.takes[:MAX_TABLE_ROWS]
        durations = plan.estimate.take_duration_s
        flagged: dict[int, QColor] = {}
        for issue in plan.issues:
            color = ERROR_COLOR if issue.is_error else WARNING_COLOR
            for index in issue.takes:
                if flagged.get(index) is not ERROR_COLOR:
                    flagged[index] = color
        table = self.plan_table
        table.setUpdatesEnabled(False)  # noqa: FBT003
        table.clearSelection()
        table.setRowCount(len(takes))
        for row, take in enumerate(takes):
            point = take.point
            settings = point.settings
            cells = (
                str(take.index),
                number_text(point.frequency_hz, 3)
                if point.frequency_hz is not None
                else "—",
                f"{number_text(point.line_time_us_requested, 2)} → "
                f"{point.line_time_us} µs",
                str(point.integration_time_us),
                str(settings.bit_depth) if settings is not None else "—",
                str(point.n_lines),
                str(take.repetition + 1),
                duration_text(durations[take.index])
                if take.index < len(durations)
                else "—",
                f"b{point.background_key:02d}"
                if point.background_key is not None
                else "—",
            )
            color = flagged.get(take.index)
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if column:
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                if color is not None:
                    item.setBackground(QBrush(color))
                table.setItem(row, column, item)
        table.setUpdatesEnabled(True)  # noqa: FBT003

    def _show_issues(self, plan: MeasurementPlan) -> None:
        self.issues_list.clear()
        issues = self._draft_issues or plan.issues
        for issue in issues:
            item = QListWidgetItem(_issue_text(issue))
            item.setData(Qt.ItemDataRole.UserRole, list(issue.takes))
            if issue.is_error:
                item.setForeground(QBrush(QColor("#b00020")))
            self.issues_list.addItem(item)
        if len(plan.takes) > MAX_TABLE_ROWS and not self._draft_issues:
            self.issues_list.addItem(
                f"La tabla muestra las primeras {MAX_TABLE_ROWS} de "
                f"{len(plan.takes)} tomas"
            )
        self._mark_fields(issues)

    def _mark_fields(self, issues: tuple[PlanIssue, ...]) -> None:
        marked: dict[QWidget, list[str]] = {}
        for issue in issues:
            if not issue.is_error:
                continue
            for widget in self._widgets_of(issue.field):
                marked.setdefault(widget, []).append(issue.message)
        for widget in self._markable():
            messages = marked.get(widget)
            widget.setStyleSheet(ERROR_STYLE if messages else "")
            widget.setToolTip("\n".join(messages) if messages else "")

    def _markable(self) -> tuple[QWidget, ...]:
        return (
            self.name_edit,
            self.operator_edit,
            self.description_edit,
            self.frequencies_edit,
            self.lpp_edit,
            self.line_times_edit,
            self.integration_value,
            self.length_value,
            self.repetitions_box,
            self.settle_box,
            self.raw_check,
            self.background_check,
            self.retries_box,
            self.data_root_edit,
        )

    def _widgets_of(self, field: str | None) -> tuple[QWidget, ...]:
        if field is None:
            return ()
        root = field.split(".")[0]
        sweep = (
            (self.frequencies_edit, self.lpp_edit)
            if self.grid_radio.isChecked()
            else (self.line_times_edit,)
        )
        widgets: dict[str, tuple[QWidget, ...]] = {
            "name": (self.name_edit,),
            "operator": (self.operator_edit,),
            "description": (self.description_edit,),
            "sweep": sweep,
            "integration": (self.integration_value,),
            "length": (self.length_value,),
            "repetitions": (self.repetitions_box,),
            "settle_s": (self.settle_box,),
            "save": (self.raw_check,),
            "background": (self.background_check,),
            "errors": (self.retries_box,),
            "data_root": (self.data_root_edit,),
        }
        return widgets.get(root, ())

    @property
    def draft_ok(self) -> bool:
        """Whether the fields form a valid configuration."""
        return not self._draft_issues

    def _update_start(self, *_: object) -> None:
        session = self._session
        self.start_button.setEnabled(
            self.draft_ok and session.plan.ok and session.connected and session.editable
        )
        self.start_button.setToolTip(
            "" if session.connected else "Hay que conectar el espectrómetro"
        )

    def show_message(self, message: str) -> None:
        """Show an error of the session under the plan.

        Args:
            message: Text in Spanish; empty hides it.

        """
        self.message_label.setText(message)
        self.message_label.setVisible(bool(message))

    # -- slots -------------------------------------------------------------------------

    def _on_edited(self, *_: object) -> None:
        self.apply_draft()

    def _on_start_clicked(self, *_: object) -> None:
        self.startRequested.emit()

    def _on_sweep_kind(self, *_: object) -> None:
        self._update_sweep_enabled()
        self.apply_draft()

    def _update_sweep_enabled(self) -> None:
        grid = self.grid_radio.isChecked()
        self.frequencies_edit.setEnabled(grid)
        self.lpp_edit.setEnabled(grid)
        self.line_times_edit.setEnabled(not grid)

    def _on_integration_kind(self, *_: object) -> None:
        if self._loading:
            return
        kind = _selected(self.integration_kind_box)
        current = self._base.integration
        defaults = {
            "fixed": FixedIntegration(),
            "line_time_minus": LineTimeMinus(),
            "fraction": FractionOfLineTime(),
        }
        rule = current if _integration_kind(current) == kind else defaults[kind]
        self._loading = True
        try:
            self._show_integration(rule)
        finally:
            self._loading = False
        self.apply_draft()

    def _on_length_kind(self, *_: object) -> None:
        if self._loading:
            return
        kind = _selected(self.length_kind_box)
        current = self._base.length
        defaults = {
            "lines": FixedLines(),
            "duration": FixedDuration(),
            "periods": FixedPeriods(),
        }
        rule = current if _length_kind(current) == kind else defaults[kind]
        self._loading = True
        try:
            self._show_length(rule)
        finally:
            self._loading = False
        self.apply_draft()

    def _on_raw_toggled(self, checked: bool) -> None:  # noqa: FBT001
        if self._loading:
            return
        if not checked:
            if not ask_user(self, "Sin señal cruda", NO_RAW_QUESTION):
                self.raw_check.blockSignals(True)  # noqa: FBT003
                self.raw_check.setChecked(True)  # noqa: FBT003
                self.raw_check.blockSignals(False)  # noqa: FBT003
                return
            self.no_raw_confirmed = True
        else:
            self.no_raw_confirmed = False
        self.apply_draft()

    def _on_config_changed(self, config: object) -> None:
        if self._applying or not isinstance(config, MeasurementConfig):
            return
        self.load_config(config)

    def _on_presets_changed(self, names: list) -> None:
        current = self.preset_box.currentText()
        self.preset_box.blockSignals(True)  # noqa: FBT003
        self.preset_box.clear()
        self.preset_box.addItems([str(n) for n in names])
        self.preset_box.setCurrentText(current)
        self.preset_box.blockSignals(False)  # noqa: FBT003

    def _on_data_root_edited(self) -> None:
        text = self.data_root_edit.text().strip()
        if not text or text == self._session.data_root:
            return
        try:
            self._session.set_data_root(text)
        except (MeasurementError, OSError, RuntimeError) as error:
            self.show_message(str(error))
            self.data_root_edit.setText(self._session.data_root)
            return
        self.show_message("")

    def _on_browse_data_root(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Carpeta de datos", self._session.data_root
        )
        if folder:
            self.data_root_edit.setText(folder)
            self._on_data_root_edited()

    def load_selected_preset(self) -> None:
        """Load the preset named in the preset box."""
        try:
            self._session.load_preset(self.preset_box.currentText())
        except (MeasurementError, RuntimeError) as error:
            self.show_message(str(error))
            return
        self.show_message("")

    def save_current_preset(self) -> None:
        """Save the draft with the name of the preset box."""
        try:
            self._session.save_preset(self.preset_box.currentText())
        except MeasurementError as error:
            self.show_message(str(error))
            return
        self.show_message("")

    def delete_selected_preset(self) -> None:
        """Delete the preset named in the preset box, after confirming."""
        name = self.preset_box.currentText().strip()
        if not name or not ask_user(self, "Borrar preset", f"¿Borrar «{name}»?"):
            return
        try:
            self._session.delete_preset(name)
        except MeasurementError as error:
            self.show_message(str(error))
            return
        self.preset_box.setCurrentText("")
        self.show_message("")

    def _on_import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Importar preset", "", "Presets (*.json)"
        )
        if not path:
            return
        try:
            self._session.import_preset(path)
        except (MeasurementError, RuntimeError) as error:
            self.show_message(str(error))

    def _on_export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Exportar preset", f"{self._base.name}.json", "Presets (*.json)"
        )
        if not path:
            return
        try:
            self._session.export_preset(path)
        except MeasurementError as error:
            self.show_message(str(error))

    def _on_issue_clicked(self, item: QListWidgetItem) -> None:
        takes = item.data(Qt.ItemDataRole.UserRole) or []
        table = self.plan_table
        table.clearSelection()
        for index in takes:
            if index < table.rowCount():
                table.selectRow(index)
        if takes and takes[0] < table.rowCount():
            table.scrollToItem(table.item(takes[0], 0))


# -- background prompt and progress ---------------------------------------------------


class BackgroundPrompt(QFrame):
    """Non-modal panel with the question of the runner (cover or uncover the arm)."""

    def __init__(
        self, session: AcquisitionSession, parent: QWidget | None = None
    ) -> None:
        """Build the panel.

        Args:
            session: The acquisition session.
            parent: Qt parent.

        """
        super().__init__(parent)
        self._session = session
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setStyleSheet("BackgroundPrompt { background: #fff3cd; }")
        self.message_label = QLabel()
        self.message_label.setWordWrap(True)
        self.continue_button = QPushButton("Continuar")
        self.cancel_button = QPushButton("Cancelar medición")
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.continue_button)
        buttons.addWidget(self.cancel_button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.message_label)
        layout.addLayout(buttons)
        self.continue_button.clicked.connect(self._on_continue_clicked)
        self.cancel_button.clicked.connect(self._on_cancel_clicked)

    def show_message(self, message: str | None) -> None:
        """Show the question, or hide the panel with ``None``.

        Args:
            message: The question of the runner.

        """
        self.message_label.setText(message or "")
        self.setVisible(message is not None)

    def _on_continue_clicked(self, *_: object) -> None:
        self.accept()

    def _on_cancel_clicked(self, *_: object) -> None:
        self.reject()

    def accept(self) -> None:
        """«Continuar»: answer yes."""
        self._answer(ok=True)

    def reject(self) -> None:
        """«Cancelar medición»: answer no, which cancels."""
        self._answer(ok=False)

    def _answer(self, *, ok: bool) -> None:
        try:
            self._session.answer_prompt(ok)
        except RuntimeError:
            logger.debug("Respuesta fuera de una pregunta", exc_info=True)
        self.show_message(None)


class ProgressView(QWidget):
    """Progress screen: take in progress, totals, takes, warnings and buttons."""

    def __init__(
        self, session: AcquisitionSession, parent: QWidget | None = None
    ) -> None:
        """Build the screen.

        Args:
            session: The acquisition session.
            parent: Qt parent.

        """
        super().__init__(parent)
        self._session = session
        self._symbols: list[str] = []
        self.title_label = QLabel()
        font = self.title_label.font()
        font.setBold(True)
        self.title_label.setFont(font)
        self.prompt = BackgroundPrompt(session)
        self.prompt.setVisible(False)
        self.take_label = QLabel()
        self.take_bar = QProgressBar()
        self.total_bar = QProgressBar()
        self.total_bar.setRange(0, 1000)
        self.time_label = QLabel()
        self.written_label = QLabel()
        self.written_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.last_take_label = QLabel()
        self.takes_label = QLabel()
        self.takes_label.setWordWrap(True)
        self.warnings_label = QLabel("Avisos (0)")
        self.warnings_list = QListWidget()
        self.warnings_list.setMaximumHeight(100)
        self.stop_button = QPushButton("Detener tras esta toma")
        self.cancel_button = QPushButton("Cancelar ahora")

        bars = QFormLayout()
        bars.addRow("Toma", self.take_bar)
        bars.addRow("Total", self.total_bar)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.stop_button)
        buttons.addWidget(self.cancel_button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.title_label)
        layout.addWidget(self.prompt)
        layout.addWidget(self.take_label)
        layout.addLayout(bars)
        for widget in (
            self.time_label,
            self.written_label,
            self.last_take_label,
            self.takes_label,
            self.warnings_label,
            self.warnings_list,
        ):
            layout.addWidget(widget)
        layout.addStretch(1)
        layout.addLayout(buttons)

        self.stop_button.clicked.connect(self._on_stop_clicked)
        self.cancel_button.clicked.connect(self._on_cancel_clicked)
        session.stateChanged.connect(self._on_state_changed)
        session.progressChanged.connect(self.show_progress)
        session.takeFinished.connect(self._on_take)
        session.warningIssued.connect(self._on_warning)
        session.promptRequested.connect(self.prompt.show_message)

    def reset(self) -> None:
        """Clear the screen for a new measurement."""
        self._symbols = []
        self.title_label.setText(f"Midiendo: {self._session.config.name}")
        self.take_label.setText("Reservando el espectrómetro…")
        self.take_bar.setRange(0, 1)
        self.take_bar.setValue(0)
        self.take_bar.setFormat("")
        self.total_bar.setValue(0)
        self.total_bar.setFormat("0 %")
        self.time_label.clear()
        self.written_label.clear()
        self.last_take_label.setText("Última toma: —")
        self.takes_label.clear()
        self.warnings_list.clear()
        self.warnings_label.setText("Avisos (0)")
        self.prompt.show_message(None)

    def _on_state_changed(self, state: object) -> None:
        if state is State.STARTING:
            self.reset()
        elif state is State.STOPPING:
            self.take_label.setText(f"{self.take_label.text()} · deteniendo…")
        self.prompt.show_message(
            self._session.prompt_message if state is State.WAITING_USER else None
        )
        self.stop_button.setEnabled(state is State.RUNNING)
        self.cancel_button.setEnabled(
            state in {State.STARTING, State.WAITING_USER, State.RUNNING, State.STOPPING}
        )

    def show_progress(self, progress: MeasurementProgress) -> None:
        """Show a progress notification.

        Args:
            progress: The progress of the runner.

        """
        self.take_label.setText(self._take_text(progress))
        n_lines = max(progress.n_lines, 1)
        self.take_bar.setRange(0, n_lines)
        self.take_bar.setValue(min(progress.lines_read, n_lines))
        self.take_bar.setFormat(f"{progress.lines_read} / {progress.n_lines} líneas")
        total = progress.elapsed_s + progress.remaining_s
        fraction = progress.elapsed_s / total if total > 0 else 0.0
        self.total_bar.setValue(round(fraction * 1000))
        self.total_bar.setFormat(f"{round(fraction * 100)} %")
        self.time_label.setText(
            f"{clock_text(progress.elapsed_s)} transcurrido · "
            f"≈ {clock_text(progress.remaining_s)} restante"
        )
        folder = progress.folder if progress.folder is not None else "—"
        self.written_label.setText(
            f"Escrito {size_text(progress.bytes_written)} en {folder}"
        )
        if progress.attempt > 1 and progress.take_index is not None:
            retry = (
                f"{progress.take_index}⟳({progress.attempt}/"
                f"{self._session.config.errors.retries + 1})"
            )
            self.takes_label.setText(_symbols_text([*self._symbols, retry]))

    def _take_text(self, progress: MeasurementProgress) -> str:
        settings = progress.settings
        details = (
            f"ltm {settings.line_time_us} µs · int {settings.integration_time_us} µs "
            f"· {settings.bit_depth} bit"
            if settings is not None
            else ""
        )
        if progress.phase is MeasurementPhase.BACKGROUND:
            return f"Capturando fondo · {details}"
        if progress.take_index is None:
            return details or "Preparando…"
        parts = [f"Toma {progress.take_index + 1} de {progress.n_takes}"]
        takes = self._session.plan.takes
        if progress.take_index < len(takes):
            take = takes[progress.take_index]
            if take.point.frequency_hz is not None:
                parts.append(f"{number_text(take.point.frequency_hz, 3)} Hz")
            if details:
                parts.append(details)
            repetitions = self._session.plan.config.repetitions
            parts.append(f"rep. {take.repetition + 1}/{repetitions}")
        elif details:
            parts.append(details)
        return " · ".join(parts)

    def _on_take(self, result: TakeResult) -> None:
        self._symbols.append(f"{result.index}{_take_symbol(result)}")
        self.takes_label.setText(_symbols_text(self._symbols))
        rate = (
            f"ritmo {number_text(result.observed_line_time_us, 1)} µs "
            f"{'✓' if result.rate_ok else '⚠'}"
            if math.isfinite(result.observed_line_time_us)
            else "ritmo —"
        )
        edge = (
            f" · picos en el borde {number_text(result.edge_peak_fraction * 100, 1)} %"
            if math.isfinite(result.edge_peak_fraction)
            else ""
        )
        error = f" · {result.error}" if result.error else ""
        self.last_take_label.setText(
            f"Última toma: {TAKE_STATUS_TEXT[result.status]} · "
            f"{result.lost_lines} perdidas · {rate}{edge}{error}"
        )

    def _on_warning(self, message: str) -> None:
        self.warnings_list.addItem(message)
        self.warnings_label.setText(f"Avisos ({self.warnings_list.count()})")

    def _on_stop_clicked(self, *_: object) -> None:
        self.stop_after_take()

    def _on_cancel_clicked(self, *_: object) -> None:
        self.cancel_now()

    def stop_after_take(self) -> None:
        """«Detener tras esta toma»."""
        self._session.request_stop()

    def cancel_now(self) -> None:
        """«Cancelar ahora», confirming if the take in progress is long."""
        progress = self._session.progress
        durations = self._session.plan.estimate.take_duration_s
        index = progress.take_index if progress is not None else None
        long_take = (
            index is not None
            and index < len(durations)
            and durations[index] > LONG_TAKE_S
        )
        if long_take and not ask_user(
            self,
            "Cancelar la medición",
            "La toma en curso no se guardará. ¿Cancelar ahora?",
        ):
            return
        self._session.cancel()


# -- summary -----------------------------------------------------------------------


class SummaryView(QWidget):
    """Summary screen: result, counts, sizes, folder and notebook line.

    Signals:
        repeatRequested(): «Repetir con esta config.» was clicked.

    """

    repeatRequested = Signal()

    def __init__(
        self, session: AcquisitionSession, parent: QWidget | None = None
    ) -> None:
        """Build the screen.

        Args:
            session: The acquisition session.
            parent: Qt parent.

        """
        super().__init__(parent)
        self._session = session
        self._folder: Path | None = None
        self.header_label = QLabel()
        font = self.header_label.font()
        font.setBold(True)
        self.header_label.setFont(font)
        self.times_label = QLabel()
        self.counts_label = QLabel()
        self.counts_label.setWordWrap(True)
        self.bytes_label = QLabel()
        self.warnings_label = QLabel()
        self.warnings_label.setWordWrap(True)
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #b00020;")
        self.folder_label = QLabel()
        self.folder_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.open_folder_button = QPushButton("Abrir carpeta")
        self.copy_folder_button = QPushButton("Copiar")
        self.notebook_label = QLabel()
        self.notebook_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.copy_notebook_button = QPushButton("Copiar")
        self.new_button = QPushButton("Nueva medición")
        self.repeat_button = QPushButton("Repetir con esta config.")

        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder_label, 1)
        folder_row.addWidget(self.open_folder_button)
        folder_row.addWidget(self.copy_folder_button)
        notebook_row = QHBoxLayout()
        notebook_row.addWidget(QLabel("Notebook:"))
        notebook_row.addWidget(self.notebook_label, 1)
        notebook_row.addWidget(self.copy_notebook_button)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.new_button)
        buttons.addWidget(self.repeat_button)
        layout = QVBoxLayout(self)
        for widget in (
            self.header_label,
            self.times_label,
            self.counts_label,
            self.bytes_label,
            self.warnings_label,
            self.error_label,
        ):
            layout.addWidget(widget)
        layout.addLayout(folder_row)
        layout.addLayout(notebook_row)
        layout.addStretch(1)
        layout.addLayout(buttons)

        self.open_folder_button.clicked.connect(self.open_folder)
        self.copy_folder_button.clicked.connect(self.copy_folder)
        self.copy_notebook_button.clicked.connect(self.copy_notebook_line)
        self.new_button.clicked.connect(self._on_new_clicked)
        self.repeat_button.clicked.connect(self._on_repeat_clicked)
        session.finished.connect(self.show_summary)

    def show_summary(self, summary: MeasurementSummary) -> None:
        """Show the summary of a measurement.

        Args:
            summary: The summary of the runner.

        """
        self._folder = summary.folder
        status = STATUS_TEXT.get(summary.status, summary.status.value)
        self.header_label.setText(f"Medición terminada: {status}")
        estimate = summary.estimate
        estimated = (
            f"; estimado {duration_text(estimate.duration_s)}"
            if estimate is not None
            else ""
        )
        self.times_label.setText(
            f"{self._session.config.name} · {_time_of(summary.started_at)} → "
            f"{_time_of(summary.finished_at)} "
            f"({duration_text(summary.duration_s)}{estimated})"
        )
        self.counts_label.setText(_counts_text(summary))
        estimated_bytes = (
            f" (estimado {size_text(estimate.bytes_total)})"
            if estimate is not None
            else ""
        )
        self.bytes_label.setText(
            f"{size_text(summary.bytes_written)} escritos{estimated_bytes} · "
            f"{summary.lost_lines_total} líneas perdidas aceptadas"
        )
        stale = sum(1 for t in summary.takes if t.saved and t.background_stale)
        warnings = (
            f"Avisos: ritmo fuera de tolerancia en {summary.rate_warnings} tomas · "
            f"fondo desactualizado en {stale}"
        )
        if summary.warnings:
            warnings += f" · {len(summary.warnings)} aviso(s) de la ejecución"
        self.warnings_label.setText(warnings)
        self.error_label.setText(summary.error or "")
        self.error_label.setVisible(bool(summary.error))
        has_folder = summary.folder is not None
        self.folder_label.setText(str(summary.folder) if has_folder else "—")
        self.notebook_label.setText(
            notebook_text(summary.folder) if has_folder else "—"
        )
        for button in (
            self.open_folder_button,
            self.copy_folder_button,
            self.copy_notebook_button,
        ):
            button.setEnabled(has_folder)

    def _on_new_clicked(self, *_: object) -> None:
        self._session.new_measurement()

    def _on_repeat_clicked(self, *_: object) -> None:
        self.repeatRequested.emit()

    def open_folder(self) -> None:
        """Open the folder of the measurement in the file explorer."""
        if self._folder is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._folder)))

    def copy_folder(self) -> None:
        """Copy the folder of the measurement to the clipboard."""
        if self._folder is not None:
            QGuiApplication.clipboard().setText(str(self._folder))

    def copy_notebook_line(self) -> None:
        """Copy ``load_measurement(r"…")`` to the clipboard."""
        if self._folder is not None:
            QGuiApplication.clipboard().setText(notebook_text(self._folder))


# -- the tab ------------------------------------------------------------------------


class MeasurementView(QWidget):
    """The *Medición* tab: configuration, progress and summary in a stack."""

    def __init__(
        self, session: AcquisitionSession, parent: QWidget | None = None
    ) -> None:
        """Build the three screens and follow the state of the session.

        Args:
            session: The acquisition session.
            parent: Qt parent.

        """
        super().__init__(parent)
        self._session = session
        self.config_view = ConfigView(session)
        self.progress_view = ProgressView(session)
        self.summary_view = SummaryView(session)
        self.stack = QStackedWidget()
        for page in (self.config_view, self.progress_view, self.summary_view):
            self.stack.addWidget(page)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.stack)
        self.config_view.startRequested.connect(self.start_measurement)
        self.summary_view.repeatRequested.connect(self.start_measurement)
        session.stateChanged.connect(self._on_state_changed)
        session.errorOccurred.connect(self.config_view.show_message)
        self._on_state_changed(session.state)

    @property
    def session(self) -> AcquisitionSession:
        """The session the tab shows."""
        return self._session

    def start_measurement(self) -> None:
        """Start, asking first if the raw signal is not saved (V11)."""
        session = self._session
        no_raw = not session.config.save.raw
        if (
            no_raw
            and not self.config_view.no_raw_confirmed
            and not ask_user(self, "Sin señal cruda", NO_RAW_QUESTION)
        ):
            return
        if no_raw:
            self.config_view.no_raw_confirmed = True
        self.config_view.show_message("")
        try:
            session.start(confirm_no_raw=no_raw)
        except (MeasurementError, SpectrometerError, RuntimeError) as error:
            self.config_view.show_message(str(error))

    def _on_state_changed(self, state: object) -> None:
        if state is State.IDLE:
            self.stack.setCurrentWidget(self.config_view)
        elif state is State.FINISHED:
            self.stack.setCurrentWidget(self.summary_view)
        else:
            self.stack.setCurrentWidget(self.progress_view)


# -- helpers ------------------------------------------------------------------------


def _combo(options: dict[str, str]) -> QComboBox:
    box = QComboBox()
    for value, text in options.items():
        box.addItem(text, value)
    return box


def _select(box: QComboBox, value: str) -> None:
    index = box.findData(value)
    if index >= 0:
        box.setCurrentIndex(index)


def _selected(box: QComboBox) -> str:
    return str(box.currentData())


def _row(*widgets: QWidget) -> QWidget:
    container = QWidget()
    layout = QHBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    for widget in widgets:
        layout.addWidget(widget)
    return container


def _configure_spin(
    spin: QDoubleSpinBox, decimals: int, low: float, high: float
) -> None:
    spin.blockSignals(True)  # noqa: FBT003
    spin.setDecimals(decimals)
    spin.setRange(low, high)
    spin.setSingleStep(1 if decimals == 0 else 10.0 ** -min(decimals, 2))
    spin.blockSignals(False)  # noqa: FBT003


def _integration_kind(rule: object) -> str:
    if isinstance(rule, LineTimeMinus):
        return "line_time_minus"
    if isinstance(rule, FractionOfLineTime):
        return "fraction"
    return "fixed"


def _length_kind(rule: object) -> str:
    if isinstance(rule, FixedDuration):
        return "duration"
    if isinstance(rule, FixedPeriods):
        return "periods"
    return "lines"


def _gain_text(config: MeasurementConfig) -> str:
    if config.gain is None and config.offset is None:
        return "Ganancia/offset: los del panel"
    gain = config.gain if config.gain is not None else "panel"
    offset = config.offset if config.offset is not None else "panel"
    return f"Ganancia {gain} · offset {offset}"


def _band_text(plan: MeasurementPlan) -> str:
    resolved = plan.resolved
    if resolved is None:
        return "Banda: — (sin procesamiento)"
    low = number_text(resolved.min_opd_nm / NM_PER_MM, 2)
    high = number_text(resolved.max_opd_nm / NM_PER_MM, 2)
    return f"Banda {low}–{high} mm · {resolved.length_opd} bins"


def _take_symbol(result: TakeResult) -> str:
    if result.status in {TakeStatus.SKIPPED, TakeStatus.FAILED}:
        return "✗"
    if (
        result.status is not TakeStatus.OK
        or not result.rate_ok
        or result.background_stale
    ):
        return "⚠"
    return "✓"


def _symbols_text(symbols: list[str]) -> str:
    if len(symbols) <= MAX_TAKE_SYMBOLS:
        return "Tomas: " + " ".join(symbols)
    return "Tomas: … " + " ".join(symbols[-MAX_TAKE_SYMBOLS:])


def _counts_text(summary: MeasurementSummary) -> str:
    n = len(summary.takes)
    parts = [f"{summary.n_ok} ok"]
    if summary.n_skipped:
        parts.append(f"{summary.n_skipped} salteada(s)")
    failed = [t for t in summary.takes if t.status is TakeStatus.FAILED]
    if failed:
        parts.append(f"{len(failed)} fallida(s)")
    text = f"{n} tomas: " + ", ".join(parts)
    problems = [t for t in summary.takes if not t.saved and t.error]
    if problems:
        first = problems[0]
        text += f" (toma {first.index}: {first.error})"
    return text


def _time_of(stamp: str) -> str:
    # ISO 8601 with time zone: show date and time to the second.
    return stamp[:19].replace("T", " ")
