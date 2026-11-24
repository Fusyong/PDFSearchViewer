from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from .models import (
    BBox,
    CharInfo,
    DocumentIndex,
    Hit,
    RegionScope,
    SearchQuery,
    StyleFilter,
    strip_font_subset,
)
from .normalize import (
    RANGE_BARRIER,
    build_normalized_stream,
    drop_row_col_breaks,
    effective_normalize,
    fold_soft_break_marks,
    normalize_display_text,
    regex_has_unescaped_dot,
    rewrite_dot_for_range_barriers,
    rewrite_dot_for_soft_breaks,
    trim_pattern_whitespace,
)
from .page_numbers import page_spread_side, to_display_page
from .regex_locale import expand_locale_escapes

# Patterns like "." can match every character. Collecting and rendering
# unbounded hits freezes the UI; stop early and tell the user.
DEFAULT_MAX_HITS = 2000
# Kept so older settings math still has a ceiling. Search itself stops at
# max_hits: style, region, and page range are boundaries inside the stream,
# so every recorded hit already lies inside them.
DEFAULT_MAX_RAW_HITS = 100_000


@dataclass(frozen=True)
class SearchResult:
    hits: list[Hit]
    truncated: bool = False
    limit: int | None = None


def _bbox_union(chars: list[CharInfo]) -> BBox:
    return (
        min(c.bbox[0] for c in chars),
        min(c.bbox[1] for c in chars),
        max(c.bbox[2] for c in chars),
        max(c.bbox[3] for c in chars),
    )


def _center_in_region(bbox: BBox, region: BBox) -> bool:
    cx = (bbox[0] + bbox[2]) / 2
    cy = (bbox[1] + bbox[3]) / 2
    return region[0] <= cx <= region[2] and region[1] <= cy <= region[3]


def _normalized_side_regions(
    style: StyleFilter,
) -> tuple[RegionScope, BBox | None, BBox | None]:
    """Resolve legacy ``region`` plus left/right into a single (scope, left, right)."""
    left = style.region_left
    right = style.region_right
    if left is not None or right is not None:
        return style.region_scope, left, right
    if style.region is not None:
        return RegionScope.GLOBAL, style.region, style.region
    return style.region_scope, None, None


def region_for_pdf_page(style: StyleFilter, pdf_page: int) -> BBox | None:
    """Return the match rectangle for *pdf_page*, or ``None`` if unconstrained.

    When the style has no region bound at all, returns ``None``. When a side is
    unset under BOOK/FACING, that side is also unconstrained (``None``).
    """
    scope, left, right = _normalized_side_regions(style)
    if left is None and right is None:
        return None
    if scope == RegionScope.GLOBAL:
        return left or right
    display = to_display_page(pdf_page, style.page_offset)
    side = page_spread_side(display, scope.value)
    return left if side == "left" else right


def _bounds_active(
    style: StyleFilter,
    page_from: int | None,
    page_to: int | None,
) -> bool:
    return (
        page_from is not None
        or page_to is not None
        or style.has_region_bounds()
        or style.has_style_constraints()
    )


def _char_matches_style(ch: CharInfo, style: StyleFilter) -> bool:
    """Font, size, and color. Each set field must pass; fonts and colors are OR."""
    if style.fonts:
        name = strip_font_subset(ch.font).casefold()
        if not any(token.casefold() in name for token in style.fonts if token):
            return False
    tolerance = style.size_tolerance
    if style.size_min is not None and ch.size + tolerance < style.size_min:
        return False
    if style.size_max is not None and ch.size - tolerance > style.size_max:
        return False
    if style.colors and ch.color not in style.colors:
        return False
    return True


def _char_in_bounds(
    ch: CharInfo,
    style: StyleFilter,
    page_from: int | None,
    page_to: int | None,
) -> bool:
    if page_from is not None and ch.page < page_from:
        return False
    if page_to is not None and ch.page > page_to:
        return False
    if style.has_region_bounds():
        region = region_for_pdf_page(style, ch.page)
        if region is not None and not _center_in_region(ch.bbox, region):
            return False
    if style.has_style_constraints() and not _char_matches_style(ch, style):
        return False
    return True


def mask_out_of_range(
    raw_text: str,
    stream_map: Sequence[int],
    chars: Sequence[CharInfo],
    style: StyleFilter,
    page_from: int | None,
    page_to: int | None,
) -> str:
    """Replace out-of-range characters with ``RANGE_BARRIER``.

    Structural newlines (``stream_map`` entry ``-1``) stay, so page breaks
    keep their own meaning. Adjacent barriers are collapsed later.
    """
    if not _bounds_active(style, page_from, page_to):
        return raw_text
    out = list(raw_text)
    limit = min(len(raw_text), len(stream_map))
    for i in range(limit):
        char_index = stream_map[i]
        if char_index < 0 or char_index >= len(chars):
            continue
        if not _char_in_bounds(chars[char_index], style, page_from, page_to):
            out[i] = RANGE_BARRIER
    return "".join(out)


def collapse_range_barriers(
    text: str, norm_to_stream: list[int]
) -> tuple[str, list[int]]:
    """Fold consecutive range barriers into one, mapped so they are not hit text."""
    out_chars: list[str] = []
    out_map: list[int] = []
    for ch, stream_i in zip(text, norm_to_stream, strict=True):
        if ch == RANGE_BARRIER:
            if out_chars and out_chars[-1] == RANGE_BARRIER:
                continue
            out_chars.append(ch)
            out_map.append(-1)
            continue
        out_chars.append(ch)
        out_map.append(stream_i)
    return "".join(out_chars), out_map


