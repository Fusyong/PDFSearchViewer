"""Saved sessions remember the PDF list and can reopen it."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from pdfsearchviewer.binder import BlankPart, FilePart
from pdfsearchviewer.cache import IndexCache
from pdfsearchviewer.models import Hit, SearchQuery
from pdfsearchviewer.session_source import (
    SavedBlank,
    SavedFile,
    source_from_document_path,
    source_from_json,
    source_label,
    source_to_json,
)
from pdfsearchviewer.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _pdf(path: Path, text: str) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=400)
    page.insert_text((40, 60), text, fontsize=12, fontname="helv")
    doc.save(path)
    doc.close()
    return path


def _window(tmp_path: Path) -> MainWindow:
    return MainWindow(
        cache_path=tmp_path / "cache.sqlite3",
        checks_dir=tmp_path / "checks",
        prefs_path=tmp_path / "settings.json",
    )


def test_source_json_roundtrip_keeps_order_and_blanks():
    parts = [
        FilePart("D:/books/alpha.pdf", "aaa", 2, (300, 400), (300, 400)),
        BlankPart(300, 400),
        FilePart("D:/books/beta.pdf", "bbb", 1, (200, 250), (200, 250)),
    ]
    restored = source_from_json(source_to_json(parts))
    assert restored == [
        SavedFile("D:/books/alpha.pdf", "aaa"),
        SavedBlank(300, 400),
        SavedFile("D:/books/beta.pdf", "bbb"),
    ]
    assert source_label(restored) == "alpha.pdf + beta.pdf，空白页 1"
    assert source_from_document_path("D:/books/alpha.pdf") == [
        SavedFile("D:/books/alpha.pdf", "")
    ]
    assert source_from_document_path("alpha.pdf + beta.pdf") is None


def test_cache_lists_sessions_without_a_fingerprint(tmp_path: Path):
    cache = IndexCache(tmp_path / "cache.sqlite3")
    hit = Hit(0, 0, "甲", "甲", (0, 0, 1, 1), 0, 1, "F", 10.0, 0)
    sid = cache.save_search(
        "fp",
        SearchQuery(pattern="甲", is_regex=False),
        [hit],
        name="甲",
        source_json=source_to_json(
            [FilePart(str(tmp_path / "book.pdf"), "fp", 1, (1, 1), (1, 1))]
        ),
    )
    rows = cache.list_searches()
    assert rows[0]["id"] == sid
    assert rows[0]["hit_count"] == 1
    loaded = cache.load_search(sid)
    assert loaded is not None
    assert "book.pdf" in (loaded["source_json"] or "")
    cache.close()


def test_session_list_shows_before_pdf_and_double_click_opens_it(
    qapp, tmp_path: Path
):
    book = _pdf(tmp_path / "book.pdf", "SESSION")
    cache_path = tmp_path / "cache.sqlite3"
    first = _window(tmp_path)
    try:
        first._ingest_paths([str(book)], replace=True)
        first.search_panel.pattern.setEditText("SESSION")
        first.run_search(first.search_panel.build_search_query())
        assert first.hits
        first.save_session()
        assert first.session_list.count() == 1
    finally:
        first.close()
        first.cache.close()

    second = MainWindow(
        cache_path=cache_path,
        checks_dir=tmp_path / "checks",
        prefs_path=tmp_path / "settings.json",
    )
    try:
        assert second.index is None
        assert second.session_list.count() == 1
        assert "book.pdf" in second.session_list.item(0).text()
        second.session_list.setCurrentRow(0)
        second._load_session()
        qapp.processEvents()
        assert second.index is not None
        assert Path(second.file_list.parts()[0].path) == book.resolve()
        assert [hit.text for hit in second.hits] == ["SESSION"]
    finally:
        second.close()
        second.cache.close()


def test_session_reopens_binder_with_blank_page(qapp, tmp_path: Path):
    alpha = _pdf(tmp_path / "alpha.pdf", "ALPHA")
    beta = _pdf(tmp_path / "beta.pdf", "BETA")
    window = _window(tmp_path)
    try:
        window._ingest_paths([str(alpha), str(beta)], replace=True)
        window.file_list.list.setCurrentRow(0)
        window.file_list.insert_blank()
        window.search_panel.pattern.setEditText("BETA")
        window.run_search(window.search_panel.build_search_query())
        assert window.hits and window.hits[0].page == 2
        window.save_session()
    finally:
        window.close()
        window.cache.close()

    again = _window(tmp_path)
    try:
        again.session_list.setCurrentRow(0)
        again._load_session()
        parts = again.file_list.parts()
        assert [Path(part.path).name for part in parts if isinstance(part, FilePart)] == [
            "alpha.pdf",
            "beta.pdf",
        ]
        assert isinstance(parts[1], BlankPart)
        assert again.hits and again.hits[0].text == "BETA"
        assert again.hits[0].page == 2
    finally:
        again.close()
        again.cache.close()


def test_missing_pdf_does_not_load_session(qapp, tmp_path: Path, monkeypatch):
    book = _pdf(tmp_path / "book.pdf", "GONE")
    window = _window(tmp_path)
    try:
        window._ingest_paths([str(book)], replace=True)
        window.search_panel.pattern.setEditText("GONE")
        window.run_search(window.search_panel.build_search_query())
        window.save_session()
    finally:
        window.close()
        window.cache.close()

    book.unlink()
    warnings: list[str] = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *args, **kwargs: warnings.append(str(args[2]) if len(args) > 2 else ""),
    )
    again = _window(tmp_path)
    try:
        again.session_list.setCurrentRow(0)
        again._load_session()
        assert again.index is None
        assert again.hits == []
        assert warnings and "book.pdf" in warnings[0]
    finally:
        again.close()
        again.cache.close()
