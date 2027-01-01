from __future__ import annotations

import os
import sqlite3

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog

from pdfsearchviewer.cache import IndexCache
from pdfsearchviewer.models import Hit
from pdfsearchviewer.page_numbers import to_display_page
from pdfsearchviewer.stats import EMPTY_MARK_LABEL, UNMARKED_LABEL, group_hits, summary_counts
from pdfsearchviewer.ui.hit_tile import CAPTION_TEXT_COLOR, HitTile, MarkNoteDialog
from pdfsearchviewer.ui.stats_panel import StatsPanel


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _hit(hit_id: int, mark: str | None, page: int = 0) -> Hit:
    return Hit(hit_id, page, "甲", "甲", (0.0, 0.0, 1.0, 1.0), 0, 1, "F", 10.0, 0, mark=mark)


def test_group_by_mark_splits_notes_and_names_empty():
    hits = [
        _hit(1, None),
        _hit(2, ""),
        _hit(3, "   "),
        _hit(4, "勘误"),
        _hit(5, " 勘误 "),
        _hit(6, EMPTY_MARK_LABEL),
    ]
    ordered = group_hits(hits, "mark")
    groups = {g.key: g for g in ordered}
    assert sum(g.count for g in groups.values()) == len(hits)
    assert groups["\x00"].label == UNMARKED_LABEL
    assert groups["\x00"].hit_ids == [1]
    assert groups["\x01"].label == EMPTY_MARK_LABEL
    assert groups["\x01"].hit_ids == [2, 3]
    assert groups["\x02勘误"].label == "勘误"
    assert groups["\x02勘误"].hit_ids == [4, 5]
    assert groups["\x02" + EMPTY_MARK_LABEL].label == EMPTY_MARK_LABEL
    assert groups["\x02" + EMPTY_MARK_LABEL].hit_ids == [6]
    # Groups follow the earliest hit in each group (match order).
    assert [g.key for g in ordered] == ["\x00", "\x01", "\x02勘误", "\x02" + EMPTY_MARK_LABEL]
    counts = summary_counts(hits)
    assert counts["marked"] == 5
    assert counts["unmarked"] == 1


def test_groups_ordered_by_earliest_hit_not_by_count():
    hits = [
        _hit(0, None, page=0),
        _hit(1, None, page=0),
        _hit(2, None, page=0),
        _hit(3, "晚", page=1),
    ]
    hits[0] = Hit(0, 0, "乙", "乙", (0.0, 0.0, 1.0, 1.0), 0, 1, "F", 10.0, 0)
    hits[1] = Hit(1, 0, "甲", "甲", (0.0, 0.0, 1.0, 1.0), 0, 1, "F", 10.0, 0)
    hits[2] = Hit(2, 0, "甲", "甲", (0.0, 0.0, 1.0, 1.0), 0, 1, "F", 10.0, 0)
    hits[3] = Hit(3, 1, "丙", "丙", (0.0, 0.0, 1.0, 1.0), 0, 1, "F", 10.0, 0)
    groups = group_hits(hits, "text")
    assert [g.label for g in groups] == ["乙", "甲", "丙"]
    assert groups[1].count == 2
    assert groups[1].hit_ids == [1, 2]


def test_stats_panel_lists_mark_groups(qapp: QApplication):
    panel = StatsPanel()
    panel.set_hits([_hit(1, None), _hit(2, ""), _hit(3, "勘误"), _hit(4, "勘误")])
    panel.select_group("mark")
    assert panel.tabs.tabToolTip(panel.tabs.currentIndex()) == "按信息比对"
    qapp.processEvents()
    labels = [panel.table.item(row, 1).text() for row in range(panel.table.rowCount())]
    assert labels.count("勘误") == 1
    assert EMPTY_MARK_LABEL in labels
    assert UNMARKED_LABEL in labels
    assert panel.hit_count.text() == "命中 4"
    assert panel.summary.text() == "分组 3    数量 4"


