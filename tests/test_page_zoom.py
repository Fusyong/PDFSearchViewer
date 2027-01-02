"""Discrete page-browse zoom levels and percent parsing."""

from __future__ import annotations

import pytest

from pdfsearchviewer.page_zoom import (
    MAX_ZOOM,
    MIN_ZOOM,
    clamp_zoom,
    format_zoom_percent,
    next_zoom_step,
    parse_zoom_text,
)


def test_zoom_in_from_actual_goes_to_125():
    kind, zoom = next_zoom_step(1.0, zoom_in=True)
    assert kind == "custom"
    assert zoom == pytest.approx(1.25)


def test_zoom_out_from_actual_goes_to_75():
    kind, zoom = next_zoom_step(1.0, zoom_in=False)
    assert kind == "custom"
    assert zoom == pytest.approx(0.75)


def test_zoom_in_inserts_fit_page_between_levels():
    kind, zoom = next_zoom_step(
        0.80, zoom_in=True, fit_page_zoom=0.87, fit_width_zoom=1.10
    )
    assert kind == "fit_page"
    assert zoom == pytest.approx(0.87)


def test_zoom_in_inserts_fit_width_when_page_is_not_between():
    kind, zoom = next_zoom_step(
        1.0, zoom_in=True, fit_page_zoom=0.87, fit_width_zoom=1.10
    )
    assert kind == "fit_width"
    assert zoom == pytest.approx(1.10)


def test_zoom_out_inserts_fit_width_before_fit_page():
    kind, zoom = next_zoom_step(
        1.25, zoom_in=False, fit_page_zoom=0.87, fit_width_zoom=1.10
    )
    assert kind == "fit_width"
    assert zoom == pytest.approx(1.10)


def test_zoom_stops_at_range_ends():
    kind, zoom = next_zoom_step(MAX_ZOOM, zoom_in=True)
    assert kind == "custom"
    assert zoom == pytest.approx(MAX_ZOOM)
    kind, zoom = next_zoom_step(MIN_ZOOM, zoom_in=False)
    assert kind == "custom"
    assert zoom == pytest.approx(MIN_ZOOM)


def test_parse_zoom_text_accepts_percent_and_clamps():
    assert parse_zoom_text("150") == pytest.approx(1.5)
    assert parse_zoom_text("150%") == pytest.approx(1.5)
    assert parse_zoom_text("66.67") == pytest.approx(0.6667)
    assert parse_zoom_text("  8.33% ") == pytest.approx(MIN_ZOOM)
    assert parse_zoom_text("900") == pytest.approx(MAX_ZOOM)
    assert parse_zoom_text("1") == pytest.approx(MIN_ZOOM)
    assert parse_zoom_text("abc") is None
    assert parse_zoom_text("") is None


def test_format_and_clamp_zoom():
    assert format_zoom_percent(1.0) == "100%"
    assert format_zoom_percent(1.25) == "125%"
    assert format_zoom_percent(0.6667) == "66.67%"
    assert clamp_zoom(0.01) == pytest.approx(MIN_ZOOM)
    assert clamp_zoom(20) == pytest.approx(MAX_ZOOM)
