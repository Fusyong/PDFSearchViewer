"""Discrete page-browse zoom levels, matching SumatraPDF defaults.

Custom zoom is stored as a factor (1.0 = 100%). The allowed custom range is
8.33%–800%: the SumatraPDF list, capped so a full-page raster stays manageable.
"""

from __future__ import annotations

# SumatraPDF default ZoomLevels, truncated at 800%.
ZOOM_PERCENTS: tuple[float, ...] = (
    8.33,
    12.5,
    18.0,
    25.0,
    33.33,
    50.0,
    66.67,
    75.0,
    100.0,
    125.0,
    150.0,
    200.0,
    300.0,
    400.0,
    600.0,
    800.0,
)

MIN_ZOOM_PERCENT = ZOOM_PERCENTS[0]
MAX_ZOOM_PERCENT = ZOOM_PERCENTS[-1]
MIN_ZOOM = MIN_ZOOM_PERCENT / 100.0
MAX_ZOOM = MAX_ZOOM_PERCENT / 100.0

# SumatraPDF uses 0.01 percentage points when comparing zoom values.
_PERCENT_FUZZ = 0.01


def clamp_zoom(zoom: float) -> float:
    """Clamp a zoom factor to the custom range."""
    try:
        value = float(zoom)
    except (TypeError, ValueError):
        return 1.0
    if value != value:  # NaN
        return 1.0
    return min(MAX_ZOOM, max(MIN_ZOOM, value))


def zoom_to_percent(zoom: float) -> float:
    return float(zoom) * 100.0


def percent_to_zoom(percent: float) -> float:
    return float(percent) / 100.0


def format_zoom_percent(zoom: float) -> str:
    """Toolbar text such as ``100%`` or ``66.67%``."""
    percent = zoom_to_percent(zoom)
    if abs(percent - round(percent)) < 0.005:
        return f"{int(round(percent))}%"
    text = f"{percent:.2f}".rstrip("0").rstrip(".")
    return f"{text}%"


def parse_zoom_text(text: str) -> float | None:
    """Parse ``150``, ``150%`` or ``66.67`` into a clamped zoom factor.

    Returns ``None`` when the text is not a number.
    """
    raw = (text or "").strip().replace("％", "%")
    if raw.endswith("%"):
        raw = raw[:-1].strip()
    if not raw:
        return None
    try:
        percent = float(raw)
    except ValueError:
        return None
    if percent != percent:
        return None
    return clamp_zoom(percent_to_zoom(percent))


def next_zoom_step(
    current_zoom: float,
    *,
    zoom_in: bool,
    fit_page_zoom: float | None = None,
    fit_width_zoom: float | None = None,
) -> tuple[str, float]:
    """Next discrete step from ``current_zoom``.

    Returns ``("fit_page"|"fit_width"|"custom", zoom_factor)``.
    Fit Page and Fit Width are inserted when they lie between the current
    zoom and the next listed level, matching SumatraPDF ``GetNextZoomStep``.
    """
    curr = zoom_to_percent(current_zoom)
    page_pct = (
        zoom_to_percent(fit_page_zoom) if fit_page_zoom is not None else None
    )
    width_pct = (
        zoom_to_percent(fit_width_zoom) if fit_width_zoom is not None else None
    )

    if zoom_in:
        new_pct = MAX_ZOOM_PERCENT
        for level in ZOOM_PERCENTS:
            if level - _PERCENT_FUZZ > curr:
                new_pct = level
                break
        if (
            page_pct is not None
            and curr + _PERCENT_FUZZ < page_pct < new_pct - _PERCENT_FUZZ
        ):
            return "fit_page", percent_to_zoom(page_pct)
        if (
            width_pct is not None
            and curr + _PERCENT_FUZZ < width_pct < new_pct - _PERCENT_FUZZ
        ):
            return "fit_width", percent_to_zoom(width_pct)
        return "custom", clamp_zoom(percent_to_zoom(new_pct))

    new_pct = MIN_ZOOM_PERCENT
    for level in reversed(ZOOM_PERCENTS):
        if level + _PERCENT_FUZZ < curr:
            new_pct = level
            break
    if (
        width_pct is not None
        and page_pct is not None
        and new_pct + _PERCENT_FUZZ < width_pct < curr - _PERCENT_FUZZ
        and abs(width_pct - page_pct) > _PERCENT_FUZZ
    ):
        return "fit_width", percent_to_zoom(width_pct)
    if (
        page_pct is not None
        and new_pct + _PERCENT_FUZZ < page_pct < curr - _PERCENT_FUZZ
    ):
        return "fit_page", percent_to_zoom(page_pct)
    return "custom", clamp_zoom(percent_to_zoom(new_pct))
