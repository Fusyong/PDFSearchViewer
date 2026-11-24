from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import replace

from .models import CharInfo, NormalizeOptions

# Same row / column if centers differ by at most this fraction of the larger size.
_ROW_COL_ALIGN = 0.5

# Fullwidth digits ０-９ -> 0-9
_FULLWIDTH_DIGIT_TRANS = str.maketrans(
    {ord("０") + i: ord("0") + i for i in range(10)}
)

_DASH_RE = re.compile(r"[\u2010\u2011\u2012\u2013\u2014\u2015\u2212\-]+")

# Soft wrap placeholder: matched by ``.``; stripped when folding for literal search.
SOFT_BREAK_MARK = "\u200b"
# Match-bound barrier. ``.`` does not match it, and「忽略换页符」does not remove it.
RANGE_BARRIER = "\uE000"


def is_whitespace_char(ch: str) -> bool:
    if not ch:
        return True
    if ch in "\u3000\xa0\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u202f\u205f":
        return True
    return ch.isspace()


def is_space_char(ch: str) -> bool:
    """Space-like whitespace for「忽略空白」, excluding newlines / carriage returns."""
    if ch in "\n\r":
        return False
    return is_whitespace_char(ch)


def apply_char_rules(ch: str, options: NormalizeOptions) -> str | None:
    """
    Transform a single character under normalize options.
    Returns None if the character should be dropped (e.g. space when「忽略空白」).
    Newlines are handled in build_normalized_stream, not here.
    """
    if options.strip_whitespace and is_space_char(ch):
        return None
    out = ch
    if options.unify_digits:
        out = out.translate(_FULLWIDTH_DIGIT_TRANS)
    if options.unify_dashes and _DASH_RE.fullmatch(out):
        out = "-"
    return out


def trim_pattern_whitespace(pattern: str) -> str:
    """Remove space-like characters from the search string when「忽略空白」is on."""
    return "".join(ch for ch in pattern if not is_space_char(ch))


def fold_soft_break_marks(
    text: str, norm_to_stream: list[int]
) -> tuple[str, list[int]]:
    """Drop soft-wrap placeholders so adjacent characters join for literal search."""
    out_chars: list[str] = []
    out_map: list[int] = []
    for ch, stream_i in zip(text, norm_to_stream):
        if ch == SOFT_BREAK_MARK:
            continue
        out_chars.append(ch)
        out_map.append(stream_i)
    return "".join(out_chars), out_map


def _char_center(ch: CharInfo) -> tuple[float, float]:
    x0, y0, x1, y1 = ch.bbox
    return (x0 + x1) / 2.0, (y0 + y1) / 2.0


def same_row_or_column(a: CharInfo, b: CharInfo) -> bool:
    """True when *a* and *b* share a horizontal band or a vertical column."""
    if a.page != b.page:
        return False
    ax, ay = _char_center(a)
    bx, by = _char_center(b)
    tol = _ROW_COL_ALIGN * max(a.size, b.size, 1.0)
    return abs(ay - by) <= tol or abs(ax - bx) <= tol


def _glyph_at(
    stream_map: Sequence[int],
    chars: Sequence[CharInfo],
    start: int,
    step: int,
) -> CharInfo | None:
    """Walk *stream_map* from *start* by *step* until a real glyph is found."""
    i = start
    n = len(stream_map)
    while 0 <= i < n:
        ci = stream_map[i]
        if 0 <= ci < len(chars):
            return chars[ci]
        i += step
    return None


