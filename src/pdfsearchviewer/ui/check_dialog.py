"""Confirm or adjust a check's parameters before searching."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .fields import hide_spin_buttons, run_on_return
from ..checks import (
    FIELD_LABELS,
    PARAM_FIELDS,
    REGION_SCOPE_LABELS,
    CheckParams,
    delete_user_check,
    diff_fields,
    path_for_name,
)

_MARK_COLOR = "#9a6700"
_SEARCH_OPTION_FIELDS = (
    "is_regex",
    "case_insensitive",
    "whole_word",
    "strip_whitespace",
    "collapse_row_col_breaks",
    "dotall",
    "ignore_page_breaks",
)
_STYLE_DETAIL_FIELDS = ("fonts", "size_min", "size_max", "colors")
_REGION_AXES = ("x0", "y0", "x1", "y1")


class _FieldRow(QWidget):
    def __init__(self, title: str, editor: QWidget):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.marker = QLabel("")
        self.marker.setFixedWidth(16)
        self.marker.setStyleSheet(f"color: {_MARK_COLOR}; font-weight: 600;")
        self.title = QLabel(title)
        self.title.setMinimumWidth(72)
        self.editor = editor
        self._base_title = title
        layout.addWidget(self.marker)
        layout.addWidget(self.title)
        layout.addWidget(editor, stretch=1)

    def use_editor_label(self) -> None:
        """Put the field name on the checkbox itself, as on the search panel."""
        self.title.hide()
        self.marker.hide()
        if isinstance(self.editor, QCheckBox):
            self.editor.setText(self._base_title)

    def set_marked(self, marked: bool) -> None:
        self.marker.setText("＊" if marked else "")
        style = f"color: {_MARK_COLOR}; font-weight: 600;" if marked else ""
        self.title.setStyleSheet(style)
        if isinstance(self.editor, QCheckBox) and self.editor.text():
            prefix = "＊ " if marked else ""
            self.editor.setText(prefix + self._base_title)
            self.editor.setStyleSheet(style)


class CheckDialog(QDialog):
    """Show every parameter in the same groups as the search panel."""

    saved = Signal()

    def __init__(
        self,
        params: CheckParams,
        parent=None,
        *,
        last_page: int | None = None,
    ):
        super().__init__(parent)
        self._source = params
        self._source_path = params.path
        self._last_page = last_page
        self._diff_keys: set[str] = set()
        self._rows: dict[str, _FieldRow] = {}
        self._result_params: CheckParams | None = None

        self.setWindowTitle(f"专项检查 — {params.name}")
        self.resize(560, 820)

        root = QVBoxLayout(self)
        title = QLabel(params.name)
        title.setStyleSheet("font-weight: 600;")
        root.addWidget(title)

        self._note = QPlainTextEdit()
        self._note.setPlaceholderText("说明")
        self._note.setPlainText(params.note)
        self._note.setFixedHeight(56)
        root.addWidget(self._note)

        legend = QLabel("＊ 与默认不同")
        legend.setStyleSheet(f"color: {_MARK_COLOR};")
        root.addWidget(legend)

        bounds_hint = QLabel(
            "样式、坐标、页码是匹配范围，和检索式一起决定命中。点「检索」后才会搜索。"
        )
        bounds_hint.setWordWrap(True)
        bounds_hint.setStyleSheet("color: #666666;")
        root.addWidget(bounds_hint)

        self._build_rows(params)

        self._groups = [
            self._build_search_group(),
            self._build_style_group(),
            self._build_region_group(),
            self._build_page_group(),
        ]
        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        for group in self._groups:
            body_layout.addWidget(group)
        body_layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(body)
        root.addWidget(scroll, stretch=1)

        self._sync_dependent_editors()
        self._refresh_marks()

        buttons = QHBoxLayout()
        self._delete_btn = QPushButton("删除")
        self._delete_btn.setVisible(not params.builtin and params.path is not None)
        self._delete_btn.clicked.connect(self._delete)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        search_btn = QPushButton("检索")
        search_btn.setDefault(True)
        search_btn.clicked.connect(self._search)
        buttons.addWidget(self._delete_btn)
        buttons.addStretch(1)
        buttons.addWidget(cancel_btn)
        buttons.addWidget(search_btn)
        root.addLayout(buttons)

    def result_params(self) -> CheckParams | None:
        """Parameters accepted for a search. None unless the user chose 检索."""
        return self._result_params

    def marked_fields(self) -> set[str]:
        return set(self._diff_keys)

    def group_titles(self) -> list[str]:
        return [box.title() for box in self._groups]

    def current_params(self) -> CheckParams:
        params = CheckParams(
            name=self._source.name,
            note=self._note.toPlainText().strip(),
            builtin=self._source.builtin,
            check_id=self._source.check_id,
            path=self._source_path,
        )
        for key, row in self._rows.items():
            setattr(params, key, _read_editor(key, row.editor))
        if self._page_to_end.isChecked():
            params.page_to = None
        return params

    def _build_rows(self, params: CheckParams) -> None:
        for key in PARAM_FIELDS:
            editor = _make_editor(key)
            value = getattr(params, key)
            if key == "page_to" and value is None and self._last_page is not None:
                value = self._last_page
            _write_editor(key, editor, value)
            row = _FieldRow(FIELD_LABELS[key], editor)
            if isinstance(editor, QCheckBox):
                row.use_editor_label()
            self._rows[key] = row
            _connect_editor(editor, lambda _value=None, field=key: self._on_field_edited(field))
            if isinstance(editor, (QSpinBox, QDoubleSpinBox)):
                run_on_return(editor, self._search)
        self._page_to_end = QCheckBox("到末页")
        self._page_to_end.setToolTip(
            "结束页随当前打开文件的最后一页，换书后仍然适用。"
        )
        self._page_to_end.setChecked(params.page_to is None)
        self._page_to_end.toggled.connect(self._on_page_to_end_toggled)

    def _build_search_group(self) -> QGroupBox:
        box = QGroupBox("搜索")
        layout = QVBoxLayout(box)
        layout.addWidget(self._rows["pattern"])
        options = QGridLayout()
        for index, key in enumerate(_SEARCH_OPTION_FIELDS):
            options.addWidget(self._rows[key], index // 2, index % 2)
        layout.addLayout(options)
        return box

    def _build_style_group(self) -> QGroupBox:
        box = QGroupBox("样式范围")
        box.setToolTip(
            "匹配范围。勾选后只在符合字体、字号、字色的文字上搜索。"
        )
        layout = QVBoxLayout(box)
        layout.addWidget(self._rows["use_style"])
        for key in _STYLE_DETAIL_FIELDS:
            layout.addWidget(self._rows[key])
        return box

    def _build_region_group(self) -> QGroupBox:
        box = QGroupBox("坐标范围")
        box.setToolTip("匹配范围。勾选后只在矩形内的文字上搜索。")
        layout = QVBoxLayout(box)
        layout.addWidget(self._rows["use_region"])
        layout.addWidget(self._rows["region_scope"])
        grid = QGridLayout()
        grid.addWidget(QLabel("左页"), 0, 1)
        grid.addWidget(QLabel("右页"), 0, 2)
        for row, axis in enumerate(_REGION_AXES, start=1):
            axis_label = QLabel(axis)
            axis_label.setAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            grid.addWidget(axis_label, row, 0)
            left = self._rows[f"region_left_{axis}"]
            right = self._rows[f"region_right_{axis}"]
            left.title.hide()
            right.title.hide()
            left.marker.hide()
            right.marker.hide()
            grid.addWidget(left, row, 1)
            grid.addWidget(right, row, 2)
        layout.addLayout(grid)
        hint = QLabel("坐标按 PDF 点保存。页面尺寸不同的文件可能需要重新框选。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #666666;")
        layout.addWidget(hint)
        return box

    def _build_page_group(self) -> QGroupBox:
        box = QGroupBox("页码")
        box.setToolTip("「限定页码」属于匹配范围，只在指定图书页码上搜索。")
        layout = QVBoxLayout(box)
        layout.addWidget(self._rows["use_page_range"])
        self._rows["page_from"].title.setText("从")
        self._rows["page_to"].title.setText("到")
        self._rows["page_from"].title.setMinimumWidth(20)
        self._rows["page_to"].title.setMinimumWidth(20)
        page_row = QHBoxLayout()
        page_row.addWidget(self._rows["page_from"])
        page_row.addWidget(self._rows["page_to"])
        page_row.addWidget(self._page_to_end)
        page_row.addStretch(1)
        layout.addLayout(page_row)
        hint = QLabel("「到末页」使用当前文件的最后一页，不把某一本书的末页码写进检查。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #666666;")
        layout.addWidget(hint)
        return box

    def _on_field_edited(self, key: str) -> None:
        if key in {"use_style", "use_region", "use_page_range"}:
            self._sync_dependent_editors()
        if key == "page_to" and self._page_to_end.isChecked():
            self._page_to_end.blockSignals(True)
            self._page_to_end.setChecked(False)
            self._page_to_end.blockSignals(False)
            self._sync_dependent_editors()
        self._refresh_marks()

    def _on_page_to_end_toggled(self, _checked: bool) -> None:
        self._sync_dependent_editors()
        self._refresh_marks()

    def _sync_dependent_editors(self) -> None:
        style_on = bool(_read_editor("use_style", self._rows["use_style"].editor))
        region_on = bool(_read_editor("use_region", self._rows["use_region"].editor))
        page_on = bool(_read_editor("use_page_range", self._rows["use_page_range"].editor))
        for key in _STYLE_DETAIL_FIELDS:
            self._rows[key].editor.setEnabled(style_on)
        self._rows["region_scope"].editor.setEnabled(region_on)
        for side in ("left", "right"):
            for axis in _REGION_AXES:
                self._rows[f"region_{side}_{axis}"].editor.setEnabled(region_on)
        self._rows["page_from"].editor.setEnabled(page_on)
        self._page_to_end.setEnabled(page_on)
        self._rows["page_to"].editor.setEnabled(
            page_on and not self._page_to_end.isChecked()
        )

    def _refresh_marks(self) -> None:
        differed = diff_fields(self.current_params())
        self._diff_keys = differed
        for key in PARAM_FIELDS:
            self._rows[key].set_marked(key in differed)
        # Coordinate editors hide their own titles; mark the left cell of a changed axis.
        for axis in _REGION_AXES:
            marked = (
                f"region_left_{axis}" in differed or f"region_right_{axis}" in differed
            )
            left = self._rows[f"region_left_{axis}"]
            left.marker.setVisible(True)
            left.set_marked(marked)

    def _search(self) -> None:
        params = self.current_params()
        if not params.pattern.strip():
            QMessageBox.information(self, "专项检查", "请输入搜索式")
            return
        self._result_params = params
        self.accept()

    def _delete(self) -> None:
        if self._source.builtin or self._source_path is None:
            return
        answer = QMessageBox.question(
            self,
            "删除检查",
            f"删除「{self._source.name}」？预置检查不受影响。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_user_check(self._source_path)
        except OSError as exc:
            QMessageBox.warning(self, "删除检查", str(exc))
            return
        self.saved.emit()
        self.reject()


def prompt_save_check_name(
    parent,
    checks_dir: Path,
    *,
    suggestion: str,
    title: str = "另存为",
) -> str | None:
    """Ask for a check name. None means the user cancelled or the name is unusable."""
    name, ok = QInputDialog.getText(parent, title, "名称：", text=suggestion)
    if not ok:
        return None
    name = name.strip()
    if not name:
        QMessageBox.warning(parent, title, "请填写名称")
        return None
    path = path_for_name(checks_dir, name)
    if path.exists():
        answer = QMessageBox.question(
            parent,
            title,
            f"已有同名检查「{name}」，是否覆盖？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return None
    return name


def _make_editor(key: str) -> QWidget:
    if key == "region_scope":
        scope = QComboBox()
        for label, value in REGION_SCOPE_LABELS:
            scope.addItem(label, value)
        return scope
    if key in {
        "is_regex",
        "case_insensitive",
        "whole_word",
        "collapse_row_col_breaks",
        "dotall",
        "ignore_page_breaks",
        "strip_whitespace",
        "use_style",
        "use_region",
        "use_page_range",
    }:
        return QCheckBox()
    if key in {"page_from", "page_to"}:
        spin = QSpinBox()
        hide_spin_buttons(spin)
        spin.setRange(-99999, 99999)
        return spin
    if key in {"size_min", "size_max"}:
        spin_f = QDoubleSpinBox()
        hide_spin_buttons(spin_f)
        spin_f.setRange(0, 200)
        spin_f.setSpecialValueText("不限")
        spin_f.setDecimals(2)
        return spin_f
    if key.startswith("region_") and key != "region_scope":
        region = QDoubleSpinBox()
        hide_spin_buttons(region)
        region.setRange(-10000, 10000)
        region.setDecimals(2)
        region.setSingleStep(1.0)
        return region
    edit = QLineEdit()
    if key == "fonts":
        edit.setPlaceholderText("字体名子串，逗号分隔")
    elif key == "colors":
        edit.setPlaceholderText("如 #000000，逗号分隔")
    elif key == "pattern":
        edit.setPlaceholderText("正则或普通文本")
    return edit


def _write_editor(key: str, editor: QWidget, value: object) -> None:
    if isinstance(editor, QCheckBox):
        editor.setChecked(bool(value))
        return
    if isinstance(editor, QComboBox):
        index = editor.findData(value)
        editor.setCurrentIndex(index if index >= 0 else 0)
        return
    if isinstance(editor, QSpinBox):
        editor.setValue(1 if value is None else int(value))
        return
    if isinstance(editor, QDoubleSpinBox):
        editor.setValue(float(value))
        return
    if isinstance(editor, QLineEdit):
        editor.setText(str(value))


def _read_editor(key: str, editor: QWidget) -> object:
    if isinstance(editor, QCheckBox):
        return editor.isChecked()
    if isinstance(editor, QComboBox):
        data = editor.currentData()
        return data if isinstance(data, str) else ""
    if isinstance(editor, QSpinBox):
        return int(editor.value())
    if isinstance(editor, QDoubleSpinBox):
        return float(editor.value())
    if isinstance(editor, QLineEdit):
        return editor.text()
    raise TypeError(key)


def _connect_editor(editor: QWidget, callback) -> None:
    if isinstance(editor, QCheckBox):
        editor.toggled.connect(callback)
    elif isinstance(editor, QComboBox):
        editor.currentIndexChanged.connect(callback)
    elif isinstance(editor, (QSpinBox, QDoubleSpinBox)):
        editor.valueChanged.connect(callback)
    elif isinstance(editor, QLineEdit):
        editor.textChanged.connect(callback)
