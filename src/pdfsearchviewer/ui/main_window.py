from __future__ import annotations

import csv
import json
from dataclasses import replace
from functools import partial
from pathlib import Path

from PySide6.QtCore import QEvent, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStatusBar,
    QTabWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from ..binder import (
    BlankPart,
    FilePart,
    assemble_binder,
    composition_key,
    file_part_from_index,
    logical_pages,
    source_pdf_page,
)
from ..batch import (
    BatchLineResult,
    BatchSession,
    PatternFileError,
    apply_batch_session,
    batch_session_to_json,
    capture_batch_session,
    flatten_batch_hits,
    format_batch_label,
    load_pattern_lines,
    run_batch,
    summarize_batch,
)
from ..cache import IndexCache
from ..checks import (
    builtin_presets,
    default_checks_dir,
    export_user_checks as write_checks_bundle,
    install_imported_checks,
    load_checks_from_file,
    load_user_checks,
    path_for_name,
    save_user_check,
)
from ..indexer import file_fingerprint, index_pdf
from ..models import (
    AlignMode,
    CameraSettings,
    DocumentIndex,
    Hit,
    LayoutMode,
    RegionScope,
    SearchQuery,
    ViewMode,
    default_align_for_view,
)
from ..normalize import color_to_hex
from ..page_numbers import to_display_page
from ..renderer import PdfRenderSession
from ..prefs import AppPrefs, default_prefs_path, load_prefs, save_prefs
from ..search_engine import attach_highlight_boxes, search
from ..session_source import (
    SavedBlank,
    SavedFile,
    missing_files,
    source_from_document_path,
    source_from_json,
    source_label,
    source_tip,
    source_to_json,
)
from .check_dialog import CheckDialog, prompt_save_check_name
from .fields import fit_field, run_on_return
from .file_list import FileListPanel
from .help_guide import OperationHelpDialog
from .hit_detail_bar import HitDetailBar
from .hit_grid import HitGrid
from .hit_table import HitTable, build_hit_table_row
from .page_view import PageView
from .search_panel import SearchPanel
from .settings_dialog import SettingsDialog
from .stats_panel import StatsPanel
from .toolbar_scroll import ToolbarScroll

# Page toolbar fits inside this width. Narrower than the old one-row camera strip,
# so the right-hand stats pane can be dragged open.
_CENTER_MIN_WIDTH = 560
_RIGHT_PREF_WIDTH = 300


