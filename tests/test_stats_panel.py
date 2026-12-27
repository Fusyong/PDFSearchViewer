from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from pdfsearchviewer.models import Hit
from pdfsearchviewer.ui.stats_panel import StatsPanel


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _hit(
    hit_id: int,
    text: str,
    font: str,
    size: float,
    mark: str | None = None,
) -> Hit:
    return Hit(hit_id, 0, text, text, (0.0, 0.0, 1.0, 1.0), 0, 1, font, size, 0, mark=mark)


def _row_for(panel: StatsPanel, label: str) -> int:
    for row in range(panel.table.rowCount()):
        if panel.table.item(row, 1).text() == label:
            return row
    raise AssertionError(f"missing group {label!r}")


def _show(panel: StatsPanel, qapp: QApplication) -> None:
    panel.resize(300, 600)
    panel.show()
    qapp.processEvents()


def _click_row(panel: StatsPanel, label: str, qapp: QApplication) -> None:
    row = _row_for(panel, label)
    pos = panel.table.visualItemRect(panel.table.item(row, 1)).center()
    QTest.mouseClick(
        panel.table.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        pos,
    )
    qapp.processEvents()


def _double_click_row(panel: StatsPanel, label: str, qapp: QApplication) -> None:
    row = _row_for(panel, label)
    pos = panel.table.visualItemRect(panel.table.item(row, 1)).center()
    QTest.mouseDClick(
        panel.table.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        pos,
    )
    qapp.processEvents()


def _click_blank(panel: StatsPanel, qapp: QApplication) -> None:
    table = panel.table
    last = table.rowCount() - 1
    y = table.rowViewportPosition(last) + table.rowHeight(last) + 16
    QTest.mouseClick(
        table.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        QPoint(20, y),
    )
    qapp.processEvents()


def _selected_labels(panel: StatsPanel) -> list[str]:
    rows = sorted(index.row() for index in panel.table.selectionModel().selectedRows())
    return [panel.table.item(row, 1).text() for row in rows]


def test_group_tabs_replace_the_combo(qapp: QApplication):
    panel = StatsPanel()
    assert panel.heading.text() == "分组比对"
    assert panel.hit_count.text() == "命中 0"
    assert panel.clear_filter_btn.text() == "显示全部"
    assert panel.tab_titles() == ["原文", "规范", "字体", "字号", "字色", "信息"]
    assert panel.tabs.tabToolTip(2) == "按字体比对"
    assert "再点同一行取消" in panel.heading.toolTip()
    assert "同一页可选多行" in panel.heading.toolTip()
    assert "各标签页同时生效" in panel.heading.toolTip()
    assert not hasattr(panel, "clear_filter_btn_hint")
    assert panel.current_group_by() == "text"
    panel.select_group("font")
    assert panel.current_group_by() == "font"
    assert not hasattr(panel, "group_by")


def test_combined_filters_keep_intersection_and_mark_tabs(qapp: QApplication):
    panel = StatsPanel()
    panel.set_hits(
        [
            _hit(1, "甲", "宋体", 12.0),
            _hit(2, "甲", "黑体", 12.0),
            _hit(3, "乙", "宋体", 10.0),
            _hit(4, "乙", "宋体", 12.0),
        ]
    )
    selected: list[set[int] | None] = []
    panel.filter_requested.connect(selected.append)

    panel.select_group("font")
    panel.table.selectRow(_row_for(panel, "宋体"))
    assert selected[-1] == {1, 3, 4}
    assert panel.tab_titles()[2] == "字体＊"
    assert panel.tabs.tabToolTip(2) == "按字体比对：正在只看这一组"

    panel.select_group("size")
    panel.table.selectRow(_row_for(panel, "12.00 pt"))
    assert selected[-1] == {1, 4}
    assert panel.tab_titles()[2] == "字体＊"
    assert panel.tab_titles()[3] == "字号＊"
    assert not panel.clear_filter_btn.isHidden()

    panel.table.clearSelection()
    assert selected[-1] == {1, 3, 4}
    assert panel.tab_titles()[3] == "字号"
    assert panel.tab_titles()[2] == "字体＊"

    panel.clear_filters()
    assert selected[-1] is None
    assert panel.tab_titles() == ["原文", "规范", "字体", "字号", "字色", "信息"]
    assert panel.clear_filter_btn.isHidden()


def test_filtered_tab_titles_stay_in_the_default_pane(qapp: QApplication):
    panel = StatsPanel()
    panel.resize(300, 600)
    panel.show()
    panel.set_hits(
        [
            _hit(1, "甲", "宋体", 12.0),
            _hit(2, "乙", "黑体", 10.0),
        ]
    )
    panel.select_group("font")
    panel.table.selectRow(_row_for(panel, "宋体"))
    panel.select_group("size")
    panel.table.selectRow(_row_for(panel, "12.00 pt"))
    qapp.processEvents()
    bar = panel.tabs.tabBar()
    assert panel.tab_titles()[2] == "字体＊"
    assert panel.tab_titles()[3] == "字号＊"
    assert abs(bar.width() - panel.tabs.width()) <= 2
    for i in range(bar.count()):
        rect = bar.tabRect(i)
        assert rect.left() >= 0
        assert rect.right() <= bar.width()
        assert panel.tabs.tabText(i) in {
            "原文",
            "规范",
            "字体＊",
            "字号＊",
            "字色",
            "信息",
        }
    panel.close()


