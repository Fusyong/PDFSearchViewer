from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from pdfsearchviewer.models import CameraSettings, Hit, LayoutMode, ViewMode
from pdfsearchviewer.ui.hit_grid import (
    HitGrid,
    arrow_step,
    next_hit_in_direction,
    tile_outer_size,
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _hit(hit_id: int, page: int) -> Hit:
    return Hit(
        hit_id=hit_id,
        page=page,
        text="甲",
        normalized_text="甲",
        bbox=(0.0, 0.0, 10.0, 10.0),
        char_start=0,
        char_end=1,
        font="SimSun",
        size=12.0,
        color=0,
    )


def test_arrow_step_ignores_modified_keys():
    assert arrow_step(Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier) == (0, 1)
    assert arrow_step(Qt.Key.Key_Up, Qt.KeyboardModifier.KeypadModifier) == (-1, 0)
    assert arrow_step(Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier) is None
    assert arrow_step(Qt.Key.Key_Down, Qt.KeyboardModifier.ControlModifier) is None
    assert arrow_step(Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier) is None


def test_next_hit_skips_empty_cells_and_stops_at_the_edge():
    cells = {
        (0, 1): 10,
        (1, 0): 20,
        (1, 1): 30,
        (2, 1): 40,
    }
    assert next_hit_in_direction(cells, None, 0, 1) == 10
    assert next_hit_in_direction(cells, None, -1, 0) == 40
    assert next_hit_in_direction(cells, (0, 1), 1, 0) == 30
    assert next_hit_in_direction(cells, (0, 1), 0, -1) is None
    assert next_hit_in_direction(cells, (1, 1), 1, 0) == 40
    assert next_hit_in_direction(cells, (1, 1), 0, -1) == 20
    assert next_hit_in_direction(cells, (2, 1), 0, -1) is None
    assert next_hit_in_direction(cells, (1, 0), 1, 0) is None
    assert next_hit_in_direction({}, (0, 0), 0, 1) is None


def _show(grid: HitGrid, qapp: QApplication) -> None:
    grid.resize(900, 700)
    grid.show()
    qapp.processEvents()


def _press(widget, key, qapp: QApplication, modifier=Qt.KeyboardModifier.NoModifier) -> None:
    QTest.keyClick(widget, key, modifier)
    qapp.processEvents()


def test_row_layout_arrows_follow_the_grid(qapp: QApplication):
    grid = HitGrid()
    grid.set_camera(
        CameraSettings(
            view_mode=ViewMode.FIT_WIDTH,
            layout=LayoutMode.ROW,
            columns=3,
            tile_w=80,
            tile_h=40,
        )
    )
    grid.set_hits([_hit(i, i) for i in range(5)])
    _show(grid, qapp)
    selected: list[int] = []
    grid.hit_selected.connect(selected.append)

    QTest.mouseClick(grid._tiles[0], Qt.MouseButton.LeftButton)
    qapp.processEvents()
    assert selected == [0]
    assert qapp.focusWidget() is grid

    _press(grid, Qt.Key.Key_Right, qapp)
    _press(grid, Qt.Key.Key_Right, qapp)
    _press(grid, Qt.Key.Key_Right, qapp)  # edge of the row: stay put
    _press(grid, Qt.Key.Key_Down, qapp)  # nothing under the last column
    assert selected == [0, 1, 2]
    _press(grid, Qt.Key.Key_Left, qapp)
    _press(grid, Qt.Key.Key_Down, qapp)
    assert selected[-1] == 4
    _press(grid, Qt.Key.Key_Left, qapp)
    _press(grid, Qt.Key.Key_Up, qapp)
    assert selected[-1] == 0

    before = len(selected)
    _press(grid, Qt.Key.Key_Right, qapp, Qt.KeyboardModifier.ShiftModifier)
    assert len(selected) == before

    grid.close()
    grid.deleteLater()
    qapp.processEvents()


def test_column_layout_down_stays_in_the_lane(qapp: QApplication):
    grid = HitGrid()
    grid.set_camera(
        CameraSettings(
            view_mode=ViewMode.LOCAL,
            layout=LayoutMode.COLUMN,
            columns=2,
            tile_w=80,
            tile_h=40,
        )
    )
    grid.set_hits([_hit(i, i) for i in range(4)])
    _show(grid, qapp)
    selected: list[int] = []
    grid.hit_selected.connect(selected.append)
    grid._select(0)
    _press(grid, Qt.Key.Key_Down, qapp)
    _press(grid, Qt.Key.Key_Right, qapp)
    assert selected[-2:] == [1, 3]
    grid.close()
    grid.deleteLater()
    qapp.processEvents()


def test_book_arrows_follow_match_order(qapp: QApplication):
    grid = HitGrid()
    grid.set_camera(CameraSettings(view_mode=ViewMode.BOOK, tile_w=80, tile_h=40))
    # Match order, not page packing: pdf 0 → right, pdf 1 → left, pdf 2 → right
    grid.set_hits(
        [
            _hit(10, 0),
            _hit(20, 1),
            _hit(30, 2),
            _hit(40, 2),
        ]
    )
    _show(grid, qapp)
    selected: list[int] = []
    grid.hit_selected.connect(selected.append)
    grid._select(10)
    _press(grid, Qt.Key.Key_Down, qapp)
    _press(grid, Qt.Key.Key_Down, qapp)
    _press(grid, Qt.Key.Key_Down, qapp)
    _press(grid, Qt.Key.Key_Left, qapp)
    _press(grid, Qt.Key.Key_Up, qapp)
    assert selected == [10, 20, 30, 40, 30, 20]

    box = grid._tiles[20].mark_cb
    box.setFocus()
    qapp.processEvents()
    assert qapp.focusWidget() is box
    _press(box, Qt.Key.Key_Right, qapp)
    assert selected[-1] == 30

    grid.close()
    grid.deleteLater()
    qapp.processEvents()


def _click(widget, qapp: QApplication, modifier=Qt.KeyboardModifier.NoModifier) -> None:
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, modifier)
    qapp.processEvents()


