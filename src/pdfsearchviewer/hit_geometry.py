"""Reading-order edges and sizes for one hit.

The union rectangle is a poor stand-in for a wrapped match: it covers the
unused ends of both lines. These measures follow the first and last glyph,
and the per-line (or per-column) highlight strips.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .models import BBox, CharInfo, Hit

# A single strip taller than this ratio is treated as a vertical column.
_VERTICAL_ASPECT = 1.25


@dataclass(frozen=True, slots=True)
class SegmentMeasure:
    """One highlight strip, in reading-order edges."""

    head: float
    tail: float
    top: float
    bottom: float
    length: float


@dataclass(frozen=True, slots=True)
class HitGeometry:
    """Start-page measures shown in the hit table."""

    head: float
    tail: float
    top: float
    bottom: float
    length: float
    height: float
    line_count: int
    vertical: bool
    segments: tuple[SegmentMeasure, ...]


def page_chars_for_hit(
    hit: Hit, chars: Sequence[CharInfo] | None
) -> list[CharInfo]:
    """Matched glyphs on the starting page, in reading order."""
    if not chars:
        return []
    start = max(0, hit.char_start)
    end = min(len(chars), hit.char_end)
    return [ch for ch in chars[start:end] if ch.page == hit.page]


def measure_hit(
    hit: Hit, chars: Sequence[CharInfo] | None = None
) -> HitGeometry:
    """Compute 首、尾、上、下、长度、高度、行数 for ``hit``."""
    boxes = hit.boxes_for_highlight()
    page_chars = page_chars_for_hit(hit, chars)
    vertical = _is_vertical(page_chars, boxes)
    segments = tuple(_segment(box, vertical) for box in boxes)
    if page_chars:
        head = _start_edge(page_chars[0].bbox, vertical)
        tail = _end_edge(page_chars[-1].bbox, vertical)
    elif segments:
        head = segments[0].head
        tail = segments[-1].tail
    else:
        head = _start_edge(hit.bbox, vertical)
        tail = _end_edge(hit.bbox, vertical)
    if boxes:
        top = min(box[1] for box in boxes)
        bottom = max(box[3] for box in boxes)
    else:
        top = hit.bbox[1]
        bottom = hit.bbox[3]
    length = sum(segment.length for segment in segments)
    return HitGeometry(
        head=head,
        tail=tail,
        top=top,
        bottom=bottom,
        length=length,
        height=bottom - top,
        line_count=max(1, len(segments)),
        vertical=vertical,
        segments=segments,
    )


def format_measure(value: float) -> str:
    return f"{value:.1f}"


def geometry_tooltip_lines(geometry: HitGeometry, bbox: BBox, *, spans_pages: bool) -> list[str]:
    """Extra hover lines for the table row."""
    axis = "竖排" if geometry.vertical else "横排"
    lines = [
        (
            f"位置（{axis}，起始页）: "
            f"首 {format_measure(geometry.head)} · "
            f"尾 {format_measure(geometry.tail)} · "
            f"上 {format_measure(geometry.top)} · "
            f"下 {format_measure(geometry.bottom)}"
        ),
        (
            f"长度 {format_measure(geometry.length)} · "
            f"高度 {format_measure(geometry.height)} · "
            f"行数 {geometry.line_count}"
        ),
    ]
    if spans_pages:
        lines.append("跨页命中：首、尾、上、下、长度、高度、行数只计起始页，后页未计入")
    for index, segment in enumerate(geometry.segments, start=1):
        unit = "列" if geometry.vertical else "行"
        lines.append(
            f"第{index}{unit} 首 {format_measure(segment.head)} · "
            f"尾 {format_measure(segment.tail)} · "
            f"上 {format_measure(segment.top)} · "
            f"下 {format_measure(segment.bottom)} · "
            f"长度 {format_measure(segment.length)}"
        )
    lines.append(
        f"外包矩形 bbox: {bbox}。"
        "跨行时外包矩形的左边常常不是「首」。"
        "详情栏里的 bbox 是同一处命中的另一种写法。"
    )
    return lines


def _is_vertical(chars: Sequence[CharInfo], boxes: Sequence[BBox]) -> bool:
    if len(chars) >= 2:
        return _mostly_downward(_center(chars[0].bbox), _center(chars[-1].bbox))
    if len(chars) == 1:
        return False
    if len(boxes) >= 2:
        return _mostly_downward(_center(boxes[0]), _center(boxes[-1]))
    if boxes:
        return _strip_is_vertical(boxes[0])
    return False


def _mostly_downward(
    start: tuple[float, float], end: tuple[float, float]
) -> bool:
    dx = abs(end[0] - start[0])
    dy = abs(end[1] - start[1])
    return dy > dx


def _strip_is_vertical(box: BBox) -> bool:
    width = box[2] - box[0]
    height = box[3] - box[1]
    if width <= 0:
        return height > 0
    # Near-square single glyphs stay horizontal.
    return height > width * _VERTICAL_ASPECT


def _segment(box: BBox, vertical: bool) -> SegmentMeasure:
    x0, y0, x1, y1 = box
    if vertical:
        return SegmentMeasure(head=y0, tail=y1, top=y0, bottom=y1, length=y1 - y0)
    return SegmentMeasure(head=x0, tail=x1, top=y0, bottom=y1, length=x1 - x0)


def _start_edge(box: BBox, vertical: bool) -> float:
    return box[1] if vertical else box[0]


def _end_edge(box: BBox, vertical: bool) -> float:
    return box[3] if vertical else box[2]


def _center(box: BBox) -> tuple[float, float]:
    return (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0
