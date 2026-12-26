"""PDF arrangement saved with a search session, so the session can reopen it."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from .binder import BlankPart, FilePart, Part


@dataclass(frozen=True, slots=True)
class SavedFile:
    path: str
    fingerprint: str = ""


@dataclass(frozen=True, slots=True)
class SavedBlank:
    width: float
    height: float


SavedPart = SavedFile | SavedBlank


def source_to_json(parts: Sequence[Part]) -> str:
    payload: list[dict[str, Any]] = []
    for part in parts:
        if isinstance(part, FilePart):
            payload.append(
                {
                    "kind": "file",
                    "path": part.path,
                    "fingerprint": part.fingerprint,
                    "page_count": part.page_count,
                }
            )
        else:
            payload.append(
                {
                    "kind": "blank",
                    "width": part.width,
                    "height": part.height,
                }
            )
    return json.dumps(payload, ensure_ascii=False)


def source_from_json(raw: str | None) -> list[SavedPart] | None:
    if not raw:
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, list) or not payload:
        return None
    parts: list[SavedPart] = []
    for item in payload:
        if not isinstance(item, dict):
            return None
        kind = item.get("kind")
        if kind == "file":
            path = str(item.get("path") or "").strip()
            if not path:
                return None
            parts.append(
                SavedFile(path=path, fingerprint=str(item.get("fingerprint") or ""))
            )
        elif kind == "blank":
            try:
                width = float(item["width"])
                height = float(item["height"])
            except (KeyError, TypeError, ValueError):
                return None
            parts.append(SavedBlank(width=width, height=height))
        else:
            return None
    if not any(isinstance(part, SavedFile) for part in parts):
        return None
    return parts


def source_from_document_path(
    path: str | None, fingerprint: str = ""
) -> list[SavedPart] | None:
    """Older single-file sessions can recover the path from the index cache."""
    text = (path or "").strip()
    if not text or " + " in text:
        return None
    if Path(text).suffix.lower() != ".pdf":
        return None
    return [SavedFile(path=text, fingerprint=fingerprint)]


def source_label(parts: Sequence[SavedPart] | None) -> str:
    if not parts:
        return "未记录文件"
    names = [Path(part.path).name for part in parts if isinstance(part, SavedFile)]
    if not names:
        return "未记录文件"
    if len(names) == 1 and len(parts) == 1:
        return names[0]
    blanks = sum(isinstance(part, SavedBlank) for part in parts)
    label = " + ".join(names)
    if blanks:
        label += f"，空白页 {blanks}"
    return label


def source_tip(parts: Sequence[SavedPart] | None) -> str:
    if not parts:
        return "这条会话没有保存文件路径。打开对应 PDF 后仍可载入命中。"
    lines: list[str] = []
    for part in parts:
        if isinstance(part, SavedFile):
            lines.append(part.path)
        else:
            lines.append(f"空白页 {part.width:.1f}×{part.height:.1f}")
    return "\n".join(lines)


def missing_files(parts: Sequence[SavedPart]) -> list[str]:
    missing: list[str] = []
    for part in parts:
        if isinstance(part, SavedFile) and not Path(part.path).is_file():
            missing.append(part.path)
    return missing
