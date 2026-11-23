"""Compact field widths, and Enter-to-commit for line edits and spin boxes."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QComboBox,
    QLineEdit,
    QSizePolicy,
    QStyle,
    QWidget,
)


def hide_spin_buttons(widget: QAbstractSpinBox) -> None:
    """Drop the up/down arrows so the typed number keeps the full field."""
    widget.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)


def fit_field(widget: QWidget, sample: str) -> None:
    """Fix the field to the width of ``sample``, not the full range or the pane."""
    if isinstance(widget, QAbstractSpinBox):
        hide_spin_buttons(widget)
    text = widget.fontMetrics().horizontalAdvance(sample)
    style = widget.style()
    metric = (
        QStyle.PixelMetric.PM_SpinBoxFrameWidth
        if isinstance(widget, QAbstractSpinBox)
        else QStyle.PixelMetric.PM_DefaultFrameWidth
    )
    frame = style.pixelMetric(metric, None, widget)
    extra = frame * 2 + 10
    widget.setFixedWidth(text + extra)
    widget.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)


def run_on_return(widget: QWidget, callback) -> None:
    """Run ``callback`` when Enter is pressed in the field.

    Spin boxes interpret the typed text first, so the value is current.
    """

    def fire(*_args) -> None:
        if isinstance(widget, QAbstractSpinBox):
            widget.interpretText()
        callback()

    line: QLineEdit | None
    if isinstance(widget, (QAbstractSpinBox, QComboBox)):
        line = widget.lineEdit()
    elif isinstance(widget, QLineEdit):
        line = widget
    else:
        line = None
    if line is None:
        return
    line.returnPressed.connect(fire)
