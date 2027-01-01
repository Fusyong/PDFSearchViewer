from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Sequence

import pymupdf
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen

from .binder import LogicalPage
from .models import AlignMode, BBox, CameraSettings, Hit, ViewMode
from .tile_layout import FALLBACK_MARGIN, camera_for_display, user_zoom

_MIN_ZOOM = 0.01


def normalize_pixel_ratio(pixel_ratio: float) -> float:
    """Device pixel ratio used for rasterization. Invalid values fall back to 1."""
    try:
        ratio = float(pixel_ratio)
    except (TypeError, ValueError):
        return 1.0
    return ratio if ratio > 0 else 1.0


def image_logical_size(image: QImage) -> tuple[int, int]:
    """Width and height in device-independent pixels."""
    ratio = image.devicePixelRatio() or 1.0
    return (
        max(1, int(round(image.width() / ratio))),
        max(1, int(round(image.height() / ratio))),
    )


def _physical_px(logical: float, pixel_ratio: float) -> int:
    return max(1, int(round(logical * pixel_ratio)))


def _qimage_from_pixmap(pix: pymupdf.Pixmap, pixel_ratio: float) -> QImage:
    fmt = QImage.Format.Format_RGB888
    img = QImage(pix.samples, pix.width, pix.height, pix.stride, fmt).copy()
    img.setDevicePixelRatio(pixel_ratio)
    return img


def _effective_zoom(page_rect: pymupdf.Rect, camera: CameraSettings) -> float:
    """Scale used to paint a hit tile.

    ``camera`` must already carry the display tile size. Local keeps the
    camera zoom (1 = PDF point size). Fit-width and book treat the display
    tile width as the page width. Fit-height treats the display tile height
    as the page height.
    """
    if camera.view_mode in (ViewMode.BOOK, ViewMode.FIT_WIDTH):
        fit = camera.tile_w / max(page_rect.width, 1.0)
        return max(fit, _MIN_ZOOM)
    if camera.view_mode == ViewMode.FIT_HEIGHT:
        fit = camera.tile_h / max(page_rect.height, 1.0)
        return max(fit, _MIN_ZOOM)
    return max(user_zoom(camera), _MIN_ZOOM)


def _view_size_pts(
    page_rect: pymupdf.Rect,
    camera: CameraSettings,
) -> tuple[float, float]:
    zoom = _effective_zoom(page_rect, camera)
    # BOOK uses the same clip geometry as FIT_WIDTH (full page width strip)
    if camera.view_mode in (ViewMode.BOOK, ViewMode.FIT_WIDTH):
        return page_rect.width, camera.tile_h / zoom
    if camera.view_mode == ViewMode.FIT_HEIGHT:
        return camera.tile_w / zoom, page_rect.height
    return camera.tile_w / zoom, camera.tile_h / zoom


def _clip_rect(
    hit_bbox: BBox,
    page_rect: pymupdf.Rect,
    camera: CameraSettings,
) -> pymupdf.Rect:
    hx0, hy0, hx1, hy1 = hit_bbox
    hit_cx = (hx0 + hx1) / 2
    hit_cy = (hy0 + hy1) / 2
    vw, vh = _view_size_pts(page_rect, camera)
    mode = camera.view_mode
    align = camera.align

    if mode in (ViewMode.BOOK, ViewMode.FIT_WIDTH):
        clip_x0 = page_rect.x0
        if align == AlignMode.TOP:
            clip_y0 = hy0
        else:
            # LEFT / CENTER: vertically center on hit
            clip_y0 = hit_cy - vh / 2
    elif mode == ViewMode.FIT_HEIGHT:
        clip_y0 = page_rect.y0
        if align == AlignMode.LEFT:
            clip_x0 = hx0
        else:
            # TOP / CENTER: horizontally center on hit
            clip_x0 = hit_cx - vw / 2
    else:
        # LOCAL
        cx = hit_cx + camera.pan_x
        cy = hit_cy + camera.pan_y
        if align == AlignMode.LEFT:
            clip_x0 = hx0 + camera.pan_x
            clip_y0 = cy - vh / 2
        elif align == AlignMode.TOP:
            clip_x0 = cx - vw / 2
            clip_y0 = hy0 + camera.pan_y
        else:
            clip_x0 = cx - vw / 2
            clip_y0 = cy - vh / 2

    clip = pymupdf.Rect(clip_x0, clip_y0, clip_x0 + vw, clip_y0 + vh)
    clip = clip & page_rect
    if clip.is_empty or clip.width < 1 or clip.height < 1:
        clip = pymupdf.Rect(
            max(page_rect.x0, hx0 - FALLBACK_MARGIN),
            max(page_rect.y0, hy0 - FALLBACK_MARGIN),
            min(page_rect.x1, hx1 + FALLBACK_MARGIN),
            min(page_rect.y1, hy1 + FALLBACK_MARGIN),
        )
    return clip


