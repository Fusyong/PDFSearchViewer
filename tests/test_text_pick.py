"""Pick text from the page browse view into the search box."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QImage, QMouseEvent
from PySide6.QtWidgets import QApplication

from pdfsearchviewer.models import CharInfo
from pdfsearchviewer.ui.page_view import (
    PickMode,
    PageView,
    char_at_point,
    selection_chars,
)
from pdfsearchviewer.ui.search_panel import SearchPanel


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _ch(
    text: str,
    index: int,
    span: int,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    *,
    line: int = 0,
    block: int = 0,
    page: int = 0,
) -> CharInfo:
    return CharInfo(
        text=text,
        font="SimSun",
        size=12.0,
        color=0,
        bbox=(x0, y0, x1, y1),
        page=page,
        block=block,
        line=line,
        span=span,
        char_index=index,
    )


def _sample() -> list[CharInfo]:
    return [
        _ch("你", 0, 0, 0, 0, 10, 10),
        _ch("好", 1, 0, 10, 0, 20, 10),
        _ch("世", 2, 1, 0, 12, 10, 22),
    ]


def _press(x: float, y: float) -> QMouseEvent:
    return QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(x, y),
        QPointF(x, y),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )


def _release(x: float, y: float) -> QMouseEvent:
    return QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        QPointF(x, y),
        QPointF(x, y),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )


def test_click_takes_style_run_drag_takes_reading_order():
    chars = _sample()
    assert "".join(c.text for c in selection_chars(chars, 5, 5, 5, 5)) == "你好"
    assert "".join(c.text for c in selection_chars(chars, 15, 5, 5, 17)) == "好世"
    assert "".join(c.text for c in selection_chars(chars, 5, 17, 5, 5)) == "你好世"
    assert selection_chars(chars, 80, 80, 90, 90) == []


def test_char_at_point_snaps_within_one_line_only():
    chars = _sample()
    assert char_at_point(chars, 22, 5).text == "好"
    assert char_at_point(chars, 40, 5) is None
    assert char_at_point(chars, 22, 5, snap=False) is None


def test_text_button_is_exclusive_and_picks_into_signal(qapp):
    view = PageView()
    assert view.btn_text.text() == "拾取文本"
    assert not view.btn_text.isEnabled()

    view.btn_text.setChecked(True)
    assert view.canvas_left.pick_mode == PickMode.TEXT
    assert view.canvas_right.pick_mode == PickMode.TEXT

    view.btn_region.setChecked(True)
    assert not view.btn_text.isChecked()
    assert view.canvas.pick_mode == PickMode.REGION

    view.btn_style.setChecked(True)
    assert not view.btn_region.isChecked()
    assert view.canvas.pick_mode == PickMode.STYLE

    view.btn_style.setChecked(False)
    assert view.canvas.pick_mode == PickMode.NONE

    chars = _sample()
    view._chars_by_page = {0: chars}
    img = QImage(40, 40, QImage.Format.Format_RGB32)
    img.fill(Qt.GlobalColor.white)
    view.canvas_right.pdf_page = 0
    view.canvas_right.set_page_image(img, 1.0, page_bounds=(0.0, 0.0, 40.0, 40.0))
    view.btn_text.setChecked(True)

    view._on_text_gesture(0, 5, 5, 5, 5, False)
    assert len(view.canvas_right._text_selection) == 2

    picked: list[str] = []
    view.text_picked.connect(picked.append)
    view.canvas_right.mousePressEvent(_press(15, 5))
    view.canvas_right.mouseReleaseEvent(_release(5, 17))
    assert picked == ["好世"]
    assert not view.btn_text.isChecked()
    assert view.canvas_right.pick_mode == PickMode.NONE
    assert view.canvas_right._text_selection == []


def test_apply_text_pick_is_literal(qapp, tmp_path):
    panel = SearchPanel(recent_path=tmp_path / "recent.json")
    assert panel.is_regex.isChecked()
    panel.apply_text_pick("图1.2")
    assert panel.pattern.currentText() == "图1.2"
    assert not panel.is_regex.isChecked()
    assert panel.build_search_query().pattern == "图1.2"
    assert panel.build_search_query().is_regex is False
    assert panel._recent.patterns[0] == "图1.2"
