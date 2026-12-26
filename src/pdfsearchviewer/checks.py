"""Named search setups for prepress checks.

A check is one full set of search-panel parameters. It does not store the
page-number offset: that belongs to the open book. Built-in checks ship with
the app. Copies the user saves go under ``%USERPROFILE%\\.pdfsearchviewer\\checks``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import get_type_hints

from .models import RegionScope

_VERSION = 1
_INVALID_STEM = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_REGION_SCOPES = {scope.value for scope in RegionScope}

# Fields the user can change. Name, note, and storage flags are not parameters.
PARAM_FIELDS: tuple[str, ...] = (
    "pattern",
    "is_regex",
    "case_insensitive",
    "whole_word",
    "collapse_row_col_breaks",
    "dotall",
    "ignore_page_breaks",
    "strip_whitespace",
    "use_style",
    "fonts",
    "size_min",
    "size_max",
    "colors",
    "use_region",
    "region_scope",
    "region_left_x0",
    "region_left_y0",
    "region_left_x1",
    "region_left_y1",
    "region_right_x0",
    "region_right_y0",
    "region_right_x1",
    "region_right_y1",
    "use_page_range",
    "page_from",
    "page_to",
)

FIELD_LABELS: dict[str, str] = {
    "pattern": "搜索式",
    "is_regex": "正则表达式",
    "case_insensitive": "忽略大小写",
    "whole_word": "整词匹配",
    "collapse_row_col_breaks": "拼合同行同列文字",
    "dotall": "允许跨行匹配",
    "ignore_page_breaks": "允许跨页匹配",
    "strip_whitespace": "忽略空白",
    "use_style": "限定样式",
    "fonts": "字体",
    "size_min": "字号 ≥",
    "size_max": "字号 ≤",
    "colors": "字色",
    "use_region": "限定坐标",
    "region_scope": "坐标作用",
    "region_left_x0": "左页 x0",
    "region_left_y0": "左页 y0",
    "region_left_x1": "左页 x1",
    "region_left_y1": "左页 y1",
    "region_right_x0": "右页 x0",
    "region_right_y0": "右页 y0",
    "region_right_x1": "右页 x1",
    "region_right_y1": "右页 y1",
    "use_page_range": "限定页码",
    "page_from": "页码从",
    "page_to": "页码到",
}

REGION_SCOPE_LABELS: tuple[tuple[str, str], ...] = (
    ("全部页（单页浏览）", RegionScope.GLOBAL.value),
    ("书籍（左双右单）", RegionScope.BOOK.value),
    ("对页（1|2、3|4…）", RegionScope.FACING.value),
)

def _resolved_field_types() -> dict[str, type]:
    hints = get_type_hints(CheckParams)
    return {key: hints[key] for key in PARAM_FIELDS}


@dataclass
class CheckParams:
    """One check. Defaults match a freshly opened search panel, not SearchQuery."""

    name: str = ""
    note: str = ""
    pattern: str = ""
    is_regex: bool = True
    case_insensitive: bool = True
    whole_word: bool = False
    collapse_row_col_breaks: bool = True
    dotall: bool = False
    ignore_page_breaks: bool = False
    strip_whitespace: bool = True
    use_style: bool = False
    fonts: str = ""
    size_min: float = 0.0
    size_max: float = 0.0
    colors: str = ""
    use_region: bool = False
    region_scope: str = RegionScope.GLOBAL.value
    region_left_x0: float = 0.0
    region_left_y0: float = 0.0
    region_left_x1: float = 0.0
    region_left_y1: float = 0.0
    region_right_x0: float = 0.0
    region_right_y0: float = 0.0
    region_right_x1: float = 0.0
    region_right_y1: float = 0.0
    use_page_range: bool = False
    page_from: int = 1
    # None means the last page of whichever file is open.
    page_to: int | None = None
    builtin: bool = False
    check_id: str = ""
    path: Path | None = None


_FIELD_TYPES = _resolved_field_types()


def app_defaults() -> CheckParams:
    """Parameter values a new search panel starts with."""
    return CheckParams()


def builtin_presets() -> list[CheckParams]:
    """Shipped checks. Each call returns new objects."""
    return [
        CheckParams(
            name="图表序号形式",
            note="看统计里「-」和「.」是否并存。不查跳号。",
            pattern=r"(?:图|表)\s*\d+\s*[-．.]\s*\d+",
            builtin=True,
            check_id="figure-number-form",
        ),
        CheckParams(
            name="章节序号体例",
            note="看「第一章」和「第1章」是否并存。",
            pattern=r"第(?:\j+|\d+)[章节篇]",
            builtin=True,
            check_id="chapter-number-style",
        ),
        CheckParams(
            name="纪年写法",
            note="看汉字纪年与四位阿拉伯纪年是否并存。",
            pattern=r"(?:\j{2,4}|[0-9〇零]{4})\s*年",
            builtin=True,
            check_id="era-year-style",
        ),
        CheckParams(
            name="“数字+汉字”标题",
            note="看行首「1绪论」「12方法」这类数字紧接汉字的标题写法是否一致。",
            pattern=r"^\d{1,2}\c.*",
            builtin=True,
            check_id="digit-han-title",
        ),
    ]


_STYLE_DETAIL_FIELDS = frozenset({"fonts", "size_min", "size_max", "colors"})
_REGION_DETAIL_FIELDS = frozenset(
    key for key in PARAM_FIELDS if key.startswith("region_")
)
_PAGE_DETAIL_FIELDS = frozenset({"page_from", "page_to"})


def values_equal(key: str, left: object, right: object) -> bool:
    """Compare one parameter. Floats use the spin box's hundredths."""
    if key == "page_to":
        if left is None or right is None:
            return left is None and right is None
        return int(left) == int(right)
    spec = _field_type(key)
    if spec is float:
        return abs(float(left) - float(right)) < 0.001
    return left == right


