from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
import pytest

from pdfsearchviewer.models import (
    AlignMode,
    CameraSettings,
    Hit,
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
from pdfsearchviewer.renderer import _clip_rect, render_hit_image
from pdfsearchviewer.tile_layout import camera_for_display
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
    clip = _clip_rect(hit, page, camera_for_display(cam))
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
    clip = _clip_rect(hit, page, camera_for_display(cam))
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
    clip = _clip_rect(hit, page, camera_for_display(cam))
    assert abs(clip.x0 - page.x0) < 1e-6
    assert abs(clip.width - page.width) < 1e-6


def test_camera_default_is_local_left():
    cam = CameraSettings()
    assert cam.view_mode == ViewMode.LOCAL
    assert cam.align == AlignMode.LEFT
    assert cam.zoom == 1.0
    assert cam.tile_h == 60
    assert cam.columns == 2
    assert default_align_for_view(ViewMode.LOCAL) == AlignMode.LEFT
    assert default_align_for_view(ViewMode.FIT_HEIGHT) == AlignMode.TOP


def test_clip_rect_fit_height_covers_page_height():
    page = pymupdf.Rect(0, 0, 400, 600)
    hit = (100.0, 200.0, 140.0, 220.0)
    cam = CameraSettings(
        zoom=1.0,
        tile_w=220,
        tile_h=60,
        view_mode=ViewMode.FIT_HEIGHT,
        align=AlignMode.TOP,
    )
    clip = _clip_rect(hit, page, camera_for_display(cam))
    assert abs(clip.y0 - page.y0) < 1e-6
    assert abs(clip.height - page.height) < 1e-6


def _marker_pdf() -> pymupdf.Document:
    """A4 pages with colour marks on the edges, head, foot, and body."""
    doc = pymupdf.open()
    for _ in range(2):
        page = doc.new_page(width=595, height=842)
        page.draw_rect(pymupdf.Rect(16, 400, 36, 420), color=(1, 0, 0), fill=(1, 0, 0))
        page.draw_rect(pymupdf.Rect(559, 400, 579, 420), color=(0, 0, 1), fill=(0, 0, 1))
        page.draw_rect(pymupdf.Rect(280, 12, 315, 32), color=(0, 0.6, 0), fill=(0, 0.6, 0))
        page.draw_rect(pymupdf.Rect(280, 810, 315, 830), color=(0.7, 0, 0.7), fill=(0.7, 0, 0.7))
        page.draw_rect(pymupdf.Rect(300, 400, 340, 420), color=(0, 0, 0), fill=(0, 0, 0))
    return doc


def _hit(page: int, bbox: tuple[float, float, float, float]) -> Hit:
    return Hit(page + 1, page, "标", "标", bbox, 0, 1, "F", 12.0, 0)


def _color_xs(img, match) -> list[int]:
    xs: list[int] = []
    for y in range(img.height()):
        for x in range(img.width()):
            if match(img.pixelColor(x, y)):
                xs.append(x)
    return xs


def _color_ys(img, match) -> list[int]:
    ys: list[int] = []
    for y in range(img.height()):
        for x in range(img.width()):
            if match(img.pixelColor(x, y)):
                ys.append(y)
    return ys


def _is_red(color) -> bool:
    return color.red() > 180 and color.green() < 80 and color.blue() < 80


def _is_blue(color) -> bool:
    return color.blue() > 180 and color.red() < 80 and color.green() < 80


def _is_green(color) -> bool:
    return color.green() > 100 and color.red() < 80 and color.blue() < 80


def _is_magenta(color) -> bool:
    return color.red() > 120 and color.blue() > 120 and color.green() < 80


def _is_black(color) -> bool:
    return color.red() < 40 and color.green() < 40 and color.blue() < 40


def test_local_default_keeps_the_hit_visible():
    doc = _marker_pdf()
    try:
        img = render_hit_image(
            doc, _hit(0, (300.0, 400.0, 340.0, 420.0)), CameraSettings(), highlight=False
        )
    finally:
        doc.close()
    assert img.width() == 220
    assert img.height() == 60
    assert _color_xs(img, _is_black)


def test_fit_width_default_shows_both_side_edges():
    doc = _marker_pdf()
    try:
        img = render_hit_image(
            doc,
            _hit(0, (300.0, 400.0, 340.0, 420.0)),
            CameraSettings(view_mode=ViewMode.FIT_WIDTH),
            highlight=False,
        )
    finally:
        doc.close()
    red_xs = _color_xs(img, _is_red)
    blue_xs = _color_xs(img, _is_blue)
    assert red_xs and blue_xs
    assert max(red_xs) < min(blue_xs)
    assert min(red_xs) < img.width() * 0.2
    assert max(blue_xs) > img.width() * 0.8
    assert _color_xs(img, _is_black)


def test_book_default_keeps_left_and_right_page_positions_symmetric():
    doc = _marker_pdf()
    cam = CameraSettings(view_mode=ViewMode.BOOK)
    try:
        # pdf 1 is display page 2, the left page: outer edge is the left mark.
        left = render_hit_image(
            doc, _hit(1, (16.0, 400.0, 36.0, 420.0)), cam, highlight=False
        )
        # pdf 0 is display page 1, the right page: outer edge is the right mark.
        right = render_hit_image(
            doc, _hit(0, (559.0, 400.0, 579.0, 420.0)), cam, highlight=False
        )
        left_inner = render_hit_image(
            doc, _hit(1, (559.0, 400.0, 579.0, 420.0)), cam, highlight=False
        )
        right_inner = render_hit_image(
            doc, _hit(0, (16.0, 400.0, 36.0, 420.0)), cam, highlight=False
        )
    finally:
        doc.close()
    left_outer = _color_xs(left, _is_red)
    right_outer = _color_xs(right, _is_blue)
    left_gutter = _color_xs(left_inner, _is_blue)
    right_gutter = _color_xs(right_inner, _is_red)
    assert left_outer and right_outer and left_gutter and right_gutter
    assert max(left_outer) < left.width() * 0.25
    assert min(right_outer) > right.width() * 0.75
    assert min(left_gutter) > left.width() * 0.75
    assert max(right_gutter) < right.width() * 0.25


def test_fit_height_default_shows_head_and_foot():
    doc = _marker_pdf()
    try:
        img = render_hit_image(
            doc,
            _hit(0, (300.0, 400.0, 340.0, 420.0)),
            CameraSettings(view_mode=ViewMode.FIT_HEIGHT, align=AlignMode.TOP),
            highlight=False,
        )
    finally:
        doc.close()
    head_ys = _color_ys(img, _is_green)
    foot_ys = _color_ys(img, _is_magenta)
    assert head_ys and foot_ys
    assert max(head_ys) < min(foot_ys)
    assert min(head_ys) < img.height() * 0.2
    assert max(foot_ys) > img.height() * 0.8
    assert _color_xs(img, _is_black)


def test_fit_width_zoom_keeps_both_side_edges():
    doc = _marker_pdf()
    try:
        img = render_hit_image(
            doc,
            _hit(0, (300.0, 400.0, 340.0, 420.0)),
            CameraSettings(view_mode=ViewMode.FIT_WIDTH, zoom=2.0),
            highlight=False,
        )
    finally:
        doc.close()
    assert img.width() == 440
    assert img.height() == 120
    red_xs = _color_xs(img, _is_red)
    blue_xs = _color_xs(img, _is_blue)
    assert red_xs and blue_xs
    assert min(red_xs) < img.width() * 0.2
    assert max(blue_xs) > img.width() * 0.8


def test_book_zoom_keeps_fore_edge_visible():
    doc = _marker_pdf()
    cam = CameraSettings(view_mode=ViewMode.BOOK, zoom=2.0)
    try:
        left = render_hit_image(
            doc, _hit(1, (300.0, 400.0, 340.0, 420.0)), cam, highlight=False
        )
        right = render_hit_image(
            doc, _hit(0, (300.0, 400.0, 340.0, 420.0)), cam, highlight=False
        )
    finally:
        doc.close()
    left_fore = _color_xs(left, _is_red)
    right_fore = _color_xs(right, _is_blue)
    assert left_fore and right_fore
    assert max(left_fore) < left.width() * 0.25
    assert min(right_fore) > right.width() * 0.75


def test_fit_modes_ignore_pan():
    page = pymupdf.Rect(0, 0, 400, 600)
    hit = (100.0, 200.0, 140.0, 220.0)
    plain = camera_for_display(
        CameraSettings(view_mode=ViewMode.FIT_WIDTH, zoom=2.0, tile_w=220, tile_h=60)
    )
    panned = camera_for_display(
        CameraSettings(
            view_mode=ViewMode.FIT_WIDTH,
            zoom=2.0,
            tile_w=220,
            tile_h=60,
            pan_x=80.0,
            pan_y=40.0,
        )
    )
    assert _clip_rect(hit, page, plain) == _clip_rect(hit, page, panned)