def _bordered(grid: HitGrid) -> set[int]:
    return {hid for hid, tile in grid._tiles.items() if tile.styleSheet()}


def _row_grid(qapp: QApplication, hits: list[Hit], columns: int = 4) -> HitGrid:
    grid = HitGrid()
    grid.set_camera(
        CameraSettings(
            view_mode=ViewMode.FIT_WIDTH,
            layout=LayoutMode.ROW,
            columns=columns,
            tile_w=80,
            tile_h=40,
        )
    )
    grid.set_hits(hits)
    _show(grid, qapp)
    return grid


def _close(grid: HitGrid, qapp: QApplication) -> None:
    grid.close()
    grid.deleteLater()
    qapp.processEvents()


def test_ctrl_click_toggles_tiles_and_plain_click_replaces(qapp: QApplication):
    grid = _row_grid(qapp, [_hit(i, i) for i in range(4)])
    chosen: list[int] = []
    grid.hit_selected.connect(chosen.append)

    _click(grid._tiles[0], qapp)
    _click(grid._tiles[2].image_label, qapp, Qt.KeyboardModifier.ControlModifier)
    _click(grid._tiles[3], qapp, Qt.KeyboardModifier.ControlModifier)
    assert grid._selected_ids == {0, 2, 3}
    assert grid._selected == 3
    assert _bordered(grid) == {0, 2, 3}
    assert chosen == [0, 2, 3]

    _click(grid._tiles[2], qapp, Qt.KeyboardModifier.ControlModifier)
    assert grid._selected_ids == {0, 3}
    assert grid._selected == 3
    assert _bordered(grid) == {0, 3}
    assert chosen == [0, 2, 3]

    _click(grid._tiles[3], qapp, Qt.KeyboardModifier.ControlModifier)
    assert grid._selected_ids == {0}
    assert grid._selected == 0
    assert chosen == [0, 2, 3, 0]

    _click(grid._tiles[0], qapp, Qt.KeyboardModifier.ControlModifier)
    assert grid._selected_ids == set()
    assert grid._selected is None
    assert _bordered(grid) == set()
    assert chosen == [0, 2, 3, 0]

    _click(grid._tiles[1], qapp)
    assert grid._selected_ids == {1}
    assert _bordered(grid) == {1}
    _close(grid, qapp)


def test_arrow_keeps_only_the_tile_it_moves_to(qapp: QApplication):
    grid = _row_grid(qapp, [_hit(i, i) for i in range(3)], columns=3)
    _click(grid._tiles[0], qapp)
    _click(grid._tiles[2], qapp, Qt.KeyboardModifier.ControlModifier)
    assert grid._selected == 2
    _press(grid, Qt.Key.Key_Left, qapp)
    assert grid._selected_ids == {1}
    assert _bordered(grid) == {1}
    _close(grid, qapp)


def test_rebuild_keeps_ctrl_selection_and_drops_missing_hits(qapp: QApplication):
    grid = _row_grid(qapp, [_hit(i, i) for i in range(4)])
    _click(grid._tiles[0], qapp)
    _click(grid._tiles[1], qapp, Qt.KeyboardModifier.ControlModifier)
    grid.set_hits([_hit(i, i) for i in range(4)])
    qapp.processEvents()
    assert grid._selected_ids == {0, 1}
    assert grid._selected == 1
    assert _bordered(grid) == {0, 1}

    grid.set_hits([_hit(1, 0), _hit(8, 1)])
    qapp.processEvents()
    assert grid._selected_ids == {1}
    assert grid._selected == 1
    assert _bordered(grid) == {1}
    _close(grid, qapp)


def _apply_marks(grid: HitGrid):
    applied: list[tuple[int, object]] = []

    def _apply(hit_id: int, mark) -> None:
        applied.append((hit_id, mark))
        grid.update_hit_mark(hit_id, mark)

    grid.mark_changed.connect(_apply)
    return applied