def diff_fields(
    params: CheckParams, defaults: CheckParams | None = None
) -> set[str]:
    """Parameter names whose values differ from the search-panel defaults.

    Detail fields are ignored while their range switch is off, so leftover
    numbers from the current file are not treated as part of the check.
    """
    base = app_defaults() if defaults is None else defaults
    differed: set[str] = set()
    for key in PARAM_FIELDS:
        if key in _STYLE_DETAIL_FIELDS and not params.use_style:
            continue
        if key in _REGION_DETAIL_FIELDS and not params.use_region:
            continue
        if key in _PAGE_DETAIL_FIELDS and not params.use_page_range:
            continue
        if not values_equal(key, getattr(params, key), getattr(base, key)):
            differed.add(key)
    return differed


def default_checks_dir() -> Path:
    return Path.home() / ".pdfsearchviewer" / "checks"


def safe_stem(name: str) -> str:
    """File stem for a check name. Empty or illegal names become a placeholder."""
    text = _INVALID_STEM.sub("_", name.strip())
    text = text.rstrip(". ")
    if len(text) > 80:
        text = text[:80].rstrip(". ")
    return text or "未命名检查"


def path_for_name(directory: Path, name: str) -> Path:
    return directory / f"{safe_stem(name)}.json"


def check_to_dict(params: CheckParams) -> dict[str, object]:
    """Serialize one check without path / builtin / check_id."""
    payload: dict[str, object] = {
        "version": _VERSION,
        "name": params.name.strip(),
        "note": params.note,
    }
    for key in PARAM_FIELDS:
        payload[key] = getattr(params, key)
    return payload


def params_from_dict(
    data: dict, *, fallback_name: str = "未命名检查"
) -> CheckParams:
    """Build a user check from a saved object. Unknown fields are ignored."""
    if not isinstance(data, dict):
        raise ValueError("检查文件不是对象")
    params = CheckParams(builtin=False)
    name = data.get("name")
    if isinstance(name, str) and name.strip():
        params.name = name.strip()
    else:
        params.name = fallback_name
    note = data.get("note")
    if isinstance(note, str):
        params.note = note
    for key in PARAM_FIELDS:
        if key not in data:
            continue
        # JSON null means "to the last page of the open file".
        if key == "page_to" and data[key] is None:
            params.page_to = None
            continue
        coerced = _coerce(key, data[key])
        if coerced is None:
            continue
        setattr(params, key, coerced)
    # Migrate pre-dual-region files: region_x0..y1 → both sides, global scope.
    if (
        "region_left_x0" not in data
        and "region_x0" in data
        and isinstance(data.get("region_x0"), (int, float))
    ):
        for side in ("left", "right"):
            for axis in ("x0", "y0", "x1", "y1"):
                old = data.get(f"region_{axis}")
                if isinstance(old, (int, float)) and not isinstance(old, bool):
                    setattr(params, f"region_{side}_{axis}", float(old))
        if "region_scope" not in data:
            params.region_scope = RegionScope.GLOBAL.value
    return params