def test_refresh_restores_filters_that_still_exist(qapp: QApplication):
    panel = StatsPanel()
    hits = [
        _hit(1, "甲", "宋体", 12.0, mark="勘误"),
        _hit(2, "乙", "黑体", 12.0),
    ]
    panel.set_hits(hits)
    selected: list[set[int] | None] = []
    panel.filter_requested.connect(selected.append)
    panel.select_group("mark")
    panel.table.selectRow(_row_for(panel, "勘误"))
    assert selected[-1] == {1}

    hits[0].mark = "勘误"
    panel.set_hits(hits)
    assert selected[-1] == {1}
    assert panel.tab_titles()[5] == "信息＊"

    hits[0].mark = None
    panel.set_hits(hits)
    assert selected[-1] is None
    assert panel.tab_titles()[5] == "信息"


def test_footer_follows_the_current_tab(qapp: QApplication):
    panel = StatsPanel()
    assert panel.summary.text() == "分组 0    数量 0"
    panel.set_hits(
        [
            _hit(1, "甲", "宋体", 12.0, mark="勘误"),
            _hit(2, "甲", "黑体", 12.0),
            _hit(3, "乙", "宋体", 10.0),
        ]
    )
    assert panel.hit_count.text() == "命中 3"
    assert panel.summary.text() == "分组 2    数量 3"
    panel.select_group("font")
    assert panel.summary.text() == "分组 2    数量 3"
    panel.select_group("size")
    assert panel.summary.text() == "分组 2    数量 3"
    panel.select_group("color")
    assert panel.summary.text() == "分组 1    数量 3"
    panel.select_group("mark")
    assert panel.summary.text() == "分组 2    数量 3"


def test_click_toggles_rows_and_blank_keeps_selection(qapp: QApplication):
    panel = StatsPanel()
    panel.set_hits(
        [
            _hit(1, "甲", "宋体", 12.0),
            _hit(2, "甲", "黑体", 12.0),
            _hit(3, "乙", "宋体", 10.0),
            _hit(4, "乙", "楷体", 12.0),
        ]
    )
    selected: list[set[int] | None] = []
    panel.filter_requested.connect(selected.append)
    panel.select_group("font")
    _show(panel, qapp)

    _click_row(panel, "宋体", qapp)
    assert _selected_labels(panel) == ["宋体"]
    assert selected[-1] == {1, 3}
    assert panel.tab_titles()[2] == "字体＊"

    _click_row(panel, "黑体", qapp)
    assert set(_selected_labels(panel)) == {"宋体", "黑体"}
    assert selected[-1] == {1, 2, 3}
    assert panel.tabs.tabToolTip(2) == "按字体比对：正在只看选中的 2 组"

    _click_blank(panel, qapp)
    assert set(_selected_labels(panel)) == {"宋体", "黑体"}
    assert selected[-1] == {1, 2, 3}

    _click_row(panel, "宋体", qapp)
    assert _selected_labels(panel) == ["黑体"]
    assert selected[-1] == {2}

    _click_row(panel, "黑体", qapp)
    assert _selected_labels(panel) == []
    assert selected[-1] is None
    assert panel.tab_titles()[2] == "字体"
    panel.close()


def test_double_click_counts_as_one_toggle(qapp: QApplication):
    panel = StatsPanel()
    panel.set_hits(
        [
            _hit(1, "甲", "宋体", 12.0),
            _hit(2, "乙", "黑体", 12.0),
        ]
    )
    selected: list[set[int] | None] = []
    panel.filter_requested.connect(selected.append)
    panel.select_group("font")
    _show(panel, qapp)

    _double_click_row(panel, "宋体", qapp)
    assert _selected_labels(panel) == ["宋体"]
    assert selected[-1] == {1}

    _double_click_row(panel, "宋体", qapp)
    assert _selected_labels(panel) == []
    assert selected[-1] is None
    panel.close()


def test_same_tab_union_intersects_with_other_tabs(qapp: QApplication):
    panel = StatsPanel()
    panel.set_hits(
        [
            _hit(1, "甲", "宋体", 12.0),
            _hit(2, "甲", "黑体", 12.0),
            _hit(3, "乙", "宋体", 10.0),
            _hit(4, "乙", "楷体", 12.0),
        ]
    )
    selected: list[set[int] | None] = []
    panel.filter_requested.connect(selected.append)
    panel.select_group("font")
    _show(panel, qapp)

    _click_row(panel, "宋体", qapp)
    _click_row(panel, "黑体", qapp)
    assert selected[-1] == {1, 2, 3}

    panel.select_group("size")
    qapp.processEvents()
    _click_row(panel, "12.00 pt", qapp)
    assert selected[-1] == {1, 2}
    assert panel.tab_titles()[2] == "字体＊"
    assert panel.tab_titles()[3] == "字号＊"

    _click_row(panel, "12.00 pt", qapp)
    assert selected[-1] == {1, 2, 3}
    assert panel.tab_titles()[3] == "字号"
    assert panel.tab_titles()[2] == "字体＊"
    panel.close()


def test_refresh_restores_every_selected_group_that_still_exists(qapp: QApplication):
    panel = StatsPanel()
    hits = [
        _hit(1, "甲", "宋体", 12.0),
        _hit(2, "乙", "黑体", 12.0),
        _hit(3, "丙", "楷体", 10.0),
    ]
    panel.set_hits(hits)
    selected: list[set[int] | None] = []
    panel.filter_requested.connect(selected.append)
    panel.select_group("font")
    panel.table.selectRow(_row_for(panel, "宋体"))
    panel.table.selectRow(_row_for(panel, "黑体"))
    assert selected[-1] == {1, 2}

    panel.set_hits(hits)
    assert selected[-1] == {1, 2}
    assert set(_selected_labels(panel)) == {"宋体", "黑体"}

    hits[1].font = "楷体"
    panel.set_hits(hits)
    assert selected[-1] == {1}
    assert _selected_labels(panel) == ["宋体"]
    panel.close()
