"""View of the *Vista en vivo* tab: controls, stats, notices, plots and panel.

``LiveView`` shows the properties of :class:`LiveViewSession` and calls its
methods; it draws each accepted frame and acknowledges it, so the session
returns the credit to the worker.
"""

import logging
import math
import time

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from hfoct.live_view.config import MAX_REFRESH_RATE_HZ, MIN_REFRESH_RATE_HZ
from hfoct.live_view.errors import LiveViewConfigError
from hfoct.live_view.frames import LiveFrame
from hfoct.live_view.monitor import (
    LiveStats,
    Notice,
    NoticeAction,
    NoticeKind,
    Severity,
)
from hfoct.live_view.plot_area import PlotArea, PlotsDialog
from hfoct.live_view.processing_panel import (
    CAPTURED_TEXT,
    CaptureDialog,
    ProcessingPanel,
)
from hfoct.live_view.session import LiveViewSession
from hfoct.live_view.units import MS_PER_S, format_number, um

logger = logging.getLogger(__name__)

WARNING_COLOR = "#ef6c00"
INFO_COLOR = "#546e7a"


def _ms(value: float | None) -> str:
    return f"{format_number(value)} ms" if value is not None else "—"


def stats_text(stats: LiveStats | None) -> str:
    """Performance line of the stats bar, as rich text.

    Args:
        stats: Last snapshot, or ``None`` outside ``RUNNING``.

    Returns:
        For example ``"Real 19,7 Hz · proc. 31 ms (p95 45) · dibujo 9 ms ·
        edad 48 ms · cobertura 20 %"``; the real rate in warning colour when
        it misses the target.

    """
    if stats is None:
        return ""
    achieved = (
        f"{format_number(stats.achieved_hz, 1)} Hz"
        if stats.achieved_hz is not None
        else "—"
    )
    if stats.below_target:
        achieved = f'<span style="color:{WARNING_COLOR}">{achieved}</span>'
    p95 = (
        f" (p95 {format_number(stats.processing_p95_ms)})"
        if stats.processing_p95_ms is not None
        else ""
    )
    coverage = (
        f"{format_number(100 * stats.coverage)} %"
        if stats.coverage is not None
        else "—"
    )
    return (
        f"Real {achieved} · proc. {_ms(stats.processing_ms)}{p95} · "
        f"dibujo {_ms(stats.gui_ms)} · edad {_ms(stats.age_ms)} · "
        f"cobertura {coverage}"
    )


def peak_text(frame: LiveFrame | None) -> str:
    """Peak of the last line in µm, with the depth (OPD/2) in parentheses.

    Args:
        frame: Last frame drawn.

    Returns:
        For example ``"Pico 1 980,3 µm (prof. 990,2)"``; empty without peak.

    """
    if frame is None or not frame.n_lines:
        return ""
    peak = float(frame.processed.peak_opd_nm[-1])
    if math.isnan(peak):
        return "Pico —"
    return f"Pico {um(peak)} µm (prof. {um(peak / 2)})"


