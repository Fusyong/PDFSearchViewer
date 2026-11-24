from __future__ import annotations

from pdfsearchviewer.models import NormalizeOptions, SearchQuery
from pdfsearchviewer.normalize import (
    SOFT_BREAK_MARK,
    build_normalized_stream,
    effective_normalize,
    fold_soft_break_marks,
)
from pdfsearchviewer.search_engine import search


def test_collapse_single_newlines_keeps_soft_mark():
    raw = "学\n习\n\n其它"
    sm = list(range(len(raw)))
    text, mapping = build_normalized_stream(
        raw, sm, NormalizeOptions(collapse_single_newlines=True)
    )
    assert text == f"学{SOFT_BREAK_MARK}习\n其它"
    assert len(mapping) == len(text)
    folded, _ = fold_soft_break_marks(text, mapping)
    assert folded == "学习\n其它"


def test_collapse_via_legacy_dotall_flag():
    raw = "学\n习\n\n其它"
    sm = list(range(len(raw)))
    opts = effective_normalize(NormalizeOptions(), dotall=True)
    text, mapping = build_normalized_stream(raw, sm, opts)
    folded, _ = fold_soft_break_marks(text, mapping)
    assert folded == "学习\n其它"


def test_without_collapse_keeps_newlines():
    raw = "学\n习\n\n其它"
    sm = list(range(len(raw)))
    text, _ = build_normalized_stream(raw, sm, NormalizeOptions())
    assert text == raw


def test_strip_whitespace_keeps_newlines_literally():
    raw = "学 习\n\n其 它"
    sm = list(range(len(raw)))
    text, _ = build_normalized_stream(
        raw, sm, NormalizeOptions(strip_whitespace=True)
    )
    assert text == "学习\n\n其它"


def test_default_collapse_and_strip_keeps_page_barrier():
    raw = "学 习\n\n其 它"
    sm = list(range(len(raw)))
    text, _ = build_normalized_stream(
        raw,
        sm,
        NormalizeOptions(strip_whitespace=True, collapse_single_newlines=True),
    )
    assert text == "学习\n其它"


def test_ignore_page_breaks_removes_barrier():
    raw = "aa\n\nbb"
    sm = list(range(len(raw)))
    text, mapping = build_normalized_stream(
        raw,
        sm,
        NormalizeOptions(collapse_single_newlines=True, ignore_page_breaks=True),
    )
    folded, _ = fold_soft_break_marks(text, mapping)
    assert folded == "aabb"


def _wrap_index(*lines: str):
    from pathlib import Path
    import tempfile
    import pymupdf
    from pdfsearchviewer.indexer import index_pdf

    doc = pymupdf.open()
    page = doc.new_page()
    y = 80
    for line in lines:
        page.insert_text((50, y), line, fontsize=12, fontname="helv")
        y += 40
    td = Path(tempfile.mkdtemp())
    path = td / "wrap.pdf"
    doc.save(path)
    doc.close()
    return index_pdf(path)


def test_dot_star_matches_across_soft_wrap():
    """忽略单个换行符: Hello.*world crosses a wrap-only gap; Hello.+world needs a real char."""
    idx = _wrap_index("Hello", "world")
    assert "\n" in idx.raw_text

    opts = NormalizeOptions(strip_whitespace=True, collapse_single_newlines=True)
    off = NormalizeOptions(strip_whitespace=True, collapse_single_newlines=False)

    crossed = search(
        idx,
        SearchQuery(pattern=r"Hello.*world", is_regex=True, normalize=opts, dotall=True),
        max_hits=None,
    )
    assert len(crossed.hits) == 1
    assert "Hello" in crossed.hits[0].text and "world" in crossed.hits[0].text

    # Only a soft mark between the words — .+ requires a real character.
    plus_gap = search(
        idx,
        SearchQuery(pattern=r"Hello.+world", is_regex=True, normalize=opts, dotall=True),
        max_hits=None,
    )
    assert plus_gap.hits == []

    blocked = search(
        idx,
        SearchQuery(pattern=r"Hello.*world", is_regex=True, normalize=off, dotall=False),
        max_hits=None,
    )
    assert blocked.hits == []

    star = search(
        idx,
        SearchQuery(pattern=".*", is_regex=True, normalize=opts, dotall=True),
        max_hits=None,
    )
    plus = search(
        idx,
        SearchQuery(pattern=".+", is_regex=True, normalize=opts, dotall=True),
        max_hits=None,
    )
    assert len(star.hits) >= 1
    assert len(plus.hits) >= 1

    literal = search(
        idx,
        SearchQuery(
            pattern="Helloworld",
            is_regex=False,
            normalize=opts,
            dotall=True,
        ),
        max_hits=None,
    )
    assert len(literal.hits) == 1

    # .+ can cross a wrap when a real character sits in the gap.
    idx2 = _wrap_index("Hello", "x", "world")
    plus_ok = search(
        idx2,
        SearchQuery(pattern=r"Hello.+world", is_regex=True, normalize=opts, dotall=True),
        max_hits=None,
    )
    assert len(plus_ok.hits) == 1


def test_dot_requires_real_char_not_soft_break_alone():
    """「假.」must not match「假」+ soft-wrap mark with no following character."""
    from pdfsearchviewer.normalize import rewrite_dot_for_soft_breaks

    assert "假" in rewrite_dot_for_soft_breaks(r"假.")
    assert SOFT_BREAK_MARK in rewrite_dot_for_soft_breaks(r".")

    # Line-final 假 then soft wrap then X on next line → 假. matches 假X.
    idx = _wrap_index("Jia", "Xtra")
    # Use ASCII to avoid CJK font issues in fixtures: end of first line "a", next "X".
    opts = NormalizeOptions(strip_whitespace=True, collapse_single_newlines=True)
    hits = search(
        idx,
        SearchQuery(pattern=r"a.", is_regex=True, normalize=opts, dotall=True),
        max_hits=None,
    )
    assert len(hits.hits) == 1
    assert hits.hits[0].text == "aX"

    # Pattern that would only see a soft mark after the letter must not hit.
    # "a" at end of a one-line page: build raw synthetic via single line + page break.
    idx2 = _wrap_index("Jia")
    lonely = search(
        idx2,
        SearchQuery(pattern=r"a.", is_regex=True, normalize=opts, dotall=True),
        max_hits=None,
    )
    assert lonely.hits == []
