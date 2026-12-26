from __future__ import annotations

import pymupdf
import pytest

from pdfsearchviewer.models import (
    AlignMode,
    CameraSettings,
    RegionScope,
    SearchQuery,
    StyleFilter,
    ViewMode,
    default_align_for_view,
)
from pdfsearchviewer.page_numbers import (
    book_spread,
    facing_spread,
    page_spread_side,
    spread_left_page,
    spread_right_page,
    to_display_page,
    to_pdf_page,
)
from pdfsearchviewer.renderer import _clip_rect
from pdfsearchviewer.search_engine import region_for_pdf_page, search

# Reuse sample PDF fixtures from the search-engine suite
from test_search_engine import doc_index, sample_pdf  # noqa: F401


def test_page_offset_roundtrip():
    assert to_display_page(0, 0) == 1
    assert to_display_page(4, -4) == 1
    assert to_pdf_page(1, -4) == 4
    assert to_display_page(0, -2) == -1
    assert to_pdf_page(-1, -2) == 0
    for offset in (-10, -1, 0, 3, 20):
        for pdf in range(0, 50):
            assert to_pdf_page(to_display_page(pdf, offset), offset) == pdf


def test_region_bounds_on_document(doc_index):
    region = (0.0, 0.0, 400.0, 100.0)
    hits = search(
        doc_index,
        SearchQuery(pattern=".", is_regex=True),
        max_hits=None,
        style=StyleFilter(region=region),
    ).hits
    assert hits
    for h in hits:
        cx = (h.bbox[0] + h.bbox[2]) / 2
        cy = (h.bbox[1] + h.bbox[3]) / 2
        assert region[0] <= cx <= region[2]
        assert region[1] <= cy <= region[3]


def test_clip_rect_fit_width_left():
    page = pymupdf.Rect(0, 0, 400, 600)
    hit = (100.0, 200.0, 140.0, 220.0)
    cam = CameraSettings(
        zoom=2.0,
        tile_w=220,
        tile_h=120,
        view_mode=ViewMode.FIT_WIDTH,
        align=AlignMode.LEFT,
    )
    clip = _clip_rect(hit, page, cam)
    assert abs(clip.x0 - page.x0) < 1e-6
    assert abs(clip.width - page.width) < 1e-6


def test_clip_rect_local_center():
    page = pymupdf.Rect(0, 0, 400, 600)
    hit = (100.0, 200.0, 140.0, 220.0)
    cam = CameraSettings(
        zoom=2.0,
        tile_w=220,
        tile_h=120,
        view_mode=ViewMode.LOCAL,
        align=AlignMode.CENTER,
    )
    clip = _clip_rect(hit, page, cam)
    assert clip.x0 < 120 < clip.x1
    assert clip.y0 < 210 < clip.y1


def test_spread_pages():
    assert spread_left_page(1) == 0
    assert spread_right_page(0) == 1
    assert spread_left_page(2) == 2
    assert spread_right_page(2) == 3
    assert spread_left_page(3) == 2
    assert spread_left_page(4) == 4
    assert spread_left_page(5) == 4


def test_book_spread():
    assert book_spread(1) == (None, 1)
    assert book_spread(2) == (2, 3)
    assert book_spread(3) == (2, 3)
    assert book_spread(4) == (4, 5)
    assert book_spread(5) == (4, 5)


def test_facing_spread():
    assert facing_spread(1) == (1, 2)
    assert facing_spread(2) == (1, 2)
    assert facing_spread(3) == (3, 4)
    assert facing_spread(4) == (3, 4)


def test_page_spread_side():
    assert page_spread_side(1, "book") == "right"
    assert page_spread_side(2, "book") == "left"
    assert page_spread_side(1, "facing") == "left"
    assert page_spread_side(2, "facing") == "right"


def test_region_for_pdf_page_book_sides():
    left = (0.0, 0.0, 50.0, 50.0)
    right = (100.0, 0.0, 150.0, 50.0)
    style = StyleFilter(
        region_left=left,
        region_right=right,
        region_scope=RegionScope.BOOK,
        page_offset=0,
    )
    # display 1 (pdf 0) → right; display 2 (pdf 1) → left
    assert region_for_pdf_page(style, 0) == right
    assert region_for_pdf_page(style, 1) == left
    # Unset side → unconstrained
    only_left = StyleFilter(
        region_left=left, region_scope=RegionScope.BOOK, page_offset=0
    )
    assert region_for_pdf_page(only_left, 0) is None
    assert region_for_pdf_page(only_left, 1) == left


def test_clip_rect_book_like_fit_width():
    page = pymupdf.Rect(0, 0, 400, 600)
    hit = (100.0, 200.0, 140.0, 220.0)
    cam = CameraSettings(
        zoom=2.0,
        tile_w=220,
        tile_h=120,
        view_mode=ViewMode.BOOK,
        align=AlignMode.LEFT,
    )
    clip = _clip_rect(hit, page, cam)
    assert abs(clip.x0 - page.x0) < 1e-6
    assert abs(clip.width - page.width) < 1e-6


def test_camera_default_is_local_left():
    cam = CameraSettings()
    assert cam.view_mode == ViewMode.LOCAL
    assert cam.align == AlignMode.LEFT
    assert cam.zoom == 1.0
    assert cam.tile_h == 60
    assert default_align_for_view(ViewMode.LOCAL) == AlignMode.LEFT
    assert default_align_for_view(ViewMode.FIT_HEIGHT) == AlignMode.TOP
