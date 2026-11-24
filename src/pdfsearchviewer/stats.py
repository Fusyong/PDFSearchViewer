from __future__ import annotations

from dataclasses import dataclass

from .models import Hit
from .normalize import color_to_hex

EMPTY_MARK_LABEL = "标记（空）"
UNMARKED_LABEL = "未标记"


@dataclass
class StatGroup:
    key: str
    label: str
    count: int
    hit_ids: list[int]


def mark_label(mark: str | None) -> str:
    """Group label for one hit's mark. Blank notes share one group."""
    if mark is None:
        return UNMARKED_LABEL
    text = mark.strip()
    return text or EMPTY_MARK_LABEL


def group_hits(hits: list[Hit], by: str) -> list[StatGroup]:
    """
    by: text | normalized | font | size | color | mark
    """
    buckets: dict[str, list[int]] = {}
    labels: dict[str, str] = {}

    for h in hits:
        if by == "text":
            key = h.text
            label = repr(h.text) if h.text != h.text.strip() else h.text
        elif by == "normalized":
            key = h.normalized_text
            label = h.normalized_text
        elif by == "font":
            key = h.font_display
            label = h.font_display
        elif by == "size":
            key = f"{h.size:.2f}"
            label = f"{h.size:.2f} pt"
        elif by == "color":
            key = color_to_hex(h.color)
            label = key
        elif by == "mark":
            label = mark_label(h.mark)
            if h.mark is None:
                key = "\x00"
            else:
                text = h.mark.strip()
                key = "\x01" if not text else "\x02" + text
        else:
            raise ValueError(f"unknown group by: {by}")
        buckets.setdefault(key, []).append(h.hit_id)
        labels[key] = label

    groups = [
        StatGroup(
            key=k,
            label=labels[k],
            count=len(ids),
            hit_ids=sorted(ids),
        )
        for k, ids in buckets.items()
    ]
    # Same order as the hit grid: by the earliest match in each group.
    groups.sort(key=lambda g: g.hit_ids[0] if g.hit_ids else 0)
    return groups


def summary_counts(hits: list[Hit]) -> dict[str, int]:
    return {
        "total": len(hits),
        "unique_text": len({h.text for h in hits}),
        "unique_normalized": len({h.normalized_text for h in hits}),
        "unique_font": len({h.font_display for h in hits}),
        "unique_size": len({round(h.size, 2) for h in hits}),
        "unique_color": len({h.color for h in hits}),
        "marked": sum(1 for h in hits if h.mark is not None),
        "unmarked": sum(1 for h in hits if h.mark is None),
    }