def drop_row_col_breaks(
    raw_text: str,
    stream_map: Sequence[int],
    chars: Sequence[CharInfo],
) -> tuple[str, list[int]]:
    """Remove lone newlines that only separate glyphs in the same row or column.

    Wide letter-spacing and single-column runs often become one PyMuPDF line per
    glyph, so the indexer inserts ``\\n`` between them. Those are not real wraps:
    drop them so「小橘灯」joins without「忽略单个换行符」. True soft wraps (next
    line, next column) and page barriers (``\\n\\n+``) stay.
    """
    if len(raw_text) != len(stream_map):
        return raw_text, list(stream_map)

    out_chars: list[str] = []
    out_map: list[int] = []
    i = 0
    n = len(raw_text)
    while i < n:
        ch = raw_text[i]
        if ch != "\n":
            out_chars.append(ch)
            out_map.append(stream_map[i])
            i += 1
            continue
        j = i + 1
        while j < n and raw_text[j] == "\n":
            j += 1
        if j - i >= 2:
            for k in range(i, j):
                out_chars.append(raw_text[k])
                out_map.append(stream_map[k])
            i = j
            continue
        prev_ch = _glyph_at(stream_map, chars, i - 1, -1)
        next_ch = _glyph_at(stream_map, chars, i + 1, 1)
        if (
            prev_ch is not None
            and next_ch is not None
            and same_row_or_column(prev_ch, next_ch)
        ):
            i = j
            continue
        out_chars.append("\n")
        out_map.append(stream_map[i])
        i = j
    return "".join(out_chars), out_map


def _class_literal(chars: str) -> str:
    """Escape characters that would change meaning inside a ``[^...]`` class."""
    return "".join("\\" + ch if ch in r"\]^-" else ch for ch in chars)


def _take_quantifier(pattern: str, i: int) -> tuple[str, int]:
    """Return (quantifier text including optional non-greedy ?, new index)."""
    if i >= len(pattern):
        return "", i
    ch = pattern[i]
    if ch in "*+?":
        i += 1
        if i < len(pattern) and pattern[i] == "?":
            return ch + "?", i + 1
        return ch, i
    if ch == "{":
        j = i + 1
        while j < len(pattern) and pattern[j] != "}":
            j += 1
        if j < len(pattern):
            quant = pattern[i : j + 1]
            j += 1
            if j < len(pattern) and pattern[j] == "?":
                return quant + "?", j + 1
            return quant, j
    return "", i


def _rewrite_unescaped_dots(
    pattern: str,
    *,
    replace: bool,
    allow_soft: bool = True,
    extra_excluded: str = "",
) -> tuple[str, bool]:
    """Walk ``pattern``; optionally replace metacharacter ``.`` outside classes.

    ``allow_soft`` keeps the soft-wrap placeholder consumable around a real
    character. ``extra_excluded`` (for example a match-bound barrier) is also
    kept out of ``.``. A newline is always excluded, matching ``re`` without
    ``DOTALL``.
    """
    excluded = "\n" + _class_literal(extra_excluded)
    if allow_soft:
        excluded = SOFT_BREAK_MARK + excluded
        atom = f"(?:{SOFT_BREAK_MARK}*[^{excluded}])"
        trail = SOFT_BREAK_MARK + "*"
    else:
        atom = f"[^{excluded}]"
        trail = ""
    out: list[str] = []
    found = False
    i = 0
    in_class = False
    while i < len(pattern):
        ch = pattern[i]
        if ch == "\\":
            # Keep the escape and the next character (if any) verbatim.
            out.append(ch)
            i += 1
            if i < len(pattern):
                out.append(pattern[i])
                i += 1
            continue
        if ch == "[" and not in_class:
            in_class = True
            out.append(ch)
            i += 1
            continue
        if ch == "]" and in_class:
            in_class = False
            out.append(ch)
            i += 1
            continue
        if ch == "." and not in_class:
            found = True
            i += 1
            if not replace:
                out.append(ch)
                continue
            quant, i = _take_quantifier(pattern, i)
            if quant:
                # Trailing soft marks let ``.*`` bridge a wrap-only gap.
                out.append(f"(?:{atom}){quant}{trail}")
            else:
                out.append(atom)
            continue
        out.append(ch)
        i += 1
    return "".join(out), found


def regex_has_unescaped_dot(pattern: str) -> bool:
    """True if ``pattern`` has a ``.`` metacharacter outside a character class."""
    return _rewrite_unescaped_dots(pattern, replace=False)[1]


def rewrite_dot_for_soft_breaks(pattern: str, *, extra_excluded: str = "") -> str:
    """Make ``.`` require a real character; soft-wrap marks alone do not count.

    Soft wraps are stored as ``SOFT_BREAK_MARK``. A bare ``.`` would otherwise
    match that mark alone, so patterns like ``假.`` report hits that are only
    「假」. Quantified forms (``.*`` / ``.+``) also absorb trailing marks so a
    wrap-only gap can still be crossed with ``.*``.
    ``extra_excluded`` lists more characters ``.`` must not match.
    """
    return _rewrite_unescaped_dots(
        pattern, replace=True, allow_soft=True, extra_excluded=extra_excluded
    )[0]


