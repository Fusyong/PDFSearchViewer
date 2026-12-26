from __future__ import annotations

import html

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTabBar,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..models import Hit
from ..stats import group_hits, summary_counts

# Short tab titles so six groups fit the right pane. Tooltips name the comparison.
_GROUP_TABS: tuple[tuple[str, str, str], ...] = (
    ("text", "原文", "按原文形态比对"),
    ("normalized", "规范", "按规范化形态比对"),
    ("font", "字体", "按字体比对"),
    ("size", "字号", "按字号比对"),
    ("color", "字色", "按字色比对"),
    ("mark", "信息", "按信息比对"),
)
_FILTER_MARK = "＊"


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
_KEY_ROLE = Qt.ItemDataRole.UserRole + 2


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


class _GroupPane:
    """One grouping dimension: its table, sort, and current row filter."""

    def __init__(self, by: str, short: str, title: str):
        self.by = by
        self.short = short
        self.title = title
        self.groups = []
        self.selected_key: str | None = None
        self.selected_ids: set[int] | None = None
        self.sort_section = -1
        self.sort_order = Qt.SortOrder.AscendingOrder
        self.page = QWidget()
        layout = QVBoxLayout(self.page)
        layout.setContentsMargins(0, 0, 0, 0)
        self.table = _make_table()
        layout.addWidget(self.table)


class _FillTabBar(QTabBar):
    """Fill the pane when titles are short; stay shrinkable when the pane is dragged narrow."""

    def sizeHint(self):
        hint = super().sizeHint()
        parent = self.parentWidget()
        if parent is not None:
            hint.setWidth(max(hint.width(), parent.width()))
        return hint

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        hint.setWidth(0)
        return hint


def _make_table() -> QTableWidget:
    table = QTableWidget(0, 3)
    table.verticalHeader().setVisible(False)
    table.setHorizontalHeaderLabels(["序号", "分组", "数量"])
    table.setWordWrap(False)
    # 列比文字窄时右侧省略，悬停仍是全文；右栏拉宽后这一列跟着变宽。
    table.setTextElideMode(Qt.TextElideMode.ElideRight)
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
    header = table.horizontalHeader()
    header.setStretchLastSection(False)
    header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
    header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
    header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
    table.horizontalHeaderItem(0).setToolTip("原始顺序。点击此栏可恢复。")
    header.setSectionsClickable(True)
    header.setSortIndicatorShown(True)
    return table


