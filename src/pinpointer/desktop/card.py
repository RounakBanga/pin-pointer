"""
Floating 3-row suggestion card widget for Pin-Pointer desktop UI (§7.4).
Matches docs/design/mockup.jpg: white surface, 1px #CFC6B2 border, 6px radius,
soft drop shadow, no gradients, line-art component icon + title + subline + %.
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QEvent, QPoint, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)


def format_suggestion_text(item: dict[str, Any]) -> tuple[str, str, str]:
    """Convert engine suggestion item into (title, subline, pct_str)."""
    lbl = item["label"]
    raw = lbl["raw"]
    fam = lbl.get("part_or_family", "")
    role = lbl.get("role", "")
    val = lbl.get("value_bucket", "")
    pct = f"{round(item['seen_in']['fraction'] * 100)}%"

    if fam == "resistor":
        val_disp = "10 kΩ" if val == "4.7k-10k" else (val or "10 kΩ")
        if role == "pullup":
            return f"{val_disp} pull-up", "to +3V3", pct
        if role == "pulldown":
            return f"{val_disp} pull-down", "to GND", pct
        if role == "series":
            return f"{val_disp} series", "inline resistor", pct
        return f"{val_disp} resistor", role.replace("_", " "), pct

    if fam == "capacitor":
        val_disp = "100 nF" if val == "100nF-1µF" else (val or "100 nF")
        if role == "bypass_to_gnd":
            return f"{val_disp} bypass", "to GND", pct
        if role == "crystal_load":
            return f"{val_disp} load cap", "to GND", pct
        return f"{val_disp} capacitor", role.replace("_", " "), pct

    if fam == "led":
        return "Status LED", "indicator to GND", pct
    if fam in ("diode", "tvs_esd"):
        return "ESD / clamp diode", "protection", pct
    if fam == "switch":
        return "Tactile switch", role.replace("_", " "), pct
    if fam == "crystal":
        return "Crystal oscillator", "clock source", pct
    if fam == "connector":
        return "Header / connector", role.replace("_", " "), pct

    # IC / module / other
    title = fam if fam != "other" else raw
    sub = item.get("wiring", role.replace("_", " "))
    return title, sub, pct


class ComponentIconWidget(QWidget):
    """Crisp 28x20 line-art schematic icon in dark red (#841F27)."""

    def __init__(self, family: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.family = family
        self.setFixedSize(30, 22)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor("#841F27"), 1.6)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)

        fam = self.family
        if fam == "resistor":
            p.drawLine(2, 11, 7, 11)
            p.drawRect(7, 6, 16, 10)
            p.drawLine(23, 11, 28, 11)
        elif fam == "capacitor":
            p.drawLine(2, 11, 13, 11)
            p.drawLine(13, 4, 13, 18)
            p.drawLine(17, 4, 17, 18)
            p.drawLine(17, 11, 28, 11)
        elif fam in ("diode", "led", "tvs_esd"):
            p.drawLine(2, 11, 10, 11)
            p.drawLine(10, 5, 10, 17)
            p.drawLine(10, 5, 20, 11)
            p.drawLine(10, 17, 20, 11)
            p.drawLine(20, 5, 20, 17)
            p.drawLine(20, 11, 28, 11)
        elif fam == "switch":
            p.drawLine(2, 14, 9, 14)
            p.drawEllipse(9, 12, 4, 4)
            p.drawLine(12, 12, 20, 6)
            p.drawEllipse(19, 12, 4, 4)
            p.drawLine(23, 14, 28, 14)
        else:
            # IC / crystal / connector
            p.drawRect(8, 4, 14, 14)
            p.drawLine(2, 8, 8, 8)
            p.drawLine(2, 14, 8, 14)
            p.drawLine(22, 8, 28, 8)
            p.drawLine(22, 14, 28, 14)


class CardRow(QFrame):
    """Single 48px row inside the suggestion card."""

    hovered = Signal(dict)
    unhovered = Signal()
    clicked = Signal(dict)

    def __init__(self, item: dict[str, Any], index: int, parent: QWidget | None = None):
        super().__init__(parent)
        self.item = item
        self.index = index
        self.setFixedHeight(48)
        self.setCursor(Qt.PointingHandCursor)
        self.setObjectName("cardRow")
        self.setMouseTracking(True)

        fam = item["label"].get("part_or_family", "")
        title, subline, pct = format_suggestion_text(item)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(10)

        icon = ComponentIconWidget(fam, self)
        icon.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lay.addWidget(icon)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(1)

        lbl_title = QLabel(title, self)
        lbl_title.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lbl_title.setStyleSheet("color: #221F1B; font-size: 13px; font-weight: 600; background: transparent;")
        lbl_sub = QLabel(subline, self)
        lbl_sub.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lbl_sub.setStyleSheet("color: #6A6356; font-size: 11px; background: transparent;")
        text_col.addWidget(lbl_title)
        text_col.addWidget(lbl_sub)
        lay.addLayout(text_col, 1)

        lbl_pct = QLabel(pct, self)
        lbl_pct.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lbl_pct.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lbl_pct.setStyleSheet(
            "color: #246A3B; font-family: 'IBM Plex Mono', monospace; font-size: 12px; font-weight: 600; background: transparent;"
        )
        lbl_pct.setToolTip(f"Seen in {pct} of designs (n={item['seen_in']['n']}/{item['seen_in']['denominator']})")
        lay.addWidget(lbl_pct)

        base_bg = "#F2EFE6" if index == 0 else "transparent"
        self.setStyleSheet(
            f"#cardRow {{ background: {base_bg}; border-radius: 4px; }}"
            f"#cardRow:hover {{ background: #F7E8E9; }}"
        )

    def enterEvent(self, event):
        self.hovered.emit(self.item)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.unhovered.emit()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            event.accept()
            self.clicked.emit(self.item)
            return
        super().mousePressEvent(event)


