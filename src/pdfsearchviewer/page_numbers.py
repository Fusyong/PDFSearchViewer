"""Display page ↔ PDF physical page conversion.

Internal storage uses 0-based PDF page indices.
Users see and enter display pages: ``display = pdf_0based + 1 + offset``.
``offset`` is an integer (may be negative) to align with book pagination.
"""

from __future__ import annotations


def to_display_page(pdf_page_0based: int, offset: int = 0) -> int:
    """Convert 0-based PDF page to user-facing book page number."""
    return pdf_page_0based + 1 + offset


def to_pdf_page(display_page: int, offset: int = 0) -> int:
    """Convert user-facing book page number to 0-based PDF page."""
    return display_page - 1 - offset


def spread_left_page(display_page: int) -> int:
    """Even (verso) page number on the left of the spread containing ``display_page``.

    Chinese book convention: even pages on the left, odd (= left + 1) on the right.
    Page 1 sits alone on the right with an empty left (left key 0).
    """
    if display_page % 2 == 0:
        return display_page
    return display_page - 1


def spread_right_page(left_page: int) -> int:
    """Odd (recto) page paired with an even left page (or 0 → 1)."""
    return left_page + 1


def book_spread(display_page: int) -> tuple[int | None, int | None]:
    """Book layout: even left, odd right. Page 1 alone → ``(None, 1)``."""
    left = spread_left_page(display_page)
    right = spread_right_page(left)
    return (left if left >= 1 else None, right if right >= 1 else None)


def facing_spread(display_page: int) -> tuple[int | None, int | None]:
    """Facing layout: consecutive pairs 1|2, 3|4, … (odd left when counting from 1)."""
    if display_page < 1:
        # Still pair around the requested number for negative/zero display pages.
        if display_page % 2 == 1:
            left = display_page
        else:
            left = display_page - 1
    elif display_page % 2 == 1:
        left = display_page
    else:
        left = display_page - 1
    return left, left + 1


def page_spread_side(display_page: int, scope: str) -> str:
    """Return ``\"left\"`` or ``\"right\"`` for *display_page* under a region scope.

    ``global`` is not side-based; callers should not need this. For safety it
    returns ``\"right\"`` (same as a lone cover page in book view).
    """
    if scope == "facing":
        return "left" if display_page % 2 == 1 else "right"
    if scope == "book":
        return "left" if display_page % 2 == 0 else "right"
    return "right"
