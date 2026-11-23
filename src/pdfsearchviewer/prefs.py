"""Persistent application preferences under ``~/.pdfsearchviewer``."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from .search_engine import DEFAULT_MAX_HITS, DEFAULT_MAX_RAW_HITS

_VERSION = 1
MIN_MAX_HITS = 100
MAX_MAX_HITS = 100_000
_MAX_RAW_CAP = 500_000


@dataclass
class AppPrefs:
    """User-tunable options. Defaults match a fresh install."""

    max_hits: int = DEFAULT_MAX_HITS

    def clamped(self) -> AppPrefs:
        return AppPrefs(max_hits=_clamp_max_hits(self.max_hits))

    def max_raw_hits(self) -> int:
        """Absolute scan ceiling derived from ``max_hits``."""
        return min(_MAX_RAW_CAP, max(DEFAULT_MAX_RAW_HITS, self.max_hits * 50))


def default_prefs_path() -> Path:
    return Path.home() / ".pdfsearchviewer" / "settings.json"


def _clamp_max_hits(value: int) -> int:
    return max(MIN_MAX_HITS, min(MAX_MAX_HITS, int(value)))


def load_prefs(path: Path | None = None) -> AppPrefs:
    target = path if path is not None else default_prefs_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return AppPrefs()
    if not isinstance(data, dict):
        return AppPrefs()
    raw = data.get("max_hits", DEFAULT_MAX_HITS)
    try:
        max_hits = int(raw)
    except (TypeError, ValueError):
        max_hits = DEFAULT_MAX_HITS
    return AppPrefs(max_hits=max_hits).clamped()


def save_prefs(prefs: AppPrefs, path: Path | None = None) -> Path:
    target = path if path is not None else default_prefs_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    cleaned = prefs.clamped()
    payload = {"version": _VERSION, **asdict(cleaned)}
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(text + "\n", encoding="utf-8")
    tmp.replace(target)
    return target
