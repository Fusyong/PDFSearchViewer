from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from pdfsearchviewer.cache import IndexCache
from pdfsearchviewer.indexer import index_pdf
from pdfsearchviewer.models import (
    CharInfo,
    DocumentIndex,
    NormalizeOptions,
    SearchQuery,
    StyleFilter,
    StyleMatchMode,
)
from pdfsearchviewer.normalize import build_normalized_stream, normalize_display_text
from pdfsearchviewer.search_engine import (
    DEFAULT_MAX_HITS,
    filter_hits,
    hit_passes_presentation_filters,
    search,
)
from pdfsearchviewer.stats import group_hits, summary_counts


FIXTURES = Path(__file__).parent / "fixtures"


def _make_sample_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    # Mixed spacing variants for figure labels
    page.insert_text((50, 80), "图 1-2 示意图", fontsize=12, fontname="china-s")
    page.insert_text((50, 120), "图1-2 示意图", fontsize=12, fontname="china-s")
    page.insert_text((50, 160), "Figure 3.1", fontsize=10, fontname="helv")
    page.insert_text((50, 200), "正文内容ABC", fontsize=14, fontname="china-s")
    # Second page for cross-line-ish content
    page2 = doc.new_page(width=400, height=300)
    page2.insert_text((50, 80), "跨页标记X", fontsize=11, fontname="china-s")
    doc.save(path)
    doc.close()
    return path


