"""Confirm or adjust a check's parameters before searching."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .fields import hide_spin_buttons, run_on_return
from ..checks import (
    FIELD_LABELS,
    MATCH_MODE_LABELS,
    PARAM_FIELDS,
    REGION_SCOPE_LABELS,
    CheckParams,
    delete_user_check,
    diff_fields,
    path_for_name,
    save_user_check,
)


class _FieldRow(QWidget):
    def __init__(self, title: str, editor: QWidget):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.marker = QLabel("")
        self.marker.setFixedWidth(52)
        self.marker.setStyleSheet("color: #9a6700; font-weight: 600;")
        self.title = QLabel(title)
        self.title.setMinimumWidth(108)
        self.editor = editor
        layout.addWidget(self.marker)
        layout.addWidget(self.title)
        layout.addWidget(editor, stretch=1)

    def set_marked(self, marked: bool) -> None:
        self.marker.setText("非默认" if marked else "")


class CheckDialog(QDialog):
    """Show every parameter. Rows that match the panel defaults start folded."""

    saved = Signal()

    def __init__(
        self,
        params: CheckParams,
        *,
        checks_dir: Path,
        parent=None,
    ):
        super().__init__(parent)
        self._checks_dir = Path(checks_dir)
        self._source = params
        self._source_path = params.path
        self._diff_keys: set[str] = set()
        self._rows: dict[str, _FieldRow] = {}
        self._result_params: CheckParams | None = None

        self.setWindowTitle(f"专项检查 — {params.name}")
        self.resize(520, 640)

        root = QVBoxLayout(self)
        title = QLabel(params.name)
        title.setStyleSheet("font-weight: 600;")
        root.addWidget(title)

        self._note = QPlainTextEdit()
        self._note.setPlaceholderText("说明")
        self._note.setPlainText(params.note)
        self._note.setFixedHeight(72)
        root.addWidget(self._note)

        self._diff_empty = QLabel("（没有与默认不同的参数）")
        self._diff_empty.setStyleSheet("color: #666666;")
        diff_title = QLabel("与默认不同")
        diff_title.setStyleSheet("font-weight: 600;")
        self._diff_host = QWidget()
        self._diff_layout = QVBoxLayout(self._diff_host)
        self._diff_layout.setContentsMargins(0, 0, 0, 0)

        self._same_toggle = QToolButton()
        self._same_toggle.setText("与默认相同的参数")
        self._same_toggle.setCheckable(True)
        self._same_toggle.setChecked(False)
        self._same_toggle.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self._same_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self._same_toggle.toggled.connect(self._on_same_toggled)
        self._same_host = QWidget()
        self._same_layout = QVBoxLayout(self._same_host)
        self._same_layout.setContentsMargins(0, 0, 0, 0)
        self._same_host.setVisible(False)

        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.addWidget(diff_title)
        body_layout.addWidget(self._diff_empty)
        body_layout.addWidget(self._diff_host)
        body_layout.addWidget(self._same_toggle)
        body_layout.addWidget(self._same_host)
        body_layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        root.addWidget(scroll, stretch=1)

        self._build_rows(params)
        self._refresh_placement(force=True)

        buttons = QHBoxLayout()
        self._delete_btn = QPushButton("删除")
        self._delete_btn.setVisible(not params.builtin and params.path is not None)
        self._delete_btn.clicked.connect(self._delete)
        save_btn = QPushButton("另存为…")
        save_btn.clicked.connect(self._save_as)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        search_btn = QPushButton("检索")
        search_btn.setDefault(True)
        search_btn.clicked.connect(self._search)
        buttons.addWidget(self._delete_btn)
        buttons.addStretch(1)
        buttons.addWidget(save_btn)
        buttons.addWidget(cancel_btn)
        buttons.addWidget(search_btn)
        root.addLayout(buttons)

    def result_params(self) -> CheckParams | None:
        """Parameters accepted for a search. None unless the user chose 检索."""
        return self._result_params

    def marked_fields(self) -> set[str]:
        return set(self._diff_keys)

    def same_section_expanded(self) -> bool:
        return self._same_toggle.isChecked()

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
        return params

    def write_copy(self, name: str) -> Path:
        """Save the current parameters under ``name``. Overwrites that file."""
        params = self.current_params()
        params.name = name.strip()
        params.builtin = False
        params.path = None
        params.check_id = ""
        path = save_user_check(self._checks_dir, params)
        self.saved.emit()
        return path

    def _build_rows(self, params: CheckParams) -> None:
        for key in PARAM_FIELDS:
            editor = _make_editor(key)
            _write_editor(key, editor, getattr(params, key))
            row = _FieldRow(FIELD_LABELS[key], editor)
            self._rows[key] = row
            _connect_editor(editor, lambda _value=None, field=key: self._on_field_edited(field))
            if isinstance(editor, (QSpinBox, QDoubleSpinBox)):
                run_on_return(editor, self._search)

    def _on_same_toggled(self, expanded: bool) -> None:
        self._same_toggle.setArrowType(
            Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow
        )
        self._same_host.setVisible(expanded)

    def _on_field_edited(self, _key: str) -> None:
        self._refresh_placement(force=False)

    def _refresh_placement(self, *, force: bool) -> None:
        differed = diff_fields(self.current_params())
        if not force and differed == self._diff_keys:
            return
        focus = QApplication.focusWidget()
        self._diff_keys = differed
        for key in PARAM_FIELDS:
            self._rows[key].setParent(None)
        for key in PARAM_FIELDS:
            row = self._rows[key]
            marked = key in differed
            row.set_marked(marked)
            layout = self._diff_layout if marked else self._same_layout
            layout.addWidget(row)
        self._diff_empty.setVisible(not differed)
        if focus is not None:
            focus.setFocus()

    def _search(self) -> None:
        params = self.current_params()
        if not params.pattern.strip():
            QMessageBox.information(self, "专项检查", "请输入搜索式")
            return
        self._result_params = params
        self.accept()

    def _save_as(self) -> None:
        suggestion = self._source.name
        if not suggestion.endswith("副本"):
            suggestion = f"{suggestion} 副本"
        name, ok = QInputDialog.getText(self, "另存为", "名称：", text=suggestion)
        if not ok:
            return
        name = name.strip()
        if not name:
            QMessageBox.warning(self, "另存为", "请填写名称")
            return
        path = path_for_name(self._checks_dir, name)
        if path.exists():
            answer = QMessageBox.question(
                self,
                "另存为",
                f"已有同名检查「{name}」，是否覆盖？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.write_copy(name)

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


def _make_editor(key: str) -> QWidget:
    if key == "match_mode":
        box = QComboBox()
        for label, value in MATCH_MODE_LABELS:
            box.addItem(label, value)
        return box
    if key == "region_scope":
        scope = QComboBox()
        for label, value in REGION_SCOPE_LABELS:
            scope.addItem(label, value)
        return scope
    if key in {
        "is_regex",
        "case_insensitive",
        "whole_word",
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
        editor.setValue(int(value))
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
        return data if isinstance(data, str) else MATCH_MODE_LABELS[0][1]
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