def test_mark_on_one_selected_tile_is_copied_to_the_group(qapp: QApplication, monkeypatch):
    asked: list[str] = []
    monkeypatch.setattr(
        "pdfsearchviewer.ui.hit_tile.ask_mark_note",
        lambda parent=None: asked.append("ask") or "勘误",
    )
    grid = _row_grid(qapp, [_hit(i, i) for i in range(4)])
    applied = _apply_marks(grid)
    _click(grid._tiles[0], qapp)
    _click(grid._tiles[2], qapp, Qt.KeyboardModifier.ControlModifier)
    _click(grid._tiles[3], qapp, Qt.KeyboardModifier.ControlModifier)
    QTest.mouseClick(grid._tiles[2].mark_cb, Qt.MouseButton.LeftButton)
    QTest.qWait(30)
    qapp.processEvents()
    assert asked == ["ask"]
    assert applied == [(2, "勘误"), (0, "勘误"), (3, "勘误")]
    assert grid._selected_ids == {0, 2, 3}
    for hid in (0, 2, 3):
        assert grid._tiles[hid].mark_cb.isChecked() is True
        assert grid.get_hit(hid).mark == "勘误"
    assert grid._tiles[1].mark_cb.isChecked() is False
    _close(grid, qapp)


def test_clearing_a_mark_clears_the_whole_group(qapp: QApplication, monkeypatch):
    def _forbidden(parent=None):
        raise AssertionError("取消标记时不应再询问信息")

    monkeypatch.setattr("pdfsearchviewer.ui.hit_tile.ask_mark_note", _forbidden)
    hits = [_hit(i, i) for i in range(3)]
    for hit in hits:
        hit.mark = "勘误"
    grid = _row_grid(qapp, hits, columns=3)
    applied = _apply_marks(grid)
    _click(grid._tiles[0], qapp)
    _click(grid._tiles[1], qapp, Qt.KeyboardModifier.ControlModifier)
    _click(grid._tiles[2], qapp, Qt.KeyboardModifier.ControlModifier)
    QTest.mouseClick(grid._tiles[0].mark_cb, Qt.MouseButton.LeftButton)
    QTest.qWait(30)
    qapp.processEvents()
    assert applied == [(0, None), (1, None), (2, None)]
    assert all(grid._tiles[i].mark_cb.isChecked() is False for i in range(3))
    assert all(grid.get_hit(i).mark is None for i in range(3))
    _close(grid, qapp)


def test_mark_outside_the_group_stays_on_that_tile(qapp: QApplication, monkeypatch):
    monkeypatch.setattr(
        "pdfsearchviewer.ui.hit_tile.ask_mark_note",
        lambda parent=None: "仅此",
    )
    grid = _row_grid(qapp, [_hit(i, i) for i in range(3)], columns=3)
    applied = _apply_marks(grid)
    _click(grid._tiles[0], qapp)
    _click(grid._tiles[1], qapp, Qt.KeyboardModifier.ControlModifier)
    QTest.mouseClick(grid._tiles[2].mark_cb, Qt.MouseButton.LeftButton)
    QTest.qWait(30)
    qapp.processEvents()
    assert applied == [(2, "仅此")]
    assert grid.get_hit(0).mark is None
    assert grid.get_hit(1).mark is None
    assert grid._tiles[2].mark_cb.isChecked() is True
    assert grid._selected_ids == {0, 1}
    _close(grid, qapp)


def test_arrow_with_no_selection_enters_the_grid(qapp: QApplication):
    grid = HitGrid()
    grid.set_camera(
        CameraSettings(view_mode=ViewMode.FIT_WIDTH, layout=LayoutMode.ROW, columns=2)
    )
    grid.set_hits([_hit(1, 0), _hit(2, 1), _hit(3, 2)])
    _show(grid, qapp)
    selected: list[int] = []
    grid.hit_selected.connect(selected.append)
    grid.setFocus()
    _press(grid, Qt.Key.Key_Down, qapp)
    assert selected == [1]
    grid.close()
    grid.deleteLater()
    qapp.processEvents()


def test_tile_padding_matches_on_every_side(qapp: QApplication):
    grid = HitGrid()
    cam = CameraSettings(tile_w=220, tile_h=60)
    grid.set_camera(cam)
    grid.set_hits([_hit(1, 0)])
    _show(grid, qapp)
    tile = grid._tiles[1]
    outer = tile_outer_size(cam.tile_w, cam.tile_h)
    assert tile.size() == outer
    extra_w = tile.width() - cam.tile_w
    extra_h = tile.height() - cam.tile_h
    assert extra_w == extra_h
    _close(grid, qapp)


def test_fit_width_and_book_tiles_fill_the_grid(qapp: QApplication):
    grid = HitGrid()
    grid.set_camera(CameraSettings(view_mode=ViewMode.FIT_WIDTH, columns=2))
    grid.set_hits([_hit(1, 0), _hit(2, 1)])
    _show(grid, qapp)
    fit_w = grid._tiles[1].width()
    assert fit_w > 200
    assert grid._tiles[1].width() == grid._tiles[2].width()

    grid.set_camera(CameraSettings(view_mode=ViewMode.BOOK))
    grid.set_hits([_hit(1, 0), _hit(2, 1)])
    qapp.processEvents()
    assert grid._tiles[1].width() == grid._tiles[2].width()
    assert grid._tiles[1].width() > 200
    _close(grid, qapp)
