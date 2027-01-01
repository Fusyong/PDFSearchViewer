"""Hit-tile fill width and zoom scaling."""

from __future__ import annotations

from pdfsearchviewer.models import CameraSettings, LayoutMode, ViewMode
from pdfsearchviewer.tile_layout import (
    DEFAULT_TILE_H,
    DEFAULT_TILE_W,
    camera_for_display,
    display_tile_size,
    fill_columns,
    filled_tile_width,
)


def test_default_columns_are_two():
    assert CameraSettings().columns == 2


def test_filled_tile_width_shares_the_viewport():
    width = filled_tile_width(800, 2)
    assert width >= 300
    assert width * 2 < 800


def test_fit_width_fill_columns_follow_layout():
    row = CameraSettings(view_mode=ViewMode.FIT_WIDTH, columns=3, layout=LayoutMode.ROW)
    col = CameraSettings(
        view_mode=ViewMode.FIT_WIDTH, columns=3, layout=LayoutMode.COLUMN
    )
    assert fill_columns(row) == 3
    assert fill_columns(col) == 2
    assert fill_columns(CameraSettings(view_mode=ViewMode.BOOK, columns=5)) == 2


def test_fit_modes_grow_with_zoom_local_does_not():
    local = CameraSettings(zoom=2.0, tile_w=220, tile_h=60)
    fit = CameraSettings(view_mode=ViewMode.FIT_WIDTH, zoom=2.0)
    height = CameraSettings(view_mode=ViewMode.FIT_HEIGHT, zoom=2.0)
    assert display_tile_size(local) == (220, 60)
    assert display_tile_size(fit, viewport_w=800)[1] == DEFAULT_TILE_H * 2
    assert display_tile_size(height) == (DEFAULT_TILE_W * 2, DEFAULT_TILE_H * 2)
    resolved = camera_for_display(fit, viewport_w=800)
    assert resolved.tile_w == display_tile_size(fit, viewport_w=800)[0]