def test_stats_header_sorts_by_label_and_count(qapp: QApplication):
    panel = StatsPanel()
    panel.set_hits(
        [
            Hit(1, 0, "乙", "乙", (0, 0, 1, 1), 0, 1, "F", 10.0, 0),
            Hit(2, 0, "甲", "甲", (0, 0, 1, 1), 0, 1, "F", 9.0, 0),
            Hit(3, 0, "甲", "甲", (0, 0, 1, 1), 0, 1, "F", 9.0, 0),
            Hit(4, 0, "丙", "丙", (0, 0, 1, 1), 0, 1, "F", 12.0, 0),
        ]
    )
    labels = lambda: [panel.table.item(row, 1).text() for row in range(panel.table.rowCount())]
    ids = lambda: [panel.table.item(row, 0).text() for row in range(panel.table.rowCount())]
    assert labels() == ["乙", "甲", "丙"]
    assert ids() == ["1", "2", "3"]

    header = panel.table.horizontalHeader()
    header.sectionClicked.emit(1)
    assert labels() == ["丙", "乙", "甲"]
    header.sectionClicked.emit(1)
    assert labels() == ["甲", "乙", "丙"]

    counts = lambda: [int(panel.table.item(row, 2).text()) for row in range(panel.table.rowCount())]
    header.sectionClicked.emit(2)
    assert counts() == [1, 1, 2]
    header.sectionClicked.emit(2)
    assert counts() == [2, 1, 1]
    assert labels()[0] == "甲"
    assert ids()[0] == "2"

    selected: list[set[int] | None] = []
    panel.filter_requested.connect(selected.append)
    panel.table.selectRow(0)
    assert selected[-1] == {2, 3}

    header.sectionClicked.emit(0)
    assert ids() == ["1", "2", "3"]
    assert labels() == ["乙", "甲", "丙"]

    panel.select_group("size")
    size_header = panel.table.horizontalHeader()
    size_header.sectionClicked.emit(1)
    assert labels() == ["9.00 pt", "10.00 pt", "12.00 pt"]


def test_tile_shows_only_the_page_and_one_mark_box(qapp: QApplication):
    hit = _hit(7, None, page=4)
    tile = HitTile(hit, page_offset=2)
    tile.show()
    qapp.processEvents()
    assert tile.meta.text() == f"p{to_display_page(4, 2)}"
    assert tile.meta.parentWidget() is tile.mark_cb.parentWidget()
    boxes = tile.findChildren(QCheckBox)
    assert [box.text() for box in boxes] == ["标记"]
    assert boxes[0].isChecked() is False

    hit.mark = ""
    tile.update_hit(hit)
    assert tile.mark_cb.isChecked() is True
    assert tile.mark_cb.toolTip() == EMPTY_MARK_LABEL

    hit.mark = "勘误"
    tile.update_hit(hit)
    assert tile.mark_cb.toolTip() == "勘误"
    tile.close()


def test_tile_overlays_page_and_mark_on_the_screenshot(qapp: QApplication):
    tile = HitTile(_hit(7, None, page=4), page_offset=2)
    tile.setFixedSize(240, 80)
    pix = QPixmap(220, 60)
    pix.fill(QColor(40, 40, 40))
    tile.set_pixmap(pix)
    tile.show()
    qapp.processEvents()
    image = tile.image_label.geometry()
    caption = tile.caption.geometry()
    mark_right = tile.mark_cb.mapTo(tile, tile.mark_cb.rect().topRight()).x()
    pix_w = int(round(pix.deviceIndependentSize().width()))
    pix_h = int(round(pix.deviceIndependentSize().height()))
    shot_x = image.x() + (image.width() - pix_w) // 2
    shot_y = image.y() + (image.height() - pix_h) // 2
    assert caption.left() == shot_x
    assert caption.bottom() == shot_y + pix_h - 1
    assert caption.right() == mark_right
    assert caption.width() < pix_w
    meta_pos = tile.meta.mapTo(tile, tile.meta.rect().center())
    mark_pos = tile.mark_cb.mapTo(tile, tile.mark_cb.rect().center())
    assert caption.contains(meta_pos)
    assert caption.contains(mark_pos)
    tile.close()


def test_tile_caption_uses_logical_pixmap_size_on_hidpi(qapp: QApplication):
    tile = HitTile(_hit(7, None, page=4), page_offset=2)
    tile.setFixedSize(240, 80)
    pix = QPixmap(275, 75)
    pix.setDevicePixelRatio(1.25)
    pix.fill(QColor(40, 40, 40))
    tile.set_pixmap(pix)
    tile.show()
    qapp.processEvents()
    image = tile.image_label.geometry()
    caption = tile.caption.geometry()
    pix_w = int(round(pix.deviceIndependentSize().width()))
    pix_h = int(round(pix.deviceIndependentSize().height()))
    shot_x = image.x() + (image.width() - pix_w) // 2
    shot_y = image.y() + (image.height() - pix_h) // 2
    assert pix_w == 220
    assert pix_h == 60
    assert caption.left() == shot_x
    assert caption.bottom() == shot_y + pix_h - 1
    tile.close()


def _caption_ink(tile: HitTile, widget) -> set[tuple[int, int, int]]:
    image = tile.grab().toImage()
    origin = widget.mapTo(tile, widget.rect().topLeft())
    found: set[tuple[int, int, int]] = set()
    for y in range(origin.y(), origin.y() + widget.height()):
        for x in range(origin.x(), origin.x() + widget.width()):
            color = image.pixelColor(x, y)
            if min(color.red(), color.green(), color.blue()) < 250:
                found.add((color.red(), color.green(), color.blue()))
    return found


