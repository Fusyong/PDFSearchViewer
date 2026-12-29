from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..checks import CheckParams
from ..models import (
    BBox,
    NormalizeOptions,
    RegionScope,
    SearchQuery,
    StyleFilter,
)
from ..normalize import color_to_hex, parse_hex_color
from ..page_numbers import to_display_page, to_pdf_page
from ..recent_searches import RecentSearches, default_recent_path
from .fields import fit_field, run_on_return

# 可编辑下拉框的回车会把 returnPressed 连发两次，同一式子在短时间内只提交一次。
_SUBMIT_GAP_S = 0.3
_ZERO_BOX: BBox = (0.0, 0.0, 0.0, 0.0)


def _box_or_zero(box: BBox | None) -> BBox:
    return box if box is not None else _ZERO_BOX


def check_params_from_query(
    query: SearchQuery,
    *,
    page_offset: int,
    last_display_page: int | None,
) -> CheckParams:
    """Turn a saved search into the form values ``apply_check`` already knows."""
    style = query.style
    left = _box_or_zero(style.region_left or style.region)
    right = _box_or_zero(style.region_right or style.region)
    use_page_range = query.page_from is not None or query.page_to is not None
    page_from = 1
    page_to: int | None = None
    if use_page_range:
        pdf_from = 0 if query.page_from is None else int(query.page_from)
        page_from = to_display_page(pdf_from, page_offset)
        if query.page_to is not None:
            display_to = to_display_page(int(query.page_to), page_offset)
            if last_display_page is None or display_to != last_display_page:
                page_to = display_to
    return CheckParams(
        pattern=query.pattern,
        is_regex=query.is_regex,
        case_insensitive=query.case_insensitive,
        whole_word=query.whole_word,
        collapse_row_col_breaks=query.normalize.collapse_row_col_breaks,
        dotall=query.dotall or query.normalize.collapse_single_newlines,
        ignore_page_breaks=query.normalize.ignore_page_breaks,
        strip_whitespace=query.normalize.strip_whitespace,
        use_style=style.has_style_constraints(),
        fonts=", ".join(style.fonts),
        size_min=0.0 if style.size_min is None else float(style.size_min),
        size_max=0.0 if style.size_max is None else float(style.size_max),
        colors=", ".join(color_to_hex(color) for color in style.colors),
        use_region=style.has_region_bounds(),
        region_scope=style.region_scope.value,
        region_left_x0=left[0],
        region_left_y0=left[1],
        region_left_x1=left[2],
        region_left_y1=left[3],
        region_right_x0=right[0],
        region_right_y0=right[1],
        region_right_x1=right[2],
        region_right_y1=right[3],
        use_page_range=use_page_range,
        page_from=page_from,
        page_to=page_to,
    )


