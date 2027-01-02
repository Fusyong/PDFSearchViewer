"""Page browse view with SumatraPDF-like zoom and pick tools."""

from __future__ import annotations

from collections import OrderedDict
from enum import Enum

from PySide6.QtCore import Qt, Signal, QEvent, QPoint, QRect, QTimer
from PySide6.QtGui import (
    QColor,
    QImage,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QShortcut,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..models import BBox, CharInfo, DocumentIndex, Hit, strip_font_subset
from ..page_numbers import (
    book_spread,
    facing_spread,
    to_display_page,
    to_pdf_page,
)
from ..page_zoom import (
    ZOOM_PERCENTS,
    clamp_zoom,
    format_zoom_percent,
    next_zoom_step,
    parse_zoom_text,
    percent_to_zoom,
)
from ..region_edit import (
    RegionHandle,
    apply_handle_drag,
    cursor_for_handle,
    hit_test_handle,
    normalize_bbox,
    pdf_to_widget,
    widget_to_pdf,
)
from ..renderer import PdfRenderSession, image_logical_size, normalize_pixel_ratio
from .fields import hide_spin_buttons, run_on_return
from .toolbar_scroll import ToolbarScroll

_SPREAD_GAP_PX = 12
_WHEEL_IDLE_MS = 150
_RESIZE_IDLE_MS = 150
_RENDER_CACHE_MAX = 8


class ZoomMode(str, Enum):
    FIT_PAGE = "fit_page"
    ACTUAL = "actual"
    FIT_WIDTH = "fit_width"
    FIT_CONTENT = "fit_content"
    CUSTOM = "custom"


_ZOOM_MODE_LABELS = {
    ZoomMode.FIT_PAGE: "适合整页",
    ZoomMode.FIT_WIDTH: "适合页宽",
    ZoomMode.FIT_CONTENT: "适合内容",
    ZoomMode.ACTUAL: "实际大小",
}


class PageLayout(str, Enum):
    """How many pages the browse view shows at once."""

    BOOK = "book"  # even left, odd right; page 1 alone on the right
    FACING = "facing"  # pairs 1|2, 3|4, …
    SINGLE = "single"


class PickMode(str, Enum):
    NONE = "none"
    STYLE = "style"
    TEXT = "text"
    REGION = "region"


def _scale_image(image: QImage, factor: float) -> QImage:
    """Scale a raster by ``factor``, keeping the device pixel ratio."""
    if factor <= 0 or abs(factor - 1.0) < 1e-6:
        return image
    dpr = image.devicePixelRatio() or 1.0
    logical_w, logical_h = image_logical_size(image)
    target_w = max(1, int(round(logical_w * factor)))
    target_h = max(1, int(round(logical_h * factor)))
    scaled = image.scaled(
        max(1, int(round(target_w * dpr))),
        max(1, int(round(target_h * dpr))),
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    scaled.setDevicePixelRatio(dpr)
    return scaled


def char_at_point(
    chars: list[CharInfo], x: float, y: float, *, snap: bool = True
) -> CharInfo | None:
    """Smallest glyph containing (x, y), or the nearest glyph within one line."""
    best: CharInfo | None = None
    best_area = float("inf")
    nearest: CharInfo | None = None
    nearest_d = float("inf")
    for ch in chars:
        x0, y0, x1, y1 = ch.bbox
        if x0 <= x <= x1 and y0 <= y <= y1:
            area = (x1 - x0) * (y1 - y0)
            if area < best_area:
                best, best_area = ch, area
            continue
        if not snap or best is not None:
            continue
        cx = (x0 + x1) / 2.0
        cy = (y0 + y1) / 2.0
        d2 = (cx - x) ** 2 + (cy - y) ** 2
        reach = min(24.0, 1.5 * max(x1 - x0, y1 - y0, 8.0))
        if d2 <= reach * reach and d2 < nearest_d:
            nearest, nearest_d = ch, d2
    return best if best is not None else nearest


def selection_chars(
    chars: list[CharInfo], x0: float, y0: float, x1: float, y1: float
) -> list[CharInfo]:
    """Click (same point / same glyph) takes that style run; a drag takes the range.

    The range is in reading order (``char_index``), including both ends.
    """
    start = char_at_point(chars, x0, y0)
    if start is None:
        return []
    end = char_at_point(chars, x1, y1)
    if end is None or end.char_index == start.char_index:
        return [
            c
            for c in chars
            if c.block == start.block and c.line == start.line and c.span == start.span
        ]
    lo = min(start.char_index, end.char_index)
    hi = max(start.char_index, end.char_index)
    return [c for c in chars if lo <= c.char_index <= hi]


class _PageCanvas(QLabel):
    clicked_pdf = Signal(int, float, float)  # pdf_page, x, y
    # page, x0, y0, x1, y1, finished
    text_gesture = Signal(int, float, float, float, float, bool)
    # Finished create / resize / move (commit to filter).
    region_committed = Signal(object)
    # Live drag of an existing region (spins follow; filter waits for commit).
    region_adjusted = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.setMouseTracking(True)
        self.pick_mode = PickMode.NONE
        self.pdf_page: int | None = None
        self._zoom = 1.0
        self._origin = (0.0, 0.0)
        # PDF page bounds (x0, y0, x1, y1); used to clamp region picks
        self._page_bounds: BBox = (0.0, 0.0, 0.0, 0.0)
        self._filter_region: BBox | None = None
        self._drag_kind: str | None = None  # "create" | "edit"
        self._edit_handle: RegionHandle | None = None
        self._drag_start_pdf: tuple[float, float] | None = None
        self._drag_start_region: BBox | None = None
        self._a: QPoint | None = None
        self._b: QPoint | None = None
        self._highlights: list[BBox] = []
        self._text_selection: list[BBox] = []
        self._base: QImage | None = None
        self._raster_zoom = 1.0

    def clear_page(self) -> None:
        self.pdf_page = None
        self._base = None
        self._raster_zoom = 1.0
        self._highlights = []
        self._text_selection = []
        self.clear()
        self.adjustSize()

    def set_text_selection(self, boxes: list[BBox]) -> None:
        """Glyph boxes for the in-progress text pick. Empty clears the overlay."""
        if list(boxes) == self._text_selection:
            return
        self._text_selection = list(boxes)
        self._paint()

    def set_blank_placeholder(
        self,
        width: float,
        height: float,
        zoom: float = 1.0,
        pixel_ratio: float = 1.0,
    ) -> None:
        """Grey stand-in for an empty side of a book/facing spread.

        ``width`` and ``height`` are PDF points; ``zoom`` is the display scale.
        """
        self.pdf_page = None
        z = zoom if zoom > 0 else 1.0
        w, h = max(1, int(round(width * z))), max(1, int(round(height * z)))
        dpr = normalize_pixel_ratio(pixel_ratio)
        img = QImage(
            max(1, int(round(w * dpr))),
            max(1, int(round(h * dpr))),
            QImage.Format.Format_RGB888,
        )
        img.setDevicePixelRatio(dpr)
        img.fill(QColor(235, 235, 235))
        self.set_page_image(
            img,
            z,
            (0.0, 0.0),
            [],
            page_bounds=(0.0, 0.0, float(width), float(height)),
        )

    def set_filter_region(self, region: BBox | None) -> None:
        """Show or hide the persistent filter rectangle (PDF coordinates)."""
        new = None if region is None else normalize_bbox(region)
        if new == self._filter_region:
            return
        self._filter_region = new
        self._paint()

    def filter_region(self) -> BBox | None:
        return self._filter_region

    def set_page_image(
        self,
        image: QImage,
        zoom: float,
        origin: tuple[float, float] = (0.0, 0.0),
        highlights: list[BBox] | None = None,
        page_bounds: tuple[float, float, float, float] | None = None,
    ) -> None:
        self._base = image
        self._zoom = zoom
        self._raster_zoom = zoom if zoom > 0 else 1.0
        self._origin = origin
        self._highlights = highlights or []
        if page_bounds is not None:
            self._page_bounds = page_bounds
        elif image is not None and not image.isNull() and zoom > 0:
            logical_w, logical_h = image_logical_size(image)
            self._page_bounds = (0.0, 0.0, logical_w / zoom, logical_h / zoom)
        else:
            self._page_bounds = (0.0, 0.0, 0.0, 0.0)
        self._paint()

    def set_preview_zoom(self, zoom: float) -> None:
        """Stretch the last sharp raster to ``zoom`` without re-rendering."""
        if self._base is None or zoom <= 0:
            return
        self._zoom = zoom
        self._paint()

    def _paint(self) -> None:
        if self._base is None:
            self.clear()
            return
        img = self._base.copy()
        p = QPainter(img)
        ox, oy = self._origin
        z = self._raster_zoom if self._raster_zoom > 0 else self._zoom
        p.setPen(QPen(QColor(255, 80, 0, 220), 2))
        for bb in self._highlights:
            x0, y0 = (bb[0] - ox) * z, (bb[1] - oy) * z
            w, h = (bb[2] - bb[0]) * z, (bb[3] - bb[1]) * z
            p.fillRect(int(x0), int(y0), max(1, int(w)), max(1, int(h)), QColor(255, 200, 0, 70))
            p.drawRect(int(x0), int(y0), max(1, int(w)), max(1, int(h)))
        if self._text_selection:
            p.setPen(QPen(QColor(0, 130, 70), 1))
            for bb in self._text_selection:
                x0, y0 = (bb[0] - ox) * z, (bb[1] - oy) * z
                w, h = (bb[2] - bb[0]) * z, (bb[3] - bb[1]) * z
                p.fillRect(
                    int(x0), int(y0), max(1, int(w)), max(1, int(h)), QColor(0, 170, 90, 90)
                )
                p.drawRect(int(x0), int(y0), max(1, int(w)), max(1, int(h)))
        preview = self._preview_region()
        creating_small = (
            preview is None
            and self._drag_kind == "create"
            and self._a is not None
            and self._b is not None
        )
        if preview is not None:
            self._draw_filter_region(p, preview, zoom=z)
        p.end()
        display_z = self._zoom if self._zoom > 0 else z
        if abs(display_z - z) > 1e-6:
            img = _scale_image(img, display_z / z)
        if creating_small:
            painter = QPainter(img)
            r = QRect(self._a, self._b).normalized()
            painter.setPen(QPen(QColor(30, 100, 220), 1, Qt.PenStyle.DashLine))
            painter.fillRect(r, QColor(30, 100, 220, 40))
            painter.drawRect(r)
            painter.end()
        self.setPixmap(QPixmap.fromImage(img))
        self.adjustSize()

    def _preview_region(self) -> BBox | None:
        if self._drag_kind == "edit" and self._filter_region is not None:
            return self._filter_region
        if self._drag_kind == "create" and self._a and self._b:
            r = QRect(self._a, self._b).normalized()
            if r.width() >= 3 and r.height() >= 3:
                x0, y0 = self._to_pdf(r.topLeft())
                x1, y1 = self._to_pdf(r.bottomRight())
                return normalize_bbox((x0, y0, x1, y1))
            return None
        return self._filter_region

    def _draw_filter_region(
        self, p: QPainter, box: BBox, zoom: float | None = None
    ) -> None:
        x0, y0, x1, y1 = pdf_to_widget(
            box, zoom=self._zoom if zoom is None else zoom, origin=self._origin
        )
        rx0, ry0 = int(min(x0, x1)), int(min(y0, y1))
        rw, rh = max(1, int(abs(x1 - x0))), max(1, int(abs(y1 - y0)))
        p.setPen(QPen(QColor(30, 100, 220), 2))
        p.fillRect(rx0, ry0, rw, rh, QColor(30, 100, 220, 45))
        p.drawRect(rx0, ry0, rw, rh)
        handle = 6
        half = handle // 2
        points = [
            (rx0, ry0),
            (rx0 + rw // 2, ry0),
            (rx0 + rw, ry0),
            (rx0, ry0 + rh // 2),
            (rx0 + rw, ry0 + rh // 2),
            (rx0, ry0 + rh),
            (rx0 + rw // 2, ry0 + rh),
            (rx0 + rw, ry0 + rh),
        ]
        p.setBrush(QColor(255, 255, 255))
        p.setPen(QPen(QColor(30, 100, 220), 1))
        for hx, hy in points:
            p.drawRect(hx - half, hy - half, handle, handle)

    def _to_pdf(self, pos: QPoint) -> tuple[float, float]:
        """Map widget pos to PDF pts; clamp to page bounds (outside becomes edge)."""
        return widget_to_pdf(
            float(pos.x()),
            float(pos.y()),
            zoom=self._zoom,
            origin=self._origin,
            bounds=self._page_bounds,
        )

    def begin_region_create(self, pos: QPoint) -> None:
        """Start drawing a new region (框选坐标 mode)."""
        self._cancel_drag(release=True)
        self._drag_kind = "create"
        self._a = self._b = pos
        self._paint()
        self.grabMouse()

    def _begin_region_edit(self, pos: QPoint, handle: RegionHandle) -> None:
        if self._filter_region is None:
            return
        self._cancel_drag(release=False)
        self._drag_kind = "edit"
        self._edit_handle = handle
        self._drag_start_pdf = self._to_pdf(pos)
        self._drag_start_region = self._filter_region
        self._paint()
        self.grabMouse()

    def _cancel_drag(self, *, release: bool) -> None:
        if release and QWidget.mouseGrabber() is self:
            self.releaseMouse()
        self._drag_kind = None
        self._edit_handle = None
        self._drag_start_pdf = None
        self._drag_start_region = None
        self._a = self._b = None

    def _finish_create(self, end: QPoint) -> None:
        if QWidget.mouseGrabber() is self:
            self.releaseMouse()
        a = self._a
        self._cancel_drag(release=False)
        if a is None:
            self._paint()
            return
        r = QRect(a, end).normalized()
        if r.width() >= 3 and r.height() >= 3:
            x0, y0 = self._to_pdf(r.topLeft())
            x1, y1 = self._to_pdf(r.bottomRight())
            box = normalize_bbox((x0, y0, x1, y1))
            self._filter_region = box
            self.region_committed.emit(box)
        self._paint()

    def _finish_edit(self) -> None:
        if QWidget.mouseGrabber() is self:
            self.releaseMouse()
        box = self._filter_region
        self._cancel_drag(release=False)
        if box is not None:
            self.region_committed.emit(box)
        self._paint()

    def _hover_handle(self, pos: QPoint) -> RegionHandle | None:
        if self._filter_region is None or self.pick_mode in (PickMode.STYLE, PickMode.TEXT):
            return None
        return hit_test_handle(
            self._filter_region,
            float(pos.x()),
            float(pos.y()),
            zoom=self._zoom,
            origin=self._origin,
        )

    def _update_cursor(self, pos: QPoint) -> None:
        if self._drag_kind == "edit" and self._edit_handle is not None:
            name = cursor_for_handle(self._edit_handle)
        elif self._drag_kind == "text" or self.pick_mode == PickMode.TEXT:
            name = "IBeamCursor"
        elif self._drag_kind == "create":
            name = "CrossCursor"
        elif self.pick_mode == PickMode.REGION:
            handle = self._hover_handle(pos)
            name = cursor_for_handle(handle) if handle else "CrossCursor"
        else:
            handle = self._hover_handle(pos)
            name = cursor_for_handle(handle)
        self.setCursor(getattr(Qt.CursorShape, name))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        pt = event.position().toPoint()
        if self.pick_mode == PickMode.STYLE:
            if self.pdf_page is not None:
                self.clicked_pdf.emit(self.pdf_page, *self._to_pdf(pt))
            return super().mousePressEvent(event)
        if self.pick_mode == PickMode.TEXT:
            if self.pdf_page is not None:
                self._cancel_drag(release=True)
                self._drag_kind = "text"
                self._a = self._b = pt
                x, y = self._to_pdf(pt)
                self.text_gesture.emit(self.pdf_page, x, y, x, y, False)
                self.grabMouse()
            return
        handle = self._hover_handle(pt)
        if handle is not None and self._filter_region is not None:
            self._begin_region_edit(pt, handle)
            return
        if self.pick_mode == PickMode.REGION:
            self.begin_region_create(pt)
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pt = event.position().toPoint()
        if self._drag_kind == "text" and self._a is not None and self.pdf_page is not None:
            self._b = pt
            x0, y0 = self._to_pdf(self._a)
            x1, y1 = self._to_pdf(pt)
            self.text_gesture.emit(self.pdf_page, x0, y0, x1, y1, False)
            self._update_cursor(pt)
            return
        if self._drag_kind == "create":
            self._b = pt
            preview = self._preview_region()
            if preview is not None:
                self.region_adjusted.emit(preview)
            self._paint()
        elif (
            self._drag_kind == "edit"
            and self._edit_handle is not None
            and self._drag_start_pdf is not None
            and self._drag_start_region is not None
        ):
            cur = self._to_pdf(pt)
            dx = cur[0] - self._drag_start_pdf[0]
            dy = cur[1] - self._drag_start_pdf[1]
            box = apply_handle_drag(
                self._drag_start_region,
                self._edit_handle,
                dx=dx,
                dy=dy,
                bounds=self._page_bounds,
            )
            self._filter_region = box
            self.region_adjusted.emit(box)
            self._paint()
        else:
            self._update_cursor(pt)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if self._drag_kind == "text":
                anchor = self._a
                end = event.position().toPoint()
                page = self.pdf_page
                if QWidget.mouseGrabber() is self:
                    self.releaseMouse()
                self._cancel_drag(release=False)
                if page is not None and anchor is not None:
                    x0, y0 = self._to_pdf(anchor)
                    x1, y1 = self._to_pdf(end)
                    self.text_gesture.emit(page, x0, y0, x1, y1, True)
                return
            if self._drag_kind == "create":
                self._finish_create(event.position().toPoint())
            elif self._drag_kind == "edit":
                self._finish_edit()
        super().mouseReleaseEvent(event)


class PageView(QWidget):
    style_picked = Signal(str, float, int)
    text_picked = Signal(str)
    # Committed / live region: (bbox, side "left"|"right"|"both", layout value)
    region_picked = Signal(object, str, str)
    region_adjusted = Signal(object, str, str)
    page_changed = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._session: PdfRenderSession | None = None
        self._index: DocumentIndex | None = None
        self._hits: list[Hit] = []
        self._page = 0
        self._offset = 0
        self._zoom_mode = ZoomMode.FIT_PAGE
        self._custom_zoom = 1.25
        self._layout = PageLayout.BOOK
        self._continuous = True
        self._focus: BBox | None = None
        self._focus_page: int | None = None
        self._focus_boxes: list[BBox] = []
        self._chars_by_page: dict[int, list[CharInfo]] = {}
        self._zoom_previewing = False
        self._wheel_anchor: tuple | None = None
        self._wheel_delta = 0
        self._render_cache: OrderedDict[tuple, QImage] = OrderedDict()
        self._wheel_timer = QTimer(self)
        self._wheel_timer.setSingleShot(True)
        self._wheel_timer.timeout.connect(self._finish_wheel_zoom)
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.timeout.connect(self._finish_resize_zoom)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(2)
        bar = QHBoxLayout()

        self.page_spin = QSpinBox()
        hide_spin_buttons(self.page_spin)
        self.page_spin.setRange(1, 1)
        self.page_spin.valueChanged.connect(self._on_page_spin)
        run_on_return(self.page_spin, lambda: self._on_page_spin(self.page_spin.value()))
        bar.addWidget(QLabel("页"))
        bar.addWidget(self.page_spin)

        self.layout_combo = QComboBox()
        for label, mode in (
            ("书籍", PageLayout.BOOK),
            ("对页", PageLayout.FACING),
            ("单页", PageLayout.SINGLE),
        ):
            self.layout_combo.addItem(label, mode.value)
        self.layout_combo.setCurrentIndex(0)
        self.layout_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToContents
        )
        self.layout_combo.setToolTip(
            "书籍：左双码、右单码（第 1 页单独在右）；对页：1|2、3|4…；单页：一次一页。"
        )
        self.layout_combo.currentIndexChanged.connect(self._on_layout_combo)
        bar.addWidget(QLabel("布局"))
        bar.addWidget(self.layout_combo)

        self.zoom_combo = QComboBox()
        self.zoom_combo.setEditable(True)
        self.zoom_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        for mode in (
            ZoomMode.FIT_PAGE,
            ZoomMode.FIT_WIDTH,
            ZoomMode.FIT_CONTENT,
            ZoomMode.ACTUAL,
        ):
            self.zoom_combo.addItem(_ZOOM_MODE_LABELS[mode], mode.value)
        for percent in ZOOM_PERCENTS:
            zoom = percent_to_zoom(percent)
            self.zoom_combo.addItem(format_zoom_percent(zoom), zoom)
        self.zoom_combo.setCurrentIndex(0)
        self.zoom_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToContents
        )
        self.zoom_combo.setToolTip(
            "选择适合模式或缩放刻度，也可输入百分比后按 Enter。Ctrl+Y 聚焦此框。"
        )
        self.zoom_combo.currentIndexChanged.connect(self._on_zoom_combo)
        run_on_return(self.zoom_combo, self._apply_zoom_edit)
        bar.addWidget(QLabel("缩放"))
        bar.addWidget(self.zoom_combo)

        self.btn_style = QToolButton()
        self.btn_style.setText("拾取属性")
        self.btn_style.setCheckable(True)
        self.btn_style.setToolTip(
            "单击页面上的文字，把该字的字体、字号、字色写入左侧匹配范围，并重新搜索。"
        )
        self.btn_style.toggled.connect(lambda on: self._toggle_pick(PickMode.STYLE, on))
        bar.addWidget(self.btn_style)

        self.btn_text = QToolButton()
        self.btn_text.setText("拾取文本")
        self.btn_text.setCheckable(True)
        self.btn_text.setToolTip(
            "单击拾取光标下同一段样式相同的文字；拖动则从起点字到终点字，"
            "按阅读顺序拾取。结果写入搜索框，并关闭正则、按字面文本搜索。"
        )
        self.btn_text.toggled.connect(lambda on: self._toggle_pick(PickMode.TEXT, on))
        bar.addWidget(self.btn_text)

        self.btn_region = QToolButton()
        self.btn_region.setText("框选坐标")
        self.btn_region.setCheckable(True)
        self.btn_region.setToolTip(
            "拖出矩形作为匹配范围里的坐标。单页：对全部页有效；书籍/对页：只写入本侧，"
            "对侧需另行框选。完成后可拖动手柄调整，并与左侧「坐标范围」联动。"
            "松开后重新搜索。"
        )
        self.btn_region.toggled.connect(lambda on: self._toggle_pick(PickMode.REGION, on))
        bar.addWidget(self.btn_region)

        self.status = QLabel("")
        bar.addWidget(self.status, stretch=1)

        self._toolbar_scroll = ToolbarScroll(bar)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(False)
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)

        self._spread_host = QWidget()
        spread_l = QHBoxLayout(self._spread_host)
        spread_l.setContentsMargins(0, 0, 0, 0)
        spread_l.setSpacing(_SPREAD_GAP_PX)
        spread_l.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)

        self.canvas_left = _PageCanvas()
        self.canvas_right = _PageCanvas()
        # Alias kept for callers that sync the primary canvas (region overlay, etc.).
        self.canvas = self.canvas_right
        self.canvas_left.clicked_pdf.connect(self._on_click)
        self.canvas_right.clicked_pdf.connect(self._on_click)
        self.canvas_left.text_gesture.connect(self._on_text_gesture)
        self.canvas_right.text_gesture.connect(self._on_text_gesture)
        self.canvas_left.region_committed.connect(
            lambda r: self._on_region_committed(r, "left")
        )
        self.canvas_right.region_committed.connect(
            lambda r: self._on_region_committed(r, "right")
        )
        self.canvas_left.region_adjusted.connect(
            lambda r: self._on_region_adjusted(r, "left")
        )
        self.canvas_right.region_adjusted.connect(
            lambda r: self._on_region_adjusted(r, "right")
        )
        spread_l.addWidget(self.canvas_left)
        spread_l.addWidget(self.canvas_right)
        self.scroll.setWidget(self._spread_host)
        self.scroll.viewport().installEventFilter(self)

        self._empty_hint = QLabel(
            "尚未打开 PDF\n\n"
            "使用菜单「文件 → 打开 PDF…」可一次加入多个文件。\n"
            "左侧文件列表可继续添加、拖动排序，并在文件之间插入空白页。"
        )
        self._empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_hint.setWordWrap(True)
        self._empty_hint.setStyleSheet("color: #666666; font-size: 15px;")

        self._stack = QStackedWidget()
        self._stack.addWidget(self._empty_hint)
        self._stack.addWidget(self.scroll)
        self._stack.setCurrentWidget(self._empty_hint)

        root.addWidget(self._toolbar_scroll)
        root.addWidget(self._stack, stretch=1)
        self._set_chrome_enabled(False)
        self._install_shortcuts()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def _canvases(self) -> tuple[_PageCanvas, ...]:
        if self._layout == PageLayout.SINGLE:
            return (self.canvas_right,)
        return (self.canvas_left, self.canvas_right)

    def set_filter_region(self, region: BBox | None) -> None:
        """Backward-compat: paint the same region on every visible canvas."""
        self.set_filter_regions(region, region)

    def set_filter_regions(
        self,
        left: BBox | None,
        right: BBox | None,
        *,
        global_region: bool = False,
    ) -> None:
        """Sync overlays: global uses one box on all pages; otherwise per side."""
        if global_region:
            box = left or right
            self.canvas_left.set_filter_region(box)
            self.canvas_right.set_filter_region(box)
            return
        self.canvas_left.set_filter_region(left)
        self.canvas_right.set_filter_region(right)

    def _pick_side(self, canvas_side: str) -> str:
        if self._layout == PageLayout.SINGLE:
            return "both"
        return canvas_side

    def eventFilter(self, watched, event):  # noqa: N802
        """Ctrl+wheel zooms; region create can start on empty viewport margins."""
        if watched is self.scroll.viewport():
            if (
                event.type() == QEvent.Type.Wheel
                and event.modifiers() & Qt.KeyboardModifier.ControlModifier
            ):
                self._on_ctrl_wheel(event)
                return True
        if watched is self.scroll.viewport() and self.canvas_right.pick_mode == PickMode.REGION:
            if (
                event.type() == QEvent.Type.MouseButtonPress
                and event.button() == Qt.MouseButton.LeftButton
            ):
                vp_pt = event.position().toPoint()
                target = self._canvas_at_viewport(vp_pt) or self.canvas_right
                local = target.mapFrom(self.scroll.viewport(), vp_pt)
                handle = target._hover_handle(local)
                if handle is not None and target.filter_region() is not None:
                    target._begin_region_edit(local, handle)
                else:
                    target.begin_region_create(local)
                return True
        return super().eventFilter(watched, event)

    def _canvas_at_viewport(self, vp_pt: QPoint) -> _PageCanvas | None:
        for c in self._canvases():
            if not c.isVisible():
                continue
            local = c.mapFrom(self.scroll.viewport(), vp_pt)
            if c.rect().contains(local):
                return c
        return None

    def _install_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+0"), self, lambda: self._set_zoom(ZoomMode.FIT_PAGE))
        QShortcut(QKeySequence("Ctrl+1"), self, lambda: self._set_zoom(ZoomMode.ACTUAL, 1.0))
        QShortcut(QKeySequence("Ctrl+2"), self, lambda: self._set_zoom(ZoomMode.FIT_WIDTH))
        QShortcut(QKeySequence("Ctrl+3"), self, lambda: self._set_zoom(ZoomMode.FIT_CONTENT))
        QShortcut(QKeySequence("Ctrl+Y"), self, self._focus_zoom_edit)
        QShortcut(QKeySequence("+"), self, self._shortcut_zoom_in)
        QShortcut(QKeySequence("-"), self, self._shortcut_zoom_out)
        QShortcut(QKeySequence("Ctrl+="), self, self._zoom_in)
        QShortcut(QKeySequence("Ctrl++"), self, self._zoom_in)
        QShortcut(QKeySequence("Ctrl+Shift+="), self, self._zoom_in)
        QShortcut(QKeySequence("Ctrl+-"), self, self._zoom_out)
        QShortcut(QKeySequence("z"), self, self._shortcut_cycle_zoom)
        QShortcut(QKeySequence("c"), self, self._shortcut_toggle_continuous)
        QShortcut(QKeySequence("Ctrl+6"), self, lambda: self._set_layout(PageLayout.SINGLE))
        QShortcut(QKeySequence("Ctrl+7"), self, lambda: self._set_layout(PageLayout.FACING))
        QShortcut(QKeySequence("Ctrl+8"), self, lambda: self._set_layout(PageLayout.BOOK))
        QShortcut(QKeySequence(Qt.Key.Key_PageDown), self, self._page_down)
        QShortcut(QKeySequence(Qt.Key.Key_PageUp), self, self._page_up)

    def set_session(
        self, session: PdfRenderSession | None, index: DocumentIndex | None = None
    ) -> None:
        self._session = session
        self._index = index
        grouped: dict[int, list[CharInfo]] = {}
        if index is not None:
            for ch in index.chars:
                grouped.setdefault(ch.page, []).append(ch)
        self._chars_by_page = grouped
        self._render_cache.clear()
        self._cancel_pending_zoom()
        if session:
            self._stack.setCurrentWidget(self.scroll)
            self._set_chrome_enabled(True)
            self._sync_range()
            self.goto_page(0)
        else:
            self._stack.setCurrentWidget(self._empty_hint)
            self._set_chrome_enabled(False)
            self.canvas_left.clear_page()
            self.canvas_right.clear_page()
            self.status.setText("")

    def _set_chrome_enabled(self, on: bool) -> None:
        for w in (
            self.page_spin,
            self.layout_combo,
            self.zoom_combo,
            self.btn_style,
            self.btn_text,
            self.btn_region,
        ):
            w.setEnabled(on)

    def set_page_offset(self, offset: int) -> None:
        self._cancel_pending_zoom()
        self._offset = offset
        self._sync_range()
        self.page_spin.blockSignals(True)
        self.page_spin.setValue(to_display_page(self._page, offset))
        self.page_spin.blockSignals(False)
        self._render()

    def set_hits(self, hits: list[Hit]) -> None:
        self._cancel_pending_zoom()
        self._hits = hits
        self._render()

    def goto_page(
        self,
        pdf_page: int,
        focus_bbox: BBox | None = None,
        highlight_boxes: list[BBox] | None = None,
    ) -> None:
        if not self._session:
            return
        pdf_page = max(0, min(self._session.page_count - 1, pdf_page))
        self._cancel_pending_zoom()
        self._page = pdf_page
        self._focus = focus_bbox
        self._focus_page = pdf_page if focus_bbox is not None else None
        if highlight_boxes:
            self._focus_boxes = list(highlight_boxes)
        elif focus_bbox is not None:
            self._focus_boxes = [focus_bbox]
        else:
            self._focus_boxes = []
        self.page_spin.blockSignals(True)
        self.page_spin.setValue(to_display_page(pdf_page, self._offset))
        self.page_spin.blockSignals(False)
        self._render()
        self.page_changed.emit(pdf_page)
        if focus_bbox:
            self._scroll_to(pdf_page, focus_bbox)

    def goto_hit(self, hit: Hit) -> None:
        self.goto_page(
            hit.page,
            focus_bbox=hit.bbox,
            highlight_boxes=hit.boxes_for_highlight(),
        )

    def _sync_range(self) -> None:
        if not self._session:
            self.page_spin.setRange(1, 1)
            return
        lo = to_display_page(0, self._offset)
        hi = to_display_page(self._session.page_count - 1, self._offset)
        self.page_spin.setRange(min(lo, hi), max(lo, hi))

    def _on_page_spin(self, display: int) -> None:
        self.goto_page(to_pdf_page(display, self._offset))

    def _on_layout_combo(self, *_args) -> None:
        self._cancel_pending_zoom()
        self._layout = PageLayout(self.layout_combo.currentData())
        self.canvas_left.setVisible(self._layout != PageLayout.SINGLE)
        self._render()

    def _set_layout(self, layout: PageLayout) -> None:
        self._cancel_pending_zoom()
        self._layout = layout
        idx = self.layout_combo.findData(layout.value)
        if idx >= 0:
            self.layout_combo.blockSignals(True)
            self.layout_combo.setCurrentIndex(idx)
            self.layout_combo.blockSignals(False)
        self.canvas_left.setVisible(layout != PageLayout.SINGLE)
        self._render()

    def _on_zoom_combo(self, *_args) -> None:
        data = self.zoom_combo.currentData()
        if isinstance(data, str):
            self._set_zoom(ZoomMode(data))
            return
        if isinstance(data, (int, float)):
            self._set_zoom(ZoomMode.CUSTOM, float(data))

    def _apply_zoom_edit(self) -> None:
        text = self.zoom_combo.currentText().strip()
        for mode, label in _ZOOM_MODE_LABELS.items():
            if text == label:
                self._set_zoom(mode)
                return
        parsed = parse_zoom_text(text)
        if parsed is None:
            self._sync_zoom_combo()
            return
        self._set_zoom(ZoomMode.CUSTOM, parsed)

    def _set_zoom(self, mode: ZoomMode, custom: float | None = None) -> None:
        anchor = self._capture_anchor(None)
        if custom is not None:
            self._custom_zoom = clamp_zoom(custom)
        self._zoom_mode = mode
        self._commit_zoom_render(anchor)

    def _zoom_in(self) -> None:
        self._step_zoom(zoom_in=True, preview=False, viewport_pos=None)

    def _zoom_out(self) -> None:
        self._step_zoom(zoom_in=False, preview=False, viewport_pos=None)

    def _shortcut_zoom_in(self) -> None:
        if not self._editing_text():
            self._zoom_in()

    def _shortcut_zoom_out(self) -> None:
        if not self._editing_text():
            self._zoom_out()

    def _shortcut_cycle_zoom(self) -> None:
        if not self._editing_text():
            self._cycle_zoom()

    def _shortcut_toggle_continuous(self) -> None:
        if not self._editing_text():
            self._toggle_continuous()

    def _editing_text(self) -> bool:
        widget = QApplication.focusWidget()
        if widget is None:
            return False
        if isinstance(widget, QLineEdit):
            return True
        return isinstance(widget, QSpinBox)

    def _focus_zoom_edit(self) -> None:
        if not self.zoom_combo.isEnabled():
            return
        self.zoom_combo.setFocus(Qt.FocusReason.ShortcutFocusReason)
        edit = self.zoom_combo.lineEdit()
        if edit is not None:
            edit.selectAll()

    def _cycle_zoom(self) -> None:
        order = [ZoomMode.FIT_PAGE, ZoomMode.FIT_WIDTH, ZoomMode.FIT_CONTENT]
        try:
            nxt = order[(order.index(self._zoom_mode) + 1) % len(order)]
        except ValueError:
            nxt = ZoomMode.FIT_WIDTH
        self._set_zoom(nxt)

    def _fit_zoom(self, mode: ZoomMode) -> float:
        previous = self._zoom_mode
        self._zoom_mode = mode
        try:
            return self._effective_zoom()
        finally:
            self._zoom_mode = previous

    def _apply_zoom_step(self, *, zoom_in: bool) -> None:
        kind, zoom = next_zoom_step(
            self._effective_zoom(),
            zoom_in=zoom_in,
            fit_page_zoom=self._fit_zoom(ZoomMode.FIT_PAGE),
            fit_width_zoom=self._fit_zoom(ZoomMode.FIT_WIDTH),
        )
        if kind == "fit_page":
            self._zoom_mode = ZoomMode.FIT_PAGE
        elif kind == "fit_width":
            self._zoom_mode = ZoomMode.FIT_WIDTH
        else:
            self._custom_zoom = zoom
            self._zoom_mode = ZoomMode.CUSTOM

    def _step_zoom(
        self,
        *,
        zoom_in: bool,
        preview: bool,
        viewport_pos: QPoint | None,
    ) -> None:
        if not self._session:
            return
        if preview:
            if self._wheel_anchor is None:
                self._wheel_anchor = self._capture_anchor(viewport_pos)
            self._apply_zoom_step(zoom_in=zoom_in)
            self._show_zoom_preview()
            self._wheel_timer.start(_WHEEL_IDLE_MS)
            return
        anchor = self._capture_anchor(viewport_pos)
        self._cancel_pending_zoom()
        self._apply_zoom_step(zoom_in=zoom_in)
        self._commit_zoom_render(anchor)

    def _show_zoom_preview(self) -> None:
        self._zoom_previewing = True
        z = self._effective_zoom()
        for canvas in (self.canvas_left, self.canvas_right):
            canvas.set_preview_zoom(z)
        self._spread_host.adjustSize()
        if self._wheel_anchor is not None:
            self._restore_anchor(self._wheel_anchor)
        self._sync_zoom_combo()
        self._update_status()

    def _commit_zoom_render(self, anchor: tuple | None) -> None:
        self._cancel_pending_zoom()
        self._render()
        if anchor is not None:
            self._restore_anchor(anchor)
        self._sync_zoom_combo()

    def _cancel_pending_zoom(self) -> None:
        self._wheel_timer.stop()
        self._resize_timer.stop()
        self._zoom_previewing = False
        self._wheel_anchor = None
        self._wheel_delta = 0

    def _finish_wheel_zoom(self) -> None:
        anchor = self._wheel_anchor
        self._zoom_previewing = False
        self._wheel_anchor = None
        self._wheel_delta = 0
        self._render()
        if anchor is not None:
            self._restore_anchor(anchor)
        self._sync_zoom_combo()

    def _finish_resize_zoom(self) -> None:
        self._zoom_previewing = False
        if self._session and self._zoom_mode in (
            ZoomMode.FIT_WIDTH,
            ZoomMode.FIT_PAGE,
            ZoomMode.FIT_CONTENT,
        ):
            self._render()
            self._sync_zoom_combo()

    def _sync_zoom_combo(self) -> None:
        self.zoom_combo.blockSignals(True)
        if self._zoom_mode == ZoomMode.CUSTOM:
            text = format_zoom_percent(self._custom_zoom)
            idx = self._percent_index(self._custom_zoom)
            if idx >= 0:
                self.zoom_combo.setCurrentIndex(idx)
            self.zoom_combo.setEditText(text)
        else:
            idx = self.zoom_combo.findData(self._zoom_mode.value)
            if idx >= 0:
                self.zoom_combo.setCurrentIndex(idx)
            self.zoom_combo.setEditText(
                _ZOOM_MODE_LABELS.get(self._zoom_mode, self._zoom_mode.value)
            )
        self.zoom_combo.blockSignals(False)

    def _percent_index(self, zoom: float) -> int:
        for i in range(self.zoom_combo.count()):
            data = self.zoom_combo.itemData(i)
            if isinstance(data, float) and abs(data - zoom) < 1e-6:
                return i
        return -1

    def _capture_anchor(self, viewport_pos: QPoint | None) -> tuple:
        if viewport_pos is None:
            viewport_pos = self.scroll.viewport().rect().center()
        canvas = self._canvas_at_viewport(viewport_pos)
        if canvas is not None and canvas.pdf_page is not None:
            local = canvas.mapFrom(self.scroll.viewport(), viewport_pos)
            pdf_x, pdf_y = canvas._to_pdf(local)
            return ("page", canvas.pdf_page, pdf_x, pdf_y, QPoint(viewport_pos))
        host = self._spread_host.mapFrom(self.scroll.viewport(), viewport_pos)
        zoom = max(self._effective_zoom(), 1e-6)
        return ("host", host.x(), host.y(), zoom, QPoint(viewport_pos))

    def _restore_anchor(self, anchor: tuple) -> None:
        kind = anchor[0]
        viewport_pos = anchor[-1]
        if kind == "page":
            _kind, page, pdf_x, pdf_y, viewport_pos = anchor
            canvas = self.canvas_right
            if self.canvas_left.pdf_page == page:
                canvas = self.canvas_left
            elif self.canvas_right.pdf_page == page:
                canvas = self.canvas_right
            cx = canvas.x() + pdf_x * canvas._zoom
            cy = canvas.y() + pdf_y * canvas._zoom
        else:
            _kind, host_x, host_y, old_zoom, viewport_pos = anchor
            scale = self._effective_zoom() / max(old_zoom, 1e-6)
            cx = host_x * scale
            cy = host_y * scale
        current = self.scroll.viewport().mapFrom(
            self._spread_host, QPoint(int(round(cx)), int(round(cy)))
        )
        hbar = self.scroll.horizontalScrollBar()
        vbar = self.scroll.verticalScrollBar()
        hbar.setValue(hbar.value() + current.x() - viewport_pos.x())
        vbar.setValue(vbar.value() + current.y() - viewport_pos.y())

    def _on_ctrl_wheel(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta == 0:
            delta = event.pixelDelta().y()
        if delta == 0:
            event.accept()
            return
        self._wheel_delta += delta
        pos = self.scroll.viewport().mapFromGlobal(event.globalPosition().toPoint())
        stepped = False
        while self._wheel_delta >= 120:
            self._wheel_delta -= 120
            self._step_zoom(zoom_in=True, preview=True, viewport_pos=pos)
            stepped = True
        while self._wheel_delta <= -120:
            self._wheel_delta += 120
            self._step_zoom(zoom_in=False, preview=True, viewport_pos=pos)
            stepped = True
        if not stepped and self._zoom_previewing:
            self._wheel_timer.start(_WHEEL_IDLE_MS)
        event.accept()

    def _toggle_continuous(self) -> None:
        self._continuous = not self._continuous
        self._update_status()

    def _page_step(self) -> int:
        return 1 if self._layout == PageLayout.SINGLE else 2

    def _page_down(self) -> None:
        self.goto_page(self._page + self._page_step())

    def _page_up(self) -> None:
        self.goto_page(self._page - self._page_step())

    def _viewport_size(self) -> tuple[int, int]:
        s = self.scroll.viewport().size()
        return max(100, s.width() - 16), max(100, s.height() - 16)

    def _content_bbox(self, page: int) -> BBox | None:
        if self._index:
            chars = [c for c in self._index.chars if c.page == page]
            if chars:
                return (
                    min(c.bbox[0] for c in chars),
                    min(c.bbox[1] for c in chars),
                    max(c.bbox[2] for c in chars),
                    max(c.bbox[3] for c in chars),
                )
        if self._session:
            r = self._session.page_rect(page)
            return (r.x0, r.y0, r.x1, r.y1)
        return None

    def _display_to_pdf(self, display: int | None) -> int | None:
        if display is None or not self._session:
            return None
        pdf = to_pdf_page(display, self._offset)
        if 0 <= pdf < self._session.page_count:
            return pdf
        return None

    def _spread_display(self) -> tuple[int | None, int | None]:
        d = to_display_page(self._page, self._offset)
        if self._layout == PageLayout.SINGLE:
            return (None, d)
        if self._layout == PageLayout.BOOK:
            return book_spread(d)
        return facing_spread(d)

    def _spread_pdf_pages(self) -> tuple[int | None, int | None]:
        left_d, right_d = self._spread_display()
        if self._layout == PageLayout.SINGLE:
            return (None, self._page)
        return self._display_to_pdf(left_d), self._display_to_pdf(right_d)

    def _spread_size_pts(self) -> tuple[float, float]:
        """Combined width × max height in PDF points for the visible spread."""
        if not self._session:
            return 1.0, 1.0
        left_pdf, right_pdf = self._spread_pdf_pages()
        pages = [p for p in (left_pdf, right_pdf) if p is not None]
        if not pages:
            return 1.0, 1.0
        widths = [self._session.page_rect(p).width for p in pages]
        heights = [self._session.page_rect(p).height for p in pages]
        max_h = max(heights)
        # Book cover (empty left): reserve a full page width so layout matches 左双右单.
        if self._layout == PageLayout.BOOK and left_pdf is None and right_pdf is not None:
            return 2.0 * widths[0], max_h
        if self._layout == PageLayout.FACING and (left_pdf is None or right_pdf is None):
            # One side missing (out of range): still size like a pair when possible.
            w = widths[0]
            return 2.0 * w, max_h
        if self._layout == PageLayout.SINGLE:
            return widths[0], heights[0]
        return sum(widths), max_h

    def _effective_zoom(self) -> float:
        if not self._session:
            return 1.0
        m = self._zoom_mode
        if m == ZoomMode.ACTUAL:
            return 1.0
        if m == ZoomMode.CUSTOM:
            return clamp_zoom(self._custom_zoom)
        vw, vh = self._viewport_size()
        gap = 0.0 if self._layout == PageLayout.SINGLE else float(_SPREAD_GAP_PX)
        total_w, total_h = self._spread_size_pts()
        if m == ZoomMode.FIT_WIDTH:
            return max(0.01, (vw - gap) / max(1.0, total_w))
        if m == ZoomMode.FIT_PAGE:
            return min(
                max(0.01, (vw - gap) / max(1.0, total_w)),
                max(0.01, vh / max(1.0, total_h)),
            )
        # FIT_CONTENT: use content boxes of visible pages
        left_pdf, right_pdf = self._spread_pdf_pages()
        boxes = []
        for p in (left_pdf, right_pdf):
            if p is not None:
                cb = self._content_bbox(p)
                if cb:
                    boxes.append(cb)
        if not boxes:
            return min(
                max(0.01, (vw - gap) / max(1.0, total_w)),
                max(0.01, vh / max(1.0, total_h)),
            )
        cw = sum(b[2] - b[0] for b in boxes)
        if self._layout == PageLayout.BOOK and left_pdf is None and len(boxes) == 1:
            cw = 2.0 * (boxes[0][2] - boxes[0][0])
        ch = max(b[3] - b[1] for b in boxes)
        return min(
            max(0.01, (vw - gap) / max(1.0, cw)),
            max(0.01, vh / max(1.0, ch)),
        )

    def _highlights_for(self, pdf_page: int) -> list[BBox]:
        boxes: list[BBox] = []
        for hit in self._hits:
            if hit.page == pdf_page:
                boxes.extend(hit.boxes_for_highlight())
        if self._focus_page == pdf_page:
            boxes.extend(self._focus_boxes)
        return boxes

    def _cache_key(self, pdf_page: int, zoom: float, dpr: float) -> tuple:
        return (pdf_page, round(zoom, 4), round(dpr, 3))

    def _cached_page_image(
        self, pdf_page: int, zoom: float, dpr: float
    ) -> QImage | None:
        key = self._cache_key(pdf_page, zoom, dpr)
        image = self._render_cache.get(key)
        if image is None:
            return None
        self._render_cache.move_to_end(key)
        return image

    def _store_page_image(
        self, pdf_page: int, zoom: float, dpr: float, image: QImage
    ) -> None:
        key = self._cache_key(pdf_page, zoom, dpr)
        self._render_cache[key] = image
        self._render_cache.move_to_end(key)
        while len(self._render_cache) > _RENDER_CACHE_MAX:
            self._render_cache.popitem(last=False)

    def _fill_canvas(self, canvas: _PageCanvas, pdf_page: int | None, z: float) -> None:
        dpr = normalize_pixel_ratio(self.devicePixelRatioF())
        if not self._session or pdf_page is None:
            # Size blank from the sibling page when possible.
            sibling = self._page
            if self._session and 0 <= sibling < self._session.page_count:
                r = self._session.page_rect(sibling)
                canvas.set_blank_placeholder(
                    r.width, r.height, z, pixel_ratio=dpr
                )
            else:
                canvas.clear_page()
            return
        img = self._cached_page_image(pdf_page, z, dpr)
        if img is None:
            img = self._session.render_page(pdf_page, z, pixel_ratio=dpr)
            self._store_page_image(pdf_page, z, dpr, img)
        rect = self._session.page_rect(pdf_page)
        canvas.pdf_page = pdf_page
        canvas.set_page_image(
            img,
            z,
            (0.0, 0.0),
            self._highlights_for(pdf_page),
            page_bounds=(float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)),
        )

    def _render(self) -> None:
        if not self._session:
            return
        self._zoom_previewing = False
        single = self._layout == PageLayout.SINGLE
        self.canvas_left.setVisible(not single)
        z = self._effective_zoom()
        left_pdf, right_pdf = self._spread_pdf_pages()
        if single:
            self.canvas_left.clear_page()
            self._fill_canvas(self.canvas_right, right_pdf, z)
        else:
            # Book with empty left: still show grey placeholder.
            if self._layout == PageLayout.BOOK and left_pdf is None:
                self._fill_canvas(self.canvas_left, None, z)
            else:
                self._fill_canvas(self.canvas_left, left_pdf, z)
            self._fill_canvas(self.canvas_right, right_pdf, z)
        self._spread_host.adjustSize()
        self._sync_zoom_combo()
        self._update_status()

    def _scroll_to(self, pdf_page: int, bbox: BBox) -> None:
        z = self._effective_zoom()
        target = self.canvas_right
        if self.canvas_left.pdf_page == pdf_page:
            target = self.canvas_left
        elif self.canvas_right.pdf_page == pdf_page:
            target = self.canvas_right
        cx = target.x() + (bbox[0] + bbox[2]) / 2 * z
        cy = target.y() + (bbox[1] + bbox[3]) / 2 * z
        vp = self.scroll.viewport().rect()
        self.scroll.ensureVisible(int(cx), int(cy), vp.width() // 3, vp.height() // 3)

    def _layout_label(self) -> str:
        return {"book": "书籍", "facing": "对页", "single": "单页"}.get(
            self._layout.value, self._layout.value
        )

    def _update_status(self) -> None:
        if not self._session:
            self.status.setText("")
            return
        d = to_display_page(self._page, self._offset)
        left_d, right_d = self._spread_display()
        if self._layout == PageLayout.SINGLE:
            spread = f"图书页 {d}"
        else:
            def _fmt(p: int | None) -> str:
                return "—" if p is None else str(p)

            spread = f"对开 {_fmt(left_d)}|{_fmt(right_d)}"
        cont = "连续" if self._continuous else "分页"
        source = self._session.page_label(self._page)
        source_bit = f" · {source}" if source else ""
        self.status.setText(
            f"{self._layout_label()} · {cont} · {spread}"
            f"（PDF {self._page + 1}/{self._session.page_count}{source_bit}）"
            f" · {self._zoom_mode.value} · {self._effective_zoom() * 100:.0f}%"
        )

    def _set_pick_mode(self, mode: PickMode) -> None:
        for c in (self.canvas_left, self.canvas_right):
            c.pick_mode = mode
        if mode != PickMode.TEXT:
            self._clear_text_selection()

    def _pick_buttons(self) -> dict[PickMode, QToolButton]:
        return {
            PickMode.STYLE: self.btn_style,
            PickMode.TEXT: self.btn_text,
            PickMode.REGION: self.btn_region,
        }

    def _toggle_pick(self, mode: PickMode, on: bool) -> None:
        buttons = self._pick_buttons()
        if on:
            for other_mode, other in buttons.items():
                if other_mode == mode:
                    continue
                other.blockSignals(True)
                other.setChecked(False)
                other.blockSignals(False)
            self._set_pick_mode(mode)
        elif not any(button.isChecked() for button in buttons.values()):
            self._set_pick_mode(PickMode.NONE)

    def _clear_text_selection(self) -> None:
        self.canvas_left.set_text_selection([])
        self.canvas_right.set_text_selection([])

    def _show_text_selection(self, page: int, boxes: list[BBox]) -> None:
        for canvas in (self.canvas_left, self.canvas_right):
            if canvas.pdf_page == page:
                canvas.set_text_selection(boxes)
            elif canvas._text_selection:
                canvas.set_text_selection([])

    def _on_text_gesture(
        self,
        page: int,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        finished: bool,
    ) -> None:
        if self.canvas_right.pick_mode != PickMode.TEXT:
            self._clear_text_selection()
            return
        chars = selection_chars(self._chars_by_page.get(page, []), x0, y0, x1, y1)
        if not finished:
            self._show_text_selection(page, [c.bbox for c in chars])
            return
        self._clear_text_selection()
        text = "".join(c.text for c in chars)
        if not text.strip():
            return
        self.text_picked.emit(text)
        self.btn_text.blockSignals(True)
        self.btn_text.setChecked(False)
        self.btn_text.blockSignals(False)
        self._set_pick_mode(PickMode.NONE)

    def _char_at(self, pdf_page: int, x: float, y: float) -> CharInfo | None:
        if not self._index:
            return None
        best: CharInfo | None = None
        best_a = float("inf")
        for ch in self._index.chars:
            if ch.page != pdf_page:
                continue
            x0, y0, x1, y1 = ch.bbox
            if x0 <= x <= x1 and y0 <= y <= y1:
                a = (x1 - x0) * (y1 - y0)
                if a < best_a:
                    best_a, best = a, ch
        return best

    def _on_click(self, pdf_page: int, x: float, y: float) -> None:
        if self.canvas_right.pick_mode != PickMode.STYLE:
            return
        ch = self._char_at(pdf_page, x, y)
        if not ch:
            return
        self.style_picked.emit(strip_font_subset(ch.font), ch.size, ch.color)
        self.btn_style.setChecked(False)
        self._set_pick_mode(PickMode.NONE)

    def _on_region_adjusted(self, region: object, canvas_side: str) -> None:
        self.region_adjusted.emit(region, self._pick_side(canvas_side), self._layout.value)

    def _on_region_committed(self, region: object, canvas_side: str) -> None:
        side = self._pick_side(canvas_side)
        self.region_picked.emit(region, side, self._layout.value)
        # Leave the rectangle on the page; editing works without 框选坐标.
        self.btn_region.blockSignals(True)
        self.btn_region.setChecked(False)
        self.btn_region.blockSignals(False)
        self._set_pick_mode(PickMode.NONE)
        if isinstance(region, tuple) and len(region) == 4:
            box = region  # type: ignore[assignment]
            if side == "both":
                self.set_filter_regions(box, box, global_region=True)
            elif side == "left":
                self.canvas_left.set_filter_region(box)
            else:
                self.canvas_right.set_filter_region(box)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self._on_ctrl_wheel(event)
            return
        super().wheelEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if not self._session:
            return
        if self._zoom_mode not in (
            ZoomMode.FIT_WIDTH,
            ZoomMode.FIT_PAGE,
            ZoomMode.FIT_CONTENT,
        ):
            return
        if not self.isVisible():
            return
        self._show_zoom_preview()
        self._resize_timer.start(_RESIZE_IDLE_MS)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # A hidden tab can keep the placeholder viewport; fit again once shown.
        if self._session and self._zoom_mode in (
            ZoomMode.FIT_WIDTH,
            ZoomMode.FIT_PAGE,
            ZoomMode.FIT_CONTENT,
        ):
            self._cancel_pending_zoom()
            self._render()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.DevicePixelRatioChange:
            self._render_cache.clear()
            self._cancel_pending_zoom()
            self._render()
