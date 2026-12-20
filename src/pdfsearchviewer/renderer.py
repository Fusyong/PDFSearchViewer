from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Sequence

import pymupdf
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen

from .binder import LogicalPage
from .models import AlignMode, BBox, CameraSettings, Hit, ViewMode


def _view_size_pts(
    page_rect: pymupdf.Rect,
    camera: CameraSettings,
) -> tuple[float, float]:
    # BOOK uses the same clip geometry as FIT_WIDTH (full page width strip)
    if camera.view_mode in (ViewMode.BOOK, ViewMode.FIT_WIDTH):
        return page_rect.width, camera.tile_h / camera.zoom
    if camera.view_mode == ViewMode.FIT_HEIGHT:
        return camera.tile_w / camera.zoom, page_rect.height
    return camera.tile_w / camera.zoom, camera.tile_h / camera.zoom


def _clip_rect(
    hit_bbox: BBox,
    page_rect: pymupdf.Rect,
    camera: CameraSettings,
) -> pymupdf.Rect:
    hx0, hy0, hx1, hy1 = hit_bbox
    cx = (hx0 + hx1) / 2 + camera.pan_x
    cy = (hy0 + hy1) / 2 + camera.pan_y
    vw, vh = _view_size_pts(page_rect, camera)
    mode = camera.view_mode
    align = camera.align

    if mode in (ViewMode.BOOK, ViewMode.FIT_WIDTH):
        clip_x0 = page_rect.x0
        if align == AlignMode.TOP:
            clip_y0 = hy0 + camera.pan_y
        else:
            # LEFT / CENTER: vertically center on hit
            clip_y0 = cy - vh / 2
    elif mode == ViewMode.FIT_HEIGHT:
        clip_y0 = page_rect.y0
        if align == AlignMode.LEFT:
            clip_x0 = hx0 + camera.pan_x
        else:
            # TOP / CENTER: horizontally center on hit
            clip_x0 = cx - vw / 2
    else:
        # LOCAL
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
            max(page_rect.x0, hx0 - camera.margin),
            max(page_rect.y0, hy0 - camera.margin),
            min(page_rect.x1, hx1 + camera.margin),
            min(page_rect.y1, hy1 + camera.margin),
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


def render_hit_image(
    doc: pymupdf.Document,
    hit: Hit,
    camera: CameraSettings,
    highlight: bool = True,
) -> QImage:
    page = doc[hit.page]
    page_rect = page.rect
    clip = _clip_rect(hit.bbox, page_rect, camera)
    mat = pymupdf.Matrix(camera.zoom, camera.zoom)
    pix = page.get_pixmap(matrix=mat, clip=clip, alpha=False)
    fmt = QImage.Format.Format_RGB888
    img = QImage(pix.samples, pix.width, pix.height, pix.stride, fmt).copy()

    if highlight and not clip.is_empty:
        scale = camera.zoom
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

    if img.width() != camera.tile_w or img.height() != camera.tile_h:
        out = QImage(camera.tile_w, camera.tile_h, QImage.Format.Format_RGB888)
        out.fill(QColor(240, 240, 240))
        painter = QPainter(out)
        x, y = _pad_offsets(
            img.width(), img.height(), camera.tile_w, camera.tile_h, camera.align
        )
        painter.drawImage(x, y, img)
        painter.end()
        return out
    return img


def render_blank_page(width: float, height: float, zoom: float) -> QImage:
    """White placeholder. A light border and label keep it distinct from a missing page."""
    w = max(1, int(round(width * zoom)))
    h = max(1, int(round(height * zoom)))
    image = QImage(w, h, QImage.Format.Format_RGB888)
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

    def render(self, hit: Hit, camera: CameraSettings, highlight: bool = True) -> QImage:
        slot = self._slot(hit.page)
        if slot.path is None:
            return render_blank_page(slot.width, slot.height, camera.zoom)
        local = replace(hit, page=slot.local_page)
        return render_hit_image(
            self._document(slot.path), local, camera, highlight=highlight
        )

    def render_page(
        self,
        page_no: int,
        zoom: float,
        clip: pymupdf.Rect | None = None,
    ) -> QImage:
        slot = self._slot(page_no)
        if slot.path is None:
            rect = pymupdf.Rect(0, 0, slot.width, slot.height)
            if clip is not None:
                rect = rect & clip
            if rect.is_empty:
                rect = pymupdf.Rect(0, 0, slot.width, slot.height)
            return render_blank_page(rect.width, rect.height, zoom)
        page = self._document(slot.path)[slot.local_page]
        mat = pymupdf.Matrix(zoom, zoom)
        pix = page.get_pixmap(matrix=mat, clip=clip, alpha=False)
        fmt = QImage.Format.Format_RGB888
        return QImage(pix.samples, pix.width, pix.height, pix.stride, fmt).copy()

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