class StatsBar(QWidget):
    """Start/stop, the target rate and the measured performance."""

    def __init__(self, session: LiveViewSession, parent: QWidget | None = None) -> None:
        """Build the controls and follow the session.

        Args:
            session: Live view session.
            parent: Qt parent.

        """
        super().__init__(parent)
        self._session = session
        self._updating = False
        self.start_button = QPushButton("▶ Iniciar")
        self.rate_box = QDoubleSpinBox()
        self.rate_box.setRange(MIN_REFRESH_RATE_HZ, MAX_REFRESH_RATE_HZ)
        self.rate_box.setDecimals(1)
        self.rate_box.setSuffix(" Hz")
        self.rate_box.setKeyboardTracking(False)
        self.period_label = QLabel()
        self.stats_label = QLabel()
        self.stats_label.setTextFormat(Qt.TextFormat.RichText)
        self.peak_label = QLabel()
        self.state_label = QLabel()
        self.state_label.setStyleSheet(f"color: {WARNING_COLOR};")
        top = QHBoxLayout()
        top.addWidget(self.start_button)
        top.addWidget(QLabel("Tasa"))
        top.addWidget(self.rate_box)
        top.addWidget(self.period_label)
        top.addWidget(self.state_label)
        top.addStretch(1)
        top.addWidget(self.peak_label)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 0)
        layout.addLayout(top)
        layout.addWidget(self.stats_label)
        self.start_button.clicked.connect(self._on_start_clicked)
        self.rate_box.valueChanged.connect(self._on_rate_edited)
        session.stateChanged.connect(self._on_state_changed)
        session.configChanged.connect(self._on_config_changed)
        session.statsChanged.connect(self._on_stats_changed)
        self._on_config_changed(session.config)
        self._on_state_changed(session.state)

    def show_frame(self, frame: LiveFrame) -> None:
        """Show the peak of the last line of a frame.

        Args:
            frame: Frame just drawn.

        """
        self.peak_label.setText(peak_text(frame))

    def show_message(self, text: str) -> None:
        """Show a passing message where the pause reason goes.

        Args:
            text: Message, or empty to clear it.

        """
        self.state_label.setText(text)

    @Slot()
    def _on_start_clicked(self) -> None:
        if self._session.state is LiveViewSession.State.IDLE:
            self._session.start()
        else:
            self._session.stop()

    @Slot(float)
    def _on_rate_edited(self, rate_hz: float) -> None:
        if self._updating:
            return
        try:
            self._session.set_refresh_rate(rate_hz)
        except LiveViewConfigError as error:
            self.state_label.setText(str(error))

    @Slot(object)
    def _on_state_changed(self, state: object) -> None:
        idle = state is LiveViewSession.State.IDLE
        self.start_button.setText("▶ Iniciar" if idle else "■ Detener")
        self.start_button.setEnabled(state is not LiveViewSession.State.STOPPING)
        self.state_label.setText(self._session.pause_text)

    @Slot(object)
    def _on_config_changed(self, config: object) -> None:
        rate = self._session.config.refresh_rate_hz
        self._updating = True
        try:
            self.rate_box.setValue(rate)
        finally:
            self._updating = False
        self.period_label.setText(f"(cada {format_number(MS_PER_S / rate)} ms)")

    @Slot(object)
    def _on_stats_changed(self, stats: LiveStats | None) -> None:
        self.stats_label.setText(stats_text(stats))


class NoticeBar(QWidget):
    """Notices in force, one per line, with the button of their action and «×».

    «×» hides a notice until its text changes.
    """

    def __init__(self, session: LiveViewSession, parent: QWidget | None = None) -> None:
        """Follow the notices of the session.

        Args:
            session: Live view session.
            parent: Qt parent.

        """
        super().__init__(parent)
        self._session = session
        self._dismissed: set[tuple[NoticeKind, str]] = set()
        self._handler = None
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(4, 0, 4, 0)
        self._layout.setSpacing(2)
        self.rows: list[QWidget] = []
        session.noticesChanged.connect(self._show)
        self._show(session.notices)

    def set_action_handler(self, handler: object) -> None:
        """Set the callable that runs the action of a notice.

        Args:
            handler: Called with the ``Notice`` whose button was clicked.

        """
        self._handler = handler

    @property
    def shown(self) -> list[Notice]:
        """Notices shown (not dismissed)."""
        return [
            notice
            for notice in self._session.notices
            if (notice.kind, notice.text) not in self._dismissed
        ]

    @Slot(object)
    def _show(self, notices: tuple[Notice, ...]) -> None:
        current = {(notice.kind, notice.text) for notice in notices}
        self._dismissed &= current
        for row in self.rows:
            self._layout.removeWidget(row)
            row.deleteLater()
        self.rows = []
        for notice in self.shown:
            row = self._row(notice)
            self._layout.addWidget(row)
            self.rows.append(row)
        self.setVisible(bool(self.rows))

    def _row(self, notice: Notice) -> QWidget:
        row = QWidget(self)
        color = WARNING_COLOR if notice.severity is Severity.WARNING else INFO_COLOR
        row.setStyleSheet(f"QLabel {{ color: {color}; }}")
        text = QLabel(
            f"(!) {notice.text}" if notice.severity is Severity.WARNING else notice.text
        )
        text.setWordWrap(True)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(text, 1)
        if notice.action is not None:
            button = QPushButton(notice.action.label)
            button.clicked.connect(lambda *_args, n=notice: self._run(n))
            layout.addWidget(button)
        close = QToolButton()
        close.setText("×")
        close.setToolTip("Ocultar hasta que cambie")
        close.clicked.connect(lambda *_args, n=notice: self._dismiss(n))
        layout.addWidget(close)
        return row

    def _run(self, notice: Notice) -> None:
        if self._handler is not None:
            self._handler(notice)

    def _dismiss(self, notice: Notice) -> None:
        self._dismissed.add((notice.kind, notice.text))
        self._show(self._session.notices)


