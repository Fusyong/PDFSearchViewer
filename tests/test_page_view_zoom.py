"""Page-browse zoom steps, typed percent, and wheel stretch preview."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from pdfsearchviewer.renderer import PdfRenderSession, image_logical_size
from pdfsearchviewer.ui.page_view import PageView, ZoomMode, _WHEEL_IDLE_MS

from test_search_engine import sample_pdf  # noqa: F401


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _pump(qapp: QApplication, turns: int = 6) -> None:
    for _ in range(turns):
        qapp.processEvents()


def _open_view(qapp: QApplication, sample_pdf) -> tuple[PageView, PdfRenderSession]:
    view = PageView()
    view.resize(1200, 900)
    view.show()
    _pump(qapp)
    session = PdfRenderSession(sample_pdf)
    view.set_session(session, None)
    _pump(qapp)
    view._set_layout(view._layout.SINGLE)
    view._set_zoom(ZoomMode.ACTUAL, 1.0)
    _pump(qapp)
    return view, session


def _ctrl_wheel(view: PageView, delta: int = 120) -> None:
    viewport = view.scroll.viewport()
    pos = QPointF(viewport.rect().center())
    event = QWheelEvent(
        pos,
        pos,
        QPoint(0, 0),
        QPoint(0, delta),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.ControlModifier,
        Qt.ScrollPhase.ScrollUpdate,
        False,
    )
    QApplication.sendEvent(viewport, event)


def test_zoom_in_steps_to_next_level(qapp, sample_pdf):
    view, session = _open_view(qapp, sample_pdf)
    try:
        view._zoom_in()
        assert view._zoom_mode == ZoomMode.CUSTOM
        assert view._custom_zoom == pytest.approx(1.25)
        assert view.zoom_combo.currentText() == "125%"
    finally:
        session.close()
        view.close()


def test_typed_percent_applies_on_return(qapp, sample_pdf):
    view, session = _open_view(qapp, sample_pdf)
    try:
        edit = view.zoom_combo.lineEdit()
        assert edit is not None
        edit.setFocus()
        edit.selectAll()
        QTest.keyClicks(edit, "150")
        QTest.keyClick(edit, Qt.Key.Key_Return)
        _pump(qapp)
        assert view._zoom_mode == ZoomMode.CUSTOM
        assert view._custom_zoom == pytest.approx(1.5)
        assert view.zoom_combo.currentText() == "150%"
    finally:
        session.close()
        view.close()


def test_invalid_zoom_text_restores_display(qapp, sample_pdf):
    view, session = _open_view(qapp, sample_pdf)
    try:
        view.zoom_combo.setEditText("not-a-zoom")
        view._apply_zoom_edit()
        assert view._zoom_mode == ZoomMode.ACTUAL
        assert view.zoom_combo.currentText() == "实际大小"
    finally:
        session.close()
        view.close()


def test_out_of_range_zoom_is_clamped(qapp, sample_pdf):
    view, session = _open_view(qapp, sample_pdf)
    try:
        view.zoom_combo.setEditText("900")
        view._apply_zoom_edit()
        assert view._custom_zoom == pytest.approx(8.0)
        view.zoom_combo.setEditText("1")
        view._apply_zoom_edit()
        assert view._custom_zoom == pytest.approx(0.0833)
    finally:
        session.close()
        view.close()


def test_ctrl_y_focuses_zoom_edit(qapp, sample_pdf):
    view, session = _open_view(qapp, sample_pdf)
    try:
        view._focus_zoom_edit()
        _pump(qapp)
        edit = view.zoom_combo.lineEdit()
        assert edit is not None
        assert edit.hasFocus() or view.zoom_combo.hasFocus()
    finally:
        session.close()
        view.close()


def test_ctrl_wheel_stretches_then_rerenders_once(qapp, sample_pdf):
    view, session = _open_view(qapp, sample_pdf)
    calls = {"n": 0}
    original = session.render_page

    def counted(*args, **kwargs):
        calls["n"] += 1
        return original(*args, **kwargs)

    session.render_page = counted  # type: ignore[method-assign]
    try:
        pix = view.canvas.pixmap()
        assert pix is not None and not pix.isNull()
        before_w, before_h = image_logical_size(pix.toImage())
        calls["n"] = 0

        _ctrl_wheel(view, 120)
        _ctrl_wheel(view, 120)
        _pump(qapp)

        assert calls["n"] == 0
        assert view._zoom_previewing
        assert view._effective_zoom() == pytest.approx(1.5)
        preview = view.canvas.pixmap()
        assert preview is not None and not preview.isNull()
        preview_w, preview_h = image_logical_size(preview.toImage())
        assert preview_w > before_w
        assert preview_h > before_h

        QTest.qWait(_WHEEL_IDLE_MS + 80)
        _pump(qapp)
        assert not view._zoom_previewing
        assert calls["n"] == 1
        sharp = view.canvas.pixmap()
        assert sharp is not None and not sharp.isNull()
        sharp_w, sharp_h = image_logical_size(sharp.toImage())
        rect = session.page_rect(0)
        z = view._effective_zoom()
        assert abs(sharp_w - rect.width * z) <= 4
        assert abs(sharp_h - rect.height * z) <= 4
    finally:
        session.close()
        view.close()