class _ContentHeightScroll(QScrollArea):
    """Search form: height follows the form; width may shrink to two thirds.

    Below the form's own width, the extra fields scroll sideways. A short
    window scrolls the form vertically instead of clipping the lower fields.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._syncing = False
        self.horizontalScrollBar().rangeChanged.connect(self._on_hbar_range)

    def _on_hbar_range(self, _minimum: int, _maximum: int) -> None:
        if self._syncing:
            return
        self._syncing = True
        self.updateGeometry()
        self._syncing = False

    def _preferred_height(self) -> int:
        child = self.widget()
        if child is None:
            return super().sizeHint().height()
        height = child.sizeHint().height() + 2 * self.frameWidth()
        bar = self.horizontalScrollBar()
        if bar.maximum() > 0:
            height += bar.sizeHint().height()
        return height

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        hint.setHeight(self._preferred_height())
        return hint

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        child = self.widget()
        if child is not None:
            form_w = max(child.minimumSizeHint().width(), child.sizeHint().width())
            hint.setWidth(max(hint.width(), (form_w * 2) // 3))
        # Prefer the full form, but allow a short window to shrink this pane
        # so the vertical scrollbar can reach the lower fields.
        hint.setHeight(min(self._preferred_height(), 180))
        return hint


class MainWindow(QMainWindow):
    def __init__(
        self,
        *,
        cache_path: str | Path | None = None,
        checks_dir: str | Path | None = None,
        prefs_path: str | Path | None = None,
    ):
        super().__init__()
        self.setWindowTitle("PDFSearchViewer")
        self.resize(1400, 900)

        self._checks_dir_override = (
            Path(checks_dir) if checks_dir is not None else None
        )
        self._prefs_path = (
            Path(prefs_path) if prefs_path is not None else default_prefs_path()
        )
        self.prefs = load_prefs(self._prefs_path)
        self.cache = IndexCache(cache_path)
        self.index: DocumentIndex | None = None
        self._file_indexes: dict[str, DocumentIndex] = {}
        self._binder_key: tuple | None = None
        self._applied_parts: list[FilePart | BlankPart] = []
        self.hits: list[Hit] = []
        self.camera = CameraSettings()
        self.render_session: PdfRenderSession | None = None
        self.current_search_id: int | None = None
        # Query that produced ``hits``. Saving a session uses this, not later edits.
        self._session_query: SearchQuery | None = None
        self._hit_by_id: dict[int, Hit] = {}
        # Hits currently shown (after the batch entry checkboxes).
        self._shown_by_id: dict[int, Hit] = {}
        self._researching = False
        self._batch_results: list[BatchLineResult] = []
        self._batch_lines: list[tuple[int, str]] = []
        self._batch_path: Path | None = None
        self._hit_entry: dict[int, int] = {}
        self._in_batch_run = False
        self._syncing_hit_views = False

        self._build_ui()
        self._build_menu()
        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.timeout.connect(self._flush_render_queue)
        self._pending_render_ids: list[int] = []

    def _hit_limit(self) -> int:
        return self.prefs.clamped().max_hits

    def _raw_hit_limit(self) -> int:
        return self.prefs.clamped().max_raw_hits()

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)

        # Left: search locks to content height (no scrollbar); sessions fill rest
        left = QWidget()
        left.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding
        )
        left_l = QVBoxLayout(left)
        left_l.setContentsMargins(0, 0, 0, 0)
        left_l.setSpacing(4)
        self.file_list = FileListPanel()
        self.file_list.add_requested.connect(self._add_pdfs)
        self.file_list.composition_changed.connect(self._on_binder_edited)
        left_l.addWidget(self.file_list, stretch=1)
        self.search_panel = SearchPanel()
        self.search_panel.search_requested.connect(self.run_search)
        self.search_panel.filters_changed.connect(self._on_filters_changed)
        self.file_list.page_offset_changed.connect(self._on_page_offset_changed)
        self.search_panel.batch_open_requested.connect(self.open_batch)
        self.search_panel.batch_rerun_requested.connect(self._rerun_batch)
        self.search_panel.batch_filter_changed.connect(self._refresh_presentation)
        self.search_panel.batch_closed.connect(self._on_batch_closed)
        self._search_scroll = _ContentHeightScroll()
        self._search_scroll.setWidgetResizable(True)
        self._search_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._search_scroll.setAlignment(
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
        )
        self._search_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        # A short window must scroll the form, not clip the lower fields.
        self._search_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self._search_scroll.setWidget(self.search_panel)
        self._search_scroll.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred
        )
        self.search_panel.installEventFilter(self)
        left_l.addWidget(self._search_scroll, stretch=0)
        self._session_label = QLabel("已保存会话")
        left_l.addWidget(self._session_label)
        self.session_list = QListWidget()
        self.session_list.itemDoubleClicked.connect(self._load_session)
        row_h = max(18, self.session_list.fontMetrics().height() + 6)
        self._session_min_h = row_h * 5 + 8
        self.session_list.setMinimumHeight(self._session_min_h)
        self.session_list.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.session_list.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        left_l.addWidget(self.session_list, stretch=0)
        self._session_refresh = QPushButton("刷新会话列表")
        self._session_refresh.clicked.connect(self._refresh_sessions)
        left_l.addWidget(self._session_refresh)
        self._left_pane = left
        self._fitting_sessions = False
        left.installEventFilter(self)
        self._refresh_sessions()

        # Center: camera + grid + detail
        center = QWidget()
        center.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        center_l = QVBoxLayout(center)
        center_l.setContentsMargins(0, 0, 0, 0)
        center_l.setSpacing(4)
        self.view_mode_combo = QComboBox()
        self.view_mode_combo.addItem("局部", ViewMode.LOCAL.value)
        self.view_mode_combo.addItem("书籍", ViewMode.BOOK.value)
        self.view_mode_combo.addItem("全宽", ViewMode.FIT_WIDTH.value)
        self.view_mode_combo.addItem("全高", ViewMode.FIT_HEIGHT.value)
        view_idx = self.view_mode_combo.findData(self.camera.view_mode.value)
        if view_idx >= 0:
            self.view_mode_combo.setCurrentIndex(view_idx)
        self.align_combo = QComboBox()
        self.align_combo.addItem("左对齐", AlignMode.LEFT.value)
        self.align_combo.addItem("上对齐", AlignMode.TOP.value)
        self.align_combo.addItem("居中", AlignMode.CENTER.value)
        align_idx = self.align_combo.findData(self.camera.align.value)
        if align_idx >= 0:
            self.align_combo.setCurrentIndex(align_idx)
        self.layout_combo = QComboBox()
        self.layout_combo.addItem("横排", LayoutMode.ROW.value)
        self.layout_combo.addItem("竖排", LayoutMode.COLUMN.value)
        self.cols_label = QLabel("列数")
        self._syncing_align = False

        self.zoom_spin = QDoubleSpinBox()
        self.zoom_spin.setRange(0.5, 8.0)
        self.zoom_spin.setSingleStep(0.25)
        self.zoom_spin.setValue(self.camera.zoom)
        fit_field(self.zoom_spin, "8.00")
        self.pan_x_spin = QDoubleSpinBox()
        self.pan_x_spin.setRange(-500, 500)
        self.pan_x_spin.setValue(0)
        fit_field(self.pan_x_spin, "-500.00")
        self.pan_y_spin = QDoubleSpinBox()
        self.pan_y_spin.setRange(-500, 500)
        self.pan_y_spin.setValue(0)
        fit_field(self.pan_y_spin, "-500.00")
        self.tile_w_spin = QSpinBox()
        self.tile_w_spin.setRange(80, 800)
        self.tile_w_spin.setValue(self.camera.tile_w)
        fit_field(self.tile_w_spin, "800")
        self.tile_h_spin = QSpinBox()
        self.tile_h_spin.setRange(60, 600)
        self.tile_h_spin.setValue(self.camera.tile_h)
        fit_field(self.tile_h_spin, "600")
        self.cols_spin = QSpinBox()
        self.cols_spin.setRange(1, 12)
        self.cols_spin.setValue(self.camera.columns)
        fit_field(self.cols_spin, "12")

        for combo in (self.view_mode_combo, self.align_combo, self.layout_combo):
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
            combo.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

        cam_row = QHBoxLayout()
        cam_row.setSpacing(2)
        self._cam_labels: dict[QWidget, QLabel] = {}
        for widget, label in (
            (self.view_mode_combo, "视窗"),
            (self.align_combo, "对齐"),
            (self.layout_combo, "排列"),
            (self.zoom_spin, "缩放"),
            (self.pan_x_spin, "平移X"),
            (self.pan_y_spin, "平移Y"),
            (self.tile_w_spin, "窗宽"),
            (self.tile_h_spin, "窗高"),
        ):
            lab = QLabel(label)
            self._cam_labels[widget] = lab
            cam_row.addWidget(lab)
            cam_row.addWidget(widget)
            run_on_return(widget, self._apply_camera)
        self._cam_labels[self.cols_spin] = self.cols_label
        cam_row.addWidget(self.cols_label)
        cam_row.addWidget(self.cols_spin)
        run_on_return(self.cols_spin, self._apply_camera)
        apply_cam = QPushButton("应用视图")
        apply_cam.clicked.connect(self._apply_camera)
        cam_row.addWidget(apply_cam)
        cam_row.addStretch(1)

        self.view_mode_combo.currentIndexChanged.connect(self._on_view_mode_changed)
        self.layout_combo.currentIndexChanged.connect(self._on_layout_changed)

        self.hit_grid = HitGrid()
        self.hit_grid.hit_selected.connect(self._on_hit_selected)
        self.hit_grid.hit_activated.connect(self._on_hit_activated)
        self.hit_grid.mark_changed.connect(self._on_mark)
        self.hit_grid.viewport_needs_render.connect(self._queue_render)

        self.hit_table = HitTable()
        self.hit_table.hit_selected.connect(self._on_table_hit_selected)
        self.hit_table.hit_activated.connect(self._on_table_hit_activated)

        self.page_view = PageView()
        self.page_view.style_picked.connect(self._on_style_picked)
        self.page_view.text_picked.connect(self._on_text_picked)
        self.page_view.region_picked.connect(self._on_region_picked)
        self.page_view.region_adjusted.connect(self._on_region_adjusted)

        self.center_tabs = QTabWidget()
        self.center_tabs.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.hits_tab = QWidget()
        hits_l = QVBoxLayout(self.hits_tab)
        hits_l.setContentsMargins(0, 0, 0, 0)
        hits_l.setSpacing(2)
        hits_l.addWidget(ToolbarScroll(cam_row))
        hits_l.addWidget(self.hit_grid, stretch=1)
        self.center_tabs.addTab(self.page_view, "页面浏览")
        self.center_tabs.addTab(self.hits_tab, "命中聚合-小窗")
        self.center_tabs.addTab(self.hit_table, "命中聚合-表格")
        self.center_tabs.setCurrentWidget(self.page_view)
        self._center_tab_before = self.page_view
        self.center_tabs.currentChanged.connect(self._on_center_tab_changed)

        self.detail_bar = HitDetailBar()

        center_l.addWidget(self.center_tabs, stretch=1)
        center_l.addWidget(self.detail_bar)
        self._on_view_mode_changed()
        self._on_layout_changed()

        # Right: stats
        self.stats_panel = StatsPanel()
        self.stats_panel.filter_requested.connect(self._on_stat_filter)

        # Left may shrink by about a third (search form then scrolls sideways)
        # and can be dragged wider than the form. Center stays wide enough for
        # the page toolbar; giving width up is what lets the stats pane open.
        self._center_pane = center
        self._center_pane.setMinimumWidth(_CENTER_MIN_WIDTH)
        self._splitter = splitter
        self._split_initialized = False
        self._split_retry_pending = False
        self._split_retries = 0
        splitter.addWidget(left)
        splitter.addWidget(center)
        splitter.addWidget(self.stats_panel)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        self._apply_pane_limits()
        form_w = self._form_width()
        splitter.setSizes([form_w, 900, _RIGHT_PREF_WIDTH])

        root.addWidget(splitter, stretch=1)
        self.setStatusBar(QStatusBar())
        self.statusBar().showMessage("打开 PDF 开始检查")
        self.statusBar().hide()

    def _form_width(self) -> int:
        return max(
            self.search_panel.sizeHint().width(),
            self.search_panel.minimumSizeHint().width(),
            1,
        )

    def _apply_pane_limits(self) -> None:
        """Left pane can shrink by about a third, and has no maximum width."""
        form_w = self._form_width()
        files_w = self.file_list.minimumSizeHint().width()
        # File-list buttons already sit near two thirds of the form; don't clip them.
        self._left_pane.setMinimumWidth(max(files_w, (form_w * 2) // 3))

    def changeEvent(self, event) -> None:  # noqa: N802 — Qt API
        super().changeEvent(event)
        if event.type() == QEvent.Type.DevicePixelRatioChange and self.render_session:
            self.hit_grid.force_rerender_all_visible()

    def showEvent(self, event) -> None:  # noqa: N802 — Qt API
        super().showEvent(event)
        if self._split_initialized or self._split_retry_pending:
            return
        self._split_retry_pending = True
        QTimer.singleShot(0, self._retry_initial_split)

    def _retry_initial_split(self) -> None:
        self._split_retry_pending = False
        if self._split_initialized:
            return
        if self._splitter.width() <= 0 and self._split_retries < 5:
            self._split_retries += 1
            self._split_retry_pending = True
            QTimer.singleShot(0, self._retry_initial_split)
            return
        self._split_initialized = True
        self._apply_initial_split()
        self._lock_search_form_height()
        self._fit_session_list()

    def _apply_initial_split(self) -> None:
        self._apply_pane_limits()
        total = self._splitter.width()
        if total <= 0:
            return
        left = max(self._left_pane.minimumWidth(), self._form_width())
        right = max(self.stats_panel.minimumWidth(), _RIGHT_PREF_WIDTH)
        center_min = max(self._center_pane.minimumWidth(), _CENTER_MIN_WIDTH)
        if left + right + center_min > total:
            right = max(self.stats_panel.minimumWidth(), total - left - center_min)
        if left + right + center_min > total:
            left = max(self._left_pane.minimumWidth(), total - right - center_min)
        self._splitter.setSizes([left, max(center_min, total - left - right), right])

    def eventFilter(self, watched, event):  # noqa: N802 — Qt API
        if (
            watched is self.search_panel
            and event.type() == QEvent.Type.LayoutRequest
        ):
            self._lock_search_form_height()
            self._search_scroll.updateGeometry()
            self._fit_session_list()
        elif watched is self._left_pane and event.type() == QEvent.Type.Resize:
            self._fit_session_list()
        return super().eventFilter(watched, event)

    def _lock_search_form_height(self) -> None:
        """Keep the form at its own height so a short viewport scrolls to it."""
        hint = self.search_panel.sizeHint().height()
        if hint > 0 and self.search_panel.minimumHeight() != hint:
            self.search_panel.setMinimumHeight(hint)

    def _fit_session_list(self) -> None:
        """Keep the saved-session list at two thirds of the height it used to fill."""
        if self._fitting_sessions:
            return
        left = self._left_pane
        if left.height() <= 0:
            return
        layout = left.layout()
        margins = layout.contentsMargins()
        spacing = max(0, layout.spacing())
        fixed = (
            self._search_scroll.sizeHint().height()
            + self._session_label.sizeHint().height()
            + self._session_refresh.sizeHint().height()
            + margins.top()
            + margins.bottom()
            + spacing * 4
        )
        full = left.height() - fixed - self.file_list.minimumSizeHint().height()
        target = max(self._session_min_h, int(round(full * 2 / 3)))
        if self.session_list.height() == target and self.session_list.maximumHeight() == target:
            return
        self._fitting_sessions = True
        try:
            self.session_list.setFixedHeight(target)
        finally:
            self._fitting_sessions = False

    def _build_menu(self) -> None:
        self._toolbar = QToolBar("主工具")
        self.addToolBar(self._toolbar)
        open_act = QAction("打开 PDF…", self)
        open_act.setToolTip("一次选择一个或多个 PDF。列表不为空时，可替换或追加。")
        open_act.triggered.connect(self.open_pdf)
        add_act = QAction("添加 PDF…", self)
        add_act.setToolTip("把一个或多个 PDF 追加到文件列表末尾。")
        add_act.triggered.connect(self._add_pdfs)
        batch_act = QAction("批处理搜索…", self)
        batch_act.triggered.connect(self.open_batch)
        export_csv = QAction("导出 CSV", self)
        export_csv.triggered.connect(self.export_csv)
        export_json = QAction("导出 JSON", self)
        export_json.triggered.connect(self.export_json)
        save_sess = QAction("保存会话", self)
        save_sess.triggered.connect(self.save_session)
        self._toolbar.addAction(open_act)
        self._toolbar.addAction(add_act)
        self._toolbar.addAction(save_sess)
        self._toolbar.addAction(export_csv)
        self._toolbar.addAction(export_json)

        menu = self.menuBar().addMenu("文件")
        menu.addAction(open_act)
        menu.addAction(add_act)
        menu.addAction(batch_act)
        menu.addAction(save_sess)
        menu.addAction(export_csv)
        menu.addAction(export_json)

        self._checks_menu = self.menuBar().addMenu("专项检查")
        self._checks_dir = (
            self._checks_dir_override
            if self._checks_dir_override is not None
            else default_checks_dir()
        )
        self._rebuild_checks_menu()

        view_menu = self.menuBar().addMenu("视图")
        self._show_toolbar_act = QAction("显示工具栏", self)
        self._show_toolbar_act.setCheckable(True)
        self._show_toolbar_act.setChecked(False)
        self._show_toolbar_act.toggled.connect(self._toolbar.setVisible)
        self._toolbar.visibilityChanged.connect(self._sync_toolbar_action)
        view_menu.addAction(self._show_toolbar_act)
        self._toolbar.setVisible(False)

        self._show_statusbar_act = QAction("显示状态栏", self)
        self._show_statusbar_act.setCheckable(True)
        self._show_statusbar_act.setChecked(False)
        self._show_statusbar_act.toggled.connect(self.statusBar().setVisible)
        view_menu.addAction(self._show_statusbar_act)

        edit_menu = self.menuBar().addMenu("编辑")
        settings_act = QAction("设置…", self)
        settings_act.triggered.connect(self.open_settings)
        edit_menu.addAction(settings_act)

        help_menu = self.menuBar().addMenu("帮助")
        ops_act = QAction("操作指导…", self)
        ops_act.setToolTip("分组选中、取消选中等界面操作说明")
        ops_act.triggered.connect(self._show_operation_help)
        help_menu.addAction(ops_act)
        regex_act = QAction("正则表达式语法…", self)
        regex_act.setToolTip("本应用的正则方言：^ / $ 为行首行尾，其余同 Python re")
        regex_act.triggered.connect(self._open_regex_docs)
        help_menu.addAction(regex_act)
        locale_act = QAction("本地字符集转义…", self)
        locale_act.setToolTip("\\y \\Y \\c \\C \\p \\P \\j \\J 说明")
        locale_act.triggered.connect(self._show_locale_escapes_help)
        help_menu.addAction(locale_act)

    def open_settings(self) -> None:
        dialog = SettingsDialog(self.prefs, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.prefs = dialog.result_prefs()
        save_prefs(self.prefs, self._prefs_path)

    def _open_regex_docs(self) -> None:
        from ..regex_locale import REGEX_SYNTAX_HELP

        box = QMessageBox(self)
        box.setWindowTitle("正则表达式语法")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(REGEX_SYNTAX_HELP)
        docs_btn = box.addButton(
            "打开 Python 文档", QMessageBox.ButtonRole.ActionRole
        )
        box.addButton("关闭", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is docs_btn:
            QDesktopServices.openUrl(
                QUrl("https://docs.python.org/zh-cn/3/library/re.html")
            )

    def _show_operation_help(self) -> None:
        dialog = getattr(self, "_operation_help", None)
        if dialog is None:
            dialog = OperationHelpDialog(self)
            self._operation_help = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _show_locale_escapes_help(self) -> None:
        from ..regex_locale import LOCALE_ESCAPE_HELP

        QMessageBox.information(self, "本地字符集转义", LOCALE_ESCAPE_HELP)

    def _sync_toolbar_action(self, visible: bool) -> None:
        act = self._show_toolbar_act
        if act.isChecked() == visible:
            return
        act.blockSignals(True)
        act.setChecked(visible)
        act.blockSignals(False)

    def _rebuild_checks_menu(self) -> None:
        self._checks_menu.clear()
        for preset in builtin_presets():
            act = QAction(preset.name, self._checks_menu)
            act.triggered.connect(partial(self._open_check, preset))
            self._checks_menu.addAction(act)
        self._checks_menu.addSeparator()
        saved = load_user_checks(self._checks_dir)
        if not saved:
            empty = QAction("（没有另存的检查）", self._checks_menu)
            empty.setEnabled(False)
            self._checks_menu.addAction(empty)
        else:
            for preset in saved:
                act = QAction(preset.name, self._checks_menu)
                act.triggered.connect(partial(self._open_check, preset))
                self._checks_menu.addAction(act)
        self._checks_menu.addSeparator()
        save_current_act = QAction("当前搜索另存为…", self._checks_menu)
        save_current_act.setToolTip(
            "把左侧当前的搜索式、选项和匹配范围存成专项检查。页码偏置仍归当前这本书。"
        )
        save_current_act.triggered.connect(self.save_current_search_as_check)
        self._checks_menu.addAction(save_current_act)
        export_act = QAction("导出用户检查…", self._checks_menu)
        export_act.setEnabled(bool(saved))
        export_act.triggered.connect(self.export_user_checks)
        self._checks_menu.addAction(export_act)
        import_act = QAction("导入用户检查…", self._checks_menu)
        import_act.triggered.connect(self.import_user_checks)
        self._checks_menu.addAction(import_act)

    def save_current_search_as_check(self) -> None:
        """Save the left-hand search setup as a user check."""
        if self._in_batch_run or self._batch_results:
            QMessageBox.information(
                self,
                "另存为专项检查",
                "批处理不是单条检索。请先关闭条目筛选，或改用普通搜索后再另存。",
            )
            return
        params = self.search_panel.capture_check()
        pattern = params.pattern.strip()
        if not pattern:
            QMessageBox.information(self, "另存为专项检查", "请输入搜索式")
            return
        suggestion = pattern if len(pattern) <= 40 else pattern[:40]
        name = prompt_save_check_name(
            self,
            self._checks_dir,
            suggestion=suggestion,
            title="另存为专项检查",
        )
        if name is None:
            return
        params.name = name
        try:
            save_user_check(self._checks_dir, params)
        except OSError as exc:
            QMessageBox.warning(self, "另存为专项检查", str(exc))
            return
        # Rebuild after this menu action returns. Clearing the menu now
        # would delete the action whose slot is still running.
        QTimer.singleShot(0, self._rebuild_checks_menu)
        self.statusBar().showMessage(f"已另存专项检查「{name}」")

    def export_user_checks(self) -> None:
        saved = load_user_checks(self._checks_dir)
        if not saved:
            QMessageBox.information(self, "导出用户检查", "没有可导出的用户检查")
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "导出用户检查",
            "专项检查.json",
            "JSON (*.json);;所有文件 (*.*)",
        )
        if not path:
            return
        out = Path(path)
        if out.suffix.lower() != ".json":
            out = out.with_suffix(".json")
        try:
            write_checks_bundle(out, saved)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "导出用户检查", str(exc))
            return
        self.statusBar().showMessage(f"已导出 {len(saved)} 项用户检查：{out.name}")

    def import_user_checks(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "导入用户检查",
            "",
            "JSON (*.json);;所有文件 (*.*)",
        )
        if not path:
            return
        try:
            incoming = load_checks_from_file(Path(path))
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
            QMessageBox.warning(self, "导入用户检查", str(exc))
            return
        conflicts = [
            item.name
            for item in incoming
            if path_for_name(self._checks_dir, item.name).exists()
        ]
        overwrite = False
        if conflicts:
            listed = "、".join(conflicts[:8])
            if len(conflicts) > 8:
                listed += f" 等 {len(conflicts)} 项"
            answer = QMessageBox.question(
                self,
                "导入用户检查",
                f"以下检查已存在：{listed}\n是否覆盖？选「否」则跳过同名项。",
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.No,
            )
            if answer == QMessageBox.StandardButton.Cancel:
                return
            overwrite = answer == QMessageBox.StandardButton.Yes
        try:
            result = install_imported_checks(
                self._checks_dir, incoming, overwrite=overwrite
            )
        except OSError as exc:
            QMessageBox.warning(self, "导入用户检查", str(exc))
            return
        self._rebuild_checks_menu()
        parts = [f"写入 {result.written} 项"]
        if result.overwritten:
            parts.append(f"其中覆盖 {result.overwritten} 项")
        if result.skipped:
            parts.append(f"跳过 {result.skipped} 项")
        self.statusBar().showMessage("导入完成：" + "，".join(parts))

    def _open_check(self, preset, _checked: bool = False) -> None:
        dialog = CheckDialog(
            preset,
            parent=self,
            last_page=self.search_panel.last_display_page(),
        )
        dirty = False

        def _mark_dirty() -> None:
            nonlocal dirty
            dirty = True

        dialog.saved.connect(_mark_dirty)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        params = dialog.result_params() if accepted else None
        if dirty:
            # Rebuild after this menu action returns. Clearing the menu now
            # would delete the action whose slot is still running.
            QTimer.singleShot(0, self._rebuild_checks_menu)
        if params is None:
            return
        self.search_panel.apply_check(params)
        self.run_search(self.search_panel.build_search_query())

    def open_pdf(self) -> None:
        self._pick_pdfs(replace=True)

    def _add_pdfs(self) -> None:
        self._pick_pdfs(replace=False)

    def _pick_pdfs(self, *, replace: bool) -> None:
        title = "打开 PDF" if replace else "添加 PDF"
        paths, _ = QFileDialog.getOpenFileNames(self, title, "", "PDF (*.pdf)")
        if not paths:
            return
        if replace and self.file_list.parts():
            choice = self._ask_replace_or_append()
            if choice is None:
                return
            replace = choice
        self._ingest_paths(paths, replace=replace)

    def _ask_replace_or_append(self) -> bool | None:
        box = QMessageBox(self)
        box.setWindowTitle("打开 PDF")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText("文件列表里已有文件。这些 PDF 要替换当前列表，还是追加到末尾？")
        replace_btn = box.addButton("替换", QMessageBox.ButtonRole.AcceptRole)
        append_btn = box.addButton("追加", QMessageBox.ButtonRole.YesRole)
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(replace_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked is replace_btn:
            return True
        if clicked is append_btn:
            return False
        return None

    def _ingest_paths(self, paths: list[str], *, replace: bool) -> None:
        parts, errors, cancelled = self._load_file_parts(paths)
        if cancelled:
            self.statusBar().showMessage("已取消，未改变文件列表")
        if errors:
            QMessageBox.warning(self, "部分文件未能加入", "\n".join(errors))
        if cancelled or not parts:
            return
        if replace:
            self.file_list.set_parts(parts)
        else:
            self.file_list.add_parts(parts)
        self._apply_binder(status_prefix="已打开" if replace else "已添加")

    def _load_file_parts(
        self, paths: list[str]
    ) -> tuple[list[FilePart], list[str], bool]:
        class _Cancelled(Exception):
            pass

        progress = QProgressDialog("正在加入 PDF…", "取消", 0, max(1, len(paths)), self)
        progress.setWindowTitle("打开 PDF")
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(400)
        progress.setValue(0)
        loaded: list[FilePart] = []
        errors: list[str] = []
        cancelled = False
        try:
            for i, path in enumerate(paths):
                if progress.wasCanceled():
                    cancelled = True
                    break
                name = Path(path).name
                progress.setLabelText(f"{i + 1}/{len(paths)}  {name}")
                progress.setValue(i)
                QApplication.processEvents()

                def on_page(cur: int, total: int, *, name: str = name, i: int = i) -> None:
                    progress.setLabelText(
                        f"{i + 1}/{len(paths)}  {name}    索引 {cur}/{total}"
                    )
                    QApplication.processEvents()
                    if progress.wasCanceled():
                        raise _Cancelled()

                try:
                    index = self._index_one(path, on_page)
                except _Cancelled:
                    cancelled = True
                    break
                except Exception as exc:
                    errors.append(f"{name}: {exc}")
                    continue
                loaded.append(file_part_from_index(index))
        finally:
            progress.setValue(progress.maximum())
            progress.close()
        if cancelled:
            return [], errors, True
        return loaded, errors, False

    def _index_one(self, path: str, on_page) -> DocumentIndex:
        fingerprint = file_fingerprint(path)
        cached = self._file_indexes.get(fingerprint)
        if cached is not None:
            return cached
        stored = self.cache.get_index(fingerprint)
        if stored is not None and Path(stored.path).exists():
            stored.path = str(Path(path).resolve())
            self._file_indexes[fingerprint] = stored
            return stored
        indexed = index_pdf(path, progress=on_page)
        self.cache.put_index(indexed)
        self._file_indexes[fingerprint] = indexed
        return indexed

    def _on_binder_edited(self) -> None:
        self._apply_binder(status_prefix="文件列表已更新")

    def _apply_binder(self, *, status_prefix: str) -> None:
        parts = self.file_list.parts()
        key = composition_key(parts)
        if key == self._binder_key:
            return
        try:
            index, session = self._compose(parts)
        except Exception as exc:
            self.file_list.set_parts(self._applied_parts)
            QMessageBox.critical(self, "无法组成文件列表", str(exc))
            return
        had_hits = bool(self.hits)
        self._binder_key = key
        self._applied_parts = list(parts)
        self._install_document(index, session, status_prefix=status_prefix, had_hits=had_hits)

    def _compose(
        self, parts: list[FilePart | BlankPart]
    ) -> tuple[DocumentIndex | None, PdfRenderSession | None]:
        if not parts:
            return None, None
        indexes: dict[str, DocumentIndex] = {}
        for part in parts:
            if not isinstance(part, FilePart):
                continue
            index = self._file_indexes.get(part.fingerprint)
            if index is None:
                raise RuntimeError(f"缺少索引：{Path(part.path).name}")
            indexes[part.fingerprint] = index
        document = assemble_binder(parts, indexes)
        pages = logical_pages(parts, indexes)
        session = PdfRenderSession(pages=pages) if pages else None
        return document, session

    def _install_document(
        self,
        index: DocumentIndex | None,
        session: PdfRenderSession | None,
        *,
        status_prefix: str,
        had_hits: bool,
    ) -> None:
        self.hits = []
        self.current_search_id = None
        self._session_query = None
        self._hit_by_id = {}
        self._shown_by_id = {}
        self.search_panel.hide_batch()
        self._drop_batch_filter()
        offset = self._page_offset()
        self.search_panel.set_page_offset(offset)
        self.hit_grid.set_page_offset(offset)
        self.hit_grid.set_hits([])
        self.stats_panel.set_hits([])
        self.hit_table.set_rows([], show_entry=False)
        self.detail_bar.clear()
        if self.render_session is not None:
            self.render_session.close()
        self.index = index
        self.render_session = session
        self.page_view.set_session(session, index)
        self.page_view.set_page_offset(offset)
        self.page_view.set_hits([])
        self.search_panel.set_page_count(0 if index is None else index.page_count)
        self._refresh_sessions()
        if session is not None:
            self.center_tabs.setCurrentWidget(self.page_view)
        self._update_title()
        message = self._binder_status(status_prefix)
        if had_hits:
            message += "。请重新搜索"
        self.statusBar().showMessage(message)

    def _binder_status(self, prefix: str) -> str:
        parts = self._applied_parts
        if not parts or self.index is None:
            return "文件列表已清空"
        files = sum(isinstance(part, FilePart) for part in parts)
        blanks = sum(isinstance(part, BlankPart) for part in parts)
        extra = f"，含空白页 {blanks}" if blanks else ""
        return f"{prefix}：{files} 个文件{extra}，共 {self.index.page_count} 页"

    def _update_title(self) -> None:
        parts = self._applied_parts
        files = [part for part in parts if isinstance(part, FilePart)]
        if not parts or self.index is None:
            self.setWindowTitle("PDFSearchViewer")
        elif not files:
            self.setWindowTitle(f"PDFSearchViewer — 空白页 {self.index.page_count}")
        elif len(parts) == 1:
            self.setWindowTitle(f"PDFSearchViewer — {Path(files[0].path).name}")
        else:
            self.setWindowTitle(
                f"PDFSearchViewer — {len(files)} 个文件，{self.index.page_count} 页"
            )

    def run_search(self, query: SearchQuery, *, focus_hits: bool = True) -> None:
        if not self.index:
            QMessageBox.information(self, "提示", "请先打开 PDF")
            return
        if not query.pattern:
            QMessageBox.information(self, "提示", "请输入搜索")
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            style, page_from, page_to = self.search_panel.match_bounds()
            outcome = search(
                self.index,
                query,
                max_hits=self._hit_limit(),
                max_raw_hits=self._raw_hit_limit(),
                style=style,
                page_from=page_from,
                page_to=page_to,
            )
            self.current_search_id = None
            self._drop_batch_filter()
            self.search_panel.hide_batch()
            status = None
            if outcome.truncated:
                status = (
                    f"命中过多，已达上限约 {outcome.limit} 处"
                    "（可收窄检索式或范围后重新搜索）"
                )
            self._install_hits(outcome.hits, status=status, focus_hits=focus_hits)
            self._session_query = self.search_panel.build_query()
            if outcome.truncated:
                QMessageBox.information(
                    self,
                    "命中过多",
                    f"命中已达上限 {outcome.limit} 处，已截断以免界面卡死。\n"
                    "可收窄检索式或样式、坐标、页码范围后重新搜索。\n"
                    "命中上限可在「编辑 → 设置」中调整。",
                )
        except ValueError as e:
            QMessageBox.warning(self, "搜索错误", str(e))
        finally:
            QApplication.restoreOverrideCursor()

    def _install_hits(
        self,
        hits: list[Hit],
        *,
        status: str | None = None,
        focus_hits: bool = True,
    ) -> None:
        self.detail_bar.clear()
        if self.index is not None:
            attach_highlight_boxes(hits, self.index)
        self.hits = hits
        self._hit_by_id = {h.hit_id: h for h in self.hits}
        offset = self._page_offset()
        self.hit_grid.set_page_offset(offset)
        self.hit_grid.set_camera(self.camera)
        self.page_view.set_page_offset(offset)
        self._refresh_presentation(status=status)
        if focus_hits:
            self.center_tabs.setCurrentWidget(self.hits_tab)

    def _presentation_hits(self) -> list[Hit]:
        """Hits to show. Style, region, and page range already shaped the search."""
        return self._apply_entry_filter(self.hits)

    def _apply_entry_filter(self, hits: list[Hit]) -> list[Hit]:
        if not self._batch_results:
            return hits
        checked = self.search_panel.checked_batch_indices()
        return [h for h in hits if self._hit_entry.get(h.hit_id) in checked]

    def _ui_hit(self, hit_id: int) -> Hit | None:
        """Prefer the hit as shown (batch entry filter may hide some)."""
        return self._shown_by_id.get(hit_id) or self._hit_by_id.get(hit_id)

    def _refresh_presentation(self, status: str | None = None) -> None:
        if self._in_batch_run:
            return
        self._sync_region_overlay()
        shown = self._presentation_hits()
        self._shown_by_id = {h.hit_id: h for h in shown}
        self.hit_grid.set_hits(shown)
        self.stats_panel.set_hits(shown)
        self.page_view.set_hits(shown)
        self._refresh_hit_table()
        if self._batch_results:
            self._sync_batch_labels()
        if status is not None:
            self.statusBar().showMessage(status)
            return
        total = len(self.hits)
        n = len(shown)
        if total and n != total:
            self.statusBar().showMessage(f"找到 {total} 处命中，显示 {n} 处")
        elif total:
            self.statusBar().showMessage(f"找到 {total} 处命中")
        else:
            self.statusBar().showMessage("无命中")

    def open_batch(self) -> None:
        if self._in_batch_run:
            return
        if not self.index:
            QMessageBox.information(self, "提示", "请先打开 PDF")
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            "批处理文本",
            "",
            "文本 (*.txt);;所有文件 (*.*)",
        )
        if not path:
            return
        try:
            lines = load_pattern_lines(path)
        except PatternFileError as e:
            QMessageBox.warning(self, "批处理", str(e))
            return
        if not lines:
            QMessageBox.information(self, "批处理", "文件中没有可搜索的行（空行已跳过）")
            return
        self._batch_path = Path(path)
        self._batch_lines = lines
        self._execute_batch()

    def _rerun_batch(self) -> None:
        if not self._batch_lines:
            return
        self._execute_batch()

    def _execute_batch(self, *, focus_hits: bool = True) -> None:
        if self._in_batch_run or not self.index or not self._batch_lines:
            return
        template = self.search_panel.build_search_query()
        progress = QProgressDialog("正在批处理…", "取消", 0, len(self._batch_lines), self)
        progress.setWindowTitle("批处理")
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setValue(0)
        cancelled = False

        def on_progress(index: int, total: int, pattern: str) -> bool:
            nonlocal cancelled
            line_no = self._batch_lines[index][0]
            shown = pattern if len(pattern) <= 40 else pattern[:39] + "…"
            progress.setLabelText(f"{index + 1}/{total}  第 {line_no} 行：{shown}")
            progress.setValue(index)
            QApplication.processEvents()
            if progress.wasCanceled():
                cancelled = True
                return False
            return True

        style, page_from, page_to = self.search_panel.match_bounds()
        self._in_batch_run = True
        try:
            results = run_batch(
                self.index,
                template,
                self._batch_lines,
                on_progress=on_progress,
                max_hits=self._hit_limit(),
                max_raw_hits=self._raw_hit_limit(),
                style=style,
                page_from=page_from,
                page_to=page_to,
            )
        except Exception as e:
            QMessageBox.critical(self, "批处理失败", str(e))
            return
        finally:
            self._in_batch_run = False
            progress.close()

        if cancelled or len(results) != len(self._batch_lines):
            self.statusBar().showMessage("已取消批处理")
            return
        self.current_search_id = None
        self._batch_results = results
        combined, self._hit_entry = flatten_batch_hits(results)
        hit_limit = self._hit_limit()
        truncated = any(entry.truncated for entry in results)
        if len(combined) > hit_limit:
            combined = combined[:hit_limit]
            kept = {h.hit_id for h in combined}
            self._hit_entry = {
                hid: entry
                for hid, entry in self._hit_entry.items()
                if hid in kept
            }
            truncated = True
        title, rows = self._batch_view()
        name = self._batch_path.name if self._batch_path else "批处理"
        tip = str(self._batch_path) if self._batch_path else ""
        self.search_panel.set_batch(
            title=title,
            file_label=name,
            file_tip=tip,
            rows=rows,
        )
        status = None
        if truncated:
            status = (
                f"命中过多，仅保留前 {hit_limit} 处"
                "（请收窄批处理中的检索式）"
            )
        self._install_hits(combined, status=status, focus_hits=focus_hits)
        self._session_query = self.search_panel.build_query()
        if truncated:
            QMessageBox.information(
                self,
                "命中过多",
                f"批处理命中合计超过上限，已截断至 {hit_limit} 处以免界面卡死。\n"
                "请改用更具体的检索式；可在「编辑 → 设置」调整命中上限。",
            )

    def _drop_batch_filter(self) -> None:
        self._batch_results = []
        self._batch_lines = []
        self._batch_path = None
        self._hit_entry = {}

    def _on_batch_closed(self) -> None:
        self._drop_batch_filter()
        if not self._in_batch_run:
            self._refresh_presentation()

    def _batch_hit_count(self, entry: BatchLineResult) -> int | None:
        if entry.error:
            return None
        return len(entry.hits)

    def _batch_view(self) -> tuple[str, list[tuple[str, str, str]]]:
        counts: list[int | None] = []
        rows: list[tuple[str, str, str]] = []
        for entry in self._batch_results:
            count = self._batch_hit_count(entry)
            counts.append(count)
            if entry.error:
                state = "error"
                tip = f"{entry.pattern}\n{entry.error}"
            elif count == 0:
                state = "empty"
                tip = entry.pattern
            else:
                state = "hits"
                tip = entry.pattern
            rows.append(
                (
                    format_batch_label(
                        entry.line_no,
                        entry.pattern,
                        count=count,
                        error=entry.error,
                    ),
                    tip,
                    state,
                )
            )
        return summarize_batch(self._batch_results, counts), rows

    def _sync_batch_labels(self) -> None:
        if not self._batch_results:
            return
        title, rows = self._batch_view()
        self.search_panel.update_batch_rows(title, rows)

    def save_session(self) -> None:
        if not self.index or not self.hits:
            QMessageBox.information(self, "提示", "没有可保存的搜索结果")
            return
        query = self._query_for_save()
        if self._batch_path:
            name = self._batch_path.stem
        else:
            name = query.pattern[:40] or "搜索"
        batch_json = None
        if self._batch_results:
            snapshot = capture_batch_session(
                self._batch_results,
                self.hits,
                self._hit_entry,
                self.search_panel.checked_batch_indices(),
                str(self._batch_path) if self._batch_path else None,
            )
            batch_json = batch_session_to_json(snapshot)
        sid = self.cache.save_search(
            self.index.fingerprint,
            query,
            self.hits,
            name=name,
            batch_json=batch_json,
            source_json=source_to_json(self._applied_parts),
        )
        self.current_search_id = sid
        self._session_query = query
        self._refresh_sessions()
        self.statusBar().showMessage(f"已保存会话 #{sid}")

    def _refresh_sessions(self) -> None:
        self.session_list.clear()
        for s in self.cache.list_searches():
            label = (s["name"] or s["pattern"] or "")[:30]
            source = self._session_source(s)
            book = source_label(source)
            self.session_list.addItem(f"#{s['id']} {book} · {label} ({s['hit_count']})")
            item = self.session_list.item(self.session_list.count() - 1)
            item.setData(Qt.ItemDataRole.UserRole, s["id"])
            item.setToolTip(source_tip(source))

    def _session_source(self, record: dict) -> list | None:
        source = source_from_json(record.get("source_json"))
        if source is not None:
            return source
        return source_from_document_path(
            record.get("document_path"), str(record.get("fingerprint") or "")
        )

    def _load_session(self) -> None:
        item = self.session_list.currentItem()
        if not item:
            return
        sid = item.data(Qt.ItemDataRole.UserRole)
        record = self.cache.load_search(sid)
        if record is None:
            return
        if not self._open_session_document(record):
            return
        query = self.cache.load_query(sid)
        if query is not None:
            self._restore_session_query(query)
        hits = self.cache.load_hits(sid)
        if self.index is not None:
            attach_highlight_boxes(hits, self.index)
        batch = self.cache.load_batch(sid)
        self.detail_bar.clear()
        self.hits = hits
        self.current_search_id = sid
        self._session_query = query
        self._hit_by_id = {h.hit_id: h for h in hits}
        if batch is not None and batch.entries:
            self._show_saved_batch(batch)
        else:
            self._drop_batch_filter()
            self.search_panel.hide_batch()
        self._refresh_presentation()

    def _open_session_document(self, record: dict) -> bool:
        fingerprint = str(record.get("fingerprint") or "")
        if self.index is not None and self.index.fingerprint == fingerprint:
            return True
        source = self._session_source(record)
        if not source:
            QMessageBox.information(
                self,
                "无法打开会话",
                "这条会话没有保存文件路径。请先打开对应的 PDF，再载入会话。",
            )
            return False
        missing = missing_files(source)
        if missing:
            QMessageBox.warning(
                self,
                "无法打开会话",
                "找不到这些 PDF：\n" + "\n".join(missing),
            )
            return False
        paths = [part.path for part in source if isinstance(part, SavedFile)]
        loaded, errors, cancelled = self._load_file_parts(paths)
        if cancelled:
            self.statusBar().showMessage("已取消，未载入会话")
            return False
        if errors or len(loaded) != len(paths):
            QMessageBox.warning(
                self,
                "无法打开会话",
                "\n".join(errors) or "部分 PDF 未能打开",
            )
            return False
        files = iter(loaded)
        parts: list[FilePart | BlankPart] = []
        changed = False
        for part in source:
            if isinstance(part, SavedBlank):
                parts.append(BlankPart(part.width, part.height))
                continue
            current = next(files)
            if part.fingerprint and current.fingerprint != part.fingerprint:
                changed = True
            parts.append(current)
        self.file_list.set_parts(parts)
        self._apply_binder(status_prefix="已打开会话中的 PDF")
        if self.index is None or composition_key(self._applied_parts) != composition_key(parts):
            return False
        if changed or (fingerprint and self.index.fingerprint != fingerprint):
            QMessageBox.information(
                self,
                "文件已改动",
                "PDF 与保存会话时不一致，命中位置可能对不上。",
            )
        return True

    def _query_for_save(self) -> SearchQuery:
        """Search that produced the current hits, with the offset now on screen."""
        if self._session_query is None:
            return self.search_panel.build_query()
        style = replace(self._session_query.style, page_offset=self._page_offset())
        return replace(self._session_query, style=style)

    def _restore_session_query(self, query: SearchQuery) -> None:
        """Put the saved search back on the form. Does not search again."""
        offset = int(query.style.page_offset)
        self.file_list.set_page_offset(offset)
        self.search_panel.set_page_offset(offset)
        self.hit_grid.set_page_offset(offset)
        self.page_view.set_page_offset(offset)
        self.detail_bar.set_page_offset(offset)
        self.search_panel.apply_query(query)
        self._sync_region_overlay()

    def _show_saved_batch(self, batch: BatchSession) -> None:
        results, entry_of = apply_batch_session(batch, self.hits)
        self._batch_results = results
        self._hit_entry = entry_of
        self._batch_lines = [(entry.line_no, entry.pattern) for entry in batch.entries]
        self._batch_path = Path(batch.path) if batch.path else None
        title, rows = self._batch_view()
        if self._batch_path:
            label, tip = self._batch_path.name, str(self._batch_path)
        else:
            label, tip = "批处理", ""
        self.search_panel.set_batch(
            title=title,
            file_label=label,
            file_tip=tip,
            rows=rows,
            checked=[entry.checked for entry in batch.entries],
        )

    def _page_offset(self) -> int:
        return self.file_list.page_offset_value()

    def _source_pdf_span(self, hit: Hit) -> tuple[int | None, int | None]:
        """Original 1-based pages in the source PDF. Blank pages are None."""
        parts = self._applied_parts
        if not parts:
            return hit.page + 1, hit.last_page + 1
        return (
            source_pdf_page(parts, hit.page),
            source_pdf_page(parts, hit.last_page),
        )

    def _on_page_offset_changed(self, *_args) -> None:
        offset = self._page_offset()
        self.search_panel.set_page_offset(offset)
        self.hit_grid.set_page_offset(offset)
        self.page_view.set_page_offset(offset)
        self.detail_bar.set_page_offset(offset)
        self._refresh_hit_table()
        if self._offset_affects_bounds():
            self._research_for_bounds()

    def _on_view_mode_changed(self, *_args) -> None:
        if self._syncing_align:
            return
        mode = ViewMode(self.view_mode_combo.currentData())
        align = default_align_for_view(mode)
        self._syncing_align = True
        idx = self.align_combo.findData(align.value)
        if idx >= 0:
            self.align_combo.setCurrentIndex(idx)
        self._syncing_align = False
        book = mode == ViewMode.BOOK
        if book:
            self.cols_label.setText("对页")
        else:
            self._on_layout_changed()
        self._sync_camera_controls()

    def _set_camera_control_enabled(self, widget: QWidget, enabled: bool) -> None:
        widget.setEnabled(enabled)
        label = self._cam_labels.get(widget)
        if label is not None:
            label.setEnabled(enabled)

    def _sync_camera_controls(self) -> None:
        """Gray out controls that the current view mode does not use."""
        mode = ViewMode(self.view_mode_combo.currentData())
        local = mode == ViewMode.LOCAL
        book = mode == ViewMode.BOOK
        self._set_camera_control_enabled(self.layout_combo, not book)
        self._set_camera_control_enabled(self.cols_spin, not book)
        self._set_camera_control_enabled(self.pan_x_spin, local)
        self._set_camera_control_enabled(self.pan_y_spin, local)
        self._set_camera_control_enabled(self.tile_w_spin, local)
        self._set_camera_control_enabled(self.tile_h_spin, local)

    def _on_layout_changed(self, *_args) -> None:
        layout = LayoutMode(self.layout_combo.currentData())
        self.cols_label.setText("行数" if layout == LayoutMode.COLUMN else "列数")

    def _apply_camera(self) -> None:
        self.camera = CameraSettings(
            zoom=self.zoom_spin.value(),
            pan_x=self.pan_x_spin.value(),
            pan_y=self.pan_y_spin.value(),
            tile_w=self.tile_w_spin.value(),
            tile_h=self.tile_h_spin.value(),
            columns=self.cols_spin.value(),
            view_mode=ViewMode(self.view_mode_combo.currentData()),
            align=AlignMode(self.align_combo.currentData()),
            layout=LayoutMode(self.layout_combo.currentData()),
        )
        self._sync_camera_controls()
        self.hit_grid.set_camera(self.camera)
        self.hit_grid.set_hits(self._presentation_hits(), self.hit_grid.filter_ids)
        self.hit_grid.force_rerender_all_visible()

    def _queue_render(self, hit_ids: list) -> None:
        self._pending_render_ids = list(dict.fromkeys(hit_ids))
        self._render_timer.start(30)

    def _flush_render_queue(self) -> None:
        if not self.render_session:
            return
        for hid in self._pending_render_ids[:24]:
            hit = self._ui_hit(hid)
            if not hit:
                continue
            try:
                img = self.render_session.render(
                    hit,
                    self.camera,
                    pixel_ratio=self.devicePixelRatioF(),
                    viewport_width=self.hit_grid.viewport_width(),
                )
                self.hit_grid.update_tile_pixmap(hid, QPixmap.fromImage(img))
            except Exception:
                continue
        self._pending_render_ids = self._pending_render_ids[24:]
        if self._pending_render_ids:
            self._render_timer.start(30)

    def _on_hit_selected(self, hit_id: int) -> None:
        hit = self._ui_hit(hit_id)
        if not hit:
            return
        offset = self._page_offset()
        entry_line = None
        entry_pattern = None
        entry_index = self._hit_entry.get(hit.hit_id)
        if entry_index is not None and 0 <= entry_index < len(self._batch_results):
            entry = self._batch_results[entry_index]
            entry_line = entry.line_no
            entry_pattern = entry.pattern
        pdf_page, pdf_page_end = self._source_pdf_span(hit)
        self.detail_bar.show_hit(
            hit,
            page_offset=offset,
            entry_line=entry_line,
            entry_pattern=entry_pattern,
            pdf_page=pdf_page,
            pdf_page_end=pdf_page_end,
        )
        self.page_view.goto_hit(hit)
        if not self._syncing_hit_views:
            self._syncing_hit_views = True
            try:
                self.hit_table.select_hit(hit_id, emit=False)
            finally:
                self._syncing_hit_views = False

    def _on_table_hit_selected(self, hit_id: int) -> None:
        if self._syncing_hit_views:
            return
        self._syncing_hit_views = True
        try:
            self.hit_grid.select_hit(hit_id, focus=False)
        finally:
            self._syncing_hit_views = False
        # Grid selection emits hit_selected, which fills the detail bar.
        # If the grid could not select, still show the row.
        if self.hit_grid.selected_hit_id != hit_id:
            self._on_hit_selected(hit_id)

    def _on_table_hit_activated(self, hit_id: int) -> None:
        self.center_tabs.setCurrentWidget(self.hits_tab)
        self.hit_grid.select_hit(hit_id)
        self.hit_grid.setFocus()

    def _on_center_tab_changed(self, _index: int) -> None:
        current = self.center_tabs.currentWidget()
        previous = self._center_tab_before
        self._center_tab_before = current
        if current is self.hit_table:
            hit_id = self.hit_grid.selected_hit_id
            if hit_id is not None:
                self.hit_table.select_hit(hit_id, emit=False)
            return
        if current is self.hits_tab and previous is self.hit_table:
            hit_id = self.hit_table.current_hit_id()
            if hit_id is not None:
                self.hit_grid.select_hit(hit_id)

    def _refresh_hit_table(self) -> None:
        offset = self._page_offset()
        chars = None if self.index is None else self.index.chars
        rows = []
        for hit in self.hit_grid.visible_hits():
            entry_line = None
            entry_pattern = None
            entry_index = self._hit_entry.get(hit.hit_id)
            if entry_index is not None and 0 <= entry_index < len(self._batch_results):
                entry = self._batch_results[entry_index]
                entry_line = entry.line_no
                entry_pattern = entry.pattern
            pdf_page, pdf_page_end = self._source_pdf_span(hit)
            rows.append(
                build_hit_table_row(
                    hit,
                    page_offset=offset,
                    entry_line=entry_line,
                    entry_pattern=entry_pattern,
                    chars=chars,
                    pdf_page=pdf_page,
                    pdf_page_end=pdf_page_end,
                )
            )
        self.hit_table.set_rows(rows, show_entry=bool(self._batch_results))
        hit_id = self.hit_grid.selected_hit_id
        if hit_id is not None:
            self.hit_table.select_hit(hit_id, emit=False)

    def _on_hit_activated(self, hit_id: int) -> None:
        hit = self._ui_hit(hit_id)
        if not hit:
            return
        self.center_tabs.setCurrentWidget(self.page_view)
        self.page_view.goto_hit(hit)
        self.page_view.setFocus()

    def _on_style_picked(self, font: str, size: float, color: int) -> None:
        self.search_panel.apply_style_pick(font=font, size=size, color=color, apply=True)
        detail = self.statusBar().currentMessage()
        message = f"已写入匹配范围 {font} {size:.1f}pt {color_to_hex(color)}"
        if detail and not detail.startswith("已写入"):
            message = f"{message} · {detail}"
        self.statusBar().showMessage(message)

    def _on_text_picked(self, text: str) -> None:
        self.search_panel.apply_text_pick(text)
        self.run_search(self.search_panel.build_search_query())
        shown = text if len(text) <= 40 else text[:40] + "…"
        detail = self.statusBar().currentMessage()
        message = f"已拾取文本「{shown}」并按字面搜索"
        if detail and not detail.startswith("已拾取"):
            message = f"{message} · {detail}"
        self.statusBar().showMessage(message)

    def _on_filters_changed(self) -> None:
        self._sync_region_overlay()
        self._research_for_bounds()

    def _offset_affects_bounds(self) -> bool:
        """Page offset changes which PDF pages or which spread side is in range."""
        style, page_from, page_to = self.search_panel.match_bounds()
        if page_from is not None or page_to is not None:
            return True
        return style.has_region_bounds() and style.region_scope != RegionScope.GLOBAL

    def _research_for_bounds(self) -> None:
        """Style, region, and page range change the match, so search again."""
        if self._researching or self._in_batch_run or self.index is None:
            return
        if self._batch_lines:
            self._execute_batch(focus_hits=False)
            return
        if not self.search_panel.pattern.currentText().strip():
            return
        self._researching = True
        try:
            self.run_search(self.search_panel.build_search_query(), focus_hits=False)
        finally:
            self._researching = False

    def _sync_region_overlay(self) -> None:
        style, _pf, _pt = self.search_panel.match_bounds()
        global_mode = style.region_scope == RegionScope.GLOBAL
        self.page_view.set_filter_regions(
            style.region_left or style.region,
            style.region_right or style.region,
            global_region=global_mode,
        )

    def _on_region_adjusted(self, region, side: str, layout: str) -> None:
        # Live drag: update spin boxes only; hit list waits for mouse release.
        self.search_panel.apply_region(region, side=side, scope=layout, apply=False)

    def _on_region_picked(self, region, side: str, layout: str) -> None:
        self.search_panel.apply_region(region, side=side, scope=layout, apply=True)
        x0, y0, x1, y1 = region
        side_label = {"both": "全部页", "left": "左页", "right": "右页"}.get(side, side)
        detail = self.statusBar().currentMessage()
        message = (
            f"已设匹配范围·坐标·{side_label} ({x0:.1f}, {y0:.1f})–({x1:.1f}, {y1:.1f})"
        )
        if detail and not detail.startswith("已设"):
            message = f"{message} · {detail}"
        self.statusBar().showMessage(message)

    def _on_mark(self, hit_id: int, mark: str | None) -> None:
        hit = self._hit_by_id.get(hit_id)
        if hit:
            hit.mark = mark
        shown = self._shown_by_id.get(hit_id)
        if shown is not None:
            shown.mark = mark
        self.hit_grid.update_hit_mark(hit_id, mark)
        if self.current_search_id is not None:
            self.cache.update_hit_mark(self.current_search_id, hit_id, mark)
        self.stats_panel.set_hits(self._presentation_hits())
        self.detail_bar.refresh()
        self._refresh_hit_table()

    def _on_stat_filter(self, ids) -> None:
        self.hit_grid.set_filter(ids)
        self._refresh_hit_table()

    def export_csv(self) -> None:
        if not self.hits:
            QMessageBox.information(self, "提示", "无命中可导出")
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出 CSV", "hits.csv", "CSV (*.csv)")
        if not path:
            return
        offset = self._page_offset()
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(
                [
                    "hit_id",
                    "page",
                    "pdf_page",
                    "page_offset",
                    "text",
                    "normalized_text",
                    "font",
                    "size",
                    "color",
                    "fonts",
                    "sizes",
                    "colors",
                    "x0",
                    "y0",
                    "x1",
                    "y1",
                    "mark",
                ]
            )
            for h in self.hits:
                pdf_page, _pdf_page_end = self._source_pdf_span(h)
                w.writerow(
                    [
                        h.hit_id,
                        to_display_page(h.page, offset),
                        "" if pdf_page is None else pdf_page,
                        offset,
                        h.text,
                        h.normalized_text,
                        h.font_label(),
                        h.size
                        if len(h.size_values()) == 1
                        else " + ".join(f"{size:.2f}" for size in h.size_values()),
                        " + ".join(color_to_hex(color) for color in h.color_values()),
                        " + ".join(h.font_names()),
                        " + ".join(f"{size:.2f}" for size in h.size_values()),
                        " + ".join(color_to_hex(color) for color in h.color_values()),
                        *h.bbox,
                        "" if h.mark is None else (h.mark.strip() or "标记（空）"),
                    ]
                )
        self.statusBar().showMessage(f"已导出 {path}")

    def export_json(self) -> None:
        if not self.hits:
            QMessageBox.information(self, "提示", "无命中可导出")
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出 JSON", "hits.json", "JSON (*.json)")
        if not path:
            return
        offset = self._page_offset()
        data = {
            "page_offset": offset,
            "hits": [
                {
                    "hit_id": h.hit_id,
                    "page": to_display_page(h.page, offset),
                    "pdf_page": self._source_pdf_span(h)[0],
                    "text": h.text,
                    "normalized_text": h.normalized_text,
                    "font": h.font_label(),
                    "size": h.size if len(h.size_values()) == 1 else h.size_label(unit=""),
                    "color": " + ".join(
                        color_to_hex(color) for color in h.color_values()
                    ),
                    "fonts": h.font_names(),
                    "sizes": h.size_values(),
                    "colors": [color_to_hex(color) for color in h.color_values()],
                    "bbox": list(h.bbox),
                    "mark": None if h.mark is None else h.mark.strip(),
                }
                for h in self.hits
            ],
        }
        Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        self.statusBar().showMessage(f"已导出 {path}")

    def closeEvent(self, event) -> None:
        if self.render_session:
            self.render_session.close()
        self.cache.close()
        super().closeEvent(event)
