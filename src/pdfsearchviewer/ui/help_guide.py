"""Operation guide for actions that menus and on-screen labels do not show."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QTextBrowser,
    QVBoxLayout,
)

OPERATION_HELP = (
    "下面说明分组选中、快捷键等需要额外记住的操作。\n"
    "\n"
    "命中聚合\n"
    "单击一个命中小窗，只选中这一处。页面浏览会翻到该命中。\n"
    "按住 Ctrl 再单击，把该小窗加入当前一组；再按住 Ctrl 单击已选中的小窗，"
    "把它从组中去掉。组里只剩一处时再这样点，则全部取消选中。\n"
    "普通单击另一处，改成只选中那一处。\n"
    "方向键移到相邻命中，并只保留这一处选中。到边缘时停住。\n"
    "双击小窗，打开「页面浏览」并定位该命中。\n"
    "一组里选中了两处以上时，在其中任一小窗上勾选「标记」并填写信息，"
    "或取消「标记」，整组都会同样处理。点组外的小窗，只改那一处。\n"
    "在「命中聚合-表格」里单击一行，选中该命中。页面浏览会翻到该命中。\n"
    "双击一行，或选中后按 Enter，打开「命中聚合-小窗」并定位该命中。\n"
    "书籍、全宽、全高下字小就调缩放，小窗会一起变大，挡住的部分用滚动条看。"
    "这三种模式里用不到的平移、窗宽、窗高等会变灰。局部仍可调窗大小和平移。\n"
    "\n"
    "已保存会话\n"
    "双击一条会话即可载入，并恢复当时的搜索式和匹配范围。\n"
    "\n"
    "页面浏览\n"
    "「拾取属性」按下后，单击页面上的文字，把该字的字体、字号、字色写入左侧匹配范围。\n"
    "PageUp、PageDown 翻页。书籍和对页布局按对开翻。\n"
    "Ctrl+6 单页，Ctrl+7 对页，Ctrl+8 书籍。\n"
    "Ctrl+0 适合整页，Ctrl+1 实际大小，Ctrl+2 适合页宽，Ctrl+3 适合内容。\n"
    "+ 与 -（以及 Ctrl+=、Ctrl+-）按固定刻度放大、缩小。按住 Ctrl 滚动滚轮同样缩放；"
    "滚动时先拉伸当前页，停稳后再按最终倍率重绘。\n"
    "工具栏「缩放」可选刻度，也可输入百分比后按 Enter。Ctrl+Y 聚焦该框。\n"
    "z 在适合整页、适合页宽、适合内容之间轮换。"
)


class OperationHelpDialog(QDialog):
    """Scrollable, selectable operation guide."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("操作指导")
        self.resize(520, 480)

        layout = QVBoxLayout(self)
        self.browser = QTextBrowser()
        self.browser.setReadOnly(True)
        self.browser.setPlainText(OPERATION_HELP)
        layout.addWidget(self.browser)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        close_btn = buttons.button(QDialogButtonBox.StandardButton.Close)
        if close_btn is not None:
            close_btn.setText("关闭")
        layout.addWidget(buttons)
