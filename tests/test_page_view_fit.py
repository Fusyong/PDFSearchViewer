"""First show of the page tab must fit the whole page, not the hidden placeholder size."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QTabWidget, QWidget

from pdfsearchviewer.renderer import PdfRenderSession
from pdfsearchviewer.ui.page_view import PageView, ZoomMode

from test_search_engine import sample_pdf  # noqa: F401


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _pump(qapp: QApplication, turns: int = 6) -> None:
    for _ in range(turns):
        qapp.processEvents()


def _assert_fits_page(view: PageView) -> None:
    pix = view.canvas.pixmap()
    assert pix is not None and not pix.isNull()
    vp = view._viewport_size()
    assert vp[0] > 800 and vp[1] > 500
    rect = view._session.page_rect(0)
    z = view._effective_zoom()
    dpr = pix.devicePixelRatio() or 1.0
    assert abs(pix.width() / dpr - rect.width * z) <= 4
    assert abs(pix.height() / dpr - rect.height * z) <= 4
    assert view._zoom_mode == ZoomMode.FIT_PAGE


def test_first_open_fits_page_after_hidden_tab(qapp: QApplication, sample_pdf):
    """Match startup: the page tab is not current when the PDF is loaded."""
    tabs = QTabWidget()
    tabs.addTab(QWidget(), "hits")
    view = PageView()
    tabs.addTab(view, "page")
    tabs.resize(1200, 900)
    tabs.show()
    _pump(qapp)

    session = PdfRenderSession(sample_pdf)
    try:
        view.set_session(session, None)
        # The deferred fit must not lock onto the hidden tab's default size.
        _pump(qapp)
        assert not view.isVisible()

        tabs.setCurrentWidget(view)
        _pump(qapp)
        _assert_fits_page(view)
    finally:
        session.close()
        tabs.close()


def test_open_while_page_tab_visible_fits_immediately(qapp: QApplication, sample_pdf):
    tabs = QTabWidget()
    view = PageView()
    tabs.addTab(view, "page")
    tabs.resize(1200, 900)
    tabs.show()
    _pump(qapp)

    session = PdfRenderSession(sample_pdf)
    try:
        view.set_session(session, None)
        _pump(qapp)
        _assert_fits_page(view)
    finally:
        session.close()
        tabs.close()
