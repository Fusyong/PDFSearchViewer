from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, Signal, QRect, QSize
from PySide6.QtGui import QKeyEvent, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..models import CameraSettings, Hit, LayoutMode, ViewMode
from ..page_numbers import spread_left_page, to_display_page
from ..tile_layout import (
    GRID_MARGIN,
    GRID_SPACING,
    TILE_CHROME,
    display_tile_size,
    fills_width,
)
from .hit_tile import HitTile


def tile_outer_size(tile_w: int, tile_h: int) -> QSize:
    return QSize(tile_w + TILE_CHROME, tile_h + TILE_CHROME)


class _EmptyPageSlot(QFrame):
    """Placeholder for a facing-page cell with no hit."""

    def __init__(self, display_page: int | None, tile_w: int, tile_h: int, parent=None):
        super().__init__(parent)
        self.setFixedSize(tile_outer_size(tile_w, tile_h))
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setStyleSheet(
            "_EmptyPageSlot { background: #f3f3f3; border: 1px dashed #bbb; }"
        )
        layout = QVBoxLayout(self)
        lab = QLabel()
        lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lab.setStyleSheet("color: #999; font-size: 12px;")
        if display_page is None or display_page < 1:
            lab.setText("（空）")
        else:
            lab.setText(f"p{display_page}\n（无命中）")
        layout.addWidget(lab)


# Plain arrows, including the keypad. Shift/Ctrl/Alt keep their usual meaning.
_ARROW_STEP: dict[Qt.Key, tuple[int, int]] = {
    Qt.Key.Key_Left: (0, -1),
    Qt.Key.Key_Right: (0, 1),
    Qt.Key.Key_Up: (-1, 0),
    Qt.Key.Key_Down: (1, 0),
}


def arrow_step(key: Qt.Key, modifiers: Qt.KeyboardModifier) -> tuple[int, int] | None:
    """Row/column delta for an unmodified arrow key, else None."""
    step = _ARROW_STEP.get(key)
    if step is None:
        return None
    extra = modifiers & ~Qt.KeyboardModifier.KeypadModifier
    if extra != Qt.KeyboardModifier.NoModifier:
        return None
    return step


def next_hit_in_direction(
    cells: dict[tuple[int, int], int],
    current: tuple[int, int] | None,
    d_row: int,
    d_col: int,
) -> int | None:
    """Hit id reached by walking the grid, skipping empty cells.

    Returns None at the edge (no wrap). With no current cell, Down/Right
    enter at the top-left hit and Up/Left enter at the bottom-right hit.
    """
    if not cells or (d_row == 0 and d_col == 0):
        return None
    if current is None or current not in cells:
        origin = max(cells) if d_row < 0 or d_col < 0 else min(cells)
        return cells[origin]
    row, col = current
    rows = [r for r, _c in cells]
    cols = [c for _r, c in cells]
    min_r, max_r = min(rows), max(rows)
    min_c, max_c = min(cols), max(cols)
    r = row + d_row
    c = col + d_col
    while min_r <= r <= max_r and min_c <= c <= max_c:
        hit_id = cells.get((r, c))
        if hit_id is not None:
            return hit_id
        r += d_row
        c += d_col
    return None