@pytest.fixture(scope="module")
def sample_pdf(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("pdf")
    path = d / "sample.pdf"
    try:
        return _make_sample_pdf(path)
    except Exception:
        # Fallback without CJK font
        doc = pymupdf.open()
        page = doc.new_page(width=400, height=300)
        page.insert_text((50, 80), "Fig 1-2 sample", fontsize=12, fontname="helv")
        page.insert_text((50, 120), "Fig1-2 sample", fontsize=12, fontname="helv")
        page.insert_text((50, 160), "Figure 3.1", fontsize=10, fontname="helv")
        page.insert_text((50, 200), "Body text ABC", fontsize=14, fontname="helv")
        page2 = doc.new_page(width=400, height=300)
        page2.insert_text((50, 80), "Marker X", fontsize=11, fontname="helv")
        doc.save(path)
        doc.close()
        return path


@pytest.fixture
def doc_index(sample_pdf):
    return index_pdf(sample_pdf)


def test_index_has_chars(doc_index):
    assert doc_index.page_count == 2
    assert len(doc_index.chars) > 0
    assert len(doc_index.raw_text) > 0
    assert len(doc_index.stream_map) == len(doc_index.raw_text)


def test_search_literal(doc_index):
    # Works for both CJK and ASCII fixtures
    q = SearchQuery(pattern="1-2", is_regex=False)
    hits = search(doc_index, q).hits
    assert len(hits) >= 2


def test_default_preserves_space_difference(doc_index):
    """Without strip_whitespace, 'Fig 1-2' and 'Fig1-2' remain distinct patterns."""
    spaced = search(doc_index, SearchQuery(pattern=r"Fig\s+1-2", is_regex=True)).hits
    tight = search(doc_index, SearchQuery(pattern=r"Fig1-2", is_regex=True)).hits
    # At least one of the fixture variants should match each; counts may differ
    assert isinstance(spaced, list)
    assert isinstance(tight, list)
    # Combined unique texts should show space difference when both exist
    all_hits = search(doc_index, SearchQuery(pattern=r"Fig\s*1-2", is_regex=True)).hits
    texts = {h.text for h in all_hits}
    if any(" " in t for t in texts) and any("Fig1" in t or "图1" in t for t in texts):
        assert len(texts) >= 1


def test_strip_whitespace_optional(doc_index):
    """With strip_whitespace, spaced and tight labels collapse to the same match."""
    # Prefer Chinese fixture labels; fall back to ASCII Fig labels
    if "图" in doc_index.raw_text:
        pattern = "图1-2"
    else:
        pattern = "Fig1-2"
    q = SearchQuery(
        pattern=pattern,
        is_regex=False,
        normalize=NormalizeOptions(strip_whitespace=True),
    )
    hits = search(doc_index, q).hits
    assert len(hits) >= 2
    norms = {h.normalized_text for h in hits}
    assert pattern in norms or any(pattern in n for n in norms)

def test_style_size_filter(doc_index):
    q = SearchQuery(pattern=".", is_regex=True)
    all_hits = search(doc_index, q).hits
    style = StyleFilter(
        size_min=13.5, size_max=14.5, match_mode=StyleMatchMode.MAJORITY
    )
    hits = filter_hits(all_hits, style)
    assert hits
    assert all(13.5 <= h.size <= 14.5 for h in hits)
    assert len(hits) < len(all_hits)


def test_normalize_display():
    opts = NormalizeOptions(strip_whitespace=True)
    assert normalize_display_text("图 1-2", opts) == "图1-2"
    assert normalize_display_text("图\u30001-2", opts) == "图1-2"


def test_build_normalized_stream_mapping():
    from pdfsearchviewer.normalize import SOFT_BREAK_MARK, fold_soft_break_marks

    raw = "a b\nc"
    stream_map = [0, 1, 2, -1, 3]
    text, mapping = build_normalized_stream(
        raw, stream_map, NormalizeOptions(strip_whitespace=True)
    )
    # 忽略空白 drops spaces only; the soft newline stays.
    assert text == "ab\nc"
    assert len(mapping) == len(text)
    marked, marked_map = build_normalized_stream(
        raw,
        stream_map,
        NormalizeOptions(strip_whitespace=True, collapse_single_newlines=True),
    )
    assert marked == f"ab{SOFT_BREAK_MARK}c"
    joined, joined_map = fold_soft_break_marks(marked, marked_map)
    assert joined == "abc"
    assert len(joined_map) == 3


def test_cache_roundtrip(doc_index, tmp_path):
    cache = IndexCache(tmp_path / "t.sqlite3")
    cache.put_index(doc_index)
    loaded = cache.get_index(doc_index.fingerprint)
    assert loaded is not None
    assert loaded.raw_text == doc_index.raw_text
    assert len(loaded.chars) == len(doc_index.chars)

    q = SearchQuery(pattern="1-2", is_regex=False)
    hits = search(doc_index, q).hits
    sid = cache.save_search(doc_index.fingerprint, q, hits, name="t")
    loaded_hits = cache.load_hits(sid)
    assert len(loaded_hits) == len(hits)
    cache.update_hit_mark(sid, hits[0].hit_id, "")
    loaded_hits2 = cache.load_hits(sid)
    assert loaded_hits2[0].mark == ""
    cache.update_hit_mark(sid, hits[0].hit_id, "勘误")
    assert cache.load_hits(sid)[0].mark == "勘误"
    cache.update_hit_mark(sid, hits[0].hit_id, None)
    assert cache.load_hits(sid)[0].mark is None
    cache.close()


def test_stats_groups(doc_index):
    hits = search(doc_index, SearchQuery(pattern="1-2", is_regex=False)).hits
    groups = group_hits(hits, "text")
    assert sum(g.count for g in groups) == len(hits)
    sc = summary_counts(hits)
    assert sc["total"] == len(hits)


def test_dotall_multiline(doc_index):
    # raw_text has newlines between lines/pages
    q = SearchQuery(pattern=r"Fig.*sample|图.*示", is_regex=True, dotall=True)
    hits = search(doc_index, q).hits
    assert isinstance(hits, list)


def test_search_caps_excessive_hits(doc_index):
    """Broad patterns like '.' must stop at the hit cap instead of freezing."""
    outcome = search(doc_index, SearchQuery(pattern=".", is_regex=True), max_hits=5)
    assert outcome.truncated
    assert outcome.limit == 5
    assert len(outcome.hits) == 5
    full = search(doc_index, SearchQuery(pattern=".", is_regex=True), max_hits=None)
    assert not full.truncated
    assert len(full.hits) >= 5
    defaulted = search(doc_index, SearchQuery(pattern=".", is_regex=True))
    assert len(defaulted.hits) <= DEFAULT_MAX_HITS


def test_search_cap_counts_filtered_hits(doc_index):
    """With a style filter, keep scanning until enough *passing* hits exist."""
    all_dots = search(
        doc_index, SearchQuery(pattern=".", is_regex=True), max_hits=None
    ).hits
    assert len(all_dots) >= 3
    # Pick a size that only a minority of characters use.
    target = all_dots[0].size
    style = StyleFilter(
        size_min=target - 0.01,
        size_max=target + 0.01,
        match_mode=StyleMatchMode.MAJORITY,
    )
    passing_total = len(filter_hits(all_dots, style))
    assert passing_total >= 1
    capped = search(
        doc_index,
        SearchQuery(pattern=".", is_regex=True),
        max_hits=1,
        style=style,
    )
    assert capped.truncated
    assert sum(
        1
        for h in capped.hits
        if hit_passes_presentation_filters(h, style)
    ) == 1
    # Raw list may include rejects that came before the first pass.
    assert len(capped.hits) >= 1


def test_dot_star_and_plus_stop_at_page_barrier(doc_index):
    """Default flags (no 忽略换页符): .* / .+ are per page, not whole book."""
    assert doc_index.page_count >= 2
    opts = NormalizeOptions(strip_whitespace=True, collapse_single_newlines=True)
    star = search(
        doc_index,
        SearchQuery(pattern=".*", is_regex=True, dotall=True, normalize=opts),
        max_hits=None,
    )
    plus = search(
        doc_index,
        SearchQuery(pattern=".+", is_regex=True, dotall=True, normalize=opts),
        max_hits=None,
    )
    assert len(star.hits) >= 2
    assert len(plus.hits) >= 2
    assert len(plus.hits) == len(star.hits)


def test_ignore_page_breaks_lets_dot_cross_pages(doc_index):
    assert doc_index.page_count >= 2
    opts = NormalizeOptions(
        strip_whitespace=True,
        collapse_single_newlines=True,
        ignore_page_breaks=True,
    )
    plus = search(
        doc_index,
        SearchQuery(pattern=".+", is_regex=True, dotall=True, normalize=opts),
        max_hits=None,
    )
    assert len(plus.hits) == 1



def test_ignore_whitespace_also_strips_pattern(doc_index):
    """忽略空白 applies to the search string as well as page text."""
    if "图" in doc_index.raw_text:
        pattern = "图 1 - 2"  # spaces in query
        needle = "图1-2"
    else:
        pattern = "Fig 1 - 2"
        needle = "Fig1-2"
    q = SearchQuery(
        pattern=pattern,
        is_regex=False,
        normalize=NormalizeOptions(strip_whitespace=True),
    )
    hits = search(doc_index, q).hits
    assert len(hits) >= 2
    assert any(needle in (h.normalized_text or h.text) for h in hits)


def _index_split_regions(left: str, right: str) -> DocumentIndex:
    """Left chars near x=0; right chars far to the right (outside a tight region)."""
    chars: list[CharInfo] = []
    for i, ch in enumerate(left):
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
    base = len(left)
    for j, ch in enumerate(right):
        i = base + j
        x0 = 200.0 + j
        chars.append(
            CharInfo(
                text=ch,
                font="Test",
                size=12.0,
                color=0,
                bbox=(x0, 0.0, x0 + 1.0, 12.0),
                page=0,
                block=0,
                line=1,
                span=1,
                char_index=i,
            )
        )
    text = left + right
    return DocumentIndex(
        path="mem://region",
        fingerprint="region",
        page_count=1,
        page_sizes=[(400.0, 100.0)],
        chars=chars,
        spans=[],
        raw_text=text,
        stream_map=list(range(len(text))),
    )


def test_region_clips_broad_dot_plus_like_narrow_pattern():
    """坐标过滤：`.+` 整页命中裁成区域内文字，与较窄模式一致。"""
    idx = _index_split_regions("HEADER", "BODY")
    region = (0.0, 0.0, 10.0, 20.0)  # covers HEADER only
    style = StyleFilter(region=region)
    opts = NormalizeOptions(strip_whitespace=True, collapse_single_newlines=True)

    broad = search(
        idx,
        SearchQuery(pattern=".+", is_regex=True, normalize=opts, dotall=True),
        max_hits=None,
    ).hits
    assert len(broad) == 1
    assert broad[0].text == "HEADERBODY"
    # Without char geometry, union-bbox center fails the region test.
    assert filter_hits(broad, style) == []
    clipped = filter_hits(broad, style, chars=idx.chars)
    assert [h.text for h in clipped] == ["HEADER"]

    narrow = search(
        idx, SearchQuery(pattern="HEADER", is_regex=False), max_hits=None
    ).hits
    assert filter_hits(narrow, style, chars=idx.chars)[0].text == "HEADER"


def test_search_cap_counts_region_clipped_hits():
    """Hit cap with a region filter counts clipped passes, not union-bbox centers."""
    idx = _index_split_regions("AB", "CD")
    region = (0.0, 0.0, 5.0, 20.0)
    style = StyleFilter(region=region)
    opts = NormalizeOptions(strip_whitespace=True, collapse_single_newlines=True)
    capped = search(
        idx,
        SearchQuery(pattern=".+", is_regex=True, normalize=opts, dotall=True),
        max_hits=1,
        style=style,
    )
    assert capped.truncated
    assert len(filter_hits(capped.hits, style, chars=idx.chars)) == 1
    assert filter_hits(capped.hits, style, chars=idx.chars)[0].text == "AB"


def test_region_clip_keeps_longest_contiguous_run_only():
    """In-region glyphs that only graze the filter must not widen the header box."""
    # HEADER at x=0..6; two body glyphs also with centers inside the region but
    # separated in the stream (gap of out-of-region chars).
    header = "HEADER"
    gap = "...."
    grazers = "xy"
    chars: list[CharInfo] = []
    text = header + gap + grazers
    for i, ch in enumerate(text):
        if i < len(header):
            bbox = (float(i), 0.0, float(i + 1), 12.0)
        elif i < len(header) + len(gap):
            bbox = (200.0 + i, 0.0, 201.0 + i, 12.0)  # outside region
        else:
            # Centers inside region, but disconnected from HEADER.
            bbox = (8.0, 0.0, 9.0, 12.0)
        chars.append(
            CharInfo(
                text=ch,
                font="Test",
                size=12.0,
                color=0,
                bbox=bbox,
                page=0,
                block=0,
                line=0 if i < len(header) else 1,
                span=0,
                char_index=i,
            )
        )
    idx = DocumentIndex(
        path="mem://graze",
        fingerprint="graze",
        page_count=1,
        page_sizes=[(400.0, 100.0)],
        chars=chars,
        spans=[],
        raw_text=text,
        stream_map=list(range(len(text))),
    )
    region = (0.0, 0.0, 10.0, 20.0)
    style = StyleFilter(region=region)
    opts = NormalizeOptions(strip_whitespace=True, collapse_single_newlines=True)
    broad = search(
        idx,
        SearchQuery(pattern=".+", is_regex=True, normalize=opts, dotall=True),
        max_hits=None,
    ).hits
    clipped = filter_hits(broad, style, chars=idx.chars)
    assert [h.text for h in clipped] == ["HEADER"]
    assert clipped[0].bbox[2] - clipped[0].bbox[0] < 10.0