def _pad_offsets(
    img_w: int,
    img_h: int,
    tile_w: int,
    tile_h: int,
    align: AlignMode,
) -> tuple[int, int]:
    if align == AlignMode.LEFT:
        x = 0
        y = max(0, (tile_h - img_h) // 2)
    elif align == AlignMode.TOP:
        x = max(0, (tile_w - img_w) // 2)
        y = 0
    else:
        x = max(0, (tile_w - img_w) // 2)
        y = max(0, (tile_h - img_h) // 2)
    return x, y


def _tile_offsets(
    img_w: int,
    img_h: int,
    camera: CameraSettings,
    hit_bbox: BBox,
    clip: pymupdf.Rect,
    scale: float,
) -> tuple[int, int]:
    """Place the clip image in the tile. Sizes are logical pixels.

    Overflow keeps the hit in view.
    """
    x, y = _pad_offsets(
        img_w, img_h, camera.tile_w, camera.tile_h, camera.align
    )
    if img_w > camera.tile_w:
        hit_cx = ((hit_bbox[0] + hit_bbox[2]) / 2 - clip.x0) * scale
        x = int(round(camera.tile_w / 2 - hit_cx))
        x = min(0, max(camera.tile_w - img_w, x))
    if img_h > camera.tile_h:
        hit_cy = ((hit_bbox[1] + hit_bbox[3]) / 2 - clip.y0) * scale
        y = int(round(camera.tile_h / 2 - hit_cy))
        y = min(0, max(camera.tile_h - img_h, y))
    return x, y


def render_hit_image(
    doc: pymupdf.Document,
    hit: Hit,
    camera: CameraSettings,
    highlight: bool = True,
    pixel_ratio: float = 1.0,
    viewport_width: int | None = None,
) -> QImage:
    camera = camera_for_display(camera, viewport_width)
    page = doc[hit.page]
    page_rect = page.rect
    clip = _clip_rect(hit.bbox, page_rect, camera)
    scale = _effective_zoom(page_rect, camera)
    dpr = normalize_pixel_ratio(pixel_ratio)
    mat = pymupdf.Matrix(scale * dpr, scale * dpr)
    pix = page.get_pixmap(matrix=mat, clip=clip, alpha=False)
    img = _qimage_from_pixmap(pix, dpr)

    if highlight and not clip.is_empty:
        painter = QPainter(img)
        painter.setPen(QPen(QColor(255, 80, 0, 220), 2))
        for box in hit.boxes_for_highlight():
            hx0 = (box[0] - clip.x0) * scale
            hy0 = (box[1] - clip.y0) * scale
            hx1 = (box[2] - clip.x0) * scale
            hy1 = (box[3] - clip.y0) * scale
            painter.fillRect(
                int(hx0),
                int(hy0),
                max(1, int(hx1 - hx0)),
                max(1, int(hy1 - hy0)),
                QColor(255, 200, 0, 80),
            )
            painter.drawRect(
                int(hx0), int(hy0), max(1, int(hx1 - hx0)), max(1, int(hy1 - hy0))
            )
        painter.end()

    logical_w, logical_h = image_logical_size(img)
    if logical_w != camera.tile_w or logical_h != camera.tile_h:
        out = QImage(
            _physical_px(camera.tile_w, dpr),
            _physical_px(camera.tile_h, dpr),
            QImage.Format.Format_RGB888,
        )
        out.setDevicePixelRatio(dpr)
        out.fill(QColor(240, 240, 240))
        painter = QPainter(out)
        x, y = _tile_offsets(
            logical_w, logical_h, camera, hit.bbox, clip, scale
        )
        painter.drawImage(x, y, img)
        painter.end()
        return out
    return img


def render_blank_page(
    width: float, height: float, zoom: float, pixel_ratio: float = 1.0
) -> QImage:
    """White placeholder. A light border and label keep it distinct from a missing page."""
    dpr = normalize_pixel_ratio(pixel_ratio)
    w = max(1, int(round(width * zoom)))
    h = max(1, int(round(height * zoom)))
    image = QImage(_physical_px(w, dpr), _physical_px(h, dpr), QImage.Format.Format_RGB888)
    image.setDevicePixelRatio(dpr)
    image.fill(QColor(255, 255, 255))
    painter = QPainter(image)
    try:
        painter.setPen(QPen(QColor(190, 190, 190), 1))
        painter.drawRect(0, 0, w - 1, h - 1)
        painter.setPen(QColor(150, 150, 150))
        font = painter.font()
        font.setPixelSize(max(12, min(w, h) // 14))
        painter.setFont(font)
        painter.drawText(QRect(0, 0, w, h), Qt.AlignmentFlag.AlignCenter, "空白页")
    finally:
        painter.end()
    return image


def _source_names(pages: Sequence[LogicalPage]) -> dict[str, str]:
    """File name for each path. Same file names in different folders keep the parent."""
    paths = [page.path for page in pages if page.path]
    unique = list(dict.fromkeys(paths))
    names = [Path(path).name for path in unique]
    if len(names) != len(set(names)):
        return {path: f"{Path(path).parent.name}/{Path(path).name}" for path in unique}
    return {path: Path(path).name for path in unique}


class PdfRenderSession:
    """Keep the PDFs of the current file list open for repeated renders.

    ``pages`` is the logical page order (files and blank placeholders). Without
    it, ``path`` is a single PDF, as before.
    """

    def __init__(
        self,
        path: str | Path | None = None,
        *,
        pages: Sequence[LogicalPage] | None = None,
    ):
        self._docs: dict[str, pymupdf.Document] = {}
        if pages is None:
            if path is None:
                raise ValueError("需要 path 或 pages")
            self.path = str(path)
            doc = pymupdf.open(self.path)
            self._docs[self.path] = doc
            self.doc = doc
            self._pages = [
                LogicalPage(
                    width=float(doc[i].rect.width),
                    height=float(doc[i].rect.height),
                    path=self.path,
                    local_page=i,
                )
                for i in range(doc.page_count)
            ]
        else:
            self._pages = list(pages)
            self.path = next((page.path for page in self._pages if page.path), "")
            self.doc = self._document(self.path) if self.path else None
        names = _source_names(self._pages)
        paths = {page.path for page in self._pages if page.path}
        self._show_source = any(page.path is None for page in self._pages) or len(paths) > 1
        self._names = names

    def close(self) -> None:
        for doc in self._docs.values():
            doc.close()
        self._docs.clear()
        self.doc = None

    def _document(self, path: str) -> pymupdf.Document:
        doc = self._docs.get(path)
        if doc is None:
            doc = pymupdf.open(path)
            self._docs[path] = doc
        return doc

    def _slot(self, page_no: int) -> LogicalPage:
        return self._pages[page_no]

    def render(
        self,
        hit: Hit,
        camera: CameraSettings,
        highlight: bool = True,
        pixel_ratio: float = 1.0,
        viewport_width: int | None = None,
    ) -> QImage:
        slot = self._slot(hit.page)
        if slot.path is None:
            return render_blank_page(
                slot.width, slot.height, camera.zoom, pixel_ratio=pixel_ratio
            )
        local = replace(hit, page=slot.local_page)
        return render_hit_image(
            self._document(slot.path),
            local,
            camera,
            highlight=highlight,
            pixel_ratio=pixel_ratio,
            viewport_width=viewport_width,
        )

    def render_page(
        self,
        page_no: int,
        zoom: float,
        clip: pymupdf.Rect | None = None,
        pixel_ratio: float = 1.0,
    ) -> QImage:
        dpr = normalize_pixel_ratio(pixel_ratio)
        slot = self._slot(page_no)
        if slot.path is None:
            rect = pymupdf.Rect(0, 0, slot.width, slot.height)
            if clip is not None:
                rect = rect & clip
            if rect.is_empty:
                rect = pymupdf.Rect(0, 0, slot.width, slot.height)
            return render_blank_page(rect.width, rect.height, zoom, pixel_ratio=dpr)
        page = self._document(slot.path)[slot.local_page]
        mat = pymupdf.Matrix(zoom * dpr, zoom * dpr)
        pix = page.get_pixmap(matrix=mat, clip=clip, alpha=False)
        return _qimage_from_pixmap(pix, dpr)

    def page_rect(self, page_no: int) -> pymupdf.Rect:
        slot = self._slot(page_no)
        if slot.path is None:
            return pymupdf.Rect(0, 0, slot.width, slot.height)
        return self._document(slot.path)[slot.local_page].rect

    def page_label(self, page_no: int) -> str:
        """Short source note for a multi-file list or a blank page. Empty for one PDF."""
        if not self._show_source:
            return ""
        slot = self._slot(page_no)
        if slot.path is None:
            return "空白页"
        name = self._names.get(slot.path, Path(slot.path).name)
        return f"{name} · 第 {slot.local_page + 1} 页"

    @property
    def page_count(self) -> int:
        return len(self._pages)
