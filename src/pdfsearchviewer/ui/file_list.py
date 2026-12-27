"""Left-hand list of PDFs and blank placeholder pages."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..binder import BlankPart, Part, blank_size_beside, page_spans
from ..page_numbers import to_display_page
from .fields import fit_field


def _span_text(span: tuple[int, int], offset: int = 0) -> str:
    start, end = span
    if start > end:
        return "无页面"
    start = to_display_page(start - 1, offset)
    end = to_display_page(end - 1, offset)
    if start == end:
        return f"第 {start} 页"
    return f"第 {start}–{end} 页"


def _item_text(part: Part, span: tuple[int, int], offset: int = 0) -> str:
    pages = _span_text(span, offset)
    if isinstance(part, BlankPart):
        return f"{pages}    空白页"
    return f"{pages}    {Path(part.path).name}"


def _item_tip(part: Part) -> str:
    if isinstance(part, BlankPart):
        return "逻辑占位页，不含文本。页码会计入，便于对齐图书页。可拖动到文件之间。"
    return part.path


class FileListPanel(QWidget):
    """Files open as one book. Add more, reorder, or insert a blank page between them."""

    add_requested = Signal()
    composition_changed = Signal()
    page_offset_changed = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._parts: list[Part] = []
        self._page_offset = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(4)

        title = QLabel("文件列表")
        title.setToolTip(
            "按此顺序合成一本。可一次添加多个 PDF，拖动或用上移、下移排序，"
            "并在文件之间插入空白页。"
        )
        root.addWidget(title)

        row1 = QHBoxLayout()
        row1.setSpacing(4)
        self.btn_add = QPushButton("添加…")
        self.btn_add.setToolTip("继续添加一个或多个 PDF，接在列表末尾。")
        self.btn_add.clicked.connect(self.add_requested.emit)
        self.btn_blank = QPushButton("空白页")
        self.btn_blank.setToolTip(
            "在所选条目下方插入一页空白。空白页只占页码，没有正文。未选择时加在末尾。"
        )
        self.btn_blank.clicked.connect(lambda: self.insert_blank(before=False))
        row1.addWidget(self.btn_add)
        row1.addWidget(self.btn_blank)

        row2 = QHBoxLayout()
        row2.setSpacing(4)
        self.btn_up = QPushButton("上移")
        self.btn_up.clicked.connect(self.move_up)
        self.btn_down = QPushButton("下移")
        self.btn_down.clicked.connect(self.move_down)
        self.btn_remove = QPushButton("移除")
        self.btn_remove.clicked.connect(self.remove_selected)
        row2.addWidget(self.btn_up)
        row2.addWidget(self.btn_down)
        row2.addWidget(self.btn_remove)
        root.addLayout(row1)
        root.addLayout(row2)

        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setDragEnabled(True)
        self.list.setAcceptDrops(True)
        self.list.setDropIndicatorShown(True)
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list.setToolTip("拖动条目排序。Delete 移除，Ctrl+上/下 移动。")
        row_h = max(18, self.list.fontMetrics().height() + 6)
        self.list.setMinimumHeight(row_h * 4 + 8)
        self.list.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.list.itemSelectionChanged.connect(self._sync_buttons)
        self.list.customContextMenuRequested.connect(self._context_menu)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.installEventFilter(self)
        self.list.viewport().installEventFilter(self)
        root.addWidget(self.list, stretch=1)

        offset_row = QHBoxLayout()
        offset_row.setSpacing(4)
        offset_label = QLabel("页码偏置")
        self.page_offset = QSpinBox()
        self.page_offset.setRange(-99999, 99999)
        self.page_offset.setValue(0)
        fit_field(self.page_offset, "-0000")
        offset_tip = (
            "图书页码 = 文件队列页（1-based）+ 偏置。可为负数。"
            "例如偏置 -1 时，队列第 2 页显示为 1，第 1 页显示为 0。"
            "界面上的页码均为偏置后的页码。"
        )
        offset_label.setToolTip(offset_tip)
        self.page_offset.setToolTip(offset_tip)
        self.page_offset.valueChanged.connect(self._on_page_offset_changed)
        offset_row.addWidget(offset_label)
        offset_row.addWidget(self.page_offset)
        offset_row.addStretch(1)
        root.addLayout(offset_row)
        self._sync_buttons()

    def page_offset_value(self) -> int:
        return int(self.page_offset.value())

    def set_page_offset(self, offset: int) -> None:
        """Set the offset without emitting ``page_offset_changed``."""
        value = int(offset)
        self._page_offset = value
        if self.page_offset.value() != value:
            self.page_offset.blockSignals(True)
            self.page_offset.setValue(value)
            self.page_offset.blockSignals(False)
        self._rebuild(select=self.list.currentRow())

    def _on_page_offset_changed(self, value: int) -> None:
        self._page_offset = int(value)
        self._rebuild(select=self.list.currentRow())
        self.page_offset_changed.emit(self._page_offset)

    def parts(self) -> list[Part]:
        return list(self._parts)

    def set_parts(self, parts: list[Part]) -> None:
        """Replace the list. Does not emit ``composition_changed``."""
        self._parts = list(parts)
        self._rebuild(select=0 if parts else -1)

    def add_parts(self, parts: list[Part]) -> None:
        """Append. Does not emit ``composition_changed``."""
        if not parts:
            return
        start = len(self._parts)
        self._parts.extend(parts)
        self._rebuild(select=start)

    def insert_blank(self, *, before: bool = False) -> None:
        row = self.list.currentRow()
        if row < 0:
            at = 0 if before else len(self._parts)
        else:
            at = row if before else row + 1
        width, height = blank_size_beside(self._parts, at)
        self._parts.insert(at, BlankPart(width, height))
        self._rebuild(select=at)
        self.composition_changed.emit()

    def move_up(self) -> None:
        row = self.list.currentRow()
        if row > 0:
            self.move_row(row, row - 1)

    def move_down(self) -> None:
        row = self.list.currentRow()
        if 0 <= row < len(self._parts) - 1:
            self.move_row(row, row + 1)

    def move_row(self, src: int, dest: int) -> None:
        """Move one entry so its new index is ``dest``. Drag-and-drop uses this too."""
        count = len(self._parts)
        if not (0 <= src < count):
            return
        dest = max(0, min(dest, count - 1))
        if src == dest:
            return
        part = self._parts.pop(src)
        self._parts.insert(dest, part)
        self._rebuild(select=dest)
        self.composition_changed.emit()

    def remove_selected(self) -> None:
        row = self.list.currentRow()
        if row < 0 or row >= len(self._parts):
            return
        del self._parts[row]
        next_row = min(row, len(self._parts) - 1)
        self._rebuild(select=next_row)
        self.composition_changed.emit()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 — Qt API
        if watched in (self.list, self.list.viewport()) and event.type() == QEvent.Type.Drop:
            self._accept_drop(event)
            return True
        if watched is self.list and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            if key == Qt.Key.Key_Delete:
                self.remove_selected()
                return True
            if ctrl and key == Qt.Key.Key_Up:
                self.move_up()
                return True
            if ctrl and key == Qt.Key.Key_Down:
                self.move_down()
                return True
        return super().eventFilter(watched, event)

    def _accept_drop(self, event) -> None:
        """Reorder ourselves. Qt's built-in row move corrupts the view on Windows."""
        src = self.list.currentRow()
        if src < 0:
            event.ignore()
            return
        pos = event.position().toPoint()
        index = self.list.indexAt(pos)
        if not index.isValid():
            dest = len(self._parts) - 1
        else:
            rect = self.list.visualRect(index)
            dest = index.row() + (1 if pos.y() >= rect.center().y() else 0)
            if src < dest:
                dest -= 1
            dest = max(0, min(dest, len(self._parts) - 1))
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()
        self.move_row(src, dest)

    def _rebuild(self, *, select: int) -> None:
        self.list.clear()
        spans = page_spans(self._parts)
        for part, span in zip(self._parts, spans):
            item = QListWidgetItem(_item_text(part, span, self._page_offset))
            item.setToolTip(_item_tip(part))
            self.list.addItem(item)
        if 0 <= select < self.list.count():
            self.list.setCurrentRow(select)
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        row = self.list.currentRow()
        count = len(self._parts)
        self.btn_up.setEnabled(row > 0)
        self.btn_down.setEnabled(0 <= row < count - 1)
        self.btn_remove.setEnabled(row >= 0)

    def _context_menu(self, pos) -> None:
        menu = QMenu(self)
        below = menu.addAction("在下方插入空白页")
        above = menu.addAction("在上方插入空白页")
        menu.addSeparator()
        up = menu.addAction("上移")
        down = menu.addAction("下移")
        menu.addSeparator()
        remove = menu.addAction("移除")
        row = self.list.currentRow()
        up.setEnabled(row > 0)
        down.setEnabled(0 <= row < len(self._parts) - 1)
        remove.setEnabled(row >= 0)
        chosen = menu.exec(self.list.mapToGlobal(pos))
        if chosen is below:
            self.insert_blank(before=False)
        elif chosen is above:
            self.insert_blank(before=True)
        elif chosen is up:
            self.move_up()
        elif chosen is down:
            self.move_down()
        elif chosen is remove:
            self.remove_selected()
