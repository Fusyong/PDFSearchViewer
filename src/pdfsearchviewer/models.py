from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


BBox = tuple[float, float, float, float]  # x0, y0, x1, y1


def strip_font_subset(font: str) -> str:
    """ABCDEF+SimSun -> SimSun."""
    if "+" in font:
        return font.split("+", 1)[1]
    return font


@dataclass(slots=True)
class CharInfo:
    """One extracted character with style and position."""

    text: str
    font: str
    size: float
    color: int  # sRGB packed int from PyMuPDF
    bbox: BBox
    page: int
    block: int
    line: int
    span: int
    char_index: int  # global index within document index

    @property
    def font_display(self) -> str:
        return strip_font_subset(self.font)


@dataclass(slots=True)
class SpanInfo:
    text: str
    font: str
    size: float
    color: int
    bbox: BBox
    page: int
    block: int
    line: int
    span: int
    char_start: int
    char_end: int  # exclusive

    @property
    def font_display(self) -> str:
        return strip_font_subset(self.font)


class RegionScope(str, Enum):
    """How left/right page regions map onto document pages."""

    GLOBAL = "global"  # one box applies to every page (single-page browse)
    BOOK = "book"  # even display → left, odd → right
    FACING = "facing"  # pairs 1|2: odd → left, even → right


@dataclass
class StyleFilter:
    """Style and region match bounds. Empty means that axis is unconstrained.

    A character outside an active bound is not searchable: the regex cannot
    see it and cannot cross it. Font, size, and color are combined with AND.
    Several font names (or several colors) are OR within that one field.
    """

    fonts: list[str] = field(default_factory=list)  # substring of the display name
    size_min: Optional[float] = None
    size_max: Optional[float] = None
    size_tolerance: float = 0.1
    colors: list[int] = field(default_factory=list)  # exact sRGB ints
    # Legacy single region (GLOBAL). Prefer region_left / region_right.
    region: Optional[BBox] = None
    region_left: Optional[BBox] = None
    region_right: Optional[BBox] = None
    region_scope: RegionScope = RegionScope.GLOBAL
    # Display-page offset used when resolving BOOK / FACING sides.
    page_offset: int = 0

    def has_style_constraints(self) -> bool:
        return (
            bool(self.fonts)
            or self.size_min is not None
            or self.size_max is not None
            or bool(self.colors)
        )

    def is_empty(self) -> bool:
        return (
            not self.fonts
            and self.size_min is None
            and self.size_max is None
            and not self.colors
            and self.region is None
            and self.region_left is None
            and self.region_right is None
        )

    def has_region_bounds(self) -> bool:
        return (
            self.region is not None
            or self.region_left is not None
            or self.region_right is not None
        )


@dataclass
class NormalizeOptions:
    # Spaces / tabs / ideographic space — not newlines (见 ignore_page_breaks)
    strip_whitespace: bool = False
    unify_digits: bool = False  # reserved
    unify_dashes: bool = False  # reserved
    # Drop lone \n that only separate glyphs in the same row or column
    # (wide letter-spacing / single-column runs). True soft wraps stay.
    collapse_row_col_breaks: bool = True
    # Drop lone \n (soft wrap); keep a barrier for \n\n+ unless ignore_page_breaks
    collapse_single_newlines: bool = False
    # Drop \n\n+ page / blank-line barriers so '.' can cross pages
    ignore_page_breaks: bool = False

    def any_enabled(self) -> bool:
        return (
            self.strip_whitespace
            or self.unify_digits
            or self.unify_dashes
            or self.collapse_row_col_breaks
            or self.collapse_single_newlines
            or self.ignore_page_breaks
        )


@dataclass
class SearchQuery:
    pattern: str
    is_regex: bool = True
    case_insensitive: bool = False
    # Legacy name: means collapse soft newlines (not re.DOTALL)
    dotall: bool = False
    whole_word: bool = False  # require Unicode word boundaries around the match
    normalize: NormalizeOptions = field(default_factory=NormalizeOptions)
    style: StyleFilter = field(default_factory=StyleFilter)
    page_from: Optional[int] = None  # 0-based inclusive
    page_to: Optional[int] = None  # 0-based inclusive


