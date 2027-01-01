"""Hit-tile size for the aggregation grid.

Local keeps the user tile size. Fit-width and book fill the grid width.
Fit-height uses the default strip width. Fit modes then scale that base
size by zoom so the same page strip stays in the tile, only larger.
"""

from __future__ import annotations

from dataclasses import replace

from .models import CameraSettings, LayoutMode, ViewMode

TILE_CHROME = 20
GRID_SPACING = 8
GRID_MARGIN = 4
DEFAULT_TILE_W = 220
DEFAULT_TILE_H = 60
DEFAULT_COLUMNS = 2
MIN_TILE = 40
FALLBACK_MARGIN = 12.0


def user_zoom(camera: CameraSettings) -> float:
    return camera.zoom if camera.zoom > 0 else 1.0


def fills_width(camera: CameraSettings) -> bool:
    return camera.view_mode in (ViewMode.BOOK, ViewMode.FIT_WIDTH)


def fill_columns(camera: CameraSettings) -> int:
    """How many tile widths share the grid viewport."""
    if camera.view_mode == ViewMode.BOOK:
        return 2
    if camera.view_mode != ViewMode.FIT_WIDTH:
        return max(1, camera.columns)
    if camera.layout == LayoutMode.COLUMN:
        return 2
    return max(1, camera.columns)


def filled_tile_width(viewport_w: int, columns: int) -> int:
    """Screenshot width so ``columns`` tiles fill ``viewport_w``."""
    columns = max(1, columns)
    inner = viewport_w - 2 * GRID_MARGIN
    gaps = GRID_SPACING * (columns - 1)
    chrome = TILE_CHROME * columns
    raw = (inner - gaps - chrome) // columns
    return max(MIN_TILE, raw)


def base_tile_size(
    camera: CameraSettings, viewport_w: int | None = None
) -> tuple[int, int]:
    """Tile size at zoom 1."""
    if camera.view_mode == ViewMode.LOCAL:
        return camera.tile_w, camera.tile_h
    if fills_width(camera):
        if viewport_w is not None and viewport_w > 0:
            width = filled_tile_width(viewport_w, fill_columns(camera))
        else:
            width = camera.tile_w if camera.tile_w > 0 else DEFAULT_TILE_W
        return width, DEFAULT_TILE_H
    return DEFAULT_TILE_W, DEFAULT_TILE_H


def display_tile_size(
    camera: CameraSettings, viewport_w: int | None = None
) -> tuple[int, int]:
    """On-screen screenshot size. Fit modes grow with zoom; local does not."""
    base_w, base_h = base_tile_size(camera, viewport_w)
    if camera.view_mode == ViewMode.LOCAL:
        return base_w, base_h
    zoom = user_zoom(camera)
    return max(1, int(round(base_w * zoom))), max(1, int(round(base_h * zoom)))


def camera_for_display(
    camera: CameraSettings, viewport_w: int | None = None
) -> CameraSettings:
    """Copy of ``camera`` whose tile size is the resolved display size."""
    width, height = display_tile_size(camera, viewport_w)
    return replace(camera, tile_w=width, tile_h=height)