def test_tile_page_and_mark_are_about_60_percent_gray(qapp: QApplication):
    tile = HitTile(_hit(7, None, page=4), page_offset=2)
    pix = QPixmap(220, 60)
    pix.fill(QColor(255, 255, 255))
    tile.set_pixmap(pix)
    tile.show()
    qapp.processEvents()
    gray = (
        CAPTION_TEXT_COLOR.red(),
        CAPTION_TEXT_COLOR.green(),
        CAPTION_TEXT_COLOR.blue(),
    )
    assert gray == (102, 102, 102)
    meta_ink = _caption_ink(tile, tile.meta)
    mark_ink = _caption_ink(tile, tile.mark_cb)
    assert gray in meta_ink
    assert gray in mark_ink
    assert (0, 0, 0) not in meta_ink
    assert (0, 0, 0) not in mark_ink
    tile.close()


def test_checking_mark_asks_and_emits_note(qapp: QApplication, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        "pdfsearchviewer.ui.hit_tile.ask_mark_note",
        lambda parent=None: "勘误",
    )
    tile = HitTile(_hit(3, None))
    notes: list[tuple[int, object]] = []
    tile.mark_changed.connect(lambda hit_id, note: notes.append((hit_id, note)))
    tile.show()
    qapp.processEvents()
    QTest.mouseClick(tile.mark_cb, Qt.MouseButton.LeftButton)
    QTest.qWait(30)
    assert notes == [(3, "勘误")]
    assert tile.mark_cb.isChecked() is True
    tile.close()


def test_unchecking_mark_clears_without_dialog(qapp: QApplication, monkeypatch: pytest.MonkeyPatch):
    def _forbidden(parent=None):
        raise AssertionError("取消标记时不应再询问信息")

    monkeypatch.setattr("pdfsearchviewer.ui.hit_tile.ask_mark_note", _forbidden)
    tile = HitTile(_hit(3, "勘误"))
    notes: list[object] = []
    tile.mark_changed.connect(lambda _hit_id, note: notes.append(note))
    tile.show()
    qapp.processEvents()
    assert tile.mark_cb.isChecked() is True
    QTest.mouseClick(tile.mark_cb, Qt.MouseButton.LeftButton)
    QTest.qWait(30)
    assert notes == [None]
    assert tile.mark_cb.isChecked() is False
    tile.close()


def test_mark_dialog_enter_keeps_text_and_escape_is_empty(qapp: QApplication):
    dialog = MarkNoteDialog()
    dialog.show()
    qapp.processEvents()
    dialog.edit.setText("  勘误  ")
    QTest.keyClick(dialog.edit, Qt.Key.Key_Return)
    assert dialog.note == "勘误"
    assert dialog.result() == QDialog.DialogCode.Accepted

    empty = MarkNoteDialog()
    empty.show()
    qapp.processEvents()
    QTest.keyClick(empty.edit, Qt.Key.Key_Return)
    assert empty.note == ""
    assert empty.result() == QDialog.DialogCode.Accepted

    discarded = MarkNoteDialog()
    discarded.show()
    qapp.processEvents()
    discarded.edit.setText("不会保存")
    QTest.keyClick(discarded.edit, Qt.Key.Key_Escape)
    assert discarded.note == ""
    assert discarded.result() == QDialog.DialogCode.Accepted

    closed = MarkNoteDialog()
    closed.edit.setText("关掉")
    closed.reject()
    assert closed.note == ""


def test_old_reviews_migrate_to_mark_notes(tmp_path):
    db = tmp_path / "old.sqlite3"
    conn = sqlite3.connect(db)
    conn.execute(
        """
        CREATE TABLE hits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            search_id INTEGER NOT NULL,
            hit_id INTEGER NOT NULL,
            page INTEGER NOT NULL,
            text TEXT NOT NULL,
            normalized_text TEXT NOT NULL,
            bbox_json TEXT NOT NULL,
            char_start INTEGER NOT NULL,
            char_end INTEGER NOT NULL,
            font TEXT NOT NULL,
            size REAL NOT NULL,
            color INTEGER NOT NULL,
            reviewed INTEGER
        )
        """
    )
    conn.executemany(
        """
        INSERT INTO hits (
            search_id, hit_id, page, text, normalized_text, bbox_json,
            char_start, char_end, font, size, color, reviewed
        ) VALUES (1, ?, 0, 'a', 'a', '[0, 0, 1, 1]', 0, 1, 'F', 10, 0, ?)
        """,
        [(1, 1), (2, 0), (3, None)],
    )
    conn.commit()
    conn.close()

    cache = IndexCache(db)
    loaded = {hit.hit_id: hit.mark for hit in cache.load_hits(1)}
    cache.close()
    assert loaded == {1: "正确", 2: "有误", 3: None}
