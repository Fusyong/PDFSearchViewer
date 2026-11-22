"""Hit-testing and drag math for a PDF-space filter rectangle."""

from __future__ import annotations

from enum import Enum

from .models import BBox

# Widget-pixel radius for grabbing a handle or edge.
HANDLE_HIT_PX = 8


class RegionHandle(str, Enum):
    MOVE = "move"
    N = "n"
    S = "s"
    E = "e"
    W = "w"
    NE = "ne"
    NW = "nw"
    SE = "se"
    SW = "sw"


def normalize_bbox(box: BBox) -> BBox:
    x0, y0, x1, y1 = box
    if x0 > x1:
        x0, x1 = x1, x0
    if y0 > y1:
        y0, y1 = y1, y0
    return (x0, y0, x1, y1)


def clamp_bbox(box: BBox, bounds: BBox) -> BBox:
    """Keep the rectangle inside page bounds; preserve width/height when possible."""
    x0, y0, x1, y1 = normalize_bbox(box)
    bx0, by0, bx1, by1 = bounds
    if bx1 <= bx0 or by1 <= by0:
        return (x0, y0, x1, y1)
    w = min(x1 - x0, bx1 - bx0)
    h = min(y1 - y0, by1 - by0)
    x0 = min(max(x0, bx0), bx1 - w)
    y0 = min(max(y0, by0), by1 - h)
    return (x0, y0, x0 + w, y0 + h)


def pdf_to_widget(
    box: BBox, *, zoom: float, origin: tuple[float, float]
) -> tuple[float, float, float, float]:
    """Return widget-local floats (x0, y0, x1, y1)."""
    ox, oy = origin
    x0, y0, x1, y1 = box
    return (
        (x0 - ox) * zoom,
        (y0 - oy) * zoom,
        (x1 - ox) * zoom,
        (y1 - oy) * zoom,
    )


def widget_to_pdf(
    x: float,
    y: float,
    *,
    zoom: float,
    origin: tuple[float, float],
    bounds: BBox | None = None,
) -> tuple[float, float]:
    ox, oy = origin
    px = ox + x / zoom
    py = oy + y / zoom
    if bounds is not None:
        bx0, by0, bx1, by1 = bounds
        if bx1 > bx0 and by1 > by0:
            px = min(max(px, bx0), bx1)
            py = min(max(py, by0), by1)
    return px, py


def hit_test_handle(
    box: BBox,
    wx: float,
    wy: float,
    *,
    zoom: float,
    origin: tuple[float, float],
    slop: float = HANDLE_HIT_PX,
) -> RegionHandle | None:
    """Which handle is under the widget point, or None if outside the box."""
    x0, y0, x1, y1 = pdf_to_widget(box, zoom=zoom, origin=origin)
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0

    near_l = abs(wx - x0) <= slop
    near_r = abs(wx - x1) <= slop
    near_t = abs(wy - y0) <= slop
    near_b = abs(wy - y1) <= slop
    in_x = (x0 - slop) <= wx <= (x1 + slop)
    in_y = (y0 - slop) <= wy <= (y1 + slop)

    if near_t and near_l:
        return RegionHandle.NW
    if near_t and near_r:
        return RegionHandle.NE
    if near_b and near_l:
        return RegionHandle.SW
    if near_b and near_r:
        return RegionHandle.SE
    if near_t and in_x:
        return RegionHandle.N
    if near_b and in_x:
        return RegionHandle.S
    if near_l and in_y:
        return RegionHandle.W
    if near_r and in_y:
        return RegionHandle.E
    if x0 <= wx <= x1 and y0 <= wy <= y1:
        return RegionHandle.MOVE
    return None


def apply_handle_drag(
    start: BBox,
    handle: RegionHandle,
    *,
    dx: float,
    dy: float,
    bounds: BBox | None = None,
) -> BBox:
    """Apply a PDF-space drag delta to ``start`` using ``handle``."""
    x0, y0, x1, y1 = normalize_bbox(start)
    if handle == RegionHandle.MOVE:
        out = (x0 + dx, y0 + dy, x1 + dx, y1 + dy)
        return clamp_bbox(out, bounds) if bounds is not None else normalize_bbox(out)
    if handle in (RegionHandle.W, RegionHandle.NW, RegionHandle.SW):
        x0 += dx
    if handle in (RegionHandle.E, RegionHandle.NE, RegionHandle.SE):
        x1 += dx
    if handle in (RegionHandle.N, RegionHandle.NE, RegionHandle.NW):
        y0 += dy
    if handle in (RegionHandle.S, RegionHandle.SE, RegionHandle.SW):
        y1 += dy
    # Degenerate: flip edges instead of collapsing past a minimum size.
    min_size = 1.0
    if x1 - x0 < min_size:
        if handle in (RegionHandle.W, RegionHandle.NW, RegionHandle.SW):
            x0 = x1 - min_size
        else:
            x1 = x0 + min_size
    if y1 - y0 < min_size:
        if handle in (RegionHandle.N, RegionHandle.NE, RegionHandle.NW):
            y0 = y1 - min_size
        else:
            y1 = y0 + min_size
    out = normalize_bbox((x0, y0, x1, y1))
    if bounds is None:
        return out
    bx0, by0, bx1, by1 = bounds
    x0, y0, x1, y1 = out
    x0 = min(max(x0, bx0), bx1)
    x1 = min(max(x1, bx0), bx1)
    y0 = min(max(y0, by0), by1)
    y1 = min(max(y1, by0), by1)
    if x1 - x0 < min_size:
        if handle in (RegionHandle.W, RegionHandle.NW, RegionHandle.SW):
            x0 = max(bx0, x1 - min_size)
        else:
            x1 = min(bx1, x0 + min_size)
    if y1 - y0 < min_size:
        if handle in (RegionHandle.N, RegionHandle.NE, RegionHandle.NW):
            y0 = max(by0, y1 - min_size)
        else:
            y1 = min(by1, y0 + min_size)
    return normalize_bbox((x0, y0, x1, y1))


def cursor_for_handle(handle: RegionHandle | None) -> str:
    """Qt cursor shape name for the handle under the pointer."""
    if handle is None:
        return "ArrowCursor"
    return {
        RegionHandle.MOVE: "SizeAllCursor",
        RegionHandle.N: "SizeVerCursor",
        RegionHandle.S: "SizeVerCursor",
        RegionHandle.E: "SizeHorCursor",
        RegionHandle.W: "SizeHorCursor",
        RegionHandle.NE: "SizeBDiagCursor",
        RegionHandle.SW: "SizeBDiagCursor",
        RegionHandle.NW: "SizeFDiagCursor",
        RegionHandle.SE: "SizeFDiagCursor",
    }[handle]
