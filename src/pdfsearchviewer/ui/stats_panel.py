from __future__ import annotations

import html

from PySide6.QtCore import QSize, Qt, Signal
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

# 分组列最多大约 8 个汉字；更长的标签省略，悬停查看全文。
_GROUP_LABEL_CHARS = 8


def _hover_tip(label: str, count: int) -> str:
    """Full group label and count. Rich text so long labels wrap."""
    safe = html.escape(label).replace("\n", "<br>")
    return (
        '<table><tr><td width="360">'
        f"{safe}<br>数量：{count}"
        "</td></tr></table>"
    )


class _RowNumberHeader(QHeaderView):
    """Row-number column. Width follows the largest row label."""

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Vertical, parent)

    def sizeHint(self):
        hint = super().sizeHint()
        rows = max(self.count(), 1)
        text = self.fontMetrics().horizontalAdvance(str(rows))
        return QSize(max(hint.width(), text + 16), hint.height())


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

        self.table = QTableWidget(0, 2)
        self.table.setVerticalHeader(_RowNumberHeader(self.table))
        self.table.setHorizontalHeaderLabels(["分组", "数量"])
        self.table.setWordWrap(False)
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
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)

        self.clear_filter_btn_hint = QLabel("点击行筛选小窗；再点空白取消")
        self.clear_filter_btn_hint.setStyleSheet("color: #666; font-size: 11px;")
        self.clear_filter_btn_hint.setWordWrap(True)

        layout.addWidget(self.summary)
        layout.addLayout(top)
        layout.addWidget(self.table, stretch=1)
        layout.addWidget(self.clear_filter_btn_hint)

        self._hits: list[Hit] = []
        self._groups = []
        self._fitting = False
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
        self.table.setRowCount(len(self._groups))
        for i, g in enumerate(self._groups):
            tip = _hover_tip(g.label, g.count)
            label_item = QTableWidgetItem(g.label)
            label_item.setToolTip(tip)
            count_item = QTableWidgetItem(str(g.count))
            count_item.setToolTip(tip)
            count_item.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            self.table.setItem(i, 0, label_item)
            self.table.setItem(i, 1, count_item)
        self._apply_column_widths()

    def _column_bounds(self) -> tuple[int, int, int, int]:
        fm = self.table.fontMetrics()
        slack = 20
        group_min = fm.horizontalAdvance("分组") + slack
        group_max = fm.horizontalAdvance("中" * _GROUP_LABEL_CHARS) + slack
        count_min = fm.horizontalAdvance("数量") + slack
        count_max = max(count_min, fm.horizontalAdvance("000000") + slack)
        return group_min, group_max, count_min, count_max

    def _content_width(self, column: int) -> int:
        header = self.table.horizontalHeader()
        return max(self.table.sizeHintForColumn(column), header.sectionSizeHint(column))

    def _row_header_width(self) -> int:
        """Width of the row-number column, sized to the largest row label."""
        return self.table.verticalHeader().sizeHint().width()

    def _apply_column_widths(self) -> None:
        """Keep the count column readable; the group column fills the pane."""
        if self._fitting:
            return
        self._fitting = True
        try:
            group_min, _group_max, count_min, count_max = self._column_bounds()
            count_w = min(max(self._content_width(1), count_min), count_max)
            self.table.setColumnWidth(1, count_w)
            self.table.horizontalHeader().setMinimumSectionSize(group_min)
            # Pane width comes from the splitter; do not shrink-wrap the table.
            self.table.setMinimumWidth(0)
            row_w = self._row_header_width()
            chrome = self.table.frameWidth() * 2
            self.setMinimumWidth(group_min + count_min + row_w + chrome + 8)
        finally:
            self._fitting = False

    def _on_select(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            self.filter_requested.emit(None)
            return
        g = self._groups[rows[0].row()]
        self.filter_requested.emit(set(g.hit_ids))