def _dominant_style(chars: list[CharInfo]) -> tuple[str, float, int]:
    printable = [c for c in chars if not c.text.isspace()] or chars
    fonts = Counter(c.font for c in printable)
    sizes = Counter(round(c.size, 2) for c in printable)
    colors = Counter(c.color for c in printable)
    font = fonts.most_common(1)[0][0]
    size = sizes.most_common(1)[0][0]
    color = colors.most_common(1)[0][0]
    return font, float(size), color


def _pattern_for_search(pattern: str, options) -> str:
    """Apply the same whitespace ignoring to the query as to page text."""
    if not options.strip_whitespace:
        return pattern
    return trim_pattern_whitespace(pattern)


def _apply_whole_word(pattern: str) -> str:
    """Require ASCII word boundaries on both sides.

    Latin/ids: a substring inside a longer token will not match.
    CJK is not treated as a word-char here, so Chinese terms still match
    inside continuous Han text.
    """
    return rf"(?<![A-Za-z0-9_])(?:{pattern})(?![A-Za-z0-9_])"


def search(
    index: DocumentIndex,
    query: SearchQuery,
    *,
    max_hits: int | None = DEFAULT_MAX_HITS,
    max_raw_hits: int | None = DEFAULT_MAX_RAW_HITS,
    style: StyleFilter | None = None,
    page_from: int | None = None,
    page_to: int | None = None,
) -> SearchResult:
    """Run text search.

    Style, region, and page range are match boundaries. Characters outside
    them become a barrier: the pattern cannot see them and ``.`` cannot cross
    them. ``max_hits`` counts the hits that result. ``max_raw_hits`` is kept
    for callers and does not change the scan.
    """
    del max_raw_hits  # boundaries are applied in the stream; every hit counts
    if not query.pattern:
        return SearchResult(hits=[])

    opts = effective_normalize(query.normalize, dotall=query.dotall)
    bound_style = style or StyleFilter()
    bounded = _bounds_active(bound_style, page_from, page_to)
    raw_text = index.raw_text
    stream_map = index.stream_map
    if bounded:
        raw_text = mask_out_of_range(
            raw_text,
            stream_map,
            index.chars,
            bound_style,
            page_from,
            page_to,
        )
    # Join glyphs that share a row or column before other newline handling.
    if opts.collapse_row_col_breaks:
        raw_text, stream_map = drop_row_col_breaks(
            raw_text, stream_map, index.chars
        )
    search_text, norm_to_stream = build_normalized_stream(
        raw_text, stream_map, opts
    )

    flags = 0
    if query.case_insensitive:
        flags |= re.IGNORECASE
    # Soft wraps become SOFT_BREAK_MARK; page barriers stay as ``\n``.
    # Do not set re.DOTALL — ``.`` stops at those barriers unless「忽略换页符」.

    pattern = _pattern_for_search(query.pattern, opts)
    if not pattern:
        return SearchResult(hits=[])

    if query.is_regex:
        try:
            body = expand_locale_escapes(pattern)
        except ValueError as e:
            raise ValueError(f"无效正则表达式: {e}") from e
    else:
        body = re.escape(pattern)
    if query.whole_word:
        body = _apply_whole_word(body)

    # Soft-break marks let ``.+`` / ``.*`` span a wrap. Patterns without ``.``
    # (and plain text) fold the marks away so「学习」still matches 学\\n习.
    # Patterns with ``.`` keep the marks, but rewrite ``.`` so it cannot match
    # a mark alone (otherwise「假.」hits are just「假」).
    # Range barriers are excluded from ``.`` as well, and are not removed when
    # soft marks are folded.「忽略换页符」does not remove them either.
    has_dot = query.is_regex and regex_has_unescaped_dot(body)
    if opts.collapse_single_newlines:
        if has_dot:
            body = rewrite_dot_for_soft_breaks(
                body, extra_excluded=RANGE_BARRIER if bounded else ""
            )
        else:
            search_text, norm_to_stream = fold_soft_break_marks(
                search_text, norm_to_stream
            )
    elif bounded and has_dot:
        body = rewrite_dot_for_range_barriers(body)
    if bounded:
        search_text, norm_to_stream = collapse_range_barriers(
            search_text, norm_to_stream
        )

    try:
        cre = re.compile(body, flags)
    except re.error as e:
        raise ValueError(f"无效正则表达式: {e}") from e

    hits: list[Hit] = []
    hit_id = 0
    truncated = False

    for m in cre.finditer(search_text):
        if m.start() == m.end():
            continue
        # map normalized [start, end) -> working stream indices -> char indices
        stream_indices = norm_to_stream[m.start() : m.end()]
        char_indices = [
            stream_map[si]
            for si in stream_indices
            if 0 <= si < len(stream_map) and stream_map[si] >= 0
        ]
        if not char_indices:
            continue

        char_start = min(char_indices)
        char_end = max(char_indices) + 1
        hit_chars = index.chars[char_start:char_end]
        if not hit_chars:
            continue

        page = hit_chars[0].page
        # multi-page hit: keep if majority on one page; use first page chars only for bbox
        page_chars = [c for c in hit_chars if c.page == page]
        if not page_chars:
            continue

        original = "".join(c.text for c in page_chars)
        # If match spanned inserted newlines, still show original from chars
        if not original:
            original = m.group(0)

        normalized = normalize_display_text(original, opts)
        font, size, color = _dominant_style(page_chars)

        hit = Hit(
            hit_id=hit_id,
            page=page,
            text=original,
            normalized_text=normalized,
            bbox=_bbox_union(page_chars),
            char_start=char_start,
            char_end=char_end,
            font=font,
            size=size,
            color=color,
        )
        hits.append(hit)
        hit_id += 1

        if max_hits is not None and len(hits) >= max_hits:
            truncated = True
            break

    return SearchResult(hits=hits, truncated=truncated, limit=max_hits)
