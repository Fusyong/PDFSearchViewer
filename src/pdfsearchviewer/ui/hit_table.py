"""Sortable table of the hits currently shown in the aggregation view."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent, QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLabel,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..hit_geometry import HitGeometry, format_measure, geometry_tooltip_lines, measure_hit
from ..models import CharInfo, Hit
from ..normalize import color_to_hex
from ..page_numbers import to_display_page
from ..stats import mark_label
from .hit_detail_bar import tooltip_html

_HIT_ROLE = Qt.ItemDataRole.UserRole
_SORT_ROLE = Qt.ItemDataRole.UserRole + 1

COL_HIT = 0
COL_ENTRY = 1
COL_BOOK_PAGE = 2
COL_PDF_PAGE = 3
COL_CROSS = 4
COL_TEXT = 5
COL_NORMALIZED = 6
COL_FONT = 7
COL_SIZE = 8
COL_COLOR = 9
COL_HEAD = 10
COL_TAIL = 11
COL_TOP = 12
COL_BOTTOM = 13
COL_LENGTH = 14
COL_HEIGHT = 15
COL_LINES = 16
COL_MARK = 17

# Short values. Default width follows the header or the cell, not 100 px.
_COMPACT_COLUMNS = (
    COL_HIT,
    COL_ENTRY,
    COL_BOOK_PAGE,
    COL_PDF_PAGE,
    COL_CROSS,
    COL_SIZE,
    COL_COLOR,
    COL_HEAD,
    COL_TAIL,
    COL_TOP,
    COL_BOTTOM,
    COL_LENGTH,
    COL_HEIGHT,
    COL_LINES,
)
# Leftover width. 原文 gets two shares; the others get one each.
_FLEX_COLUMNS = (COL_TEXT, COL_NORMALIZED, COL_FONT, COL_MARK)
_FLEX_WEIGHTS = {
    COL_TEXT: 2,
    COL_NORMALIZED: 1,
    COL_FONT: 1,
    COL_MARK: 1,
}
# Mixed 「12.00 + 10.00 pt」and 「#000000 + #FF0000」stay in the tooltip.
_CAPPED_COLUMNS = (COL_SIZE, COL_COLOR)
_CELL_TEXT_PAD = 10
_FLEX_MIN = 48

HEADERS: tuple[str, ...] = (
    "命中",
    "条目",
    "图书页",
    "PDF页",
    "跨页",
    "原文",
    "规范化",
    "字体",
    "字号",
    "字色",
    "首",
    "尾",
    "上",
    "下",
    "长度",
    "高度",
    "行数",
    "标记",
)

HEADER_TIPS: dict[str, str] = {
    "命中": "命中编号，与详情栏一致。点此栏排序。升序回到搜索得到的先后。",
    "条目": "批处理文本中的行号。点此栏排序。同值时再按图书页、上、命中。",
    "图书页": "偏置后的图书页码。点此栏排序。同页再按上、首、命中。",
    "PDF页": "当前 PDF 文件内的原始页码，从 1 起算，不受页码偏置影响。点此栏排序。同页再按上、首、命中。",
    "跨页": "匹配是否延续到后续页。点此栏排序。同值时再按图书页、上、命中。",
    "原文": "命中的原文。点此栏排序。同文再按命中。",
    "规范化": "按当前规范化选项处理后的文字。点此栏排序。同文再按命中。",
    "字体": "命中中出现的字体，按首次出现的顺序。点此栏排序。同文再按命中。",
    "字号": "命中中出现的字号。混排时按首次出现的字号排。同值时再按图书页、上、命中。",
    "字色": "命中中出现的字色。点此栏排序。同文再按命中。",
    "首": (
        "第一个字的起点。横排是左缘，竖排是上缘。"
        "要和「上」一起看，才能定到页面上的位置。"
        "点此栏排序。同值时再按图书页、上、命中。"
    ),
    "尾": (
        "最后一个字的终点。横排是右缘，竖排是下缘。"
        "跨行时尾可以小于首。点此栏排序。同值时再按图书页、上、命中。"
    ),
    "上": (
        "各行或各列的最上缘。坐标原点在页左上，y 向下，所以上的数值小于下。"
        "点此栏排序。同值时再按图书页、首、命中。"
    ),
    "下": (
        "各行或各列的最下缘。坐标原点在页左上，y 向下，所以上的数值小于下。"
        "点此栏排序。同值时再按图书页、首、命中。"
    ),
    "长度": (
        "各段沿阅读方向的长度之和。多行时是各行宽度相加，表示这段文字有多长。"
        "点此栏排序。同值时再按图书页、上、命中。"
    ),
    "高度": (
        "下减上。跨行时包含行间空隙，表示从上到下占了多少。"
        "点此栏排序。同值时再按图书页、上、命中。"
    ),
    "行数": "横排是行数，竖排是列数。点此栏排序。同值时再按图书页、上、命中。",
    "标记": "标记信息。未标记、空标记和已填信息分开显示。点此栏排序。同文再按命中。",
}


@dataclass(frozen=True, slots=True)
class HitTableRow:
    """One visible hit, already formatted for the table."""

    hit_id: int
    entry_line: int | None
    book_page: int
    book_page_end: int
    pdf_page: int | None
    pdf_page_end: int | None
    spans_pages: bool
    text: str
    text_display: str
    normalized: str
    font: str
    size_label: str
    size_key: float
    color: str
    geometry: HitGeometry
    mark: str
    tooltip: str

    def cell_text(self, column: int) -> str:
        if column == COL_HIT:
            return f"#{self.hit_id}"
        if column == COL_ENTRY:
            return "" if self.entry_line is None else str(self.entry_line)
        if column == COL_BOOK_PAGE:
            return _span(self.book_page, self.book_page_end)
        if column == COL_PDF_PAGE:
            return _optional_span(self.pdf_page, self.pdf_page_end)
        if column == COL_CROSS:
            return "跨页" if self.spans_pages else ""
        if column == COL_TEXT:
            return self.text_display
        if column == COL_NORMALIZED:
            return self.normalized
        if column == COL_FONT:
            return self.font
        if column == COL_SIZE:
            return self.size_label
        if column == COL_COLOR:
            return self.color
        if column == COL_HEAD:
            return format_measure(self.geometry.head)
        if column == COL_TAIL:
            return format_measure(self.geometry.tail)
        if column == COL_TOP:
            return format_measure(self.geometry.top)
        if column == COL_BOTTOM:
            return format_measure(self.geometry.bottom)
        if column == COL_LENGTH:
            return format_measure(self.geometry.length)
        if column == COL_HEIGHT:
            return format_measure(self.geometry.height)
        if column == COL_LINES:
            return str(self.geometry.line_count)
        if column == COL_MARK:
            return self.mark
        return ""

    def sort_key(self, column: int) -> tuple:
        """Primary value plus ascending tie-breakers. Hit id always closes."""
        hit = self.hit_id
        page = self.book_page
        top = self.geometry.top
        head = self.geometry.head
        if column == COL_HIT:
            return (hit,)
        if column == COL_ENTRY:
            entry = -1 if self.entry_line is None else self.entry_line
            return (entry, page, top, hit)
        if column == COL_BOOK_PAGE:
            return (page, top, head, hit)
        if column == COL_PDF_PAGE:
            page = -1 if self.pdf_page is None else self.pdf_page
            return (page, top, head, hit)
        if column == COL_CROSS:
            return (1 if self.spans_pages else 0, page, top, hit)
        if column == COL_TEXT:
            return (self.text, hit)
        if column == COL_NORMALIZED:
            return (self.normalized, hit)
        if column == COL_FONT:
            return (self.font, hit)
        if column == COL_SIZE:
            return (self.size_key, page, top, hit)
        if column == COL_COLOR:
            return (self.color, hit)
        if column == COL_HEAD:
            return (head, page, top, hit)
        if column == COL_TAIL:
            return (self.geometry.tail, page, top, hit)
        if column == COL_TOP:
            return (top, page, head, hit)
        if column == COL_BOTTOM:
            return (self.geometry.bottom, page, head, hit)
        if column == COL_LENGTH:
            return (self.geometry.length, page, top, hit)
        if column == COL_HEIGHT:
            return (self.geometry.height, page, top, hit)
        if column == COL_LINES:
            return (self.geometry.line_count, page, top, hit)
        if column == COL_MARK:
            return (self.mark, hit)
        return (hit,)


def build_hit_table_row(
    hit: Hit,
    *,
    page_offset: int,
    entry_line: int | None = None,
    entry_pattern: str | None = None,
    chars: Sequence[CharInfo] | None = None,
    pdf_page: int | None = None,
    pdf_page_end: int | None = None,
) -> HitTableRow:
    geometry = measure_hit(hit, chars)
    book_page = to_display_page(hit.page, page_offset)
    book_page_end = to_display_page(hit.last_page, page_offset)
    if pdf_page is None and pdf_page_end is None:
        pdf_page = hit.page + 1
        pdf_page_end = hit.last_page + 1
    elif pdf_page_end is None:
        pdf_page_end = pdf_page
    color = " + ".join(color_to_hex(value) for value in hit.color_values())
    pdf_label = _optional_span(pdf_page, pdf_page_end)
    pdf_tip = f"（PDF 第 {pdf_label} 页）" if pdf_label else ""
    lines = [
        f"命中 #{hit.hit_id}",
        f"图书页 {_span(book_page, book_page_end)}{pdf_tip}",
        f"原文: {hit.text}",
        f"规范化: {hit.normalized_text}",
        f"字体: {hit.font_label()}",
        f"字号: {hit.size_label()}",
        f"字色: {color}",
        f"字符范围: [{hit.char_start}, {hit.char_end})",
        f"标记: {mark_label(hit.mark)}",
    ]
    if entry_line is not None:
        lines.insert(1, f"条目 第 {entry_line} 行: {entry_pattern or ''}")
    lines.extend(geometry_tooltip_lines(geometry, hit.bbox, spans_pages=hit.spans_pages))
    sizes = hit.size_values()
    return HitTableRow(
        hit_id=hit.hit_id,
        entry_line=entry_line,
        book_page=book_page,
        book_page_end=book_page_end,
        pdf_page=pdf_page,
        pdf_page_end=pdf_page_end,
        spans_pages=hit.spans_pages,
        text=hit.text,
        text_display=" ".join(hit.text.split()),
        normalized=hit.normalized_text,
        font=hit.font_label(),
        size_label=hit.size_label(),
        size_key=sizes[0] if sizes else hit.size,
        color=color,
        geometry=geometry,
        mark=mark_label(hit.mark),
        tooltip="\n".join(lines),
    )


def _span(start: int, end: int) -> str:
    if end != start:
        return f"{start}–{end}"
    return str(start)


def _optional_span(start: int | None, end: int | None) -> str:
    if start is None and end is None:
        return ""
    if start is None:
        return "" if end is None else str(end)
    if end is None:
        return str(start)
    return _span(start, end)


class _SortItem(QTableWidgetItem):
    """Compare the stored sort tuple. Display text is ignored."""

    def __lt__(self, other: QTableWidgetItem) -> bool:
        left = self.data(_SORT_ROLE)
        right = other.data(_SORT_ROLE) if isinstance(other, QTableWidgetItem) else None
        if left is None or right is None:
            return super().__lt__(other)
        try:
            return left < right
        except TypeError:
            return str(left) < str(right)


class _HitTableView(QTableWidget):
    enter_pressed = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 — Qt API
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.enter_pressed.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class HitTable(QWidget):
    """Hits currently shown, with one sortable column at a time."""

    hit_selected = Signal(int)
    hit_activated = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._rows: list[HitTableRow] = []
        self._show_entry = False
        self._sort_section = COL_HIT
        self._sort_order = Qt.SortOrder.AscendingOrder
        self._syncing = False
        self._fitting = False
        self._user_resized = False
        self._selected: int | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._placeholder = QLabel("暂无命中")
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.table = _HitTableView(0, len(HEADERS))
        self.table.setHorizontalHeaderLabels(list(HEADERS))
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setDragEnabled(False)
        self.table.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        header = self.table.horizontalHeader()
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(24)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        # Windows 的表头默认不画底边。这条线与表体网格同色。
        header.setStyleSheet(
            "QHeaderView { border: none; border-bottom: 1px solid #d8d8d8; }"
        )
        for index, title in enumerate(HEADERS):
            item = self.table.horizontalHeaderItem(index)
            if item is not None:
                item.setToolTip(HEADER_TIPS[title])
        header.sectionClicked.connect(self._sort_by_section)
        header.sectionResized.connect(self._on_section_resized)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.cellDoubleClicked.connect(self._on_double_clicked)
        self.table.enter_pressed.connect(self._activate_current)
        layout.addWidget(self._placeholder)
        layout.addWidget(self.table, stretch=1)
        self._show_entry_column(False)
        self._refresh_empty()

    def set_rows(self, rows: list[HitTableRow], *, show_entry: bool) -> None:
        selected = self._selected
        self._rows = list(rows)
        self._show_entry_column(show_entry)
        self._fill()
        if selected is not None:
            self.select_hit(selected, emit=False)

    def select_hit(self, hit_id: int | None, *, emit: bool = False) -> None:
        self._selected = hit_id
        self._syncing = True
        try:
            self.table.clearSelection()
            if hit_id is None:
                return
            for row in range(self.table.rowCount()):
                item = self.table.item(row, COL_HIT)
                if item is not None and item.data(_HIT_ROLE) == hit_id:
                    self.table.selectRow(row)
                    self.table.scrollToItem(item)
                    if emit:
                        self.hit_selected.emit(hit_id)
                    return
        finally:
            self._syncing = False

    def current_hit_id(self) -> int | None:
        return self._selected

    def header_tip(self, title: str) -> str:
        return HEADER_TIPS[title]

    def visible_hit_ids(self) -> list[int]:
        ids: list[int] = []
        for row in range(self.table.rowCount()):
            item = self.table.item(row, COL_HIT)
            if item is not None:
                ids.append(int(item.data(_HIT_ROLE)))
        return ids

    def _show_entry_column(self, show: bool) -> None:
        self._show_entry = show
        self._fitting = True
        try:
            self.table.setColumnHidden(COL_ENTRY, not show)
        finally:
            self._fitting = False

    def _fill(self) -> None:
        ordered = self._ordered_rows()
        self._syncing = True
        try:
            self.table.clearSelection()
            self.table.setRowCount(len(ordered))
            for row_index, row in enumerate(ordered):
                tip = tooltip_html(row.tooltip)
                for column in range(len(HEADERS)):
                    item = _SortItem(row.cell_text(column))
                    item.setData(_HIT_ROLE, row.hit_id)
                    item.setData(_SORT_ROLE, row.sort_key(column))
                    item.setToolTip(tip)
                    if column in (
                        COL_HIT,
                        COL_ENTRY,
                        COL_BOOK_PAGE,
                        COL_PDF_PAGE,
                        COL_HEAD,
                        COL_TAIL,
                        COL_TOP,
                        COL_BOTTOM,
                        COL_LENGTH,
                        COL_HEIGHT,
                        COL_LINES,
                    ):
                        item.setTextAlignment(
                            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                        )
                    self.table.setItem(row_index, column, item)
            header = self.table.horizontalHeader()
            header.blockSignals(True)
            header.setSortIndicator(self._sort_section, self._sort_order)
            header.blockSignals(False)
        finally:
            self._syncing = False
        self._refresh_empty()
        self._relayout_columns()

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802 — Qt API
        super().showEvent(event)
        self._relayout_columns()

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802 — Qt API
        super().resizeEvent(event)
        self._relayout_columns()

    def _on_section_resized(self, _index: int, _old: int, _new: int) -> None:
        if not self._fitting:
            self._user_resized = True

    def _relayout_columns(self) -> None:
        if self._user_resized or not self._rows:
            return
        self._apply_default_widths()

    def _content_width(self, column: int) -> int:
        header = self.table.horizontalHeader()
        return max(
            self.table.sizeHintForColumn(column),
            header.sectionSizeHint(column),
            header.minimumSectionSize(),
        )

    def _longest_single_label(self, column: int) -> str:
        labels = [HEADERS[column]]
        for row in self._rows:
            text = row.cell_text(column)
            if text and " + " not in text:
                labels.append(text)
        metrics = self.table.fontMetrics()
        return max(labels, key=metrics.horizontalAdvance)

    def _default_width(self, column: int) -> int:
        header = self.table.horizontalHeader()
        if column in _CAPPED_COLUMNS:
            sample = self._longest_single_label(column)
            fitted = self.table.fontMetrics().horizontalAdvance(sample) + _CELL_TEXT_PAD
            return max(fitted, header.sectionSizeHint(column), header.minimumSectionSize())
        return self._content_width(column)

    def _apply_default_widths(self) -> None:
        """Size short columns to one value; give leftover space mostly to 原文."""
        if self._fitting:
            return
        viewport = self.table.viewport().width()
        if viewport <= 0:
            return
        self._fitting = True
        try:
            header = self.table.horizontalHeader()
            fixed = 0
            for column in _COMPACT_COLUMNS:
                if self.table.isColumnHidden(column):
                    continue
                width = self._default_width(column)
                self.table.setColumnWidth(column, width)
                fixed += width
            flex = [
                column
                for column in _FLEX_COLUMNS
                if not self.table.isColumnHidden(column)
            ]
            if not flex:
                return
            remain = max(0, viewport - fixed)
            weight_sum = sum(_FLEX_WEIGHTS[column] for column in flex)
            assigned = 0
            for column in flex:
                if column == COL_TEXT:
                    continue
                width = max(_FLEX_MIN, remain * _FLEX_WEIGHTS[column] // weight_sum)
                self.table.setColumnWidth(column, width)
                assigned += width
            if COL_TEXT in flex:
                text_width = max(_FLEX_MIN, remain - assigned)
                self.table.setColumnWidth(COL_TEXT, text_width)
        finally:
            self._fitting = False

    def _ordered_rows(self) -> list[HitTableRow]:
        rows = list(self._rows)
        section = self._sort_section
        descending = self._sort_order == Qt.SortOrder.DescendingOrder

        def primary(row: HitTableRow):
            return row.sort_key(section)[0]

        def rest(row: HitTableRow):
            key = row.sort_key(section)
            return key[1:] if len(key) > 1 else ()

        rows.sort(key=rest)
        rows.sort(key=primary, reverse=descending)
        return rows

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
        selected = self._selected
        self._fill()
        if selected is not None:
            self.select_hit(selected, emit=False)

    def _on_selection_changed(self) -> None:
        if self._syncing:
            return
        items = self.table.selectedItems()
        if not items:
            self._selected = None
            return
        hit_id = items[0].data(_HIT_ROLE)
        if hit_id is None:
            return
        self._selected = int(hit_id)
        self.hit_selected.emit(self._selected)

    def _on_double_clicked(self, row: int, _column: int) -> None:
        item = self.table.item(row, COL_HIT)
        if item is None:
            return
        hit_id = item.data(_HIT_ROLE)
        if hit_id is None:
            return
        self.hit_activated.emit(int(hit_id))

    def _activate_current(self) -> None:
        if self._selected is not None:
            self.hit_activated.emit(self._selected)

    def _refresh_empty(self) -> None:
        empty = not self._rows
        self._placeholder.setVisible(empty)
        self.table.setVisible(not empty)