class PatternBox(QComboBox):
    """可编辑搜索框。下拉列出最近式子，输入时不自动补全。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.setCompleter(None)
        self.setMaxVisibleItems(12)
        self.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.setMinimumContentsLength(16)
        edit = self.lineEdit()
        if edit is not None:
            edit.setPlaceholderText("正则或普通文本…（\\y \\c \\p \\j 等见帮助）")
            edit.setClearButtonEnabled(True)
        self.view().setTextElideMode(Qt.TextElideMode.ElideMiddle)

    def showPopup(self) -> None:
        view = self.view()
        column = view.sizeHintForColumn(0)
        if column > 0:
            view.setMinimumWidth(max(self.width(), min(column + 36, 640)))
        super().showPopup()


class SearchPanel(QWidget):
    search_requested = Signal(object)  # SearchQuery — text search only
    filters_changed = Signal()  # style / region / page bounds; caller searches again
    batch_open_requested = Signal()
    batch_rerun_requested = Signal()
    batch_filter_changed = Signal()
    batch_closed = Signal()

    def __init__(self, parent=None, *, recent_path: str | Path | None = None):
        super().__init__(parent)
        # Cap height at content sizeHint so a taller scroll viewport leaves
        # empty space below the form, not above「搜索」.
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 0, 4, 4)
        layout.setSpacing(4)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.pattern = PatternBox()
        self.pattern.setToolTip(
            "点右侧箭头，可选用最近搜索过的式子。选中后按回车或点「搜索」执行。"
        )
        path = Path(recent_path) if recent_path is not None else default_recent_path()
        self._recent = RecentSearches(path)
        self._last_submit: str | None = None
        self._last_submit_at = 0.0
        self._show_history(self._recent.patterns, text="")
        self.is_regex = QCheckBox("正则表达式")
        self.is_regex.setChecked(True)
        self.is_regex.setToolTip(
            "使用 Python re 方言。^ 匹配行首，$ 匹配行尾，. 不跨换行。"
            "全书起止用 \\A / \\Z。"
            "本地扩展：\\y/\\Y 拼音，\\c/\\C 汉字，"
            "\\p/\\P 中文标点，\\j/\\J 汉字数字。"
            "详见菜单「帮助 → 正则表达式语法…」。"
        )
        self.case_insensitive = QCheckBox("忽略大小写")
        self.case_insensitive.setChecked(True)
        self.whole_word = QCheckBox("整词匹配")
        self.whole_word.setToolTip(
            "匹配两侧不能是英文字母、数字或下划线（便于整词搜英文/编号；连续汉字中仍可命中）。"
        )
        self.collapse_row_col = QCheckBox("拼合同行同列文字")
        self.collapse_row_col.setChecked(True)
        self.collapse_row_col.setToolTip(
            "PDF 常把字距大的标题、竖排文字拆成一字一行。"
            "勾选后，同一横行或同一竖列中的字会先拼回去再搜索，例如「小橘灯」。"
            "真正折到下一行的文字仍分开。"
        )
        self.dotall = QCheckBox("允许跨行匹配")
        self.dotall.setChecked(False)
        self.dotall.setToolTip(
            "正文折到下一行时仍可连起来匹配，例如行尾「学」、下行「习」可搜成「学习」。"
            ".* / .+ 也可跨过这一处折行。空行和换页仍断开，除非勾选「允许跨页匹配」。"
        )
        self.ignore_page_breaks = QCheckBox("允许跨页匹配")
        self.ignore_page_breaks.setChecked(False)
        self.ignore_page_breaks.setToolTip(
            "空行和换页不再断开匹配。勾选后 .* / .+ 可跨页；"
            "过宽的式子更容易命中过多，请慎用。"
        )
        self.strip_ws = QCheckBox("忽略空白")
        self.strip_ws.setChecked(True)
        self.strip_ws.setToolTip(
            "匹配前去掉搜索式与页面文本中的空格、制表符等（不含换行）。"
            "做空格体例检查时请取消勾选。"
        )

        opts = QVBoxLayout()
        opts.addWidget(self.is_regex)
        opts.addWidget(self.case_insensitive)
        opts.addWidget(self.whole_word)
        opts.addWidget(self.strip_ws)
        opts.addWidget(self.collapse_row_col)
        opts.addWidget(self.dotall)
        opts.addWidget(self.ignore_page_breaks)

        style_box = QGroupBox("样式范围")
        style_box.setToolTip(
            "匹配范围的一部分。勾选后只在符合的文字上搜索，修改后会重新搜索。"
            "搜完后要比对字体、字号、字色，请用右侧「分组比对」。"
        )
        form = QFormLayout(style_box)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        form.setLabelAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.use_style = QCheckBox("限定样式")
        self.use_style.setToolTip(
            "这是匹配范围：只在符合字体、字号、字色的文字上匹配。"
            "几项都填写时须同时满足。字体、字色各自可以写多个，满足其一即可。"
            "范围外的文字不参与匹配，表达式也不能跨过。修改后会重新搜索。"
            "搜完后若要看命中的字体、字号、字色是否一致，请用右侧「分组比对」。"
        )
        self.font_edit = QLineEdit()
        self.font_edit.setPlaceholderText("字体名子串，逗号分隔")
        fit_field(self.font_edit, "Times New Roman")
        self.size_min = QDoubleSpinBox()
        self.size_min.setRange(0, 200)
        self.size_min.setSpecialValueText("不限")
        self.size_min.setValue(0)
        fit_field(self.size_min, "200.00")
        self.size_max = QDoubleSpinBox()
        self.size_max.setRange(0, 200)
        self.size_max.setSpecialValueText("不限")
        self.size_max.setValue(0)
        fit_field(self.size_max, "200.00")
        self.color_edit = QLineEdit()
        self.color_edit.setPlaceholderText("如 #000000，逗号分隔")
        fit_field(self.color_edit, "#000000")
        self._style_widgets = (
            self.font_edit,
            self.size_min,
            self.size_max,
            self.color_edit,
        )
        for w in self._style_widgets:
            w.setEnabled(False)
        self.use_style.toggled.connect(self._on_style_toggled)
        form.addRow(self.use_style)
        form.addRow("字体", self.font_edit)
        form.addRow("字号 ≥", self.size_min)
        form.addRow("字号 ≤", self.size_max)
        form.addRow("字色", self.color_edit)

        region_box = QGroupBox("坐标范围")
        region_box.setToolTip(
            "匹配范围的一部分。勾选后只在矩形内的文字上搜索。修改后会重新搜索。"
        )
        region_outer = QVBoxLayout(region_box)
        self.use_region = QCheckBox("限定坐标")
        self.use_region.setToolTip(
            "这是匹配范围：只匹配字符中心落在矩形内的文字。"
            "范围外的文字不参与匹配，表达式也不能跨过。"
            "单页浏览：对全部页有效（左右栏同步）。"
            "书籍或对页：只写入本侧，对侧需另行框选。修改后会重新搜索。"
        )
        self._region_scope = RegionScope.GLOBAL
        self.region_left_x0 = QDoubleSpinBox()
        self.region_left_y0 = QDoubleSpinBox()
        self.region_left_x1 = QDoubleSpinBox()
        self.region_left_y1 = QDoubleSpinBox()
        self.region_right_x0 = QDoubleSpinBox()
        self.region_right_y0 = QDoubleSpinBox()
        self.region_right_x1 = QDoubleSpinBox()
        self.region_right_y1 = QDoubleSpinBox()
        # Aliases for older call sites / tests that still use region_x0…
        self.region_x0 = self.region_left_x0
        self.region_y0 = self.region_left_y0
        self.region_x1 = self.region_left_x1
        self.region_y1 = self.region_left_y1
        self._region_spins = (
            self.region_left_x0,
            self.region_left_y0,
            self.region_left_x1,
            self.region_left_y1,
            self.region_right_x0,
            self.region_right_y0,
            self.region_right_x1,
            self.region_right_y1,
        )
        for sp in self._region_spins:
            sp.setRange(-10000, 10000)
            sp.setDecimals(2)
            sp.setSingleStep(1.0)
            sp.setEnabled(False)
            # A few digits cover a page; the ±10000 range must not widen the box.
            fit_field(sp, "-000.00")
        self.use_region.toggled.connect(self._on_region_toggled)
        region_outer.addWidget(self.use_region)
        region_grid = QGridLayout()
        region_grid.setHorizontalSpacing(4)
        region_grid.setColumnStretch(3, 1)
        region_grid.addWidget(QLabel("左页"), 0, 1)
        region_grid.addWidget(QLabel("右页"), 0, 2)
        for row, axis in enumerate(("x0", "y0", "x1", "y1"), start=1):
            axis_label = QLabel(axis)
            axis_label.setAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            axis_label.setSizePolicy(
                QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred
            )
            region_grid.addWidget(axis_label, row, 0)
            region_grid.addWidget(
                getattr(self, f"region_left_{axis}"),
                row,
                1,
                Qt.AlignmentFlag.AlignLeft,
            )
            region_grid.addWidget(
                getattr(self, f"region_right_{axis}"),
                row,
                2,
                Qt.AlignmentFlag.AlignLeft,
            )
        region_outer.addLayout(region_grid)

        page_box = QGroupBox("页码")
        page_box.setToolTip(
            "「限定页码」属于匹配范围，只在指定图书页上搜索。页码偏置在文件列表下方。"
        )
        page_form = QFormLayout(page_box)
        page_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        page_form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._page_offset = 0
        page_row = QHBoxLayout()
        self.page_from = QSpinBox()
        self.page_from.setRange(-99999, 99999)
        self.page_from.setValue(1)
        fit_field(self.page_from, "-0000")
        self.page_to = QSpinBox()
        self.page_to.setRange(-99999, 99999)
        self.page_to.setValue(1)
        fit_field(self.page_to, "-0000")
        self.page_to.setEnabled(False)
        self.page_to_end = QCheckBox("到末页")
        self.page_to_end.setChecked(True)
        self.page_to_end.setToolTip(
            "结束页随当前文件的最后一页。取消勾选后可指定固定页码。"
        )
        self._page_count = 0
        self._default_page_to: int | None = None
        self.use_page_range = QCheckBox("限定页码")
        self.use_page_range.setToolTip(
            "这是匹配范围：只在从…到…的图书页码上匹配。"
            "范围外的页不参与匹配，表达式也不能跨过。修改后会重新搜索。"
        )
        page_row.addWidget(self.use_page_range)
        page_row.addWidget(QLabel("从"))
        page_row.addWidget(self.page_from)
        page_row.addWidget(QLabel("到"))
        page_row.addWidget(self.page_to)
        page_row.addWidget(self.page_to_end)
        page_row.addStretch(1)
        page_form.addRow(page_row)

        self.search_btn = QPushButton("搜索")
        self.search_btn.clicked.connect(self._emit_search)
        edit = self.pattern.lineEdit()
        if edit is not None:
            edit.returnPressed.connect(self._emit_search)
        self.batch_btn = QPushButton("批处理…")
        self.batch_btn.setToolTip(
            "选择文本文件，用当前搜索选项逐行搜索，合并为一次搜索结果。"
            "完成后可按条目勾选显示。空行跳过。"
        )
        self.batch_btn.clicked.connect(self.batch_open_requested.emit)
        btn_row = QHBoxLayout()
        btn_row.addWidget(self.search_btn)
        btn_row.addWidget(self.batch_btn)

        self.batch_box = QGroupBox("条目筛选")
        self.batch_box.setVisible(False)
        batch_layout = QVBoxLayout(self.batch_box)
        self.batch_file_label = QLabel()
        self.batch_file_label.setWordWrap(True)
        self.batch_rerun = QPushButton("重新运行")
        self.batch_rerun.setToolTip("搜索选项改过之后，用当前选项重新处理每一行。")
        self.batch_close = QPushButton("关闭")
        self.batch_close.setToolTip("关掉条目筛选，仍保留这次搜索的全部命中。")
        self.batch_rerun.clicked.connect(self.batch_rerun_requested.emit)
        self.batch_close.clicked.connect(self._close_batch)
        nav = QHBoxLayout()
        nav.addWidget(self.batch_rerun)
        nav.addWidget(self.batch_close)
        self.batch_list = QListWidget()
        self.batch_list.setMinimumHeight(120)
        self.batch_list.itemChanged.connect(self._on_batch_item_changed)
        batch_layout.addWidget(self.batch_file_label)
        batch_layout.addLayout(nav)
        batch_layout.addWidget(self.batch_list)

        layout.addWidget(QLabel("搜索"))
        layout.addWidget(self.pattern)
        layout.addLayout(opts)
        self.bounds_toggle = QToolButton()
        self.bounds_toggle.setText("匹配范围")
        self.bounds_toggle.setCheckable(True)
        self.bounds_toggle.setChecked(False)
        self.bounds_toggle.setAutoRaise(True)
        self.bounds_toggle.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self.bounds_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.bounds_toggle.setToolTip(
            "和检索式一起决定哪些文字可以配上。"
            "范围外的文字不参与匹配，表达式也不能跨过。修改后会重新搜索。"
            "搜完后分类比对请用右侧「分组比对」。点击展开或收起。"
        )
        self.bounds_toggle.setSizePolicy(
            QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed
        )
        self.bounds_label = self.bounds_toggle
        self._bounds_boxes = (style_box, region_box, page_box)
        self.bounds_toggle.toggled.connect(self.set_bounds_open)
        layout.addWidget(self.bounds_toggle)
        layout.addWidget(style_box)
        layout.addWidget(region_box)
        layout.addWidget(page_box)
        layout.addLayout(btn_row)
        layout.addWidget(self.batch_box)
        self.set_bounds_open(False)

        self.page_to_end.toggled.connect(self._on_page_to_end_toggled)
        self._connect_filter_signals()
        self._bind_enter_actions()

    def _bind_enter_actions(self) -> None:
        """Enter in a bound field searches again with that value."""
        apply_filters = self.filters_changed.emit
        for widget in (
            self.font_edit,
            self.color_edit,
            self.size_min,
            self.size_max,
            *self._region_spins,
            self.page_from,
            self.page_to,
        ):
            run_on_return(widget, apply_filters)

    def _connect_filter_signals(self) -> None:
        self.use_style.toggled.connect(lambda *_: self.filters_changed.emit())
        self.use_region.toggled.connect(lambda *_: self.filters_changed.emit())
        self.use_page_range.toggled.connect(lambda *_: self.filters_changed.emit())
        for w in (
            self.size_min,
            self.size_max,
            *self._region_spins,
            self.page_from,
            self.page_to,
        ):
            w.valueChanged.connect(lambda *_: self.filters_changed.emit())
        self.font_edit.editingFinished.connect(self.filters_changed.emit)
        self.color_edit.editingFinished.connect(self.filters_changed.emit)

    def set_page_count(self, page_count: int) -> None:
        """Remember document length; set page-range end to last display page."""
        self._page_count = max(0, int(page_count))
        self.page_to_end.blockSignals(True)
        self.page_to_end.setChecked(True)
        self.page_to_end.blockSignals(False)
        self.page_to.setEnabled(False)
        self._apply_page_to_max()

    def last_display_page(self) -> int | None:
        """Last book page of the open file, or None if no file is open."""
        return self._display_page_max()

    def _display_page_max(self) -> int | None:
        if self._page_count <= 0:
            return None
        return to_display_page(self._page_count - 1, self.page_offset_value())

    def _apply_page_to_max(self) -> None:
        hi = self._display_page_max()
        if hi is None:
            return
        self._default_page_to = hi
        if not self.page_to_end.isChecked():
            return
        self.page_to.blockSignals(True)
        self.page_to.setValue(hi)
        self.page_to.blockSignals(False)

    def _on_offset_sync_page_to(self, *_args) -> None:
        hi = self._display_page_max()
        if hi is None:
            return
        # Keep following the document end while 「到末页」 is on.
        if self.page_to_end.isChecked():
            self.page_to.blockSignals(True)
            self.page_to.setValue(hi)
            self.page_to.blockSignals(False)
        self._default_page_to = hi

    def _on_page_to_end_toggled(self, checked: bool) -> None:
        self.page_to.setEnabled(not checked)
        if checked:
            hi = self._display_page_max()
            if hi is not None:
                self.page_to.blockSignals(True)
                self.page_to.setValue(hi)
                self.page_to.blockSignals(False)
                self._default_page_to = hi
        self.filters_changed.emit()

    def page_offset_value(self) -> int:
        return int(self._page_offset)

    def set_page_offset(self, offset: int) -> None:
        """Use the book offset from the file list. Does not emit search signals."""
        self._page_offset = int(offset)
        self._on_offset_sync_page_to()

    def bounds_open(self) -> bool:
        return self.bounds_toggle.isChecked()

    def set_bounds_open(self, opened: bool) -> None:
        """Show or hide style, region, and page bounds. Default is collapsed."""
        opened = bool(opened)
        self.bounds_toggle.blockSignals(True)
        self.bounds_toggle.setChecked(opened)
        self.bounds_toggle.blockSignals(False)
        self.bounds_toggle.setArrowType(
            Qt.ArrowType.DownArrow if opened else Qt.ArrowType.RightArrow
        )
        for box in self._bounds_boxes:
            box.setVisible(opened)
        self.updateGeometry()

    def _on_style_toggled(self, checked: bool) -> None:
        for w in self._style_widgets:
            w.setEnabled(checked)

    def _on_region_toggled(self, checked: bool) -> None:
        for sp in self._region_spins:
            sp.setEnabled(checked)

    def region_scope(self) -> RegionScope:
        return self._region_scope

    def set_region_scope(self, scope: RegionScope) -> None:
        self._region_scope = scope

    def _write_side_spins(self, side: str, box: BBox) -> None:
        x0, y0, x1, y1 = box
        prefix = "region_left_" if side == "left" else "region_right_"
        for axis, val in (("x0", x0), ("y0", y0), ("x1", x1), ("y1", y1)):
            sp = getattr(self, prefix + axis)
            sp.blockSignals(True)
            sp.setValue(val)
            sp.blockSignals(False)

    def apply_region(
        self,
        region: BBox,
        *,
        side: str = "both",
        scope: RegionScope | str | None = None,
        apply: bool = False,
    ) -> None:
        """Fill the coordinate range from a picked PDF-coordinate box.

        *side*: ``\"left\"`` / ``\"right\"`` / ``\"both\"`` (single-page → all pages).
        """
        x0, y0, x1, y1 = region
        if x0 > x1:
            x0, x1 = x1, x0
        if y0 > y1:
            y0, y1 = y1, y0
        box = (x0, y0, x1, y1)
        if scope is not None:
            if isinstance(scope, RegionScope):
                self._region_scope = scope
            elif scope == "single":
                self._region_scope = RegionScope.GLOBAL
            else:
                try:
                    self._region_scope = RegionScope(scope)
                except ValueError:
                    self._region_scope = RegionScope.GLOBAL
        elif side == "both":
            self._region_scope = RegionScope.GLOBAL
        self.use_region.blockSignals(True)
        self.use_region.setChecked(True)
        self.use_region.blockSignals(False)
        self._on_region_toggled(True)
        if side in ("both", "left"):
            self._write_side_spins("left", box)
        if side in ("both", "right"):
            self._write_side_spins("right", box)
        self.set_bounds_open(True)
        if apply:
            self.filters_changed.emit()

    def apply_style_pick(
        self,
        *,
        font: str | None = None,
        size: float | None = None,
        color: int | None = None,
        apply: bool = False,
    ) -> None:
        """Fill style fields from a text property pick."""
        self.use_style.blockSignals(True)
        self.use_style.setChecked(True)
        self.use_style.blockSignals(False)
        self._on_style_toggled(True)
        if font:
            self.font_edit.blockSignals(True)
            self.font_edit.setText(font)
            self.font_edit.blockSignals(False)
        if size is not None:
            self.size_min.blockSignals(True)
            self.size_max.blockSignals(True)
            self.size_min.setValue(max(0.0, size - 0.05))
            self.size_max.setValue(size + 0.05)
            self.size_min.blockSignals(False)
            self.size_max.blockSignals(False)
        if color is not None:
            self.color_edit.blockSignals(True)
            self.color_edit.setText(color_to_hex(color))
            self.color_edit.blockSignals(False)
        self.set_bounds_open(True)
        if apply:
            self.filters_changed.emit()

    def apply_text_pick(self, text: str) -> None:
        """Put picked page text into the search box and search it literally."""
        self.is_regex.blockSignals(True)
        self.is_regex.setChecked(False)
        self.is_regex.blockSignals(False)
        updated = self._recent.remember(text)
        patterns = updated if updated is not None else self._recent.patterns
        self._show_history(patterns, text=text)

    def _read_side_region(self, side: str) -> BBox | None:
        prefix = "region_left_" if side == "left" else "region_right_"
        x0 = getattr(self, prefix + "x0").value()
        y0 = getattr(self, prefix + "y0").value()
        x1 = getattr(self, prefix + "x1").value()
        y1 = getattr(self, prefix + "y1").value()
        if x0 > x1:
            x0, x1 = x1, x0
        if y0 > y1:
            y0, y1 = y1, y0
        if abs(x1 - x0) < 1e-6 and abs(y1 - y0) < 1e-6:
            return None
        return (x0, y0, x1, y1)

    def _read_region(self) -> BBox | None:
        """Legacy single-region read (left side, or global when both equal)."""
        if not self.use_region.isChecked():
            return None
        left = self._read_side_region("left")
        right = self._read_side_region("right")
        if self._region_scope == RegionScope.GLOBAL:
            return left or right
        return left

    def capture_check(self, *, name: str = "", note: str = "") -> CheckParams:
        """Copy the panel into a check. Page offset stays with the open book."""
        return CheckParams(
            name=name,
            note=note,
            pattern=self.pattern.currentText(),
            is_regex=self.is_regex.isChecked(),
            case_insensitive=self.case_insensitive.isChecked(),
            whole_word=self.whole_word.isChecked(),
            collapse_row_col_breaks=self.collapse_row_col.isChecked(),
            dotall=self.dotall.isChecked(),
            ignore_page_breaks=self.ignore_page_breaks.isChecked(),
            strip_whitespace=self.strip_ws.isChecked(),
            use_style=self.use_style.isChecked(),
            fonts=self.font_edit.text(),
            size_min=float(self.size_min.value()),
            size_max=float(self.size_max.value()),
            colors=self.color_edit.text(),
            use_region=self.use_region.isChecked(),
            region_scope=self._region_scope.value,
            region_left_x0=float(self.region_left_x0.value()),
            region_left_y0=float(self.region_left_y0.value()),
            region_left_x1=float(self.region_left_x1.value()),
            region_left_y1=float(self.region_left_y1.value()),
            region_right_x0=float(self.region_right_x0.value()),
            region_right_y0=float(self.region_right_y0.value()),
            region_right_x1=float(self.region_right_x1.value()),
            region_right_y1=float(self.region_right_y1.value()),
            use_page_range=self.use_page_range.isChecked(),
            page_from=int(self.page_from.value()),
            page_to=None if self.page_to_end.isChecked() else int(self.page_to.value()),
        )

    def apply_check(self, params: CheckParams) -> None:
        """Copy a check onto the panel. Page offset stays with the open book.

        Page-from / page-to are written only when the check turns the page
        range on. An unchecked range would otherwise replace the document's
        last page with the unused default of 1.
        """
        widgets = (
            self.pattern,
            self.is_regex,
            self.case_insensitive,
            self.whole_word,
            self.collapse_row_col,
            self.dotall,
            self.ignore_page_breaks,
            self.strip_ws,
            self.use_style,
            self.font_edit,
            self.size_min,
            self.size_max,
            self.color_edit,
            self.use_region,
            *self._region_spins,
            self.use_page_range,
            self.page_from,
            self.page_to,
            self.page_to_end,
        )
        for widget in widgets:
            widget.blockSignals(True)
        try:
            if params.pattern:
                updated = self._recent.remember(params.pattern)
                patterns = updated if updated is not None else self._recent.patterns
                self._show_history(patterns, text=params.pattern)
            else:
                self._show_history(self._recent.patterns, text="")
            self.is_regex.setChecked(params.is_regex)
            self.case_insensitive.setChecked(params.case_insensitive)
            self.whole_word.setChecked(params.whole_word)
            self.collapse_row_col.setChecked(params.collapse_row_col_breaks)
            self.dotall.setChecked(params.dotall)
            self.ignore_page_breaks.setChecked(params.ignore_page_breaks)
            self.strip_ws.setChecked(params.strip_whitespace)
            self.use_style.setChecked(params.use_style)
            self._on_style_toggled(params.use_style)
            self.font_edit.setText(params.fonts)
            self.size_min.setValue(params.size_min)
            self.size_max.setValue(params.size_max)
            self.color_edit.setText(params.colors)
            self.use_region.setChecked(params.use_region)
            self._on_region_toggled(params.use_region)
            try:
                self._region_scope = RegionScope(params.region_scope)
            except ValueError:
                self._region_scope = RegionScope.GLOBAL
            self.region_left_x0.setValue(params.region_left_x0)
            self.region_left_y0.setValue(params.region_left_y0)
            self.region_left_x1.setValue(params.region_left_x1)
            self.region_left_y1.setValue(params.region_left_y1)
            self.region_right_x0.setValue(params.region_right_x0)
            self.region_right_y0.setValue(params.region_right_y0)
            self.region_right_x1.setValue(params.region_right_x1)
            self.region_right_y1.setValue(params.region_right_y1)
            if params.use_page_range:
                self.page_from.setValue(params.page_from)
                to_end = params.page_to is None
                self.page_to_end.setChecked(to_end)
                self.page_to.setEnabled(not to_end)
                if to_end:
                    last = self._display_page_max()
                    if last is not None:
                        self.page_to.setValue(last)
                else:
                    self.page_to.setValue(params.page_to)
            self.use_page_range.setChecked(params.use_page_range)
        finally:
            for widget in widgets:
                widget.blockSignals(False)
        if params.use_style or params.use_region or params.use_page_range:
            self.set_bounds_open(True)

    def apply_query(self, query: SearchQuery) -> None:
        """Fill the form from a saved search. Does not run the search."""
        params = check_params_from_query(
            query,
            page_offset=self.page_offset_value(),
            last_display_page=self.last_display_page(),
        )
        self.apply_check(params)
        self.set_bounds_open(
            params.use_style or params.use_region or params.use_page_range
        )

    def build_search_query(self) -> SearchQuery:
        """Text options only. Style, region, and page range are match bounds."""
        return SearchQuery(
            pattern=self.pattern.currentText(),
            is_regex=self.is_regex.isChecked(),
            case_insensitive=self.case_insensitive.isChecked(),
            dotall=self.dotall.isChecked(),
            whole_word=self.whole_word.isChecked(),
            normalize=NormalizeOptions(
                strip_whitespace=self.strip_ws.isChecked(),
                collapse_row_col_breaks=self.collapse_row_col.isChecked(),
                collapse_single_newlines=self.dotall.isChecked(),
                ignore_page_breaks=self.ignore_page_breaks.isChecked(),
            ),
        )

    def match_bounds(self) -> tuple[StyleFilter, int | None, int | None]:
        """Style, region, and page range used as match boundaries."""
        fonts: list[str] = []
        colors: list[int] = []
        size_min = size_max = None
        if self.use_style.isChecked():
            fonts = [f.strip() for f in self.font_edit.text().split(",") if f.strip()]
            for part in self.color_edit.text().split(","):
                part = part.strip()
                if not part:
                    continue
                c = parse_hex_color(part)
                if c is not None:
                    colors.append(c)
            size_min = self.size_min.value() if self.size_min.value() > 0 else None
            size_max = self.size_max.value() if self.size_max.value() > 0 else None

        offset = self.page_offset_value()
        page_from = page_to = None
        if self.use_page_range.isChecked():
            page_from = to_pdf_page(self.page_from.value(), offset)
            end_page = self.page_to.value()
            if self.page_to_end.isChecked():
                last = self._display_page_max()
                if last is not None:
                    end_page = last
            page_to = to_pdf_page(end_page, offset)
            if page_to < page_from:
                page_from, page_to = page_to, page_from
            page_from = max(0, page_from)
            page_to = max(0, page_to)

        left = right = None
        scope = self._region_scope
        if self.use_region.isChecked():
            left = self._read_side_region("left")
            right = self._read_side_region("right")
        # Legacy ``region`` mirrors GLOBAL so older callers / sessions keep working.
        legacy = None
        if scope == RegionScope.GLOBAL and (left is not None or right is not None):
            legacy = left or right
            if left is None:
                left = legacy
            if right is None:
                right = legacy
        style = StyleFilter(
            fonts=fonts,
            size_min=size_min,
            size_max=size_max,
            colors=colors,
            region=legacy,
            region_left=left,
            region_right=right,
            region_scope=scope,
            page_offset=offset,
        )
        return style, page_from, page_to

    def build_query(self) -> SearchQuery:
        """Full query snapshot (search plus match bounds) for session save."""
        q = self.build_search_query()
        style, page_from, page_to = self.match_bounds()
        q.style = style
        q.page_from = page_from
        q.page_to = page_to
        return q

    def _show_history(self, patterns: list[str], *, text: str) -> None:
        box = self.pattern
        box.blockSignals(True)
        box.clear()
        if patterns:
            box.addItems(patterns)
        box.setCurrentIndex(-1)
        box.setEditText(text)
        box.blockSignals(False)

    def _emit_search(self) -> None:
        text = self.pattern.currentText()
        now = time.monotonic()
        if (
            self._last_submit is not None
            and text == self._last_submit
            and now - self._last_submit_at < _SUBMIT_GAP_S
        ):
            return
        self._last_submit = text
        self._last_submit_at = now
        if text != "":
            updated = self._recent.remember(text)
            if updated is not None:
                self._show_history(updated, text=text)
        self.search_requested.emit(self.build_search_query())

    def checked_batch_indices(self) -> set[int]:
        """Entry rows whose checkbox is on. Row index matches the batch result list."""
        checked: set[int] = set()
        for i in range(self.batch_list.count()):
            item = self.batch_list.item(i)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                checked.add(i)
        return checked

    def set_batch(
        self,
        *,
        title: str,
        file_label: str,
        file_tip: str,
        rows: list[tuple[str, str, str]],
        checked: list[bool] | None = None,
    ) -> None:
        """Show the entry filter. ``rows`` are (label, tooltip, state).

        ``state`` is ``hits``, ``empty``, or ``error``.
        Boxes start checked unless ``checked`` says otherwise.
        """
        self.batch_box.setVisible(True)
        self.batch_box.setTitle(title)
        self.batch_file_label.setText(file_label)
        self.batch_file_label.setToolTip(file_tip)
        self.batch_list.blockSignals(True)
        self.batch_list.clear()
        for i, (label, tip, state) in enumerate(rows):
            item = QListWidgetItem(label)
            item.setToolTip(tip)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            on = True if checked is None or i >= len(checked) else checked[i]
            item.setCheckState(
                Qt.CheckState.Checked if on else Qt.CheckState.Unchecked
            )
            self._paint_batch_item(item, state)
            self.batch_list.addItem(item)
        self.batch_list.blockSignals(False)

    def update_batch_rows(
        self, title: str, rows: list[tuple[str, str, str]]
    ) -> None:
        """Refresh labels. Keeps checkboxes."""
        self.batch_box.setTitle(title)
        if self.batch_list.count() != len(rows):
            return
        self.batch_list.blockSignals(True)
        for i, (label, tip, state) in enumerate(rows):
            item = self.batch_list.item(i)
            if item is None:
                continue
            item.setText(label)
            item.setToolTip(tip)
            self._paint_batch_item(item, state)
        self.batch_list.blockSignals(False)

    def _paint_batch_item(self, item: QListWidgetItem, state: str) -> None:
        if state == "error":
            item.setForeground(QColor("#a12626"))
        elif state == "empty":
            item.setForeground(QColor("#666666"))
        else:
            item.setForeground(self.palette().color(QPalette.ColorRole.Text))

    def _on_batch_item_changed(self, _item: QListWidgetItem) -> None:
        self.batch_filter_changed.emit()

    def hide_batch(self) -> None:
        """Hide the entry list without telling the window (search is being replaced)."""
        self.batch_list.blockSignals(True)
        self.batch_list.clear()
        self.batch_list.blockSignals(False)
        self.batch_box.setVisible(False)
        self.batch_file_label.clear()

    def _close_batch(self) -> None:
        self.hide_batch()
        self.batch_closed.emit()