class SuggestionCard(QFrame):
    """Floating 3-row suggestion card (~300px wide, flat, crisp border)."""

    row_hovered = Signal(dict)
    row_unhovered = Signal()
    row_clicked = Signal(dict)
    card_entered = Signal()
    card_left = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setFixedWidth(308)
        self.setObjectName("suggestionCard")
        self.setStyleSheet(
            "#suggestionCard { background: #FFFFFF; border: 1px solid #CFC6B2; border-radius: 6px; }"
        )

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(18)
        shadow.setOffset(0, 6)
        shadow.setColor(QColor(34, 31, 27, 32))
        self.setGraphicsEffect(shadow)

        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(8, 6, 8, 8)
        self._layout.setSpacing(4)

        self._header = QLabel(self)
        self._header.setFixedHeight(26)
        self._header.setStyleSheet(
            "color: #841F27; font-family: 'IBM Plex Mono', monospace; font-size: 12px; font-weight: 600; "
            "border-bottom: 1px solid #ECE6D8; padding-bottom: 4px; background: transparent;"
        )
        self._layout.addWidget(self._header)

        self._flag_lbl = QLabel(self)
        self._flag_lbl.setWordWrap(True)
        self._flag_lbl.setStyleSheet(
            "color: #841F27; background: #FDF1DC; border-radius: 3px; padding: 3px 6px; font-size: 11px;"
        )
        self._flag_lbl.hide()
        self._layout.addWidget(self._flag_lbl)

        self._rows_container = QWidget(self)
        self._rows_layout = QVBoxLayout(self._rows_container)
        self._rows_layout.setContentsMargins(0, 2, 0, 0)
        self._rows_layout.setSpacing(3)
        self._layout.addWidget(self._rows_container)

        self._footer = QLabel(self)
        self._footer.setStyleSheet(
            "color: #6A6356; font-family: 'IBM Plex Mono', monospace; font-size: 10px; padding-top: 2px; background: transparent;"
        )
        self._footer.hide()
        self._layout.addWidget(self._footer)

        self._current_items: list[dict[str, Any]] = []
        self.setMouseTracking(True)
        self.hide()

    def enterEvent(self, event):
        self.card_entered.emit()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.card_left.emit()
        super().leaveEvent(event)

    def set_data(self, payload: dict[str, Any]) -> None:
        tgt = payload["target"]
        self._header.setText(f"{tgt['chip_ref']} {tgt['chip_key']} · {tgt['pin']}")

        # Pin-specific omission flag
        pin_flags = [f for f in payload.get("flags", []) if f.get("pin") == tgt["pin"]]
        if pin_flags:
            self._flag_lbl.setText(f"! {pin_flags[0]['description']}")
            self._flag_lbl.show()
        else:
            self._flag_lbl.hide()

        # Clear old rows immediately (setParent(None) prevents ghost overlap before deleteLater)
        while self._rows_layout.count():
            child = self._rows_layout.takeAt(0)
            w = child.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

        self._current_items = payload.get("top3", [])
        if payload.get("abstain") or not self._current_items:
            ab = QLabel("not enough examples for this pin", self._rows_container)
            ab.setStyleSheet("color: #6A6356; font-size: 12px; padding: 10px 6px; background: transparent;")
            self._rows_layout.addWidget(ab)
            self._footer.hide()
        else:
            for idx, item in enumerate(self._current_items[:3]):
                row = CardRow(item, idx, self._rows_container)
                row.hovered.connect(self._on_row_hovered)
                row.unhovered.connect(self.row_unhovered)
                row.clicked.connect(self.row_clicked)
                self._rows_layout.addWidget(row)
            top = self._current_items[0]
            self._footer.setText(f"n={top['seen_in']['n']}/{top['seen_in']['denominator']} · click or 1-3 to apply")
            self._footer.hide()

        self.adjustSize()

    def _on_row_hovered(self, item: dict[str, Any]) -> None:
        self._footer.setText(
            f"n={item['seen_in']['n']}/{item['seen_in']['denominator']} ({item['seen_in']['backoff_level']}) · click to apply"
        )
        self.row_hovered.emit(item)

    def toggle_evidence(self) -> None:
        self._footer.setVisible(not self._footer.isVisible())
        self.adjustSize()

    def item_at(self, idx: int) -> dict[str, Any] | None:
        if 0 <= idx < len(self._current_items):
            return self._current_items[idx]
        return None
