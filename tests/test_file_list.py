"""File list: add, reorder, and insert blank pages. The window follows the list."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from pdfsearchviewer.binder import BlankPart, FilePart
from pdfsearchviewer.models import SearchQuery
from pdfsearchviewer.search_engine import search
from pdfsearchviewer.ui.file_list import FileListPanel
from pdfsearchviewer.ui.hit_table import COL_BOOK_PAGE, COL_PDF_PAGE
from pdfsearchviewer.ui.main_window import MainWindow
from pdfsearchviewer.ui.page_view import PageView


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _part(name: str, pages: int, size: tuple[float, float]) -> FilePart:
    return FilePart(
        path=rf"D:\books\{name}.pdf",
        fingerprint=name,
        page_count=pages,
        first_size=size,
        last_size=size,
    )


def _pdf(path: Path, text: str, width: float = 300, height: float = 400) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    page = doc.new_page(width=width, height=height)
    page.insert_text((40, 60), text, fontsize=12, fontname="helv")
    doc.save(path)
    doc.close()
    return path


def _done(widget, qapp: QApplication) -> None:
    widget.close()
    widget.deleteLater()
    qapp.processEvents()


def test_list_inserts_blank_between_files_and_can_reorder(qapp):
    panel = FileListPanel()
    changes: list[int] = []
    panel.composition_changed.connect(lambda: changes.append(1))
    alpha = _part("alpha", 2, (300, 400))
    beta = _part("beta", 1, (200, 250))
    panel.set_parts([alpha, beta])
    assert changes == []
    assert "第 1–2 页" in panel.list.item(0).text()
    assert "第 3 页" in panel.list.item(1).text()
    assert panel.list.item(0).toolTip().endswith("alpha.pdf")

    panel.list.setCurrentRow(0)
    panel.insert_blank()
    assert changes == [1]
    assert isinstance(panel.parts()[1], BlankPart)
    blank = panel.parts()[1]
    assert (blank.width, blank.height) == (300.0, 400.0)
    assert "空白页" in panel.list.item(1).text()
    assert "第 3 页" in panel.list.item(1).text()
    assert "第 4 页" in panel.list.item(2).text()

    panel.insert_blank(before=True)
    assert [type(part) for part in panel.parts()] == [
        FilePart,
        BlankPart,
        BlankPart,
        FilePart,
    ]

    panel.move_up()
    assert isinstance(panel.parts()[0], BlankPart)
    panel.list.setCurrentRow(0)
    before = len(changes)
    panel.move_up()
    assert len(changes) == before

    panel.list.setCurrentRow(3)
    panel.remove_selected()
    assert [type(part) for part in panel.parts()] == [BlankPart, FilePart, BlankPart]
    _done(panel, qapp)


def test_drag_reorders_and_updates_page_ranges(qapp):
    panel = FileListPanel()
    alpha = _part("alpha", 1, (300, 400))
    beta = _part("beta", 1, (200, 250))
    panel.set_parts([alpha, beta])
    moved: list[int] = []
    panel.composition_changed.connect(lambda: moved.append(1))
    # Dropping a row calls the same move. Qt's own row-move is not used.
    panel.move_row(0, 1)
    assert [part.fingerprint for part in panel.parts()] == ["beta", "alpha"]
    assert moved
    assert "第 1 页" in panel.list.item(0).text()
    assert "beta.pdf" in panel.list.item(0).text()
    assert "第 2 页" in panel.list.item(1).text()
    _done(panel, qapp)


def _press(panel: FileListPanel, key: Qt.Key, modifier=Qt.KeyboardModifier.NoModifier) -> None:
    panel.eventFilter(
        panel.list,
        QKeyEvent(QEvent.Type.KeyPress, key, modifier),
    )


def test_delete_and_ctrl_arrow_keys(qapp):
    panel = FileListPanel()
    panel.set_parts([_part("alpha", 1, (10, 10)), _part("beta", 1, (10, 10))])
    panel.list.setCurrentRow(0)
    _press(panel, Qt.Key.Key_Down, Qt.KeyboardModifier.ControlModifier)
    assert [part.fingerprint for part in panel.parts()] == ["beta", "alpha"]
    _press(panel, Qt.Key.Key_Delete)
    assert len(panel.parts()) == 1
    _done(panel, qapp)


def test_page_offset_shifts_the_list_and_keeps_source_pdf_pages(qapp, tmp_path: Path):
    panel = FileListPanel()
    panel.set_parts([_part("alpha", 2, (300, 400)), _part("beta", 1, (200, 250))])
    assert panel.page_offset_value() == 0
    panel.page_offset.setValue(-1)
    assert "第 0–1 页" in panel.list.item(0).text()
    assert "第 2 页" in panel.list.item(1).text()
    _done(panel, qapp)

    alpha = _pdf(tmp_path / "alpha.pdf", "ALPHA")
    beta = _pdf(tmp_path / "beta.pdf", "BETA")
    window = MainWindow(
        cache_path=tmp_path / "cache.sqlite3",
        checks_dir=tmp_path / "checks",
        prefs_path=tmp_path / "settings.json",
    )
    try:
        window._ingest_paths([str(alpha), str(beta)], replace=True)
        window.file_list.page_offset.setValue(-1)
        qapp.processEvents()
        assert "第 0 页" in window.file_list.list.item(0).text()
        assert "第 1 页" in window.file_list.list.item(1).text()
        window.search_panel.pattern.setEditText("BETA")
        window.search_panel.is_regex.setChecked(False)
        window.run_search(window.search_panel.build_search_query())
        qapp.processEvents()
        assert window.hits and window.hits[0].page == 1
        window.center_tabs.setCurrentWidget(window.hit_table)
        qapp.processEvents()
        row = window.hit_table._rows[0]
        assert row.cell_text(COL_BOOK_PAGE) == "1"
        assert row.cell_text(COL_PDF_PAGE) == "1"
        window.page_view.goto_page(0)
        assert window.page_view.page_spin.value() == 0
        window.page_view.goto_page(1)
        assert window.page_view.page_spin.value() == 1
    finally:
        window.close()
        window.cache.close()


def test_window_follows_the_file_list(qapp, tmp_path: Path):
    alpha = _pdf(tmp_path / "alpha.pdf", "ALPHA", 300, 400)
    beta = _pdf(tmp_path / "nested" / "beta.pdf", "BETA", 200, 250)
    window = MainWindow(
        cache_path=tmp_path / "cache.sqlite3",
        checks_dir=tmp_path / "checks",
        prefs_path=tmp_path / "settings.json",
    )
    try:
        window._ingest_paths([str(alpha)], replace=True)
        assert window.index is not None
        assert window.index.page_count == 1
        assert window.index.fingerprint
        assert Path(alpha).name in window.windowTitle()
        assert window.render_session is not None
        assert window.render_session.page_label(0) == ""

        window._ingest_paths([str(beta)], replace=False)
        assert window.index.page_count == 2
        assert "2 个文件" in window.windowTitle()
        assert len(window.file_list.parts()) == 2

        window.file_list.list.setCurrentRow(0)
        window.file_list.insert_blank()
        assert window.index.page_count == 3
        assert isinstance(window.file_list.parts()[1], BlankPart)
        hits = search(window.index, SearchQuery(pattern="BETA", is_regex=False)).hits
        assert hits and hits[0].page == 2
        image = window.render_session.render(hits[0], window.camera)
        assert not image.isNull()
        window.page_view.goto_page(1)
        qapp.processEvents()
        assert "空白页" in window.page_view.status.text()
        assert isinstance(window.page_view, PageView)

        window.file_list.list.setCurrentRow(1)
        window.file_list.move_up()
        hits = search(window.index, SearchQuery(pattern="ALPHA", is_regex=False)).hits
        assert hits and hits[0].page == 1

        window.file_list.list.setCurrentRow(0)
        window.file_list.remove_selected()
        assert window.index.page_count == 2
        assert all(not isinstance(part, BlankPart) for part in window.file_list.parts())
    finally:
        window.close()
        window.deleteLater()
        qapp.processEvents()