class LiveView(QWidget):
    """The *Vista en vivo* tab: the plots in a column and the processing panel."""

    def __init__(self, session: LiveViewSession, parent: QWidget | None = None) -> None:
        """Build the tab and follow ``session``.

        Args:
            session: Live view session.
            parent: Qt parent.

        """
        super().__init__(parent)
        self._session = session
        self.stats_bar = StatsBar(session, self)
        self.notice_bar = NoticeBar(session, self)
        self.notice_bar.set_action_handler(self.run_action)
        self.plot_area = PlotArea(session, self)
        self.processing_panel = ProcessingPanel(session, self)
        self.plots_button = QPushButton("Gráficos…")
        self.collapse_button = QToolButton()
        self.collapse_button.setText("«")
        self.collapse_button.setToolTip("Plegar el panel de procesamiento")
        self.collapse_button.setCheckable(True)

        header = QHBoxLayout()
        header.addWidget(QLabel("<b>Procesamiento</b>"))
        header.addStretch(1)
        header.addWidget(self.collapse_button)
        scroll = QScrollArea()
        scroll.setWidget(self.processing_panel)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._side_content = QWidget()
        content = QVBoxLayout(self._side_content)
        content.setContentsMargins(0, 0, 0, 0)
        content.addWidget(scroll, 1)
        content.addWidget(self.plots_button)
        side = QWidget()
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(4, 0, 4, 4)
        side_layout.addLayout(header)
        side_layout.addWidget(self._side_content, 1)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(self.plot_area)
        self.splitter.addWidget(side)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.stats_bar)
        layout.addWidget(self.notice_bar)
        layout.addWidget(self.splitter, 1)

        session.frameReady.connect(self._on_frame)
        session.stateChanged.connect(self._on_state_changed)
        self.plots_button.clicked.connect(self.open_plots_dialog)
        self.processing_panel.captureRequested.connect(self.open_capture_dialog)
        self.collapse_button.toggled.connect(self._on_collapse)
        self._on_state_changed(session.state)

    @property
    def session(self) -> LiveViewSession:
        """The session shown."""
        return self._session

    @Slot(object)
    def _on_frame(self, frame: LiveFrame) -> None:
        try:
            self.plot_area.update_frame(frame)
            self.stats_bar.show_frame(frame)
        finally:
            self._session.acknowledge_frame(frame, time.perf_counter())

    @Slot(object)
    def _on_state_changed(self, state: object) -> None:
        paused = state is LiveViewSession.State.PAUSED
        self.plot_area.set_paused(self._session.pause_text if paused else None)

    @Slot(bool)
    def _on_collapse(self, collapsed: bool) -> None:
        self._side_content.setVisible(not collapsed)
        self.collapse_button.setText("»" if collapsed else "«")

    def run_action(self, notice: Notice) -> None:
        """Run the action suggested by a notice.

        Args:
            notice: Notice whose button was clicked.

        """
        match notice.action:
            case NoticeAction.CAPTURE_BACKGROUND:
                self.open_capture_dialog()
            case NoticeAction.USE_BACKGROUND:
                self._session.editor.set_background_mode("reference")
            case NoticeAction.EDIT_BAND:
                self.collapse_button.setChecked(False)
                upper = notice.kind is NoticeKind.EDGE_UPPER
                self.processing_panel.focus_band(upper=upper)
            case NoticeAction.LOWER_RATE:
                self.stats_bar.rate_box.setFocus()
                self.stats_bar.rate_box.selectAll()

    @Slot()
    def open_capture_dialog(self) -> CaptureDialog:
        """Open the background capture dialog (non-modal for the event loop).

        Returns:
            The dialog.

        """
        dialog = CaptureDialog(self._session, self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.captured.connect(self._on_captured)
        dialog.open()
        return dialog

    @Slot()
    def _on_captured(self) -> None:
        self.stats_bar.show_message(CAPTURED_TEXT)

    @Slot()
    def open_plots_dialog(self) -> PlotsDialog:
        """Open the dialog that chooses and orders the plots.

        Returns:
            The dialog.

        """
        dialog = PlotsDialog(self._session, self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()
        return dialog
