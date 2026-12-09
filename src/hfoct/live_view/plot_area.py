"""Layout of the plots (one column in the first deliverable) and its dialog."""

import logging
from dataclasses import replace

import pyqtgraph as pg
from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from hfoct.live_view.config import LiveViewConfig, PlotSlot
from hfoct.live_view.errors import LiveViewConfigError
from hfoct.live_view.frames import LiveFrame
from hfoct.live_view.plots import PLOT_TYPES, LivePlot, options_form
from hfoct.live_view.session import LiveViewSession
from hfoct.processing import ResolvedConfig

logger = logging.getLogger(__name__)

ERROR_TITLE = "Error: ver registro"


def slot_title(slot: PlotSlot) -> str:
    """Title of a slot, with the trace window when it has one.

    Args:
        slot: The slot.

    Returns:
        For example ``"Pico de cada línea (últimos 5 s)"``.

    """
    title = PLOT_TYPES[slot.kind].title
    window_s = getattr(slot.options, "window_s", None)
    if window_s is not None:
        title += f" (últimos {window_s:g} s)".replace(".", ",")
    return title


class _PlotBox(QWidget):
    """One plot with its header: title and the options button «⚙»."""

    def __init__(self, area: "PlotArea", slot: PlotSlot, plot: LivePlot) -> None:
        super().__init__(area)
        self.slot = slot
        self.plot = plot
        self.failed = False
        self._pause: str | None = None
        self.title_label = QLabel()
        self.title_label.setStyleSheet("font-weight: bold;")
        self.options_button = QToolButton()
        self.options_button.setText("⚙")
        self.options_button.setToolTip("Opciones del gráfico")
        self.options_button.clicked.connect(area.open_options)
        self.options_button.setProperty("slot_id", slot.slot_id)
        self.widget = pg.PlotWidget(plotItem=plot.item)
        header = QHBoxLayout()
        header.setContentsMargins(4, 2, 4, 0)
        header.addWidget(self.title_label)
        header.addStretch(1)
        header.addWidget(self.options_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(header)
        layout.addWidget(self.widget, 1)
        self.refresh_title()

    def set_slot(self, slot: PlotSlot) -> None:
        self.slot = slot
        self.refresh_title()

    def set_pause(self, reason: str | None) -> None:
        self._pause = reason
        self.plot.set_paused(reason)
        self.refresh_title()

    def set_failed(self) -> None:
        self.failed = True
        self.refresh_title()

    def refresh_title(self) -> None:
        text = slot_title(self.slot)
        if self.failed:
            text += f" — {ERROR_TITLE}"
        elif self._pause:
            text += f" — {self._pause}"
        self.title_label.setText(text)


class PlotArea(QWidget):
    """The visible plots, in one column, fed by the frames of the session.

    A plot whose ``update()`` raises is logged with its traceback, disabled
    and titled «Error: ver registro»; the others go on.
    """

    def __init__(self, session: LiveViewSession, parent: QWidget | None = None) -> None:
        """Build the plots of ``session.config``.

        Args:
            session: Live view session.
            parent: Qt parent.

        """
        super().__init__(parent)
        self._session = session
        self._boxes: list[_PlotBox] = []
        self._layout_key: tuple | None = None
        self._pause: str | None = None
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        session.configChanged.connect(self._on_config_changed)
        session.processing.processorChanged.connect(self._on_processor_changed)
        self._on_config_changed(session.config)

    # -- properties ------------------------------------------------------------

    @property
    def plots(self) -> list[LivePlot]:
        """Visible plots, in layout order."""
        return [box.plot for box in self._boxes]

    def box(self, slot_id: str) -> _PlotBox:
        """Return the box of a visible slot.

        Args:
            slot_id: Identifier of the slot.

        Returns:
            The box with the title, the options button and the plot.

        Raises:
            KeyError: If the slot is not visible.

        """
        for box in self._boxes:
            if box.slot.slot_id == slot_id:
                return box
        raise KeyError(slot_id)

    # -- drawing -------------------------------------------------------------------

    def update_frame(self, frame: LiveFrame) -> None:
        """Draw a frame in every visible plot that has not failed.

        Args:
            frame: Frame accepted by the session.

        """
        for box in self._boxes:
            if box.failed:
                continue
            try:
                box.plot.update(frame)
            except Exception:
                logger.exception("El gráfico %s falló y se desactiva", box.slot.slot_id)
                box.set_failed()

    def set_paused(self, reason: str | None) -> None:
        """Dim every plot with the reason of the pause, or restore them.

        Args:
            reason: Text of the pause, or ``None``.

        """
        self._pause = reason
        for box in self._boxes:
            box.set_pause(reason)

    def clear(self) -> None:
        """Empty every plot."""
        for box in self._boxes:
            box.plot.clear()

    # -- configuration ---------------------------------------------------------------

    @Slot(object)
    def _on_config_changed(self, config: LiveViewConfig) -> None:
        visible = config.visible_plots()
        key = (tuple((slot.slot_id, slot.kind) for slot in visible), config.antialias)
        if key != self._layout_key:
            self._rebuild(visible, antialias=config.antialias)
            self._layout_key = key
            return
        for box, slot in zip(self._boxes, visible, strict=True):
            if slot.options != box.plot.options:
                box.plot.set_options(slot.options)
            box.set_slot(slot)

    def _rebuild(self, slots: tuple[PlotSlot, ...], *, antialias: bool) -> None:
        for box in self._boxes:
            self._layout.removeWidget(box)
            box.deleteLater()
        self._boxes = []
        resolved = self._session.processing.resolved
        for slot in slots:
            plot = PLOT_TYPES[slot.kind](slot.options, antialias=antialias)
            plot.on_resolved(resolved)
            box = _PlotBox(self, slot, plot)
            box.set_pause(self._pause)
            self._layout.addWidget(box, 1)
            self._boxes.append(box)

    @Slot(object)
    def _on_processor_changed(self, _processor: object) -> None:
        resolved: ResolvedConfig | None = self._session.processing.resolved
        for box in self._boxes:
            box.plot.on_resolved(resolved)

    @Slot()
    def open_options(self) -> None:
        """Open the options of the plot whose «⚙» was clicked."""
        button = self.sender()
        slot_id = button.property("slot_id") if button is not None else None
        if slot_id is None:
            return
        dialog = PlotOptionsDialog(self._session, slot_id, self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()


class PlotOptionsDialog(QDialog):
    """Options of one plot, from the form generated by ``options_form()``."""

    def __init__(
        self, session: LiveViewSession, slot_id: str, parent: QWidget | None = None
    ) -> None:
        """Build the form of the slot's options.

        Args:
            session: Live view session.
            slot_id: Identifier of the slot.
            parent: Qt parent.

        """
        super().__init__(parent)
        self._session = session
        self._slot_id = slot_id
        slot = session.config.slot(slot_id)
        self.setWindowTitle(f"Opciones: {slot_title(slot)}")
        self.form = options_form(slot.options, self)
        self.error_label = QLabel()
        self.error_label.setStyleSheet("color: #d32f2f;")
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.form)
        layout.addWidget(self.error_label)
        layout.addWidget(buttons)

    def accept(self) -> None:
        """Apply the options with ``set_plot_options()`` and close."""
        try:
            self._session.set_plot_options(self._slot_id, self.form.options())
        except LiveViewConfigError as error:
            self.error_label.setText(str(error))
            return
        super().accept()


class PlotsDialog(QDialog):
    """Which plots are shown and their order, in one column (first deliverable)."""

    def __init__(self, session: LiveViewSession, parent: QWidget | None = None) -> None:
        """List the slots with a visibility check box and «Subir»/«Bajar».

        Args:
            session: Live view session.
            parent: Qt parent.

        """
        super().__init__(parent)
        self._session = session
        self.setWindowTitle("Gráficos")
        self.list = QListWidget()
        config = session.config
        ordered = sorted(config.plots, key=lambda s: (not s.visible, s.row, s.col))
        for slot in ordered:
            item = QListWidgetItem(slot_title(slot))
            item.setData(Qt.ItemDataRole.UserRole, slot.slot_id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if slot.visible else Qt.CheckState.Unchecked
            )
            self.list.addItem(item)
        self.up_button = QPushButton("Subir")
        self.down_button = QPushButton("Bajar")
        self.up_button.clicked.connect(self.move_up)
        self.down_button.clicked.connect(self.move_down)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        side = QVBoxLayout()
        side.addWidget(self.up_button)
        side.addWidget(self.down_button)
        side.addStretch(1)
        row = QHBoxLayout()
        row.addWidget(self.list, 1)
        row.addLayout(side)
        layout = QVBoxLayout(self)
        layout.addLayout(row)
        layout.addWidget(buttons)
        self.list.setCurrentRow(0)

    @Slot()
    def move_up(self) -> None:
        """Move the selected plot one place up."""
        self._move(-1)

    @Slot()
    def move_down(self) -> None:
        """Move the selected plot one place down."""
        self._move(1)

    def _move(self, step: int) -> None:
        row = self.list.currentRow()
        target = row + step
        if row < 0 or not 0 <= target < self.list.count():
            return
        item = self.list.takeItem(row)
        self.list.insertItem(target, item)
        self.list.setCurrentRow(target)

    def result_config(self) -> LiveViewConfig:
        """Return the configuration with the slots reordered in one column.

        Returns:
            The visible slots get rows 0, 1, … in list order; hidden ones keep
            row 0 (they are not laid out).

        """
        config = self._session.config
        slots = []
        row = 0
        for index in range(self.list.count()):
            item = self.list.item(index)
            slot = config.slot(item.data(Qt.ItemDataRole.UserRole))
            visible = item.checkState() == Qt.CheckState.Checked
            slots.append(
                replace(slot, visible=visible, row=row if visible else 0, col=0)
            )
            row += visible
        return replace(config, plots=tuple(slots))

    def accept(self) -> None:
        """Apply the layout with ``set_config()`` and close."""
        self._session.set_config(self.result_config())
        super().accept()
