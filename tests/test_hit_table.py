from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QHeaderView

from pdfsearchviewer.models import Hit
from pdfsearchviewer.ui.hit_table import (
    COL_BOOK_PAGE,
    COL_COLOR,
    COL_CROSS,
    COL_HEAD,
    COL_HIT,
    COL_LENGTH,
    COL_LINES,
    COL_NORMALIZED,
    COL_PDF_PAGE,
    COL_SIZE,
    COL_TEXT,
    COL_TOP,
    HEADER_TIPS,
    HitTable,
    build_hit_table_row,
)
from pdfsearchviewer.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _hit(
    hit_id: int,
    text: str,
    *,
    page: int = 0,
    bbox: tuple[float, float, float, float] = (10.0, 40.0, 34.0, 52.0),
    highlight_boxes: list | None = None,
    page_end: int | None = None,
    sizes: list[float] | None = None,
    colors: list[int] | None = None,
) -> Hit:
    return Hit(
        hit_id,
        page,
        text,
        text,
        bbox,
        0,
        1,
        "SimSun",
        12.0,
        0,
        highlight_boxes=highlight_boxes or [bbox],
        page_end=page_end,
        sizes=sizes or [],
        colors=colors or [],
    )


def _show(table: HitTable, qapp: QApplication) -> None:
    table.resize(900, 400)
    table.show()
    qapp.processEvents()


def test_row_text_matches_detail_fields():
    row = build_hit_table_row(_hit(3, "甲乙"), page_offset=-1, entry_line=2)
    assert row.cell_text(COL_HIT) == "#3"
    assert row.cell_text(1) == "2"
    assert row.cell_text(COL_BOOK_PAGE) == "0"
    assert row.cell_text(COL_PDF_PAGE) == "1"
    assert row.cell_text(COL_TEXT) == "甲乙"
    assert "SimSun" in row.cell_text(7)
    assert row.cell_text(COL_HEAD) == "10.0"
    assert row.cell_text(COL_LENGTH) == "24.0"
    assert "字符范围" in row.tooltip
    assert "只计起始页" not in row.tooltip


def test_pdf_page_keeps_the_source_file_number():
    row = build_hit_table_row(
        _hit(3, "甲乙", page=4),
        page_offset=-1,
        pdf_page=1,
        pdf_page_end=1,
    )
    assert row.cell_text(COL_BOOK_PAGE) == "4"
    assert row.cell_text(COL_PDF_PAGE) == "1"


def test_cross_page_tooltip_says_start_page_only():
    row = build_hit_table_row(_hit(1, "甲乙", page_end=1), page_offset=0)
    assert row.spans_pages
    assert "只计起始页" in row.tooltip
    assert "bbox" in row.tooltip


def test_compact_columns_stay_narrower_than_the_text(qapp: QApplication):
    table = HitTable()
    rows = [
        build_hit_table_row(_hit(0, "甲乙丙丁" * 8), page_offset=0),
        build_hit_table_row(
            _hit(12, "末开", page_end=4, sizes=[12.0, 10.0], colors=[0, 0xFF0000]),
            page_offset=0,
        ),
    ]
    try:
        table.set_rows(rows, show_entry=True)
        table.resize(1200, 400)
        table.show()
        qapp.processEvents()
        header = table.table.horizontalHeader()
        for column in range(table.table.columnCount()):
            assert header.sectionResizeMode(column) == QHeaderView.ResizeMode.Interactive
        for column in (COL_HIT, COL_BOOK_PAGE, COL_CROSS, COL_LENGTH, COL_LINES):
            assert table.table.columnWidth(column) < 80
        assert table.table.columnWidth(COL_SIZE) < table.table.sizeHintForColumn(COL_SIZE)
        assert table.table.columnWidth(COL_COLOR) < table.table.sizeHintForColumn(COL_COLOR)
        assert table.table.columnWidth(COL_TEXT) > table.table.columnWidth(COL_NORMALIZED)
        assert table.table.columnWidth(COL_TEXT) > table.table.columnWidth(COL_CROSS)
    finally:
        table.close()


def test_user_column_width_survives_refill(qapp: QApplication):
    table = HitTable()
    rows = [
        build_hit_table_row(_hit(0, "甲乙"), page_offset=0),
        build_hit_table_row(_hit(1, "丙丁"), page_offset=0),
    ]
    try:
        table.set_rows(rows, show_entry=False)
        table.resize(1200, 400)
        table.show()
        qapp.processEvents()
        table.table.setColumnWidth(COL_TEXT, 260)
        qapp.processEvents()
        assert table.table.columnWidth(COL_TEXT) == 260
        table.set_rows(rows, show_entry=False)
        table.resize(1300, 400)
        qapp.processEvents()
        assert table.table.columnWidth(COL_TEXT) == 260
    finally:
        table.close()


