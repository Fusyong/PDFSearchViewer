"""Regex ``^`` / ``$`` match line starts and ends by default."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pymupdf

from pdfsearchviewer.indexer import index_pdf
from pdfsearchviewer.models import NormalizeOptions, SearchQuery
from pdfsearchviewer.search_engine import search


def _index_pages(*pages: tuple[str, ...]):
    doc = pymupdf.open()
    for lines in pages:
        page = doc.new_page(width=400, height=400)
        y = 80
        for line in lines:
            page.insert_text((50, y), line, fontsize=12, fontname="helv")
            y += 40
    td = Path(tempfile.mkdtemp())
    path = td / "lines.pdf"
    doc.save(path)
    doc.close()
    return index_pdf(path)


def _hits(index, pattern: str, **kwargs):
    opts = kwargs.pop(
        "normalize",
        NormalizeOptions(strip_whitespace=True, collapse_row_col_breaks=True),
    )
    query = SearchQuery(
        pattern=pattern,
        is_regex=kwargs.pop("is_regex", True),
        normalize=opts,
        case_insensitive=kwargs.pop("case_insensitive", False),
        whole_word=kwargs.pop("whole_word", False),
        dotall=kwargs.pop("dotall", False),
    )
    return search(index, query, max_hits=None, **kwargs).hits


KEEP_WS = NormalizeOptions(strip_whitespace=False, collapse_row_col_breaks=True)
SOFT = NormalizeOptions(
    strip_whitespace=True,
    collapse_row_col_breaks=True,
    collapse_single_newlines=True,
)
IGNORE_PAGES = NormalizeOptions(
    strip_whitespace=True,
    collapse_row_col_breaks=True,
    collapse_single_newlines=True,
    ignore_page_breaks=True,
)


def test_caret_matches_each_line_start():
    idx = _index_pages(("Note one", "xx Note mid", "Note two"), ("Note page2", "end."))
    hits = _hits(idx, r"^Note")
    assert [h.text for h in hits] == ["Note", "Note", "Note"]
    mid = _hits(idx, r"^xx")
    assert [h.text for h in mid] == ["xx"]


def test_dollar_matches_each_line_end():
    idx = _index_pages(("Note one", "xx Note mid", "Note two"))
    hits = _hits(idx, r"one$", normalize=KEEP_WS)
    assert [h.text for h in hits] == ["one"]
    whole = _hits(idx, r"^Note one$", normalize=KEEP_WS)
    assert [h.text for h in whole] == ["Note one"]


def test_whole_word_with_line_start():
    idx = _index_pages(("Note one", "xx Note mid", "Note two"))
    hits = _hits(idx, r"^Note", normalize=KEEP_WS, whole_word=True)
    assert [h.text for h in hits] == ["Note", "Note"]


def test_literal_caret_is_not_an_anchor():
    idx = _index_pages(("Note one", "Note two"))
    hits = _hits(idx, r"^Note", is_regex=False)
    assert hits == []


def test_document_anchors_ignore_line_breaks():
    idx = _index_pages(("Note one", "Note two"), ("Note page2",))
    start = _hits(idx, r"\ANote")
    assert [h.text for h in start] == ["Note"]
    assert start[0].page == 0
    disabled = _hits(idx, r"(?-m:^Note)")
    assert [h.text for h in disabled] == ["Note"]
    end = _hits(idx, r"page2\Z")
    assert [h.text for h in end] == ["page2"]


def test_soft_newlines_join_visual_lines():
    idx = _index_pages(("Note one", "Note two"), ("Note page2",))
    kept = _hits(idx, r"^Note")
    assert len(kept) == 3
    joined = _hits(idx, r"^Note", normalize=SOFT, dotall=True)
    assert [h.text for h in joined] == ["Note", "Note"]
    assert joined[0].page == 0
    assert joined[1].page == 1


def test_ignore_page_breaks_joins_page_starts():
    idx = _index_pages(("Note one",), ("Note page2",))
    hits = _hits(idx, r"^Note", normalize=IGNORE_PAGES, dotall=True)
    assert [h.text for h in hits] == ["Note"]


def test_page_range_keeps_first_in_range_line_start():
    idx = _index_pages(("Note one", "Note two"), ("Note page2", "end."))
    hits = _hits(idx, r"^Note", page_from=1, page_to=1)
    assert [h.text for h in hits] == ["Note"]
    assert hits[0].page == 1
    line_end = _hits(idx, r"^end", page_from=1, page_to=1)
    assert [h.text for h in line_end] == ["end"]


def test_dot_still_stops_at_newline():
    idx = _index_pages(("Hello", "world"))
    blocked = _hits(idx, r"Hello.*world")
    assert blocked == []
    per_line = _hits(idx, r"^Hello.*$")
    assert [h.text for h in per_line] == ["Hello"]
    dots = _hits(idx, r".")
    assert all("\n" not in h.text for h in dots)


def test_case_insensitive_line_start():
    idx = _index_pages(("Note one", "xx mid", "Note two"))
    hits = _hits(idx, r"^note", case_insensitive=True)
    assert [h.text for h in hits] == ["Note", "Note"]
