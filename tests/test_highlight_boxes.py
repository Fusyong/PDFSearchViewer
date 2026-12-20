"""Search highlights follow the matched glyphs, not the union rectangle."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
from pdfsearchviewer.cache import IndexCache
from pdfsearchviewer.indexer import index_pdf
from pdfsearchviewer.models import (
    CameraSettings,
    CharInfo,
    DocumentIndex,
    Hit,
    NormalizeOptions,
    SearchQuery,
)
from pdfsearchviewer.renderer import render_hit_image
from pdfsearchviewer.search_engine import (
    attach_highlight_boxes,
    line_highlight_boxes,
    search,
)


def _char(
    text: str,
    x0: float,
    y0: float,
    *,
    line: int,
    index: int,
    size: float = 12.0,
) -> CharInfo:
    return CharInfo(
        text=text,
        font="Test",
        size=size,
        color=0,
        bbox=(x0, y0, x0 + size, y0 + size),
        page=0,
        block=0,
        line=line,
        span=0,
        char_index=index,
    )


def _index_from_chars(chars: list[CharInfo], raw_text: str, stream_map: list[int]) -> DocumentIndex:
    return DocumentIndex(
        path="mem://hl",
        fingerprint="hl",
        page_count=1,
        page_sizes=[(400.0, 200.0)],
        chars=chars,
        spans=[],
        raw_text=raw_text,
        stream_map=stream_map,
    )


def test_line_highlight_boxes_splits_a_wrap():
    chars = [
        _char("末", 300.0, 40.0, line=0, index=0),
        _char("开", 50.0, 80.0, line=1, index=1),
    ]
    boxes = line_highlight_boxes(chars)
    assert len(boxes) == 2
    assert boxes[0][2] - boxes[0][0] <= 12.0
    assert boxes[1][2] - boxes[1][0] <= 12.0
    union_w = max(c.bbox[2] for c in chars) - min(c.bbox[0] for c in chars)
    assert union_w > 200.0


def test_line_highlight_boxes_keeps_one_line_together():
    chars = [
        _char("甲", 10.0, 40.0, line=0, index=0),
        _char("乙", 22.0, 40.0, line=0, index=1),
    ]
    boxes = line_highlight_boxes(chars)
    assert len(boxes) == 1
    assert boxes[0][0] == 10.0
    assert boxes[0][2] == 34.0


def test_letterspaced_row_stays_one_strip():
    chars = [
        _char("小", 50.0, 40.0, line=0, index=0),
        _char("橘", 90.0, 40.0, line=1, index=1),
        _char("灯", 130.0, 40.0, line=2, index=2),
    ]
    boxes = line_highlight_boxes(chars)
    assert len(boxes) == 1
    assert boxes[0][0] == 50.0
    assert boxes[0][2] == 142.0


def test_short_line_wrap_does_not_merge_on_shared_x():
    chars = [
        _char("末", 50.0, 40.0, line=0, index=0),
        _char("开", 50.0, 80.0, line=1, index=1),
    ]
    boxes = line_highlight_boxes(chars)
    assert len(boxes) == 2


def test_wrap_search_highlights_only_matched_glyphs():
    chars = [
        _char("前", 50.0, 40.0, line=0, index=0),
        _char("末", 300.0, 40.0, line=0, index=1),
        _char("开", 50.0, 80.0, line=1, index=2),
        _char("后", 62.0, 80.0, line=1, index=3),
    ]
    raw = "前末\n开后"
    stream_map = [0, 1, -1, 2, 3]
    idx = _index_from_chars(chars, raw, stream_map)
    hits = search(
        idx,
        SearchQuery(
            pattern="末开",
            is_regex=False,
            normalize=NormalizeOptions(
                strip_whitespace=True,
                collapse_row_col_breaks=True,
                collapse_single_newlines=True,
            ),
            dotall=True,
        ),
        max_hits=None,
    ).hits
    assert len(hits) == 1
    hit = hits[0]
    assert hit.text == "末开"
    assert hit.bbox[2] - hit.bbox[0] > 200.0
    boxes = hit.boxes_for_highlight()
    assert len(boxes) == 2
    assert all(box[2] - box[0] <= 12.0 for box in boxes)


def test_attach_highlight_boxes_repairs_union_only_hit():
    chars = [
        _char("末", 300.0, 40.0, line=0, index=0),
        _char("开", 50.0, 80.0, line=1, index=1),
    ]
    idx = _index_from_chars(chars, "末\n开", [0, -1, 1])
    hit = Hit(
        hit_id=0,
        page=0,
        text="末开",
        normalized_text="末开",
        bbox=(50.0, 40.0, 312.0, 92.0),
        char_start=0,
        char_end=2,
        font="Test",
        size=12.0,
        color=0,
    )
    attach_highlight_boxes([hit], idx)
    assert len(hit.highlight_boxes) == 2


def test_cache_roundtrip_keeps_highlight_boxes(tmp_path):
    chars = [
        _char("末", 300.0, 40.0, line=0, index=0),
        _char("开", 50.0, 80.0, line=1, index=1),
    ]
    idx = _index_from_chars(chars, "末\n开", [0, -1, 1])
    hits = search(
        idx,
        SearchQuery(
            pattern="末开",
            is_regex=False,
            normalize=NormalizeOptions(collapse_single_newlines=True),
            dotall=True,
        ),
        max_hits=None,
    ).hits
    cache = IndexCache(tmp_path / "t.sqlite3")
    sid = cache.save_search(idx.fingerprint, SearchQuery(pattern="末开"), hits)
    loaded = cache.load_hits(sid)
    cache.close()
    assert loaded[0].highlight_boxes == hits[0].highlight_boxes
    assert len(loaded[0].highlight_boxes) == 2


def _wrap_pdf() -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=200)
    page.insert_text((40, 80), "XXXXXXXXXXXXXXXXXXXXA", fontsize=12, fontname="helv")
    page.insert_text((40, 120), "BXXXXXXXXXXXXXXXXXXXX", fontsize=12, fontname="helv")
    td = Path(tempfile.mkdtemp())
    path = td / "wrap.pdf"
    doc.save(path)
    doc.close()
    return path


def _is_highlight_fill(color) -> bool:
    return color.red() > 240 and 220 <= color.green() <= 250 and 150 <= color.blue() <= 200


def test_render_wrap_hit_does_not_paint_the_union_rectangle():
    idx = index_pdf(_wrap_pdf())
    hits = search(
        idx,
        SearchQuery(
            pattern="AB",
            is_regex=False,
            normalize=NormalizeOptions(
                strip_whitespace=True,
                collapse_row_col_breaks=True,
                collapse_single_newlines=True,
            ),
            dotall=True,
        ),
        max_hits=None,
    ).hits
    assert hits
    hit = hits[0]
    boxes = hit.boxes_for_highlight()
    assert len(boxes) == 2
    assert hit.bbox[2] - hit.bbox[0] > 80.0
    camera = CameraSettings(zoom=2.0, tile_w=400, tile_h=240, margin=8.0)
    doc = pymupdf.open(idx.path)
    try:
        img = render_hit_image(doc, hit, camera, highlight=True)
        plain = render_hit_image(doc, hit, camera, highlight=False)
    finally:
        doc.close()
    painted = 0
    fill_pixels: list[tuple[int, int]] = []
    for y in range(img.height()):
        for x in range(img.width()):
            if _is_highlight_fill(img.pixelColor(x, y)):
                painted += 1
                fill_pixels.append((x, y))
    assert painted > 0
    # Two glyph boxes stay small. The old union covered both line remnants.
    assert painted < 2500
    left_x = min(x for x, _y in fill_pixels)
    right_x = max(x for x, _y in fill_pixels)
    assert right_x - left_x > 40
    # Same row as the left-hand glyph, midway toward the right-hand glyph:
    # that unused stretch of the line must stay unpainted.
    row_ys = [y for x, y in fill_pixels if x <= left_x + 2]
    gap_x = (left_x + right_x) // 2
    gap_y = row_ys[len(row_ys) // 2]
    assert img.pixelColor(gap_x, gap_y) == plain.pixelColor(gap_x, gap_y)