def test_header_tips_explain_geometry_and_sort(qapp: QApplication):
    table = HitTable()
    try:
        for title in ("首", "尾", "上", "下", "长度", "高度", "行数"):
            tip = table.table.horizontalHeaderItem(
                ["命中", "条目", "图书页", "PDF页", "跨页", "原文", "规范化", "字体", "字号", "字色", "首", "尾", "上", "下", "长度", "高度", "行数", "标记"].index(title)
            ).toolTip()
            assert tip == HEADER_TIPS[title]
            assert tip
        assert "尾可以小于首" in HEADER_TIPS["尾"]
        assert "行间空隙" in HEADER_TIPS["高度"]
        assert "竖排是列数" in HEADER_TIPS["行数"]
        assert table.table.isColumnHidden(1)
    finally:
        table.close()


def test_sort_by_page_then_top_and_hit_restores_order(qapp: QApplication):
    table = HitTable()
    rows = [
        build_hit_table_row(
            _hit(0, "甲", page=1, bbox=(10.0, 80.0, 22.0, 92.0)),
            page_offset=0,
        ),
        build_hit_table_row(
            _hit(1, "乙", page=0, bbox=(40.0, 20.0, 52.0, 32.0)),
            page_offset=0,
        ),
        build_hit_table_row(
            _hit(2, "丙", page=0, bbox=(10.0, 60.0, 22.0, 72.0)),
            page_offset=0,
        ),
    ]
    try:
        table.set_rows(rows, show_entry=False)
        _show(table, qapp)
        assert table.visible_hit_ids() == [0, 1, 2]
        table._sort_by_section(COL_BOOK_PAGE)
        assert table.visible_hit_ids() == [1, 2, 0]
        table._sort_by_section(COL_TOP)
        assert table.visible_hit_ids() == [1, 2, 0]
        table._sort_by_section(COL_HIT)
        table._sort_by_section(COL_HIT)
        assert table.visible_hit_ids() == [2, 1, 0]
        table._sort_by_section(COL_HIT)
        assert table.visible_hit_ids() == [0, 1, 2]
    finally:
        table.close()


def test_click_selects_and_double_click_activates(qapp: QApplication):
    table = HitTable()
    rows = [
        build_hit_table_row(_hit(4, "甲"), page_offset=0),
        build_hit_table_row(_hit(5, "乙"), page_offset=0),
    ]
    selected: list[int] = []
    activated: list[int] = []
    table.hit_selected.connect(selected.append)
    table.hit_activated.connect(activated.append)
    try:
        table.set_rows(rows, show_entry=False)
        _show(table, qapp)
        item = table.table.item(1, COL_TEXT)
        pos = table.table.visualItemRect(item).center()
        QTest.mouseClick(
            table.table.viewport(),
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
            pos,
        )
        qapp.processEvents()
        assert selected[-1] == 5
        QTest.mouseDClick(
            table.table.viewport(),
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
            pos,
        )
        qapp.processEvents()
        assert activated[-1] == 5
        table.table.setFocus()
        QTest.keyClick(table.table, Qt.Key.Key_Return)
        qapp.processEvents()
        assert activated[-1] == 5
    finally:
        table.close()


def test_main_window_table_follows_filter_and_jumps_back(qapp: QApplication, tmp_path):
    window = MainWindow(
        cache_path=tmp_path / "cache.sqlite3",
        checks_dir=tmp_path / "checks",
    )
    try:
        window.resize(1400, 900)
        window.show()
        qapp.processEvents()
        assert window.center_tabs.tabText(0) == "页面浏览"
        assert window.center_tabs.tabText(1) == "命中聚合-小窗"
        assert window.center_tabs.tabText(2) == "命中聚合-表格"
        hits = [_hit(0, "甲"), _hit(1, "乙"), _hit(2, "丙")]
        window.hits = hits
        window._hit_by_id = {hit.hit_id: hit for hit in hits}
        window._refresh_presentation()
        window.center_tabs.setCurrentWidget(window.hit_table)
        qapp.processEvents()
        assert window.hit_table.visible_hit_ids() == [0, 1, 2]
        window.hit_grid.set_filter({1, 2})
        window._refresh_hit_table()
        assert window.hit_table.visible_hit_ids() == [1, 2]
        window.hit_table.select_hit(2, emit=True)
        qapp.processEvents()
        assert "#2" in window.detail_bar.shown_text()
        window._on_table_hit_activated(2)
        qapp.processEvents()
        assert window.center_tabs.currentWidget() is window.hits_tab
        assert window.hit_grid.selected_hit_id == 2
    finally:
        window.close()
        window.cache.close()
