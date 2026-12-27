"""Ordered file list: several PDFs plus logical blank pages, as one document.

Each PDF keeps its own index (and cache entry). This module only remaps page
numbers and character indexes so search, page view, and book pagination see one
continuous document. A blank page occupies a page number and has no text.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from .models import CharInfo, DocumentIndex, SpanInfo


# ISO A4 in PDF points, used when nothing nearby can lend a page size.
A4_SIZE: tuple[float, float] = (595.0, 842.0)


@dataclass(frozen=True, slots=True)
class FilePart:
    """One PDF in the list. Page sizes are the first and last page, in points."""

    path: str
    fingerprint: str
    page_count: int
    first_size: tuple[float, float]
    last_size: tuple[float, float]


@dataclass(frozen=True, slots=True)
class BlankPart:
    """One logical placeholder page. It is not written into any PDF."""

    width: float
    height: float


Part = FilePart | BlankPart


@dataclass(frozen=True, slots=True)
class LogicalPage:
    """One page in the assembled document.

    ``path`` is None for a blank page. ``local_page`` is the 0-based page
    inside that PDF.
    """

    width: float
    height: float
    path: str | None
    local_page: int = 0


def file_part_from_index(index: DocumentIndex) -> FilePart:
    if index.page_sizes:
        first = (float(index.page_sizes[0][0]), float(index.page_sizes[0][1]))
        last = (float(index.page_sizes[-1][0]), float(index.page_sizes[-1][1]))
    else:
        first = last = A4_SIZE
    return FilePart(
        path=str(index.path),
        fingerprint=index.fingerprint,
        page_count=index.page_count,
        first_size=first,
        last_size=last,
    )


def part_page_count(part: Part) -> int:
    if isinstance(part, BlankPart):
        return 1
    return max(0, part.page_count)


def page_spans(parts: Sequence[Part]) -> list[tuple[int, int]]:
    """1-based inclusive page ranges, in list order. Empty parts get ``(start, start - 1)``."""
    spans: list[tuple[int, int]] = []
    start = 1
    for part in parts:
        count = part_page_count(part)
        end = start + count - 1 if count else start - 1
        spans.append((start, end))
        start += count
    return spans


def source_pdf_page(parts: Sequence[Part], binder_page_0based: int) -> int | None:
    """1-based page inside the source PDF.

    Blank pages and indexes outside the assembled document return ``None``.
    """
    if binder_page_0based < 0:
        return None
    remaining = binder_page_0based
    for part in parts:
        count = part_page_count(part)
        if remaining < count:
            if isinstance(part, BlankPart):
                return None
            return remaining + 1
        remaining -= count
    return None


def blank_size_beside(parts: Sequence[Part], index: int) -> tuple[float, float]:
    """Page size for a blank inserted at ``index`` (0 = before the first item).

    Prefer the previous item's last page, otherwise the next item's first page,
    otherwise A4.
    """
    if index > 0:
        prev = parts[index - 1]
        if isinstance(prev, BlankPart):
            return (prev.width, prev.height)
        return prev.last_size
    if index < len(parts):
        nxt = parts[index]
        if isinstance(nxt, BlankPart):
            return (nxt.width, nxt.height)
        return nxt.first_size
    return A4_SIZE


def composition_fingerprint(parts: Sequence[Part]) -> str:
    """Identity of this arrangement.

    A single PDF and no blanks keeps that file's fingerprint, so saved sessions
    from before multi-file support still match. Any other arrangement hashes
    the order, the file fingerprints, and each blank page's size.
    """
    if len(parts) == 1 and isinstance(parts[0], FilePart):
        return parts[0].fingerprint
    digest = hashlib.sha256()
    digest.update(b"pdfsearchviewer-binder-v1\0")
    for part in parts:
        if isinstance(part, FilePart):
            digest.update(b"F\0")
            digest.update(part.fingerprint.encode("utf-8"))
            digest.update(b"\0")
        else:
            digest.update(b"B\0")
            digest.update(f"{part.width:.3f}x{part.height:.3f}".encode("ascii"))
            digest.update(b"\0")
    return digest.hexdigest()


def composition_key(parts: Sequence[Part]) -> tuple:
    """Comparable key. Same arrangement compares equal; paths are not included."""
    key: list[tuple] = []
    for part in parts:
        if isinstance(part, FilePart):
            key.append(("file", part.fingerprint))
        else:
            key.append(("blank", round(part.width, 3), round(part.height, 3)))
    return tuple(key)


def display_path(parts: Sequence[Part]) -> str:
    files = [part.path for part in parts if isinstance(part, FilePart)]
    if len(parts) == 1 and len(files) == 1:
        return files[0]
    if not files:
        return ""
    return " + ".join(Path(path).name for path in files)


def logical_pages(
    parts: Sequence[Part], indexes: dict[str, DocumentIndex]
) -> list[LogicalPage]:
    pages: list[LogicalPage] = []
    for part in parts:
        if isinstance(part, BlankPart):
            pages.append(
                LogicalPage(width=part.width, height=part.height, path=None, local_page=0)
            )
            continue
        index = indexes[part.fingerprint]
        sizes = index.page_sizes
        for local in range(index.page_count):
            if local < len(sizes):
                width, height = float(sizes[local][0]), float(sizes[local][1])
            else:
                width, height = part.last_size
            pages.append(
                LogicalPage(
                    width=width,
                    height=height,
                    path=part.path,
                    local_page=local,
                )
            )
    return pages


def _shift_char(char: CharInfo, page_base: int, char_base: int) -> CharInfo:
    return CharInfo(
        text=char.text,
        font=char.font,
        size=char.size,
        color=char.color,
        bbox=char.bbox,
        page=char.page + page_base,
        block=char.block,
        line=char.line,
        span=char.span,
        char_index=char.char_index + char_base,
    )


def _shift_span(span: SpanInfo, page_base: int, char_base: int) -> SpanInfo:
    return SpanInfo(
        text=span.text,
        font=span.font,
        size=span.size,
        color=span.color,
        bbox=span.bbox,
        page=span.page + page_base,
        block=span.block,
        line=span.line,
        span=span.span,
        char_start=span.char_start + char_base,
        char_end=span.char_end + char_base,
    )


def assemble_binder(
    parts: Sequence[Part], indexes: dict[str, DocumentIndex]
) -> DocumentIndex:
    """Concatenate indexes in list order. Source indexes are not modified.

    A one-file list returns that index object unchanged. Blank pages add a page
    size and shift later page numbers. Text from separate files is joined with
    the same ``\\n\\n`` page barrier the indexer puts between pages, so a match
    does not cross a file or a blank page unless「允许跨页匹配」is on.
    """
    if len(parts) == 1 and isinstance(parts[0], FilePart):
        return indexes[parts[0].fingerprint]

    chars: list[CharInfo] = []
    spans: list[SpanInfo] = []
    page_sizes: list[tuple[float, float]] = []
    raw_parts: list[str] = []
    stream_map: list[int] = []
    page_base = 0
    char_base = 0

    for part in parts:
        if isinstance(part, BlankPart):
            page_sizes.append((part.width, part.height))
            page_base += 1
            continue
        src = indexes[part.fingerprint]
        if src.raw_text:
            if raw_parts:
                raw_parts.append("\n\n")
                stream_map.extend((-1, -1))
            raw_parts.append(src.raw_text)
            for mapped in src.stream_map:
                stream_map.append(-1 if mapped < 0 else mapped + char_base)
        chars.extend(_shift_char(char, page_base, char_base) for char in src.chars)
        spans.extend(_shift_span(span, page_base, char_base) for span in src.spans)
        page_sizes.extend((float(w), float(h)) for w, h in src.page_sizes)
        page_base += src.page_count
        char_base += len(src.chars)

    return DocumentIndex(
        path=display_path(parts),
        fingerprint=composition_fingerprint(parts),
        page_count=page_base,
        page_sizes=page_sizes,
        chars=chars,
        spans=spans,
        raw_text="".join(raw_parts),
        stream_map=stream_map,
    )
