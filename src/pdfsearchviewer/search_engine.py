from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace

from .models import (
    BBox,
    CharInfo,
    DocumentIndex,
    Hit,
    NormalizeOptions,
    RegionScope,
    SearchQuery,
    StyleFilter,
    strip_font_subset,
)
from .normalize import (
    build_normalized_stream,
    effective_normalize,
    fold_soft_break_marks,
    normalize_display_text,
    regex_has_unescaped_dot,
    rewrite_dot_for_soft_breaks,
    trim_pattern_whitespace,
)
from .page_numbers import page_spread_side, to_display_page
from .regex_locale import expand_locale_escapes

# Patterns like "." can match every character. Collecting and rendering
# unbounded hits freezes the UI; stop early and tell the user.
DEFAULT_MAX_HITS = 2000
# When presentation filters reject most text matches, keep scanning until
# enough *passing* hits exist — but never retain more raw hits than this.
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
    """Return the clip rectangle for *pdf_page*, or ``None`` if unconstrained.

    When the style has no region filter at all, returns ``None``. When a side is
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


def _contiguous_char_runs(chars: Sequence[CharInfo]) -> list[list[CharInfo]]:
    """Group characters into runs of adjacent ``char_index`` values."""
    if not chars:
        return []
    ordered = sorted(chars, key=lambda c: c.char_index)
    runs: list[list[CharInfo]] = [[ordered[0]]]
    for c in ordered[1:]:
        if c.char_index == runs[-1][-1].char_index + 1:
            runs[-1].append(c)
        else:
            runs.append([c])
    return runs


def clip_hit_to_region(
    hit: Hit,
    chars: Sequence[CharInfo],
    region: BBox,
    *,
    normalize: NormalizeOptions | None = None,
) -> Hit | None:
    """Keep the main in-region character run of *hit*.

    Broad matches such as ``.+`` / ``.*`` often span a whole page. Characters
    whose centers fall inside the filter rectangle can still form several
    disconnected clusters (e.g. a side header plus body glyphs that only
    graze the rectangle). Unioning them yields a huge highlight box; instead
    keep the longest contiguous run — the same shape a per-character ``.``
    search would emphasize for that cluster.
    """
    if hit.char_start < 0 or hit.char_end > len(chars):
        return None
    slice_chars = chars[hit.char_start : hit.char_end]
    inside = [
        c
        for c in slice_chars
        if c.page == hit.page and _center_in_region(c.bbox, region)
    ]
    if not inside:
        return None

    page_chars = [c for c in slice_chars if c.page == hit.page]
    runs = _contiguous_char_runs(inside)
    # Prefer the longest run; ties keep reading order (first run).
    primary = max(runs, key=lambda run: (len(run), -run[0].char_index))

    if (
        page_chars
        and len(inside) == len(page_chars)
        and len(runs) == 1
        and len(primary) == len(page_chars)
    ):
        # Entire page portion already one in-region run — keep original hit.
        return hit

    original = "".join(c.text for c in primary)
    if not original:
        return None
    opts = normalize or NormalizeOptions()
    font, size, color = _dominant_style(primary)
    return Hit(
        hit_id=hit.hit_id,
        page=hit.page,
        text=original,
        normalized_text=normalize_display_text(original, opts),
        bbox=_bbox_union(primary),
        char_start=primary[0].char_index,
        char_end=primary[-1].char_index + 1,
        font=font,
        size=size,
        color=color,
        mark=hit.mark,
    )


def hit_passes_presentation_filters(
    hit: Hit,
    style: StyleFilter,
    page_from: int | None = None,
    page_to: int | None = None,
    *,
    chars: Sequence[CharInfo] | None = None,
) -> bool:
    """Style / region / page range. Also used while searching to count the hit cap.

    When *chars* is provided and a region filter is active, a hit passes if any
    of its characters fall inside the region (see ``clip_hit_to_region``), not
    only if the union-bbox center does.
    """
    return (
        refine_hit_for_presentation(
            hit, style, page_from=page_from, page_to=page_to, chars=chars
        )
        is not None
    )


def refine_hit_for_presentation(
    hit: Hit,
    style: StyleFilter,
    page_from: int | None = None,
    page_to: int | None = None,
    *,
    chars: Sequence[CharInfo] | None = None,
    normalize: NormalizeOptions | None = None,
) -> Hit | None:
    """Return the hit as shown under filters, or ``None`` if it is rejected.

    May return a region-clipped copy when *chars* and a page region are set.
    """
    if page_from is not None and hit.page < page_from:
        return None
    if page_to is not None and hit.page > page_to:
        return None

    working = hit
    style_rest = style
    if style.has_region_filter():
        page_region = region_for_pdf_page(style, hit.page)
        if page_region is not None:
            if chars is not None:
                clipped = clip_hit_to_region(
                    hit, chars, page_region, normalize=normalize
                )
                if clipped is None:
                    return None
                working = clipped
            else:
                # Fallback without char geometry: union-bbox center must lie inside.
                if not _center_in_region(hit.bbox, page_region):
                    return None
        style_rest = replace(
            style,
            region=None,
            region_left=None,
            region_right=None,
        )

    if style_rest.is_empty():
        return working
    if style_rest.fonts:
        name = strip_font_subset(working.font).lower()
        if not any(f.lower() in name or name in f.lower() for f in style_rest.fonts):
            return None
    if (
        style_rest.size_min is not None
        and working.size + style_rest.size_tolerance < style_rest.size_min
    ):
        return None
    if (
        style_rest.size_max is not None
        and working.size - style_rest.size_tolerance > style_rest.size_max
    ):
        return None
    if style_rest.colors and working.color not in style_rest.colors:
        return None
    return working


def filter_hits(
    hits: list[Hit],
    style: StyleFilter | None = None,
    page_from: int | None = None,
    page_to: int | None = None,
    *,
    chars: Sequence[CharInfo] | None = None,
    normalize: NormalizeOptions | None = None,
) -> list[Hit]:
    """Apply presentation filters; optionally clip hits to ``style.region``."""
    style = style or StyleFilter()
    out: list[Hit] = []
    for h in hits:
        refined = refine_hit_for_presentation(
            h,
            style,
            page_from=page_from,
            page_to=page_to,
            chars=chars,
            normalize=normalize,
        )
        if refined is not None:
            out.append(refined)
    return out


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
    """Run text search; optional style / page filters affect the hit cap only.

    ``max_hits`` counts hits that pass ``style`` / page range (the same filters
    used for presentation). Rejected text matches are still kept in ``hits`` so
    the user can loosen filters later without re-searching, until the scan stops.

    Without active filters this matches the old behaviour (stop at ``max_hits``
    raw hits). With selective filters the scan may go further — that is intentional
    so a broad pattern plus a tight region/style still finds enough rows. An absolute
    ``max_raw_hits`` ceiling still protects memory and UI time.
    """
    if not query.pattern:
        return SearchResult(hits=[])

    opts = effective_normalize(query.normalize, dotall=query.dotall)
    search_text, norm_to_stream = build_normalized_stream(
        index.raw_text, index.stream_map, opts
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
    if opts.collapse_single_newlines:
        if query.is_regex and regex_has_unescaped_dot(body):
            body = rewrite_dot_for_soft_breaks(body)
        else:
            search_text, norm_to_stream = fold_soft_break_marks(
                search_text, norm_to_stream
            )

    try:
        cre = re.compile(body, flags)
    except re.error as e:
        raise ValueError(f"无效正则表达式: {e}") from e

    cap_style = style or StyleFilter()
    use_cap_filters = (
        not cap_style.is_empty()
        or page_from is not None
        or page_to is not None
    )

    hits: list[Hit] = []
    hit_id = 0
    passing = 0
    truncated = False

    for m in cre.finditer(search_text):
        if m.start() == m.end():
            continue
        # map normalized [start, end) -> stream indices -> char indices
        stream_indices = norm_to_stream[m.start() : m.end()]
        char_indices = [
            index.stream_map[si]
            for si in stream_indices
            if 0 <= si < len(index.stream_map) and index.stream_map[si] >= 0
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

        if use_cap_filters:
            if (
                refine_hit_for_presentation(
                    hit,
                    cap_style,
                    page_from=page_from,
                    page_to=page_to,
                    chars=index.chars,
                    normalize=opts,
                )
                is not None
            ):
                passing += 1
            if max_hits is not None and passing >= max_hits:
                truncated = True
                break
            if max_raw_hits is not None and len(hits) >= max_raw_hits:
                truncated = True
                break
        elif max_hits is not None and len(hits) >= max_hits:
            truncated = True
            break

    return SearchResult(hits=hits, truncated=truncated, limit=max_hits)
