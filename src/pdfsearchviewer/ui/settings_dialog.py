"""Application settings dialog."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QSpinBox,
    QVBoxLayout,
)

from .fields import hide_spin_buttons, run_on_return

from ..prefs import MAX_MAX_HITS, MIN_MAX_HITS, AppPrefs


class SettingsDialog(QDialog):
    def __init__(self, prefs: AppPrefs, parent=None):
        super().__init__(parent)
        self.setWindowTitle("设置")
        self._prefs = prefs.clamped()

        root = QVBoxLayout(self)
        form = QFormLayout()
        self.max_hits = QSpinBox()
        hide_spin_buttons(self.max_hits)
        self.max_hits.setRange(MIN_MAX_HITS, MAX_MAX_HITS)
        self.max_hits.setSingleStep(100)
        self.max_hits.setValue(self._prefs.max_hits)
        self.max_hits.setToolTip(
            "一次搜索最多保留多少处命中。左侧匹配范围（样式、坐标、页码）在匹配时已经生效。"
            "超出则截断并提示，以免界面卡死。"
        )
        form.addRow("命中上限", self.max_hits)
        hint = QLabel(
            f"默认 {AppPrefs().max_hits}；范围 {MIN_MAX_HITS}–{MAX_MAX_HITS}。"
            "过宽的正则（如 .）仍请尽量收窄检索式。"
        )
        hint.setWordWrap(True)
        form.addRow(hint)
        root.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok is not None:
            ok.setDefault(True)
            ok.setAutoDefault(True)
        run_on_return(self.max_hits, self.accept)
        root.addWidget(buttons)

    def result_prefs(self) -> AppPrefs:
        return AppPrefs(max_hits=self.max_hits.value()).clamped()
