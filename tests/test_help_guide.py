from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QDialogButtonBox

from pdfsearchviewer.ui.help_guide import OPERATION_HELP, OperationHelpDialog
from pdfsearchviewer.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_operation_help_covers_hidden_actions():
    text = OPERATION_HELP
    assert "Ctrl" in text
    assert "加入当前一组" in text
    assert "从组中去掉" in text
    assert "全部取消选中" in text
    assert "方向键" in text
    assert "双击小窗" in text
    assert "双击一行" in text
    assert "按 Enter" in text
    assert "整组都会同样处理" in text
    assert "双击一条会话" in text
    assert "拾取属性" in text
    assert "匹配范围" in text
    assert "Ctrl+6" in text
    assert "Ctrl+滚轮" in text or "按住 Ctrl 滚动滚轮" in text
    assert "Ctrl+Y" in text
    assert "输入百分比" in text
    # Visible controls stay out of this guide.
    assert "打开 PDF" not in text
    assert "清除筛选" not in text
    assert "显示全部" not in text
    assert "限定样式" not in text
    assert "分组比对" not in text


def test_operation_help_dialog_shows_the_guide(qapp: QApplication):
    dialog = OperationHelpDialog()
    try:
        assert dialog.windowTitle() == "操作指导"
        assert dialog.browser.toPlainText() == OPERATION_HELP
        close_btn = dialog.findChild(QDialogButtonBox).button(
            QDialogButtonBox.StandardButton.Close
        )
        assert close_btn is not None
        assert close_btn.text() == "关闭"
    finally:
        dialog.close()


def test_help_menu_lists_operation_guide(qapp: QApplication, tmp_path: Path):
    window = MainWindow(
        cache_path=tmp_path / "cache.sqlite3",
        checks_dir=tmp_path / "checks",
    )
    try:
        help_menu = next(
            action.menu()
            for action in window.menuBar().actions()
            if action.text() == "帮助"
        )
        names = [action.text() for action in help_menu.actions()]
        assert names == [
            "操作指导…",
            "正则表达式语法…",
            "本地字符集转义…",
        ]
        window._show_operation_help()
        qapp.processEvents()
        dialog = window._operation_help
        assert dialog.isVisible()
        assert dialog.browser.toPlainText() == OPERATION_HELP
        window._show_operation_help()
        assert window._operation_help is dialog
    finally:
        window.close()
        window.cache.close()