@dataclass(slots=True)
class Hit:
    hit_id: int
    page: int
    text: str  # original matched text
    normalized_text: str  # after normalize rules (may equal text)
    bbox: BBox
    char_start: int
    char_end: int  # exclusive in document char list
    font: str
    size: float
    color: int
    # None = 未标记；"" = 已标记但未填信息；其他 = 标记信息
    mark: Optional[str] = None
    # One box per visual line/column of the match. Empty means fall back to bbox.
    highlight_boxes: list[BBox] = field(default_factory=list)
    # Last page of a match that continues past ``page``. None means the same page.
    page_end: Optional[int] = None
    # Distinct styles in the match, in first-seen order. Empty on older sessions
    # until the character index fills them in.
    fonts: list[str] = field(default_factory=list)
    sizes: list[float] = field(default_factory=list)
    colors: list[int] = field(default_factory=list)

    def boxes_for_highlight(self) -> list[BBox]:
        """Boxes to paint. A wrap match is several line boxes, not the union."""
        if self.highlight_boxes:
            return list(self.highlight_boxes)
        return [self.bbox]

    @property
    def last_page(self) -> int:
        return self.page if self.page_end is None else self.page_end

    @property
    def spans_pages(self) -> bool:
        return self.last_page > self.page

    @property
    def font_display(self) -> str:
        return strip_font_subset(self.font)

    def font_names(self) -> list[str]:
        """Display font names in the match. Falls back to the stored representative."""
        if self.fonts:
            return list(self.fonts)
        return [self.font_display]

    def size_values(self) -> list[float]:
        if self.sizes:
            return list(self.sizes)
        return [round(self.size, 2)]

    def color_values(self) -> list[int]:
        if self.colors:
            return list(self.colors)
        return [self.color]

    def font_label(self) -> str:
        return " + ".join(self.font_names())

    def size_label(self, *, decimals: int = 2, unit: str = " pt") -> str:
        body = " + ".join(f"{size:.{decimals}f}" for size in self.size_values())
        return f"{body}{unit}"


@dataclass
class DocumentIndex:
    path: str
    fingerprint: str
    page_count: int
    page_sizes: list[tuple[float, float]]  # width, height per page
    chars: list[CharInfo]
    spans: list[SpanInfo]
    # raw text with newlines between lines; stream_map[i] -> char_index or -1 for inserted \n
    raw_text: str
    stream_map: list[int]


class ViewMode(str, Enum):
    """Hit-tile viewport preset."""

    BOOK = "book"  # facing pages: even left, odd right; fit page width
    FIT_WIDTH = "fit_width"  # full page width mapped into the tile
    FIT_HEIGHT = "fit_height"  # full page height mapped into the tile
    LOCAL = "local"  # fixed window on the hit; default


class AlignMode(str, Enum):
    LEFT = "left"  # default (book / fit_width / local)
    TOP = "top"  # default for fit_height
    CENTER = "center"


class LayoutMode(str, Enum):
    """How hit tiles are arranged in the grid."""

    ROW = "row"  # left-to-right, then next row (横排)
    COLUMN = "column"  # top-to-bottom, then next column (竖排)


def default_align_for_view(mode: ViewMode) -> AlignMode:
    if mode == ViewMode.FIT_HEIGHT:
        return AlignMode.TOP
    return AlignMode.LEFT


@dataclass
class CameraSettings:
    zoom: float = 1.0
    margin: float = 12.0
    pan_x: float = 0.0
    pan_y: float = 0.0
    tile_w: int = 220
    tile_h: int = 60
    columns: int = 4  # lane count: columns when ROW, rows when COLUMN (ignored in BOOK)
    view_mode: ViewMode = ViewMode.LOCAL
    align: AlignMode = AlignMode.LEFT
    layout: LayoutMode = LayoutMode.ROW
