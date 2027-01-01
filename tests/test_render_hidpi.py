"""PDF rasterization follows the screen device pixel ratio."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
import pytest
from PySide6.QtWidgets import QApplication

from pdfsearchviewer.models import CameraSettings, Hit
from pdfsearchviewer.renderer import (
    PdfRenderSession,
    image_logical_size,
    render_blank_page,
    render_hit_image,
)
from pdfsearchviewer.ui.page_view import PageView

from test_search_engine import sample_pdf  # noqa: F401


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _hit(page: int, bbox: tuple[float, float, float, float]) -> Hit:
    return Hit(
        hit_id=1,
        page=page,
        text="A",
        normalized_text="A",
        bbox=bbox,
        char_start=0,
        char_end=1,
        font="helv",
        size=12.0,
        color=0,
    )


def test_hit_tile_keeps_logical_size_and_raises_physical_resolution(qapp):
    del qapp
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=400, height=300)
        page.insert_text((40, 80), "Sharp text", fontsize=14, fontname="helv")
        camera = CameraSettings()
        plain = render_hit_image(
            doc, _hit(0, (40.0, 66.0, 120.0, 84.0)), camera, highlight=False
        )
        dense = render_hit_image(
            doc,
            _hit(0, (40.0, 66.0, 120.0, 84.0)),
            camera,
            highlight=False,
            pixel_ratio=1.25,
        )
    finally:
        doc.close()

    assert image_logical_size(plain) == (camera.tile_w, camera.tile_h)
    assert plain.devicePixelRatio() == 1.0
    assert dense.devicePixelRatio() == 1.25
    assert image_logical_size(dense) == (camera.tile_w, camera.tile_h)
    assert dense.width() == 275
    assert dense.height() == 75


def test_page_render_uses_pixel_ratio_for_physical_size(qapp, sample_pdf):
    del qapp
    session = PdfRenderSession(sample_pdf)
    try:
        rect = session.page_rect(0)
        plain = session.render_page(0, 1.0)
        dense = session.render_page(0, 1.0, pixel_ratio=1.25)
    finally:
        session.close()

    assert plain.devicePixelRatio() == 1.0
    assert abs(plain.width() - rect.width) <= 1
    assert dense.devicePixelRatio() == 1.25
    logical_w, logical_h = image_logical_size(dense)
    assert abs(logical_w - rect.width) <= 1
    assert abs(logical_h - rect.height) <= 1
    assert abs(dense.width() - rect.width * 1.25) <= 2
    assert abs(dense.height() - rect.height * 1.25) <= 2


def test_blank_page_logical_size_stays_at_zoom(qapp):
    del qapp
    image = render_blank_page(300, 400, 1.0, pixel_ratio=1.25)
    assert image.devicePixelRatio() == 1.25
    assert image_logical_size(image) == (300, 400)
    assert image.width() == 375
    assert image.height() == 500


def test_page_view_pixmap_matches_widget_pixel_ratio(qapp, sample_pdf):
    view = PageView()
    view.resize(1200, 900)
    view.show()
    qapp.processEvents()
    session = PdfRenderSession(sample_pdf)
    try:
        view.set_session(session, None)
        qapp.processEvents()
        pix = view.canvas.pixmap()
        assert pix is not None and not pix.isNull()
        dpr = view.devicePixelRatioF() or 1.0
        assert abs(pix.devicePixelRatio() - dpr) < 0.01
        rect = session.page_rect(0)
        z = view._effective_zoom()
        assert abs(pix.width() / dpr - rect.width * z) <= 4
        assert abs(pix.height() / dpr - rect.height * z) <= 4
        assert view.canvas.width() == pytest.approx(pix.width() / dpr, abs=2)
    finally:
        session.close()
        view.close()