def rewrite_dot_for_range_barriers(pattern: str) -> str:
    """Make ``.`` match one character, but not a newline or a match-bound barrier."""
    return _rewrite_unescaped_dots(
        pattern,
        replace=True,
        allow_soft=False,
        extra_excluded=RANGE_BARRIER,
    )[0]


def build_normalized_stream(
    raw_text: str,
    stream_map: list[int],
    options: NormalizeOptions,
) -> tuple[str, list[int]]:
    """
    Build a searchable string from raw_text under options.
    Returns (normalized_text, map_from_norm_index_to_stream_index).
    stream_map entries of -1 (inserted newlines) are treated as newline chars.

    strip_whitespace (忽略空白): drop spaces / tabs / ideographic space, not ``\\n``.

    collapse_single_newlines (忽略单个换行符): turn a lone ``\\n`` into
    ``SOFT_BREAK_MARK`` so ``.`` / ``.+`` / ``.*`` can still consume the gap;
    keep one real ``\\n`` for ``\\n\\n+`` (page / blank-line barrier) unless
    ignore_page_breaks is on. Literal searches fold the mark away in ``search``.

    ignore_page_breaks (忽略换页符): drop ``\\n\\n+`` barriers so matches can
    cross pages. Default off.

    collapse_row_col_breaks is applied in ``search`` before this function.
    """
    stream_options = replace(options, collapse_row_col_breaks=False)
    if not stream_options.any_enabled():
        return raw_text, list(range(len(raw_text)))

    norm_chars: list[str] = []
    norm_to_stream: list[int] = []
    i = 0
    n = len(raw_text)
    fold_newlines = options.collapse_single_newlines or options.ignore_page_breaks

    while i < n:
        ch = raw_text[i]

        if fold_newlines and ch == "\n":
            j = i + 1
            while j < n and raw_text[j] == "\n":
                j += 1
            run = j - i
            if run >= 2:
                if not options.ignore_page_breaks:
                    norm_chars.append("\n")
                    norm_to_stream.append(i)
            elif options.collapse_single_newlines:
                # Soft wrap: keep a placeholder so ``.+`` can match across it.
                norm_chars.append(SOFT_BREAK_MARK)
                norm_to_stream.append(i)
            else:
                norm_chars.append("\n")
                norm_to_stream.append(i)
            i = j
            continue

        if stream_map[i] < 0:
            if options.strip_whitespace and is_space_char(ch):
                i += 1
                continue
            norm_chars.append(ch)
            norm_to_stream.append(i)
            i += 1
            continue

        transformed = apply_char_rules(ch, options)
        if transformed is None:
            i += 1
            continue
        if options.unify_dashes and len(transformed) == 1 and transformed == "-":
            if norm_chars and norm_chars[-1] == "-":
                i += 1
                continue
        norm_chars.append(transformed)
        norm_to_stream.append(i)
        i += 1

    return "".join(norm_chars), norm_to_stream


def normalize_display_text(text: str, options: NormalizeOptions) -> str:
    """Normalize a plain string for display / grouping (no stream map)."""
    if not options.any_enabled():
        return text
    stream_map = list(range(len(text)))
    out, mapping = build_normalized_stream(text, stream_map, options)
    if options.collapse_single_newlines:
        out, _ = fold_soft_break_marks(out, mapping)
    return out


def effective_normalize(options: NormalizeOptions, *, dotall: bool) -> NormalizeOptions:
    """Merge legacy ``dotall`` into normalize options (collapse soft newlines)."""
    if dotall and not options.collapse_single_newlines:
        return replace(options, collapse_single_newlines=True)
    return options


def color_to_hex(color: int) -> str:
    return f"#{color & 0xFFFFFF:06X}"


def parse_hex_color(s: str) -> int | None:
    s = s.strip().lstrip("#")
    if len(s) != 6:
        return None
    try:
        return int(s, 16)
    except ValueError:
        return None
