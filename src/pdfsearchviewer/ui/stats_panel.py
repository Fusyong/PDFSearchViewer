from __future__ import annotations

import html

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..models import Hit
from ..stats import group_hits, summary_counts

def _hover_tip(label: str, count: int) -> str:
    """Full group label and count. Rich text so long labels wrap."""
    safe = html.escape(label).replace("\n", "<br>")
    return (
        '<table><tr><td width="360">'
        f"{safe}<br>数量：{count}"
        "</td></tr></table>"
    )


_SORT_ROLE = Qt.ItemDataRole.UserRole
_HIT_ROLE = Qt.ItemDataRole.UserRole + 1


class _SortItem(QTableWidgetItem):
    """Sort by the value stored in UserRole, not by the displayed text."""

    def __lt__(self, other: QTableWidgetItem) -> bool:
        left = self.data(_SORT_ROLE)
        right = other.data(_SORT_ROLE) if isinstance(other, QTableWidgetItem) else None
        if left is None or right is None:
            return super().__lt__(other)
        try:
            return left < right
        except TypeError:
            return str(left) < str(right)


class StatsPanel(QWidget):
    filter_requested = Signal(object)  # set[int] | None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self.summary = QLabel("命中: 0")
        self.summary.setWordWrap(True)
        self.group_by = QComboBox()
        self.group_by.addItem("按原文形态", "text")
        self.group_by.addItem("按规范化形态", "normalized")
        self.group_by.addItem("按字体", "font")
        self.group_by.addItem("按字号", "size")
        self.group_by.addItem("按字色", "color")
        self.group_by.addItem("按信息", "mark")
        self.group_by.currentIndexChanged.connect(self._refresh_table)

        top = QHBoxLayout()
        top.addWidget(QLabel("分组"))
        top.addWidget(self.group_by, stretch=1)

        self.table = QTableWidget(0, 3)
        self.table.verticalHeader().setVisible(False)
        self.table.setHorizontalHeaderLabels(["序号", "分组", "数量"])
        self.table.setWordWrap(False)
        # 列比文字窄时右侧省略，悬停仍是全文；右栏拉宽后这一列跟着变宽。
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.table.itemSelectionChanged.connect(self._on_select)
        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeaderItem(0).setToolTip("原始顺序。点击此栏可恢复。")
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.sectionClicked.connect(self._sort_by_section)

        self.clear_filter_btn_hint = QLabel("点击行筛选小窗；再点空白取消")
        self.clear_filter_btn_hint.setStyleSheet("color: #666; font-size: 11px;")
        self.clear_filter_btn_hint.setWordWrap(True)

        layout.addLayout(top)
        layout.addWidget(self.table, stretch=1)
        layout.addWidget(self.clear_filter_btn_hint)
        layout.addWidget(self.summary)

        self._hits: list[Hit] = []
        self._groups = []
        self._fitting = False
        self._sort_section = -1
        self._sort_order = Qt.SortOrder.AscendingOrder
        self._apply_column_widths()

    def set_hits(self, hits: list[Hit]) -> None:
        self._hits = hits
        sc = summary_counts(hits)
        self.summary.setText(
            f"命中 {sc['total']}｜原文形态 {sc['unique_text']}｜"
            f"规范化 {sc['unique_normalized']}｜字体 {sc['unique_font']}｜"
            f"字号 {sc['unique_size']}｜字色 {sc['unique_color']}\n"
            f"标记 {sc['marked']} 未标记 {sc['unmarked']}"
        )
        self._refresh_table()

    def _refresh_table(self) -> None:
        by = self.group_by.currentData()
        self._groups = group_hits(self._hits, by) if self._hits else []
        # Sorting moves rows as items are inserted. Fill first, then sort.
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(self._groups))
        for i, g in enumerate(self._groups):
            tip = _hover_tip(g.label, g.count)
            order = i + 1
            id_item = _SortItem(str(order))
            id_item.setData(_SORT_ROLE, order)
            id_item.setToolTip("原始顺序")
            id_item.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            label_item = _SortItem(g.label)
            label_item.setData(_SORT_ROLE, _label_sort_key(by, g.key, g.label))
            label_item.setData(_HIT_ROLE, list(g.hit_ids))
            label_item.setToolTip(tip)
            count_item = _SortItem(str(g.count))
            count_item.setData(_SORT_ROLE, g.count)
            count_item.setToolTip(tip)
            count_item.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            self.table.setItem(i, 0, id_item)
            self.table.setItem(i, 1, label_item)
            self.table.setItem(i, 2, count_item)
        if self._sort_section >= 0:
            self.table.sortItems(self._sort_section, self._sort_order)
            header = self.table.horizontalHeader()
            header.blockSignals(True)
            header.setSortIndicator(self._sort_section, self._sort_order)
            header.blockSignals(False)
        self._apply_column_widths()

    def _sort_by_section(self, section: int) -> None:
        if (
            section == self._sort_section
            and self._sort_order == Qt.SortOrder.AscendingOrder
        ):
            order = Qt.SortOrder.DescendingOrder
        else:
            order = Qt.SortOrder.AscendingOrder
        self._sort_section = section
        self._sort_order = order
        header = self.table.horizontalHeader()
        header.blockSignals(True)
        header.setSortIndicator(section, order)
        header.blockSignals(False)
        self.table.sortItems(section, order)

    def _column_bounds(self) -> tuple[int, int, int]:
        fm = self.table.fontMetrics()
        slack = 20
        id_min = fm.horizontalAdvance("序号") + slack
        group_min = fm.horizontalAdvance("分组") + slack
        count_min = fm.horizontalAdvance("数量") + slack
        count_max = max(count_min, fm.horizontalAdvance("000000") + slack)
        return id_min, group_min, count_min, count_max

    def _content_width(self, column: int) -> int:
        header = self.table.horizontalHeader()
        return max(self.table.sizeHintForColumn(column), header.sectionSizeHint(column))

    def _apply_column_widths(self) -> None:
        """Keep the sequence and count columns readable; the group column fills the pane."""
        if self._fitting:
            return
        self._fitting = True
        try:
            id_min, group_min, count_min, count_max = self._column_bounds()
            id_w = max(self._content_width(0), id_min)
            count_w = min(max(self._content_width(2), count_min), count_max)
            self.table.setColumnWidth(0, id_w)
            self.table.setColumnWidth(2, count_w)
            self.table.horizontalHeader().setMinimumSectionSize(group_min)
            # Pane width comes from the splitter; do not shrink-wrap the table.
            self.table.setMinimumWidth(0)
            chrome = self.table.frameWidth() * 2
            self.setMinimumWidth(id_min + group_min + count_min + chrome + 8)
        finally:
            self._fitting = False

    def _on_select(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            self.filter_requested.emit(None)
            return
        item = self.table.item(rows[0].row(), 1)
        ids = item.data(_HIT_ROLE) if item is not None else None
        if not ids:
            self.filter_requested.emit(None)
            return
        self.filter_requested.emit(set(ids))


def _label_sort_key(by: str, key: str, label: str) -> str | float:
    """Sort key for the group column. Sizes compare as numbers."""
    if by == "size":
        try:
            return float(key)
        except ValueError:
            return label.casefold()
    return label.casefold()
