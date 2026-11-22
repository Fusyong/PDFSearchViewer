"""Main window panes expand instead of shrink-wrapping to fixed widths."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSize
from PySide6.QtWidgets import QApplication, QSizePolicy

from pdfsearchviewer.ui.main_window import MainWindow
from pdfsearchviewer.ui.stats_panel import StatsPanel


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
        assert window._search_scroll.height() >= search_h
        assert not window._search_scroll.verticalScrollBar().isVisible()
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
