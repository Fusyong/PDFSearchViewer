"""Toolbar holder that scrolls sideways instead of forcing the pane wide."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QFrame, QLayout, QScrollArea, QSizePolicy, QWidget


class ToolbarScroll(QScrollArea):
    """Keep a toolbar on one strip. A narrow pane scrolls it; it does not set the pane width."""

    def __init__(self, bar: QLayout, parent=None):
        super().__init__(parent)
        host = QWidget()
        host.setLayout(bar)
        # Default style margins leave a wide empty band around the controls.
        bar.setContentsMargins(2, 1, 2, 1)
        bar.setSpacing(2)
        self._host = host
        self.setWidget(host)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._adjusting = False
        self._apply_height()

    def _bar_extra(self) -> int:
        bar = self.horizontalScrollBar()
        if bar.maximum() > 0:
            return bar.sizeHint().height()
        return 0

    def _content_height(self) -> int:
        return self._host.sizeHint().height() + self._bar_extra() + 2 * self.frameWidth()

    def _apply_height(self) -> None:
        height = self._content_height()
        if self.height() != height or self.minimumHeight() != height:
            self.setFixedHeight(height)

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        hint.setHeight(self._host.sizeHint().height() + 2 * self.frameWidth())
        return hint

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        hint.setHeight(self._content_height())
        return hint

    def resizeEvent(self, event) -> None:  # noqa: N802 — Qt API
        super().resizeEvent(event)
        if self._adjusting:
            return
        self._adjusting = True
        try:
            before = self.height()
            self._apply_height()
            if self.height() != before:
                self.updateGeometry()
        finally:
            self._adjusting = False
