"""Application preferences for hit-cap and related options."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from pdfsearchviewer.prefs import (
    MAX_MAX_HITS,
    MIN_MAX_HITS,
    AppPrefs,
    load_prefs,
    save_prefs,
)
from pdfsearchviewer.search_engine import DEFAULT_MAX_HITS
from pdfsearchviewer.ui.main_window import MainWindow
from pdfsearchviewer.ui.settings_dialog import SettingsDialog


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_prefs_roundtrip_and_clamp(tmp_path):
    path = tmp_path / "settings.json"
    assert load_prefs(path).max_hits == DEFAULT_MAX_HITS

    save_prefs(AppPrefs(max_hits=3500), path)
    assert load_prefs(path).max_hits == 3500

    save_prefs(AppPrefs(max_hits=1), path)
    assert load_prefs(path).max_hits == MIN_MAX_HITS

    save_prefs(AppPrefs(max_hits=10**9), path)
    assert load_prefs(path).max_hits == MAX_MAX_HITS

    prefs = AppPrefs(max_hits=500)
    assert prefs.max_raw_hits() >= prefs.max_hits


def test_settings_dialog_writes_prefs(qapp, tmp_path):
    path = tmp_path / "settings.json"
    window = MainWindow(
        cache_path=tmp_path / "cache.sqlite3",
        checks_dir=tmp_path / "checks",
        prefs_path=path,
    )
    try:
        assert window._hit_limit() == DEFAULT_MAX_HITS
        dialog = SettingsDialog(window.prefs, window)
        dialog.max_hits.setValue(2500)
        assert dialog.result_prefs().max_hits == 2500
        window.prefs = dialog.result_prefs()
        save_prefs(window.prefs, path)
        assert load_prefs(path).max_hits == 2500
        assert window.open_settings  # callable
    finally:
        window.close()
        window.cache.close()
