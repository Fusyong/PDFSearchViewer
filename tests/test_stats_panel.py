from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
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


def test_group_tabs_replace_the_combo(qapp: QApplication):
    panel = StatsPanel()
    assert panel.heading.text() == "分组比对"
    assert panel.clear_filter_btn.text() == "显示全部"
    assert panel.tab_titles() == ["原文", "规范", "字体", "字号", "字色", "信息"]
    assert panel.tabs.tabToolTip(2) == "按字体比对"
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