class HitGrid(QScrollArea):
    """Scrollable grid of hit tiles with lazy image filling.

    A plain click selects one tile. Ctrl+click adds a tile or removes it
    from the current group. Arrow keys move to the neighboring hit and
    leave only that hit selected. Empty cells are skipped, and movement
    stops at the edge of the grid.

    Checking or clearing the mark on any tile in the group, including the
    note typed for a new mark, is applied to every tile in the group.
    """

    hit_selected = Signal(int)
    hit_activated = Signal(int)  # double-click → browse page
    mark_changed = Signal(int, object)
    viewport_needs_render = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self._container = QWidget()
        self._grid = QGridLayout(self._container)
        self._grid.setContentsMargins(GRID_MARGIN, GRID_MARGIN, GRID_MARGIN, GRID_MARGIN)
        self._grid.setSpacing(GRID_SPACING)
        self.setWidget(self._container)

        self._hits: list[Hit] = []
        self._tiles: dict[int, HitTile] = {}
        self._empties: list[_EmptyPageSlot] = []
        self._cells: dict[tuple[int, int], int] = {}
        self._cell_of: dict[int, tuple[int, int]] = {}
        self._filter_ids: set[int] | None = None
        self._camera = CameraSettings()
        self._display_size = display_tile_size(self._camera)
        self._page_offset = 0
        self._selected: int | None = None
        self._selected_ids: set[int] = set()
        self._key_filter_installed = False
        self._syncing_fill = False
        self._placeholder = QLabel("暂无命中")
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._grid.addWidget(self._placeholder, 0, 0)

        self.verticalScrollBar().valueChanged.connect(lambda _: self.request_visible_render())
        self.horizontalScrollBar().valueChanged.connect(lambda _: self.request_visible_render())
        self._install_key_filter()

    def viewport_width(self) -> int:
        return max(0, self.viewport().width())

    def display_size(self) -> tuple[int, int]:
        return display_tile_size(self._camera, self.viewport_width())

    def set_camera(self, camera: CameraSettings) -> None:
        self._camera = camera
        self._display_size = self.display_size()
        self._apply_tile_sizes()

    def set_page_offset(self, offset: int) -> None:
        rebuild = offset != self._page_offset and self._camera.view_mode == ViewMode.BOOK
        self._page_offset = offset
        for tile in self._tiles.values():
            tile.set_page_offset(offset)
        if rebuild:
            self._rebuild()

    def set_hits(self, hits: list[Hit], filter_ids: set[int] | None = None) -> None:
        self._hits = hits
        self._filter_ids = filter_ids
        self._rebuild()

    def set_filter(self, filter_ids: set[int] | None) -> None:
        self._filter_ids = filter_ids
        self._rebuild()

    @property
    def filter_ids(self) -> set[int] | None:
        return self._filter_ids

    def visible_hits(self) -> list[Hit]:
        """Hits to show, in match order (``hit_id``)."""
        if self._filter_ids is None:
            hits = list(self._hits)
        else:
            hits = [h for h in self._hits if h.hit_id in self._filter_ids]
        hits.sort(key=lambda h: h.hit_id)
        return hits

    @property
    def selected_hit_id(self) -> int | None:
        return self._selected

    def select_hit(self, hit_id: int, *, focus: bool = True) -> None:
        """Select one visible hit and scroll it into view."""
        visible = {hit.hit_id for hit in self.visible_hits()}
        if hit_id not in visible:
            return
        self._select(hit_id, take_focus=focus)

    def get_hit(self, hit_id: int) -> Hit | None:
        for h in self._hits:
            if h.hit_id == hit_id:
                return h
        return None

    def update_hit_mark(self, hit_id: int, mark: str | None) -> None:
        for h in self._hits:
            if h.hit_id == hit_id:
                h.mark = mark
                break
        tile = self._tiles.get(hit_id)
        if tile:
            h = self.get_hit(hit_id)
            if h:
                tile.update_hit(h, self._page_offset)

    def _clear_grid(self) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            w = item.widget()
            if w:
                w.setParent(None)
                w.deleteLater()
        self._tiles.clear()
        self._empties.clear()

    def _make_tile(self, hit: Hit) -> HitTile:
        tile = HitTile(hit, page_offset=self._page_offset)
        tile.setFixedSize(tile_outer_size(*self._display_size))
        tile.clicked.connect(self._on_tile_clicked)
        tile.double_clicked.connect(self.hit_activated.emit)
        tile.mark_changed.connect(self._on_tile_mark)
        if hit.hit_id in self._selected_ids:
            tile.set_selected(True)
        self._tiles[hit.hit_id] = tile
        return tile

    def _empty_slot(self, display_page: int | None) -> _EmptyPageSlot:
        slot = _EmptyPageSlot(display_page, *self._display_size)
        self._empties.append(slot)
        return slot

    def _apply_tile_sizes(self) -> None:
        outer = tile_outer_size(*self._display_size)
        for tile in self._tiles.values():
            tile.setFixedSize(outer)
        for slot in self._empties:
            slot.setFixedSize(outer)

    def _sync_fill_size(self) -> None:
        if self._syncing_fill or not fills_width(self._camera):
            return
        size = self.display_size()
        if size == self._display_size:
            return
        self._syncing_fill = True
        try:
            self._display_size = size
            self._apply_tile_sizes()
            self.force_rerender_all_visible()
        finally:
            self._syncing_fill = False

    def _rebuild_book(self, hits: list[Hit]) -> None:
        """Two columns: even display left, odd right. One hit per row, match order."""
        for row, hit in enumerate(hits):
            disp = to_display_page(hit.page, self._page_offset)
            left_page = spread_left_page(disp)
            right_page = left_page + 1
            if disp % 2 == 0:
                self._place(self._make_tile(hit), row, 0, hit.hit_id)
                self._place(self._empty_slot(right_page), row, 1)
            else:
                # page 0 means "no verso" (e.g. before page 1)
                slot_page = left_page if left_page >= 1 else None
                self._place(self._empty_slot(slot_page), row, 0)
                self._place(self._make_tile(hit), row, 1, hit.hit_id)

    def _rebuild_linear(self, hits: list[Hit]) -> None:
        lanes = max(1, self._camera.columns)
        for i, hit in enumerate(hits):
            tile = self._make_tile(hit)
            if self._camera.layout == LayoutMode.COLUMN:
                c, r = divmod(i, lanes)
            else:
                r, c = divmod(i, lanes)
            self._place(tile, r, c, hit.hit_id)

    def _place(self, widget: QWidget, row: int, col: int, hit_id: int | None = None) -> None:
        self._grid.addWidget(widget, row, col)
        if hit_id is not None:
            self._cells[(row, col)] = hit_id
            self._cell_of[hit_id] = (row, col)

    def _rebuild(self) -> None:
        self._clear_grid()
        self._cells.clear()
        self._cell_of.clear()
        self._grid.setRowStretch(0, 0)
        self._grid.setColumnStretch(0, 0)
        hits = self.visible_hits()
        self._retain_visible_selection(hits)
        if not hits:
            ph = QLabel("暂无命中")
            ph.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ph.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
            )
            self._grid.addWidget(ph, 0, 0)
            self._grid.setRowStretch(0, 1)
            self._grid.setColumnStretch(0, 1)
            return

        self._display_size = self.display_size()
        if self._camera.view_mode == ViewMode.BOOK:
            self._rebuild_book(hits)
        else:
            self._rebuild_linear(hits)

        self.request_visible_render()

    def _retain_visible_selection(self, hits: list[Hit]) -> None:
        alive = {h.hit_id for h in hits}
        self._selected_ids &= alive
        if self._selected not in self._selected_ids:
            self._selected = self._first_selected()

    def _first_selected(self) -> int | None:
        if not self._selected_ids:
            return None
        for hit in self.visible_hits():
            if hit.hit_id in self._selected_ids:
                return hit.hit_id
        return min(self._selected_ids)

    def _paint_selection(self) -> None:
        for hid, tile in self._tiles.items():
            tile.set_selected(hid in self._selected_ids)

    def _reveal(self, hit_id: int | None) -> None:
        if hit_id is None:
            return
        tile = self._tiles.get(hit_id)
        if tile is None:
            return
        self.ensureWidgetVisible(tile, 24, 24)
        if self._camera.view_mode == ViewMode.BOOK:
            self._reveal_book_fore_edge(hit_id, tile)

    def _reveal_book_fore_edge(self, hit_id: int, tile: HitTile) -> None:
        """Keep the current page's outer edge (切口) in the viewport."""
        hit = self.get_hit(hit_id)
        if hit is None:
            return
        disp = to_display_page(hit.page, self._page_offset)
        geo = tile.geometry()
        view_w = self.viewport().width()
        bar = self.horizontalScrollBar()
        if disp % 2 == 0:
            bar.setValue(max(bar.minimum(), geo.left() - GRID_MARGIN))
        else:
            bar.setValue(min(bar.maximum(), geo.right() - view_w + GRID_MARGIN))

    def _on_tile_clicked(self, hit_id: int, ctrl: bool = False) -> None:
        if ctrl:
            self._toggle_selected(hit_id)
        else:
            self._select(hit_id)

    def _select(self, hit_id: int, *, take_focus: bool = True) -> None:
        self._selected = hit_id
        self._selected_ids = {hit_id}
        self._paint_selection()
        self._reveal(hit_id)
        # Keep later arrow keys on this grid, including after a click on a tile.
        if take_focus:
            self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.hit_selected.emit(hit_id)

    def _toggle_selected(self, hit_id: int) -> None:
        emit_id: int | None = None
        if hit_id in self._selected_ids:
            self._selected_ids.discard(hit_id)
            if self._selected == hit_id:
                self._selected = self._first_selected()
                self._reveal(self._selected)
                emit_id = self._selected
        else:
            self._selected_ids.add(hit_id)
            self._selected = hit_id
            self._reveal(hit_id)
            emit_id = hit_id
        self._paint_selection()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        if emit_id is not None:
            self.hit_selected.emit(emit_id)

    def _on_tile_mark(self, hit_id: int, mark: str | None) -> None:
        for hid in self._mark_targets(hit_id):
            self.mark_changed.emit(hid, mark)

    def _mark_targets(self, hit_id: int) -> list[int]:
        """Tiles that receive the mark just set on ``hit_id``.

        A group shares the operation only when the tile used is one of
        the tiles Ctrl+click selected. The used tile comes first; the
        others follow match order.
        """
        if hit_id not in self._selected_ids or len(self._selected_ids) < 2:
            return [hit_id]
        rest = [
            hit.hit_id
            for hit in self.visible_hits()
            if hit.hit_id in self._selected_ids and hit.hit_id != hit_id
        ]
        return [hit_id, *rest]

    def _install_key_filter(self) -> None:
        if self._key_filter_installed:
            return
        app = QApplication.instance()
        if app is None:
            return
        app.installEventFilter(self)
        self._key_filter_installed = True

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._install_key_filter()
        self._sync_fill_size()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_fill_size()

    def _move_selection(self, d_row: int, d_col: int) -> None:
        # Book layout is one hit per row in match order; arrows follow that order
        # so Left/Right are not stranded on empty facing pages.
        if self._camera.view_mode == ViewMode.BOOK:
            if d_row == 0 and d_col == 0:
                return
            ids = [h.hit_id for h in self.visible_hits()]
            if not ids:
                return
            forward = d_row > 0 or d_col > 0
            if self._selected is None or self._selected not in ids:
                self._select(ids[0] if forward else ids[-1])
                return
            index = ids.index(self._selected)
            nxt_i = index + (1 if forward else -1)
            if 0 <= nxt_i < len(ids):
                self._select(ids[nxt_i])
            return
        current = self._cell_of.get(self._selected) if self._selected is not None else None
        nxt = next_hit_in_direction(self._cells, current, d_row, d_col)
        if nxt is None or nxt == self._selected:
            return
        self._select(nxt)

    def _handle_arrow(self, event: QKeyEvent) -> bool:
        step = arrow_step(event.key(), event.modifiers())
        if step is None:
            return False
        self._move_selection(*step)
        return True

    def eventFilter(self, watched, event) -> bool:
        # Seen before the focused widget. Needed so arrows still move the
        # selection while a child (the mark checkbox) has focus, and so the
        # scroll area does not scroll as well.
        if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            focus = QApplication.focusWidget()
            inside = focus is not None and (focus is self or self.isAncestorOf(focus))
            if inside and self._handle_arrow(event):
                return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self._handle_arrow(event):
            event.accept()
            return
        super().keyPressEvent(event)

    def update_tile_pixmap(self, hit_id: int, pixmap: QPixmap) -> None:
        tile = self._tiles.get(hit_id)
        if tile:
            tile.set_pixmap(pixmap)

    def visible_hit_ids_needing_images(self) -> list[int]:
        if not self._tiles:
            return []
        vp = self.viewport().rect()
        top_left = self._container.mapFrom(self.viewport(), vp.topLeft())
        bottom_right = self._container.mapFrom(self.viewport(), vp.bottomRight())
        view_rect = QRect(top_left, bottom_right).adjusted(0, -300, 0, 300)
        needed = []
        for hid, tile in self._tiles.items():
            if view_rect.intersects(tile.geometry()):
                pm = tile.image_label.pixmap()
                if pm is None or pm.isNull():
                    needed.append(hid)
        if not needed:
            for hid, tile in self._tiles.items():
                if view_rect.intersects(tile.geometry()):
                    needed.append(hid)
        return needed

    def request_visible_render(self) -> None:
        self.viewport_needs_render.emit(self.visible_hit_ids_needing_images())

    def force_rerender_all_visible(self) -> None:
        """Clear pixmaps and re-request (after camera change)."""
        for tile in self._tiles.values():
            tile.image_label.clear()
        self.request_visible_render()
