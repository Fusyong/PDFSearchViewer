from __future__ import annotations

from pdfsearchviewer.hit_geometry import measure_hit
from pdfsearchviewer.models import CharInfo, Hit


def _char(
    text: str,
    x0: float,
    y0: float,
    *,
    index: int,
    x1: float | None = None,
    y1: float | None = None,
    size: float = 12.0,
) -> CharInfo:
    return CharInfo(
        text=text,
        font="Test",
        size=size,
        color=0,
        bbox=(x0, y0, x0 + size if x1 is None else x1, y0 + size if y1 is None else y1),
        page=0,
        block=0,
        line=index,
        span=0,
        char_index=index,
    )


def _hit(**overrides) -> Hit:
    data = dict(
        hit_id=0,
        page=0,
        text="甲乙",
        normalized_text="甲乙",
        bbox=(10.0, 40.0, 34.0, 52.0),
        char_start=0,
        char_end=2,
        font="Test",
        size=12.0,
        color=0,
        highlight_boxes=[(10.0, 40.0, 34.0, 52.0)],
    )
    data.update(overrides)
    return Hit(**data)


def test_single_line_uses_first_and_last_glyph():
    chars = [_char("甲", 10.0, 40.0, index=0), _char("乙", 22.0, 40.0, index=1)]
    geometry = measure_hit(_hit(), chars)
    assert geometry.vertical is False
    assert geometry.head == 10.0
    assert geometry.tail == 34.0
    assert geometry.top == 40.0
    assert geometry.bottom == 52.0
    assert geometry.length == 24.0
    assert geometry.height == 12.0
    assert geometry.line_count == 1


def test_wrap_keeps_reading_ends_and_sums_line_widths():
    chars = [
        _char("末", 300.0, 40.0, index=0),
        _char("开", 50.0, 80.0, index=1),
    ]
    hit = _hit(
        text="末开",
        normalized_text="末开",
        bbox=(50.0, 40.0, 312.0, 92.0),
        char_end=2,
        highlight_boxes=[(300.0, 40.0, 312.0, 52.0), (50.0, 80.0, 62.0, 92.0)],
    )
    geometry = measure_hit(hit, chars)
    assert geometry.head == 300.0
    assert geometry.tail == 62.0
    assert geometry.top == 40.0
    assert geometry.bottom == 92.0
    assert geometry.length == 24.0
    assert geometry.height == 52.0
    assert geometry.line_count == 2
    assert geometry.tail < geometry.head


def test_letterspaced_row_stays_one_line():
    chars = [
        _char("小", 50.0, 40.0, index=0),
        _char("橘", 90.0, 40.0, index=1),
        _char("灯", 130.0, 40.0, index=2),
    ]
    hit = _hit(
        text="小橘灯",
        normalized_text="小橘灯",
        bbox=(50.0, 40.0, 142.0, 52.0),
        char_end=3,
        highlight_boxes=[(50.0, 40.0, 142.0, 52.0)],
    )
    geometry = measure_hit(hit, chars)
    assert geometry.line_count == 1
    assert geometry.head == 50.0
    assert geometry.tail == 142.0
    assert geometry.length == 92.0


def test_vertical_column_uses_top_and_bottom():
    chars = [
        _char("甲", 40.0, 10.0, index=0),
        _char("乙", 40.0, 22.0, index=1),
        _char("丙", 40.0, 34.0, index=2),
    ]
    hit = _hit(
        text="甲乙丙",
        normalized_text="甲乙丙",
        bbox=(40.0, 10.0, 52.0, 46.0),
        char_end=3,
        highlight_boxes=[(40.0, 10.0, 52.0, 46.0)],
    )
    geometry = measure_hit(hit, chars)
    assert geometry.vertical is True
    assert geometry.head == 10.0
    assert geometry.tail == 46.0
    assert geometry.length == 36.0
    assert geometry.height == 36.0
    assert geometry.line_count == 1
