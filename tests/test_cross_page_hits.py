"""Cross-page hits keep the full text; viewports stay on the first page."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from pdfsearchviewer.cache import IndexCache
from pdfsearchviewer.models import (
    CharInfo,
    DocumentIndex,
    Hit,
    NormalizeOptions,
    SearchQuery,
)
from pdfsearchviewer.search_engine import attach_highlight_boxes, search
from pdfsearchviewer.ui.hit_detail_bar import format_hit_detail
from pdfsearchviewer.ui.hit_tile import HitTile


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _index_two_pages() -> DocumentIndex:
    chars: list[CharInfo] = []
    for i, ch in enumerate("AAA"):
        chars.append(
            CharInfo(
                text=ch,
                font="Test",
                size=12.0,
                color=0,
                bbox=(float(i), 0.0, float(i + 1), 12.0),
                page=0,
                block=0,
                line=0,
                span=0,
                char_index=i,
            )
        )
    for j, ch in enumerate("BBB"):
        i = 3 + j
        chars.append(
            CharInfo(
                text=ch,
                font="Test",
                size=12.0,
                color=0,
                bbox=(float(j), 40.0, float(j + 1), 52.0),
                page=1,
                block=0,
                line=0,
                span=0,
                char_index=i,
            )
        )
    return DocumentIndex(
        path="mem://pages",
        fingerprint="pages",
        page_count=2,
        page_sizes=[(100.0, 20.0), (100.0, 80.0)],
        chars=chars,
        spans=[],
        raw_text="AAA\n\nBBB",
        stream_map=[0, 1, 2, -1, -1, 3, 4, 5],
    )


def _cross_page_hit():
    idx = _index_two_pages()
    opts = NormalizeOptions(
        strip_whitespace=True,
        collapse_single_newlines=True,
        ignore_page_breaks=True,
    )
    hits = search(
        idx,
        SearchQuery(pattern="AAABBB", is_regex=False, normalize=opts, dotall=True),
        max_hits=None,
    ).hits
    return idx, hits[0]


def test_cross_page_hit_keeps_full_text_and_first_page_boxes():
    _idx, hit = _cross_page_hit()
    assert hit.page == 0
    assert hit.page_end == 1
    assert hit.spans_pages
    assert hit.text == "AAABBB"
    assert hit.normalized_text == "AAABBB"
    assert hit.bbox[3] <= 12.0
    assert hit.highlight_boxes
    assert all(box[3] <= 12.0 for box in hit.highlight_boxes)
    assert hit.char_start == 0
    assert hit.char_end == 6


def test_attach_repairs_old_first_page_fragment():
    idx, _hit = _cross_page_hit()
    stale = Hit(
        hit_id=0,
        page=0,
        text="AAA",
        normalized_text="AAA",
        bbox=(0.0, 0.0, 3.0, 12.0),
        char_start=0,
        char_end=6,
        font="Test",
        size=12.0,
        color=0,
    )
    attach_highlight_boxes([stale], idx)
    assert stale.text == "AAABBB"
    assert stale.normalized_text == "AAABBB"
    assert stale.page_end == 1
    assert stale.spans_pages


def test_cache_roundtrip_keeps_page_end(tmp_path):
    idx, hit = _cross_page_hit()
    cache = IndexCache(tmp_path / "t.sqlite3")
    sid = cache.save_search(idx.fingerprint, SearchQuery(pattern="AAABBB"), [hit])
    loaded = cache.load_hits(sid)[0]
    cache.close()
    assert loaded.text == "AAABBB"
    assert loaded.page == 0
    assert loaded.page_end == 1
    assert loaded.spans_pages


def test_detail_marks_cross_page_and_keeps_full_quote():
    _idx, hit = _cross_page_hit()
    parts = format_hit_detail(hit, 3, display_page_end=4)
    assert "图书页 3–4" in parts.head
    assert "PDF 1–2" in parts.head
    assert "跨页" in parts.head
    assert parts.quote == "AAABBB"
    assert "跨页命中：视窗显示起始页，后文在后续页" in parts.full
    assert "原文: AAABBB" in parts.full


def test_tile_shows_page_span(qapp: QApplication):
    _idx, hit = _cross_page_hit()
    tile = HitTile(hit, page_offset=2)
    assert tile.meta.text() == "p3–4"
    assert "跨页命中" in tile.meta.toolTip()