class StatsPanel(QWidget):
    filter_requested = Signal(object)  # set[int] | None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        self._hits: list[Hit] = []
        self._syncing = False
        self._fitting = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self.summary = QLabel("命中: 0")
        self.summary.setWordWrap(True)

        self.heading = QLabel("分组比对")
        self.heading.setToolTip(
            "按当前命中分类，用来查看同类项目是否一致。"
            "点击一行，命中小窗只显示这一组，便于并排看。"
        )

        self.tabs = QTabWidget()
        self.tabs.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.tabs.setUsesScrollButtons(True)
        # Tighter padding so six titles, including ＊, fit the default right pane.
        self.tabs.setStyleSheet(
            "QTabBar::tab { padding: 4px 4px; margin: 0px; }"
        )
        bar = _FillTabBar()
        bar.setExpanding(True)
        bar.setElideMode(Qt.TextElideMode.ElideRight)
        self.tabs.setTabBar(bar)
        self._panes: list[_GroupPane] = []
        for by, short, title in _GROUP_TABS:
            pane = _GroupPane(by, short, title)
            pane.table.itemSelectionChanged.connect(self._on_select)
            pane.table.horizontalHeader().sectionClicked.connect(self._sort_by_section)
            self.tabs.addTab(pane.page, short)
            self.tabs.setTabToolTip(self.tabs.count() - 1, title)
            self._panes.append(pane)
        self.tabs.currentChanged.connect(self._on_tab_changed)

        self.clear_filter_btn_hint = QLabel(
            "点击一行，命中小窗只显示这一组，便于比对。"
            "再点空白取消本页。各标签页同时生效，取相交命中。"
        )
        self.clear_filter_btn_hint.setStyleSheet("color: #666; font-size: 11px;")
        self.clear_filter_btn_hint.setWordWrap(True)

        clear_row = QHBoxLayout()
        clear_row.setContentsMargins(0, 0, 0, 0)
        self.clear_filter_btn = QPushButton("显示全部")
        self.clear_filter_btn.setToolTip(
            "取消各标签页上的只看，命中小窗恢复显示当前列出的全部命中。"
        )
        self.clear_filter_btn.clicked.connect(self.clear_filters)
        self.clear_filter_btn.hide()
        clear_row.addWidget(self.clear_filter_btn)
        clear_row.addStretch(1)

        layout.addWidget(self.heading)
        layout.addWidget(self.tabs, stretch=1)
        layout.addWidget(self.clear_filter_btn_hint)
        layout.addLayout(clear_row)
        layout.addWidget(self.summary)

        self._apply_column_widths()

    @property
    def table(self) -> QTableWidget:
        """Table of the grouping tab now in front."""
        return self._current_pane().table

    def current_group_by(self) -> str:
        return self._current_pane().by

    def select_group(self, by: str) -> None:
        for i, pane in enumerate(self._panes):
            if pane.by == by:
                self.tabs.setCurrentIndex(i)
                return
        raise ValueError(f"unknown group by: {by}")

    def tab_titles(self) -> list[str]:
        return [self.tabs.tabText(i) for i in range(self.tabs.count())]

    def set_hits(self, hits: list[Hit]) -> None:
        self._hits = hits
        sc = summary_counts(hits)
        self.summary.setText(
            f"命中 {sc['total']}｜原文形态 {sc['unique_text']}｜"
            f"规范化 {sc['unique_normalized']}\n"
            f"字体 {sc['unique_font']}｜字号 {sc['unique_size']}｜"
            f"字色 {sc['unique_color']}\n"
            f"标记 {sc['marked']} 未标记 {sc['unmarked']}"
        )
        self._syncing = True
        try:
            for pane in self._panes:
                self._refresh_pane(pane)
                self._restore_selection(pane)
            self._refresh_tab_marks()
        finally:
            self._syncing = False
        self._apply_column_widths()
        self._emit_filter()

    def clear_filters(self) -> None:
        self._syncing = True
        try:
            for pane in self._panes:
                pane.selected_key = None
                pane.selected_ids = None
                pane.table.clearSelection()
            self._refresh_tab_marks()
        finally:
            self._syncing = False
        self._emit_filter()

    def _current_pane(self) -> _GroupPane:
        index = self.tabs.currentIndex()
        if index < 0:
            return self._panes[0]
        return self._panes[index]

    def _pane_for_table(self, table: QTableWidget) -> _GroupPane | None:
        for pane in self._panes:
            if pane.table is table:
                return pane
        return None

    def _pane_for_header(self, header) -> _GroupPane | None:
        for pane in self._panes:
            if pane.table.horizontalHeader() is header:
                return pane
        return None

    def _refresh_pane(self, pane: _GroupPane) -> None:
        pane.groups = group_hits(self._hits, pane.by) if self._hits else []
        table = pane.table
        # Sorting moves rows as items are inserted. Fill first, then sort.
        table.setSortingEnabled(False)
        table.clearSelection()
        table.setRowCount(len(pane.groups))
        for i, g in enumerate(pane.groups):
            tip = _hover_tip(g.label, g.count)
            order = i + 1
            id_item = _SortItem(str(order))
            id_item.setData(_SORT_ROLE, order)
            id_item.setToolTip("原始顺序")
            id_item.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            label_item = _SortItem(g.label)
            label_item.setData(_SORT_ROLE, _label_sort_key(pane.by, g.key, g.label))
            label_item.setData(_HIT_ROLE, list(g.hit_ids))
            label_item.setData(_KEY_ROLE, g.key)
            label_item.setToolTip(tip)
            count_item = _SortItem(str(g.count))
            count_item.setData(_SORT_ROLE, g.count)
            count_item.setToolTip(tip)
            count_item.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            table.setItem(i, 0, id_item)
            table.setItem(i, 1, label_item)
            table.setItem(i, 2, count_item)
        if pane.sort_section >= 0:
            table.sortItems(pane.sort_section, pane.sort_order)
            header = table.horizontalHeader()
            header.blockSignals(True)
            header.setSortIndicator(pane.sort_section, pane.sort_order)
            header.blockSignals(False)

    def _restore_selection(self, pane: _GroupPane) -> None:
        key = pane.selected_key
        if key is None:
            pane.selected_ids = None
            return
        table = pane.table
        for row in range(table.rowCount()):
            item = table.item(row, 1)
            if item is not None and item.data(_KEY_ROLE) == key:
                ids = item.data(_HIT_ROLE) or []
                pane.selected_ids = set(ids)
                table.selectRow(row)
                return
        pane.selected_key = None
        pane.selected_ids = None

    def _refresh_tab_marks(self) -> None:
        for i, pane in enumerate(self._panes):
            marked = pane.selected_key is not None
            title = f"{pane.short}{_FILTER_MARK}" if marked else pane.short
            self.tabs.setTabText(i, title)
            if marked:
                self.tabs.setTabToolTip(i, f"{pane.title}：正在只看这一组")
            else:
                self.tabs.setTabToolTip(i, pane.title)
        active = any(pane.selected_key is not None for pane in self._panes)
        self.clear_filter_btn.setVisible(active)

    def _sort_by_section(self, section: int) -> None:
        pane = self._pane_for_header(self.sender())
        if pane is None:
            return
        if (
            section == pane.sort_section
            and pane.sort_order == Qt.SortOrder.AscendingOrder
        ):
            order = Qt.SortOrder.DescendingOrder
        else:
            order = Qt.SortOrder.AscendingOrder
        pane.sort_section = section
        pane.sort_order = order
        header = pane.table.horizontalHeader()
        header.blockSignals(True)
        header.setSortIndicator(section, order)
        header.blockSignals(False)
        pane.table.sortItems(section, order)

    def _column_bounds(self) -> tuple[int, int, int, int]:
        fm = self.table.fontMetrics()
        slack = 20
        id_min = fm.horizontalAdvance("序号") + slack
        group_min = fm.horizontalAdvance("分组") + slack
        count_min = fm.horizontalAdvance("数量") + slack
        count_max = max(count_min, fm.horizontalAdvance("000000") + slack)
        return id_min, group_min, count_min, count_max

    def _content_width(self, column: int) -> int:
        table = self.table
        header = table.horizontalHeader()
        return max(table.sizeHintForColumn(column), header.sectionSizeHint(column))

    def _apply_column_widths(self) -> None:
        """Keep the sequence and count columns readable; the group column fills the pane."""
        if self._fitting:
            return
        self._fitting = True
        try:
            table = self.table
            id_min, group_min, count_min, count_max = self._column_bounds()
            id_w = max(self._content_width(0), id_min)
            count_w = min(max(self._content_width(2), count_min), count_max)
            table.setColumnWidth(0, id_w)
            table.setColumnWidth(2, count_w)
            table.horizontalHeader().setMinimumSectionSize(group_min)
            # Pane width comes from the splitter; do not shrink-wrap the table.
            table.setMinimumWidth(0)
            chrome = table.frameWidth() * 2
            self.setMinimumWidth(id_min + group_min + count_min + chrome + 8)
        finally:
            self._fitting = False

    def _on_tab_changed(self, _index: int) -> None:
        self._apply_column_widths()

    def resizeEvent(self, event) -> None:  # noqa: N802 — Qt API
        super().resizeEvent(event)
        self._apply_column_widths()

    def _on_select(self) -> None:
        if self._syncing:
            return
        table = self.sender()
        if not isinstance(table, QTableWidget):
            return
        pane = self._pane_for_table(table)
        if pane is None:
            return
        rows = table.selectionModel().selectedRows()
        if not rows:
            pane.selected_key = None
            pane.selected_ids = None
        else:
            item = table.item(rows[0].row(), 1)
            ids = item.data(_HIT_ROLE) if item is not None else None
            key = item.data(_KEY_ROLE) if item is not None else None
            if not ids or key is None:
                pane.selected_key = None
                pane.selected_ids = None
            else:
                pane.selected_key = str(key)
                pane.selected_ids = set(ids)
        self._refresh_tab_marks()
        self._emit_filter()

    def _emit_filter(self) -> None:
        chosen = [
            pane.selected_ids
            for pane in self._panes
            if pane.selected_ids is not None
        ]
        if not chosen:
            self.filter_requested.emit(None)
            return
        combined = set(chosen[0])
        for ids in chosen[1:]:
            combined &= ids
        self.filter_requested.emit(combined)


def _label_sort_key(by: str, key: str, label: str) -> str | float:
    """Sort key for the group column. Sizes compare as numbers."""
    if by == "size":
        first = key.split(" + ", 1)[0]
        try:
            return float(first)
        except ValueError:
            return label.casefold()
    return label.casefold()
