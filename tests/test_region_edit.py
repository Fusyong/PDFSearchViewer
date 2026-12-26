"""Coordinate-filter rectangle hit-testing and drag math."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QAbstractSpinBox, QApplication

from pdfsearchviewer.region_edit import (
    RegionHandle,
    apply_handle_drag,
    hit_test_handle,
    normalize_bbox,
)
from pdfsearchviewer.ui.page_view import PageLayout, PageView, _PageCanvas
from pdfsearchviewer.ui.search_panel import SearchPanel


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_normalize_and_resize_handles():
    assert normalize_bbox((10, 20, 5, 8)) == (5, 8, 10, 20)
    start = (10.0, 20.0, 40.0, 50.0)
    moved = apply_handle_drag(start, RegionHandle.MOVE, dx=3, dy=-2)
    assert moved == (13.0, 18.0, 43.0, 48.0)
    east = apply_handle_drag(start, RegionHandle.E, dx=5, dy=0)
    assert east == (10.0, 20.0, 45.0, 50.0)
    north = apply_handle_drag(start, RegionHandle.N, dx=0, dy=-4)
    assert north == (10.0, 16.0, 40.0, 50.0)
    clamped = apply_handle_drag(
        start,
        RegionHandle.MOVE,
        dx=100,
        dy=100,
        bounds=(0.0, 0.0, 60.0, 70.0),
    )
    assert clamped[2] <= 60.0
    assert clamped[3] <= 70.0


def test_hit_test_corners_and_interior():
    box = (0.0, 0.0, 100.0, 50.0)
    assert (
        hit_test_handle(box, 0, 0, zoom=1.0, origin=(0.0, 0.0)) == RegionHandle.NW
    )
    assert (
        hit_test_handle(box, 100, 50, zoom=1.0, origin=(0.0, 0.0)) == RegionHandle.SE
    )
    assert (
        hit_test_handle(box, 50, 25, zoom=1.0, origin=(0.0, 0.0)) == RegionHandle.MOVE
    )
    assert hit_test_handle(box, 200, 200, zoom=1.0, origin=(0.0, 0.0)) is None


def test_canvas_keeps_region_after_set(qapp):
    canvas = _PageCanvas()
    img = QImage(200, 200, QImage.Format.Format_RGB32)
    img.fill(Qt.GlobalColor.white)
    canvas.set_page_image(img, 1.0, page_bounds=(0.0, 0.0, 200.0, 200.0))
    canvas.set_filter_region((20.0, 30.0, 80.0, 90.0))
    assert canvas.filter_region() == (20.0, 30.0, 80.0, 90.0)
    # Re-render must not wipe the overlay.
    canvas.set_page_image(img, 2.0, page_bounds=(0.0, 0.0, 200.0, 200.0))
    assert canvas.filter_region() == (20.0, 30.0, 80.0, 90.0)
    canvas.set_filter_region(None)
    assert canvas.filter_region() is None


def test_page_view_default_layout_is_book(qapp):
    view = PageView()
    assert view._layout == PageLayout.BOOK
    assert view.layout_combo.currentData() == PageLayout.BOOK.value
    assert view._page_step() == 2
    view._set_layout(PageLayout.SINGLE)
    assert view._layout == PageLayout.SINGLE
    assert view._page_step() == 1
    assert view.canvas_left.isHidden()
    view._set_layout(PageLayout.FACING)
    assert view._layout == PageLayout.FACING
    assert view._page_step() == 2
    assert not view.canvas_left.isHidden()


def test_page_view_region_syncs_with_search_panel(qapp, tmp_path):
    panel = SearchPanel(recent_path=tmp_path / "recent.json")
    view = PageView()
    img = QImage(300, 400, QImage.Format.Format_RGB32)
    img.fill(Qt.GlobalColor.white)
    view.canvas.set_page_image(img, 1.0, page_bounds=(0.0, 0.0, 300.0, 400.0))

    committed = []
    view.region_picked.connect(
        lambda box, side, layout: committed.append((box, side, layout))
    )
    view.canvas.set_filter_region((10.0, 20.0, 110.0, 120.0))
    view.canvas.region_committed.emit((10.0, 20.0, 110.0, 120.0))
    # Default browse layout is book; right canvas → right-side region only.
    assert committed == [((10.0, 20.0, 110.0, 120.0), "right", "book")]

    panel.apply_region((10.0, 20.0, 110.0, 120.0), side="both", apply=False)
    assert panel.use_region.isChecked()
    assert panel.region_left_x0.value() == pytest.approx(10.0)
    assert panel.region_right_y1.value() == pytest.approx(120.0)

    panel.region_left_x1.setValue(150)
    panel.region_right_x1.setValue(150)
    style, _, _ = panel.match_bounds()
    assert style.region is not None
    assert style.region[2] == pytest.approx(150.0)
    view.set_filter_regions(style.region_left, style.region_right, global_region=True)
    assert view.canvas.filter_region()[2] == pytest.approx(150.0)

    panel.use_region.setChecked(False)
    style, _, _ = panel.match_bounds()
    assert style.region is None
    view.set_filter_region(None)
    assert view.canvas.filter_region() is None


def test_apply_region_side_only_updates_one_column(qapp, tmp_path):
    panel = SearchPanel(recent_path=tmp_path / "recent.json")
    panel.apply_region((1, 2, 3, 4), side="left", scope="book", apply=False)
    assert panel.region_left_x0.value() == pytest.approx(1.0)
    assert panel.region_right_x0.value() == pytest.approx(0.0)
    panel.apply_region((10, 20, 30, 40), side="right", scope="book", apply=False)
    assert panel.region_left_x0.value() == pytest.approx(1.0)
    assert panel.region_right_x1.value() == pytest.approx(30.0)
    style, _, _ = panel.match_bounds()
    assert style.region_scope.value == "book"
    assert style.region_left == (1.0, 2.0, 3.0, 4.0)
    assert style.region_right == (10.0, 20.0, 30.0, 40.0)


def test_filter_fields_stay_narrow_and_enter_applies(qapp, tmp_path):
    from PySide6.QtTest import QTest

    panel = SearchPanel(recent_path=tmp_path / "recent.json")
    panel.set_bounds_open(True)
    panel.show()
    qapp.processEvents()
    assert panel.region_left_x0.buttonSymbols() == QAbstractSpinBox.ButtonSymbols.NoButtons
    assert panel.page_from.buttonSymbols() == QAbstractSpinBox.ButtonSymbols.NoButtons
    assert panel.size_min.buttonSymbols() == QAbstractSpinBox.ButtonSymbols.NoButtons
    assert panel.region_left_x0.maximumWidth() <= 130
    assert panel.page_from.maximumWidth() <= 100
    assert panel.font_edit.maximumWidth() <= 220
    assert panel.size_min.maximumWidth() <= 110
    assert panel.color_edit.maximumWidth() <= 140

    panel.use_region.setChecked(True)
    fired: list[int] = []
    panel.filters_changed.connect(lambda: fired.append(1))
    edit = panel.region_left_x0.lineEdit()
    edit.setFocus()
    edit.selectAll()
    QTest.keyClicks(edit, "15.5")
    fired.clear()
    QTest.keyClick(edit, Qt.Key.Key_Return)
    qapp.processEvents()
    assert panel.region_left_x0.value() == pytest.approx(15.5)
    assert fired
    panel.close()


def test_region_axis_labels_stay_beside_the_fields(qapp, tmp_path):
    panel = SearchPanel(recent_path=tmp_path / "recent.json")
    panel.set_bounds_open(True)
    panel.resize(520, 900)
    panel.show()
    qapp.processEvents()
    grid = panel.use_region.parentWidget().layout().itemAt(1).layout()
    label = grid.itemAtPosition(1, 0).widget()
    spin = grid.itemAtPosition(1, 1).widget()
    gap = spin.x() - (label.x() + label.width())
    assert label.width() < 48
    assert gap <= 8
    panel.close()
