"""Hits keep every font, size, and color; grouping uses the full combination."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from pdfsearchviewer.cache import IndexCache
from pdfsearchviewer.models import CharInfo, DocumentIndex, Hit, SearchQuery
from pdfsearchviewer.search_engine import attach_highlight_boxes, search
from pdfsearchviewer.stats import group_hits, summary_counts
from pdfsearchviewer.ui.hit_detail_bar import format_hit_detail
from pdfsearchviewer.ui.stats_panel import StatsPanel


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _index(
    text: str,
    fonts: list[str],
    *,
    sizes: list[float] | None = None,
    colors: list[int] | None = None,
    pages: list[int] | None = None,
) -> DocumentIndex:
    sizes = sizes or [12.0] * len(text)
    colors = colors or [0] * len(text)
    pages = pages or [0] * len(text)
    chars = [
        CharInfo(
            text=ch,
            font=fonts[i],
            size=sizes[i],
            color=colors[i],
            bbox=(float(i), 0.0, float(i + 1), 12.0),
            page=pages[i],
            block=0,
            line=0,
            span=0,
            char_index=i,
        )
        for i, ch in enumerate(text)
    ]
    page_count = max(pages) + 1
    raw = text if page_count == 1 else "\n\n".join(
        "".join(ch for ch, page in zip(text, pages, strict=True) if page == p)
        for p in range(page_count)
    )
    if page_count == 1:
        stream_map = list(range(len(text)))
    else:
        stream_map = []
        for p in range(page_count):
            if p:
                stream_map.extend([-1, -1])
            stream_map.extend(i for i, page in enumerate(pages) if page == p)
    return DocumentIndex(
        path="mem://styles",
        fingerprint="styles",
        page_count=page_count,
        page_sizes=[(200.0, 40.0)] * page_count,
        chars=chars,
        spans=[],
        raw_text=raw if page_count > 1 else text,
        stream_map=stream_map,
    )


def _search(idx: DocumentIndex, pattern: str, *, cross_page: bool = False):
    from pdfsearchviewer.models import NormalizeOptions

    opts = NormalizeOptions(
        strip_whitespace=False,
        collapse_single_newlines=True,
        ignore_page_breaks=cross_page,
    )
    return search(
        idx,
        SearchQuery(pattern=pattern, is_regex=False, normalize=opts, dotall=cross_page),
        max_hits=None,
    ).hits


def test_search_keeps_mixed_fonts_in_first_seen_order():
    hits = _search(_index("宋黑宋", ["Song", "Hei", "Song"]), "宋黑宋")
    hit = hits[0]
    assert hit.fonts == ["Song", "Hei"]
    assert hit.font_label() == "Song + Hei"
    groups = group_hits(hits, "font")
    assert [g.label for g in groups] == ["Song + Hei"]


def test_mixed_hit_is_not_grouped_with_a_single_font():
    mixed = _search(_index("宋黑", ["Song", "Hei"]), "宋黑")[0]
    song = _search(_index("宋宋", ["Song", "Song"]), "宋宋")[0]
    song.hit_id = 1
    groups = group_hits([mixed, song], "font")
    labels = {g.label: g.hit_ids for g in groups}
    assert labels["Song + Hei"] == [0]
    assert labels["Song"] == [1]
    assert summary_counts([mixed, song])["unique_font"] == 2


def test_subset_prefixes_count_as_the_same_font():
    hits = _search(
        _index("宋宋", ["ABCDEF+SimSun", "GHIJKL+SimSun"]),
        "宋宋",
    )
    assert hits[0].fonts == ["SimSun"]
    assert hits[0].font_label() == "SimSun"


def test_whitespace_font_is_kept():
    hits = _search(_index("宋 宋", ["SimSun", "Arial", "SimSun"]), "宋 宋")
    assert hits[0].fonts == ["SimSun", "Arial"]


def test_cross_page_styles_include_later_pages():
    idx = _index(
        "宋黑",
        ["Song", "Hei"],
        sizes=[12.0, 10.0],
        colors=[0, 0xFF0000],
        pages=[0, 1],
    )
    hit = _search(idx, "宋黑", cross_page=True)[0]
    assert hit.spans_pages
    assert hit.fonts == ["Song", "Hei"]
    assert hit.sizes == [12.0, 10.0]
    assert hit.colors == [0, 0xFF0000]
    assert [g.label for g in group_hits([hit], "size")] == ["12.00 + 10.00 pt"]
    assert [g.label for g in group_hits([hit], "color")] == ["#000000 + #FF0000"]


def test_mixed_size_and_color_group_as_combinations():
    hit = _search(
        _index("甲乙", ["Song", "Song"], sizes=[12.0, 10.0], colors=[0, 0xFF0000]),
        "甲乙",
    )[0]
    assert hit.size_values() == [12.0, 10.0]
    assert hit.color_values() == [0, 0xFF0000]
    assert group_hits([hit], "size")[0].label == "12.00 + 10.00 pt"
    assert group_hits([hit], "color")[0].label == "#000000 + #FF0000"


def test_old_hit_without_lists_falls_back_to_the_stored_style():
    hit = Hit(0, 0, "甲", "甲", (0, 0, 1, 1), 0, 1, "ABCDEF+SimSun", 12.0, 0)
    assert hit.fonts == []
    assert hit.font_label() == "SimSun"
    assert group_hits([hit], "font")[0].label == "SimSun"
    assert group_hits([hit], "size")[0].label == "12.00 pt"


def test_attach_fills_style_lists_on_an_old_session_hit():
    idx = _index("宋黑", ["Song", "Hei"])
    stale = Hit(0, 0, "宋黑", "宋黑", (0, 0, 2, 12), 0, 2, "Song", 12.0, 0)
    attach_highlight_boxes([stale], idx)
    assert stale.fonts == ["Song", "Hei"]
    assert stale.font_label() == "Song + Hei"


def test_cache_roundtrip_keeps_style_lists(tmp_path: Path):
    idx = _index("宋黑", ["Song", "Hei"], sizes=[12.0, 10.0], colors=[0, 1])
    hit = _search(idx, "宋黑")[0]
    cache = IndexCache(tmp_path / "t.sqlite3")
    sid = cache.save_search(idx.fingerprint, SearchQuery(pattern="宋黑"), [hit])
    loaded = cache.load_hits(sid)[0]
    cache.close()
    assert loaded.fonts == ["Song", "Hei"]
    assert loaded.sizes == [12.0, 10.0]
    assert loaded.colors == [0, 1]


def test_old_cache_without_style_lists_still_loads(tmp_path: Path):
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
    conn.execute(
        """
        INSERT INTO hits (
            search_id, hit_id, page, text, normalized_text, bbox_json,
            char_start, char_end, font, size, color
        ) VALUES (1, 0, 0, '甲', '甲', '[0, 0, 1, 1]', 0, 1, 'SimSun', 12, 0)
        """
    )
    conn.commit()
    conn.close()

    cache = IndexCache(db)
    loaded = cache.load_hits(1)[0]
    cache.close()
    assert loaded.fonts == []
    assert loaded.font_label() == "SimSun"


def test_detail_and_panel_show_the_mixed_combination(qapp: QApplication):
    hit = Hit(
        0,
        0,
        "宋黑",
        "宋黑",
        (0, 0, 2, 12),
        0,
        2,
        "Song",
        12.0,
        0,
        fonts=["Song", "Hei"],
        sizes=[12.0, 10.0],
        colors=[0, 0xFF0000],
    )
    parts = format_hit_detail(hit, 1)
    assert parts.tail == " · Song + Hei 12.0 + 10.0pt #000000 + #FF0000"
    assert "字体: Song + Hei" in parts.full
    assert "字号: 12.00 + 10.00 pt" in parts.full
    assert "字色: #000000 + #FF0000" in parts.full

    panel = StatsPanel()
    panel.set_hits([hit])
    panel.select_group("font")
    assert panel.table.item(0, 1).text() == "Song + Hei"
    panel.select_group("size")
    assert panel.table.item(0, 1).text() == "12.00 + 10.00 pt"