def save_user_check(directory: Path, params: CheckParams) -> Path:
    """Write a user copy. The file name comes from ``params.name``."""
    directory.mkdir(parents=True, exist_ok=True)
    path = path_for_name(directory, params.name)
    text = json.dumps(check_to_dict(params), ensure_ascii=False, indent=2)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text + "\n", encoding="utf-8")
    tmp.replace(path)
    params.path = path
    params.check_id = path.stem
    params.builtin = False
    return path


def load_user_checks(directory: Path) -> list[CheckParams]:
    """Load user copies. Unreadable files are skipped. Sorted by name."""
    if not directory.is_dir():
        return []
    loaded: list[CheckParams] = []
    for path in directory.glob("*.json"):
        try:
            params = read_user_check(path)
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
            continue
        loaded.append(params)
    loaded.sort(key=lambda item: item.name)
    return loaded


def read_user_check(path: Path) -> CheckParams:
    data = json.loads(path.read_text(encoding="utf-8"))
    params = params_from_dict(data, fallback_name=path.stem)
    params.path = path
    params.check_id = path.stem
    params.builtin = False
    return params


def delete_user_check(path: Path) -> None:
    path.unlink()


def export_user_checks(path: Path, checks: list[CheckParams]) -> None:
    """Write a shareable bundle of user checks."""
    if not checks:
        raise ValueError("没有可导出的用户检查")
    payload = {
        "version": _VERSION,
        "checks": [check_to_dict(item) for item in checks],
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text + "\n", encoding="utf-8")
    tmp.replace(path)


def parse_import_payload(data: object) -> list[CheckParams]:
    """Accept a bundle ``{"checks": [...]}`` or a single check object."""
    if not isinstance(data, dict):
        raise ValueError("导入文件必须是 JSON 对象")
    if "checks" in data:
        raw = data["checks"]
        if not isinstance(raw, list) or not raw:
            raise ValueError("导入文件的 checks 必须是非空数组")
        out: list[CheckParams] = []
        for i, item in enumerate(raw):
            if not isinstance(item, dict):
                raise ValueError(f"第 {i + 1} 条检查不是对象")
            out.append(params_from_dict(item, fallback_name=f"未命名检查{i + 1}"))
        return out
    if "pattern" in data or "name" in data:
        return [params_from_dict(data)]
    raise ValueError("无法识别的检查文件格式")


def load_checks_from_file(path: Path) -> list[CheckParams]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return parse_import_payload(data)


@dataclass
class ImportResult:
    written: int = 0
    skipped: int = 0
    overwritten: int = 0


def install_imported_checks(
    directory: Path,
    checks: list[CheckParams],
    *,
    overwrite: bool,
) -> ImportResult:
    """Save imported checks into the user directory.

    When ``overwrite`` is false, existing same-name files are left alone.
    """
    result = ImportResult()
    for item in checks:
        path = path_for_name(directory, item.name)
        existed = path.exists()
        if existed and not overwrite:
            result.skipped += 1
            continue
        save_user_check(directory, item)
        result.written += 1
        if existed:
            result.overwritten += 1
    return result


def _field_type(key: str) -> type:
    # Annotations are strings until resolved; bool must stay bool so JSON
    # false is not dropped as a non-string.
    if key == "page_to":
        return int
    kind = _FIELD_TYPES[key]
    if kind in (bool, int, float, str):
        return kind
    raise KeyError(key)


def _coerce(key: str, value: object) -> object | None:
    """Return a stored parameter value, or None to keep the default."""
    kind = _field_type(key)
    if kind is bool:
        if isinstance(value, bool):
            return value
        return None
    if kind is int:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return int(value)
    if kind is float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value)
    if not isinstance(value, str):
        return None
    if key == "region_scope" and value not in _REGION_SCOPES:
        return None
    return value
