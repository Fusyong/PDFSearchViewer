"""Main window panes expand instead of shrink-wrapping to fixed widths."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSize, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractSpinBox, QApplication, QHBoxLayout, QSizePolicy

from pdfsearchviewer.models import Hit
from pdfsearchviewer.ui.main_window import MainWindow
from pdfsearchviewer.ui.stats_panel import StatsPanel
from pdfsearchviewer.ui.toolbar_scroll import ToolbarScroll


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_stats_panel_table_expands_with_pane(qapp):
    panel = StatsPanel()
    assert panel.table.sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Expanding
    assert panel.table.sizePolicy().verticalPolicy() == QSizePolicy.Policy.Expanding
    panel.resize(400, 600)
    panel.show()
    qapp.processEvents()
    assert panel.table.width() >= 200
    assert panel.table.height() >= 200
    panel.close()


def test_main_window_center_gets_extra_width(qapp, tmp_path):
    window = MainWindow(
        cache_path=tmp_path / "cache.sqlite3",
        checks_dir=tmp_path / "checks",
    )
    try:
        window.resize(QSize(1400, 900))
        window.show()
        qapp.processEvents()
        center = window.center_tabs
        left = window.search_panel.parentWidget().parentWidget()
        assert center.width() > left.width()
        assert center.height() > 400
        assert window.stats_panel.height() > 400
        # Sessions keep at least ~5 lines, and stay about two thirds of the
        # leftover they used to fill. Search stays at content height.
        assert window.session_list.minimumHeight() >= 5 * window.session_list.fontMetrics().height()
        assert window.session_list.height() >= window._session_min_h
        layout = window._left_pane.layout()
        margins = layout.contentsMargins()
        spacing = max(0, layout.spacing())
        fixed = (
            window._search_scroll.sizeHint().height()
            + window._session_label.sizeHint().height()
            + window._session_refresh.sizeHint().height()
            + margins.top()
            + margins.bottom()
            + spacing * 4
        )
        full = (
            window._left_pane.height()
            - fixed
            - window.file_list.minimumSizeHint().height()
        )
        expected = max(window._session_min_h, int(round(full * 2 / 3)))
        assert abs(window.session_list.height() - expected) <= 2
        search_h = window.search_panel.sizeHint().height()
        scroll = window._search_scroll
        if scroll.height() >= search_h:
            assert scroll.verticalScrollBar().maximum() == 0
        else:
            assert scroll.verticalScrollBar().maximum() > 0
        assert (
            window.hit_grid.sizePolicy().horizontalPolicy()
            == QSizePolicy.Policy.Expanding
        )
        assert window.center_tabs.currentWidget() is window.page_view
        assert "尚未打开 PDF" in window.page_view._empty_hint.text()
        assert window.page_view._stack.currentWidget() is window.page_view._empty_hint
        assert window.statusBar().isHidden()
        assert not window._show_statusbar_act.isChecked()
        window._show_statusbar_act.setChecked(True)
        assert not window.statusBar().isHidden()
    finally:
        window.close()
        window.cache.close()


def test_left_shrinks_by_a_third_and_right_opens_group_labels(qapp, tmp_path):
    window = MainWindow(
        cache_path=tmp_path / "cache.sqlite3",
        checks_dir=tmp_path / "checks",
    )
    try:
        window.resize(QSize(1400, 900))
        window.show()
        qapp.processEvents()
        assert window.width() <= 1550

        splitter = window._splitter
        form_w = window.search_panel.sizeHint().width()
        floor = window._left_pane.minimumWidth()
        files_w = window.file_list.minimumSizeHint().width()
        assert floor <= max(files_w, (form_w * 2) // 3) + 8

        bar = window.hits_tab.findChild(ToolbarScroll)
        assert isinstance(bar._host.layout(), QHBoxLayout)
        assert window.zoom_spin.buttonSymbols() == QAbstractSpinBox.ButtonSymbols.NoButtons
        assert window.page_view.page_spin.buttonSymbols() == QAbstractSpinBox.ButtonSymbols.NoButtons
        assert window.zoom_spin.maximumWidth() <= 90
        assert window.pan_x_spin.maximumWidth() <= 120

        total = sum(splitter.sizes())
        center_min = window._center_pane.minimumWidth()
        right_min = window.stats_panel.minimumWidth()
        splitter.setSizes([floor, center_min, total - floor - center_min])
        qapp.processEvents()
        shrunk = splitter.sizes()
        assert shrunk[0] <= floor + 8
        assert shrunk[2] >= 400
        if window.search_panel.minimumSizeHint().width() > shrunk[0] + 8:
            assert window._search_scroll.horizontalScrollBar().maximum() > 0

        left_wide = min(max(form_w, floor) + 140, total - center_min - right_min)
        splitter.setSizes([left_wide, total - left_wide - right_min, right_min])
        qapp.processEvents()
        assert splitter.sizes()[0] >= min(form_w, floor) + 80

        edit = window.zoom_spin.lineEdit()
        edit.setFocus()
        edit.selectAll()
        QTest.keyClicks(edit, "3")
        QTest.keyClick(edit, Qt.Key.Key_Return)
        qapp.processEvents()
        assert window.camera.zoom == 3

        stats_layout = window.stats_panel.layout()
        assert stats_layout.itemAt(stats_layout.count() - 1).widget() is window.stats_panel.summary

        label = "宋体加粗很长的分组名称拉宽右栏后应完整显示"
        window.stats_panel.set_hits(
            [Hit(1, 0, label, label, (0.0, 0.0, 1.0, 1.0), 0, 1, "F", 10.0, 0)]
        )
        qapp.processEvents()
        narrow_right = max(right_min, 170)
        splitter.setSizes([floor, total - floor - narrow_right, narrow_right])
        qapp.processEvents()
        narrow_col = window.stats_panel.table.columnWidth(1)
        text_w = window.stats_panel.table.fontMetrics().horizontalAdvance(label)
        wide_right = min(max(text_w + 180, 520), total - floor - center_min)
        splitter.setSizes([floor, total - floor - wide_right, wide_right])
        qapp.processEvents()
        wide_col = window.stats_panel.table.columnWidth(1)
        assert wide_col > narrow_col + 40
        assert wide_col >= text_w
        assert window.stats_panel.table.item(0, 1).text() == label
    finally:
        window.close()
        window.cache.close()


def test_left_search_scrolls_when_the_window_is_short(qapp, tmp_path):
    window = MainWindow(
        cache_path=tmp_path / "cache.sqlite3",
        checks_dir=tmp_path / "checks",
    )
    try:
        window.resize(QSize(1100, 620))
        window.show()
        qapp.processEvents()
        window.search_panel.set_bounds_open(True)
        qapp.processEvents()
        scroll = window._search_scroll
        bar = scroll.verticalScrollBar()
        assert bar.maximum() > 0
        bar.setValue(bar.maximum())
        qapp.processEvents()
        button = window.search_panel.search_btn
        point = button.mapTo(scroll.viewport(), button.rect().center())
        assert scroll.viewport().rect().contains(point)
    finally:
        window.close()
        window.cache.close()


def test_camera_toolbar_hides_margin_and_grays_unused_controls(qapp, tmp_path):
    window = MainWindow(
        cache_path=tmp_path / "cache.sqlite3",
        checks_dir=tmp_path / "checks",
    )
    try:
        window.show()
        qapp.processEvents()
        assert not hasattr(window, "margin_spin")
        assert window.cols_spin.value() == 2
        assert window.pan_x_spin.isEnabled()
        assert window.tile_w_spin.isEnabled()

        idx = window.view_mode_combo.findData("book")
        window.view_mode_combo.setCurrentIndex(idx)
        qapp.processEvents()
        assert not window.pan_x_spin.isEnabled()
        assert not window.pan_y_spin.isEnabled()
        assert not window.tile_w_spin.isEnabled()
        assert not window.tile_h_spin.isEnabled()
        assert not window.layout_combo.isEnabled()
        assert not window.cols_spin.isEnabled()
        assert window.zoom_spin.isEnabled()
        assert window.align_combo.isEnabled()

        idx = window.view_mode_combo.findData("fit_width")
        window.view_mode_combo.setCurrentIndex(idx)
        qapp.processEvents()
        assert not window.pan_x_spin.isEnabled()
        assert not window.tile_h_spin.isEnabled()
        assert window.cols_spin.isEnabled()
        assert window.layout_combo.isEnabled()

        idx = window.view_mode_combo.findData("local")
        window.view_mode_combo.setCurrentIndex(idx)
        qapp.processEvents()
        assert window.pan_x_spin.isEnabled()
        assert window.tile_w_spin.isEnabled()
    finally:
        window.close()
        window.cache.close()
