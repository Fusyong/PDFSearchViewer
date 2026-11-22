"""Checks: defaults, presets, saved copies, and the parameter dialog."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from pdfsearchviewer.checks import (
    CheckParams,
    app_defaults,
    builtin_presets,
    delete_user_check,
    diff_fields,
    export_user_checks,
    install_imported_checks,
    load_checks_from_file,
    load_user_checks,
    parse_import_payload,
    path_for_name,
    safe_stem,
    save_user_check,
)
from pdfsearchviewer.models import StyleMatchMode
from pdfsearchviewer.page_numbers import to_pdf_page
from pdfsearchviewer.regex_locale import expand_locale_escapes
from pdfsearchviewer.ui.check_dialog import CheckDialog
from pdfsearchviewer.ui.main_window import MainWindow
from pdfsearchviewer.ui.search_panel import SearchPanel


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_builtin_presets_differ_only_by_pattern():
    assert [item.name for item in builtin_presets()] == [
        "图表序号形式",
        "章节序号体例",
        "纪年写法",
    ]
    for preset in builtin_presets():
        assert preset.builtin
        assert diff_fields(preset) == {"pattern"}
        re.compile(expand_locale_escapes(preset.pattern))


def test_diff_fields_ignores_unchanged_flags():
    params = app_defaults()
    params.pattern = "图"
    params.whole_word = True
    assert diff_fields(params) == {"pattern", "whole_word"}


def test_user_check_roundtrip(tmp_path: Path):
    params = CheckParams(
        name="自定义检查",
        note="看字体是否分叉",
        pattern="第",
        is_regex=False,
        case_insensitive=False,
        whole_word=True,
        dotall=False,
        strip_whitespace=False,
        use_style=True,
        fonts="宋体, 黑体",
        size_min=10.5,
        size_max=12.0,
        colors="#112233",
        match_mode=StyleMatchMode.ALL.value,
        use_region=True,
        region_left_x0=1.0,
        region_left_y0=2.5,
        region_left_x1=30.0,
        region_left_y1=40.0,
        region_right_x0=1.0,
        region_right_y0=2.5,
        region_right_x1=30.0,
        region_right_y1=40.0,
        use_page_range=True,
        page_from=3,
        page_to=8,
    )
    path = save_user_check(tmp_path, params)
    assert path == path_for_name(tmp_path, "自定义检查")
    loaded = load_user_checks(tmp_path)
    assert len(loaded) == 1
    got = loaded[0]
    assert got.name == params.name
    assert got.note == params.note
    assert not got.builtin
    assert got.path == path
    for key in (
        "pattern",
        "is_regex",
        "case_insensitive",
        "whole_word",
        "dotall",
        "ignore_page_breaks",
        "strip_whitespace",
        "use_style",
        "fonts",
        "colors",
        "match_mode",
        "use_region",
        "use_page_range",
        "page_from",
        "page_to",
    ):
        assert getattr(got, key) == getattr(params, key)
    assert got.size_min == pytest.approx(10.5)
    assert got.region_left_y0 == pytest.approx(2.5)

    # Legacy single-region files still load into both sides.
    legacy = {
        "version": 1,
        "name": "旧坐标",
        "note": "",
        "pattern": "a",
        "use_region": True,
        "region_x0": 5,
        "region_y0": 6,
        "region_x1": 7,
        "region_y1": 8,
    }
    (tmp_path / "旧坐标.json").write_text(
        __import__("json").dumps(legacy, ensure_ascii=False), encoding="utf-8"
    )
    legacy_loaded = [c for c in load_user_checks(tmp_path) if c.name == "旧坐标"]
    assert len(legacy_loaded) == 1
    assert legacy_loaded[0].region_left_x0 == pytest.approx(5.0)
    assert legacy_loaded[0].region_right_y1 == pytest.approx(8.0)
    assert legacy_loaded[0].region_scope == "global"

    (tmp_path / "坏的.json").write_text("{", encoding="utf-8")
    (tmp_path / "不是对象.json").write_text("[]", encoding="utf-8")
    assert sorted(item.name for item in load_user_checks(tmp_path)) == [
        "旧坐标",
        "自定义检查",
    ]

    delete_user_check(path)
    delete_user_check(legacy_loaded[0].path)
    assert load_user_checks(tmp_path) == []


def test_safe_stem_strips_illegal_characters():
    assert safe_stem('  图表/序号:检查  ') == "图表_序号_检查"
    assert safe_stem("   ") == "未命名检查"


def test_export_import_bundle_and_single(tmp_path: Path):
    first = CheckParams(name="甲", pattern="图", whole_word=True)
    second = CheckParams(name="乙", pattern="表", is_regex=False)
    save_user_check(tmp_path / "src", first)
    save_user_check(tmp_path / "src", second)
    bundle = tmp_path / "bundle.json"
    export_user_checks(bundle, load_user_checks(tmp_path / "src"))
    payload = json.loads(bundle.read_text(encoding="utf-8"))
    assert payload["version"] == 1
    assert [item["name"] for item in payload["checks"]] == ["乙", "甲"]

    dest = tmp_path / "dest"
    imported = load_checks_from_file(bundle)
    result = install_imported_checks(dest, imported, overwrite=False)
    assert result.written == 2
    assert [item.name for item in load_user_checks(dest)] == ["乙", "甲"]
    assert load_user_checks(dest)[1].whole_word is True

    # A single-check object (not a bundle) also imports.
    one_path = tmp_path / "single-check.json"
    one_path.write_text(
        json.dumps(
            {
                "version": 1,
                "name": "丙",
                "note": "",
                "pattern": "章",
                "is_regex": True,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    assert [item.name for item in load_checks_from_file(one_path)] == ["丙"]

    conflict = install_imported_checks(
        dest,
        [CheckParams(name="甲", pattern="图改")],
        overwrite=False,
    )
    assert conflict.written == 0
    assert conflict.skipped == 1
    assert load_user_checks(dest)[1].pattern == "图"

    overwritten = install_imported_checks(
        dest,
        [CheckParams(name="甲", pattern="图改")],
        overwrite=True,
    )
    assert overwritten.written == 1
    assert overwritten.overwritten == 1
    assert load_user_checks(dest)[1].pattern == "图改"

    with pytest.raises(ValueError):
        export_user_checks(tmp_path / "empty.json", [])
    with pytest.raises(ValueError):
        parse_import_payload([])
    with pytest.raises(ValueError):
        parse_import_payload({"checks": []})


def test_apply_check_writes_search_and_keeps_offset(qapp, tmp_path: Path):
    panel = SearchPanel(recent_path=tmp_path / "recent.json")
    panel.page_offset.setValue(4)
    panel.set_page_count(20)
    end_before = panel.page_to.value()

    preset = builtin_presets()[0]
    panel.apply_check(preset)
    assert panel.page_offset_value() == 4
    assert panel.page_to.value() == end_before
    assert not panel.use_page_range.isChecked()
    query = panel.build_search_query()
    assert query.pattern == preset.pattern
    assert query.is_regex
    assert query.case_insensitive
    assert query.dotall
    assert query.normalize.strip_whitespace
    assert not query.normalize.ignore_page_breaks
    assert not query.whole_word

    custom = CheckParams(
        pattern="图",
        is_regex=False,
        case_insensitive=False,
        whole_word=True,
        dotall=False,
        ignore_page_breaks=True,
        strip_whitespace=False,
        use_style=True,
        fonts="宋体, 黑体",
        size_min=10.5,
        size_max=0.0,
        colors="#112233, #00ff00",
        match_mode=StyleMatchMode.ALL.value,
        use_region=True,
        region_left_x0=1,
        region_left_y0=2,
        region_left_x1=30,
        region_left_y1=40,
        region_right_x0=1,
        region_right_y0=2,
        region_right_x1=30,
        region_right_y1=40,
        use_page_range=True,
        page_from=3,
        page_to=8,
    )
    panel.apply_check(custom)
    assert panel.page_offset_value() == 4
    query = panel.build_search_query()
    assert query.pattern == "图"
    assert not query.is_regex
    assert not query.case_insensitive
    assert query.whole_word
    assert not query.dotall
    assert query.normalize.ignore_page_breaks
    assert not query.normalize.strip_whitespace
    assert not query.normalize.collapse_single_newlines
    style, page_from, page_to = panel.presentation_filters()
    assert style.fonts == ["宋体", "黑体"]
    assert style.size_min == pytest.approx(10.5)
    assert style.size_max is None
    assert style.colors == [0x112233, 0x00FF00]
    assert style.match_mode == StyleMatchMode.ALL
    assert style.region == (1.0, 2.0, 30.0, 40.0)
    assert style.region_left == (1.0, 2.0, 30.0, 40.0)
    assert style.region_right == (1.0, 2.0, 30.0, 40.0)
    assert page_from == max(0, to_pdf_page(3, 4))
    assert page_to == max(0, to_pdf_page(8, 4))


def test_dialog_marks_nondefaults_and_starts_collapsed(qapp, tmp_path: Path):
    preset = builtin_presets()[1]
    dialog = CheckDialog(preset, checks_dir=tmp_path)
    try:
        assert dialog.marked_fields() == {"pattern"}
        assert not dialog.same_section_expanded()
        assert dialog._rows["pattern"].parent() is dialog._diff_host
        dialog._rows["whole_word"].editor.setChecked(True)
        assert "whole_word" in dialog.marked_fields()
        assert dialog._rows["whole_word"].parent() is dialog._diff_host
        dialog._rows["pattern"].editor.setText("")
        assert "pattern" not in dialog.marked_fields()
        dialog._note.setPlainText("改过的说明")
        path = dialog.write_copy("章节副本")
        assert path.exists()
        saved = json.loads(path.read_text(encoding="utf-8"))
        assert saved["name"] == "章节副本"
        assert saved["note"] == "改过的说明"
        assert saved["whole_word"] is True
        assert saved["pattern"] == ""
    finally:
        dialog.close()


def test_toolbar_hidden_until_view_menu(qapp, tmp_path: Path):
    window = MainWindow(
        cache_path=tmp_path / "cache.sqlite3",
        checks_dir=tmp_path / "checks",
    )
    try:
        assert window._toolbar.isHidden()
        assert not window._show_toolbar_act.isChecked()
        names = [
            action.text()
            for action in window.menuBar().actions()
        ]
        assert names[:5] == ["文件", "专项检查", "视图", "编辑", "帮助"]
        check_names = [
            action.text()
            for action in window._checks_menu.actions()
            if action.text()
        ]
        assert check_names[:3] == ["图表序号形式", "章节序号体例", "纪年写法"]
        assert "导出用户检查…" in check_names
        assert "导入用户检查…" in check_names
        export_act = next(
            action
            for action in window._checks_menu.actions()
            if action.text() == "导出用户检查…"
        )
        assert not export_act.isEnabled()
        window._show_toolbar_act.setChecked(True)
        assert not window._toolbar.isHidden()
        window._toolbar.setVisible(False)
        assert window._toolbar.isHidden()
        assert not window._show_toolbar_act.isChecked()
    finally:
        window.close()
        window.cache.close()
