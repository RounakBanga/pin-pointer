"""
Native PySide6 MainWindow for Pin-Pointer (§5–§7).
16:9 default (1280x720), slim top-left title + status pill, no heavy toolbars,
background model warm-up, QFileSystemWatcher sync, floating 3-row card,
ghost preview, and apply/undo toast.
"""
from __future__ import annotations

import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QFileSystemWatcher, QPoint, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QFontDatabase, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QVBoxLayout,
    QWidget,
)

from ..kicad.discovery import discover_active_schematic, is_open_in_kicad
from ..kicad.writer import apply_suggestion, restore_backup
from ..normalize.anchors import AnchorRegistry
from ..omission.detector import detect_omissions
from ..parse import ParsedDesign, parse_schematic
from ..service.engine import (
    PinPointerEngine,
    collect_chip_pin_attachments,
    export_kicad_svg,
)
from .canvas import SchematicCanvas
from .card import SuggestionCard

logger = logging.getLogger(__name__)


class ModelLoaderThread(QThread):
    loaded = Signal()

    def __init__(self, engine: PinPointerEngine, parent=None):
        super().__init__(parent)
        self.engine = engine

    def run(self):
        self.engine.load_models()
        self.loaded.emit()


class PinPointerWindow(QMainWindow):
    """Main native desktop window for Pin-Pointer."""

    def __init__(
        self,
        schematic_path: Path | None = None,
        frameless: bool = False,
        always_on_top: bool = False,
        root_dir: Path | None = None,
    ):
        super().__init__()
        self.root_dir = root_dir or Path(__file__).resolve().parents[3]
        self._load_bundled_fonts()

        flags = self.windowFlags()
        if frameless:
            flags |= Qt.FramelessWindowHint
        if always_on_top:
            flags |= Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)

        self.resize(1280, 720)
        self.setWindowTitle("Pin-Pointer")

        self.engine = PinPointerEngine(self.root_dir)
        self.current_path: Path | None = None
        self.current_design: ParsedDesign | None = None
        self.chips_info: dict[str, dict[str, Any]] = {}
        self._pinned_pin: tuple[str, dict[str, Any]] | None = None
        self._active_hover: tuple[str, dict[str, Any]] | None = None
        self._undo_stack: list[tuple[Path, str]] = []  # (path, backup_path)
        self._apply_callback = self._apply_suggestion_to_file

        self._watcher = QFileSystemWatcher(self)
        self._watcher.fileChanged.connect(self._on_file_changed)

        self._leave_timer = QTimer(self)
        self._leave_timer.setSingleShot(True)
        self._leave_timer.setInterval(120)
        self._leave_timer.timeout.connect(self._maybe_hide_card)

        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.setInterval(4000)

        self._build_ui()
        self._setup_shortcuts()

        # Warm up models in background so window opens in < 1s
        self._set_status("Warming up", "#FDF1DC", "#A65E00")
        self._loader = ModelLoaderThread(self.engine, self)
        self._loader.loaded.connect(self._on_models_loaded)
        self._loader.start()

        if schematic_path and Path(schematic_path).exists():
            QTimer.singleShot(20, lambda: self.load_file(Path(schematic_path)))
        else:
            discovered = discover_active_schematic([self.root_dir / "demo", Path.cwd()])
            if discovered:
                QTimer.singleShot(20, lambda p=discovered: self.load_file(p))

    def _load_bundled_fonts(self) -> None:
        fonts_dir = Path(__file__).parent / "assets" / "fonts"
        if fonts_dir.exists():
            for ttf in fonts_dir.glob("*.ttf"):
                QFontDatabase.addApplicationFont(str(ttf))

    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        root_lay = QVBoxLayout(central)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)

        # Slim white top bar matching docs/design/mockup.jpg (52px, centered icon+label tools)
        self._hud = QFrame(central)
        self._hud.setFixedHeight(52)
        self._hud.setStyleSheet(
            "QFrame { background: #FFFFFF; border-bottom: 1px solid #CFC6B2; }"
        )
        hud_lay = QHBoxLayout(self._hud)
        hud_lay.setContentsMargins(14, 4, 14, 4)
        hud_lay.setSpacing(6)

        menu_lbl = QLabel("☰", self._hud)
        menu_lbl.setStyleSheet("color: #221F1B; font-size: 16px; border: none; background: transparent; padding-right: 4px;")
        hud_lay.addWidget(menu_lbl)

        self._title_lbl = QLabel("Pin-Pointer · Schematic", self._hud)
        self._title_lbl.setStyleSheet(
            "color: #221F1B; font-family: 'Public Sans', sans-serif; font-size: 13px; font-weight: 500; border: none; background: transparent;"
        )
        hud_lay.addWidget(self._title_lbl)
        hud_lay.addStretch(1)

        from PySide6.QtWidgets import QToolButton
        btn_style = (
            "QToolButton { background: transparent; color: #221F1B; border: 1px solid transparent; "
            "border-radius: 4px; padding: 3px 9px; font-family: 'Public Sans', sans-serif; font-size: 10px; }"
            "QToolButton:hover { background: #F5F0E1; border-color: #CFC6B2; }"
        )
        for icon_txt, label, cb in [
            ("↶", "Undo", self._undo_last),
            ("⊕", "Zoom In", lambda: self.canvas.scale(1.2, 1.2)),
            ("⊖", "Zoom Out", lambda: self.canvas.scale(1 / 1.2, 1 / 1.2)),
            ("✥", "Fit", lambda: self.canvas.fit_circuit()),
            ("＋", "Open", self._open_file_dialog),
        ]:
            b = QToolButton(self._hud)
            b.setText(f"{icon_txt}\n{label}")
            b.setStyleSheet(btn_style)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(cb)
            hud_lay.addWidget(b)

        hud_lay.addStretch(1)

        self._status_pill = QLabel("Warming up", self._hud)
        self._status_pill.setStyleSheet(
            "color: #A65E00; background: #FDF1DC; border-radius: 4px; padding: 3px 8px; "
            "font-family: 'IBM Plex Mono', monospace; font-size: 10px; font-weight: 600; border: none;"
        )
        hud_lay.addWidget(self._status_pill)
        root_lay.addWidget(self._hud)

        self.canvas = SchematicCanvas(central)
        self.canvas.pin_hovered.connect(self._on_pin_hovered)
        self.canvas.pin_left.connect(self._on_pin_left)
        self.canvas.pin_clicked.connect(self._on_pin_clicked)
        self.canvas.canvas_clicked.connect(self._on_canvas_clicked)
        root_lay.addWidget(self.canvas, 1)

        # Floating 3-row suggestion card (child of canvas viewport)
        self.card = SuggestionCard(self.canvas.viewport())
        self.card.row_hovered.connect(self._on_card_row_hovered)
        self.card.row_unhovered.connect(self.canvas.clear_ghost)
        self.card.row_clicked.connect(self._on_card_row_clicked)

        # Bottom-left flat toast (§7.5)
        self._toast = QLabel(self.canvas)
        self._toast.setStyleSheet(
            "background: #221F1B; color: #F7F3E8; border-radius: 5px; padding: 7px 12px; "
            "font-family: 'Public Sans', sans-serif; font-size: 12px;"
        )
        self._toast.hide()
        self._toast_timer.timeout.connect(self._toast.hide)

    def _setup_shortcuts(self) -> None:
        QShortcut(QKeySequence("F"), self, self.canvas.fit_circuit)
        QShortcut(QKeySequence("Escape"), self, self.dismiss_card)
        QShortcut(QKeySequence("I"), self, self.card.toggle_evidence)
        QShortcut(QKeySequence("Ctrl+O"), self, self._open_file_dialog)
        QShortcut(QKeySequence("Ctrl+Z"), self, self._undo_last)
        for idx in (1, 2, 3):
            QShortcut(QKeySequence(str(idx)), self, lambda i=idx - 1: self._apply_index(i))

    def _set_status(self, text: str, bg: str, fg: str) -> None:
        self._status_pill.setText(text)
        self._status_pill.setStyleSheet(
            f"color: {fg}; background: {bg}; border-radius: 4px; padding: 2px 7px; "
            f"font-family: 'IBM Plex Mono', monospace; font-size: 10px; font-weight: 600; border: none;"
        )
        self._hud.adjustSize()

    def _on_models_loaded(self) -> None:
        if self.engine.models_loaded:
            self._set_status("Ready", "#E5F3E9", "#246A3B")
            if self.current_design:
                self._refresh_omission_markers()
        else:
            self._set_status("No models", "#FDF1DC", "#A65E00")

    def show_toast(self, msg: str) -> None:
        self._toast.setText(msg)
        self._toast.adjustSize()
        self._toast.move(14, max(12, self.canvas.height() - self._toast.height() - 14))
        self._toast.show()
        self._toast_timer.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._toast.isVisible():
            self._toast.move(14, max(12, self.canvas.height() - self._toast.height() - 14))

    def _open_file_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open KiCad Schematic", str(self.root_dir), "KiCad Schematic (*.kicad_sch)")
        if path:
            self.load_file(Path(path))

    def load_file(self, path: Path, preserve_view: bool = False) -> None:
        path = Path(path).resolve()
        if not path.exists():
            self.show_toast(f"File not found: {path.name}")
            return

        content = path.read_text(encoding="utf-8", errors="replace")
        design = parse_schematic(content, file_name=path.name)
        svg_raw = export_kicad_svg(content)
        if not svg_raw:
            self.show_toast("kicad-cli SVG export failed")
            return

        from .svg_style import compute_circuit_bbox_mm, recolor_kicad_svg

        svg_styled = recolor_kicad_svg(svg_raw)
        crop_bbox = compute_circuit_bbox_mm(design, pad_mm=15.0)
        chips_info = collect_chip_pin_attachments(design, self.engine.anchors)

        self.current_path = path
        self.current_design = design
        self.chips_info = chips_info

        # Update watcher
        existing = self._watcher.files()
        if existing:
            self._watcher.removePaths(existing)
        self._watcher.addPath(str(path))

        omission_pins = self._compute_omission_pins()
        self.canvas.load_schematic_view(
            svg_text=svg_styled,
            crop_bbox=crop_bbox,
            chips=list(chips_info.values()),
            omission_pins=omission_pins,
            preserve_view=preserve_view,
        )

        self._title_lbl.setText(f"Pin-Pointer · {path.name}")
        if self.engine.models_loaded:
            ts = datetime.now().strftime("%H:%M")
            self._set_status(f"Synced {ts}", "#E5F3E9", "#246A3B")
        self._hud.adjustSize()

    def _compute_omission_pins(self) -> set[tuple[str, str]]:
        om_pins: set[tuple[str, str]] = set()
        for c in self.chips_info.values():
            flags = detect_omissions(
                chip_key=c["chip_key"],
                chip_ref=c["chip_ref"],
                pin_attachments=c["attachments_by_pin"],
                rules_engine=self.engine.rules,
                stage1_model=self.engine.stage1,
            )
            for fl in flags:
                om_pins.add((c["chip_ref"], fl["pin"]))
        return om_pins

    def _refresh_omission_markers(self) -> None:
        if self.current_path:
            self.load_file(self.current_path, preserve_view=True)

    def _on_file_changed(self, changed_path: str) -> None:
        # KiCad atomic saves replace the file; re-add to watcher after short delay
        QTimer.singleShot(150, lambda: self.load_file(Path(changed_path), preserve_view=True))

    def _on_pin_hovered(self, chip_ref: str, pin_info: dict[str, Any], global_pos: QPoint) -> None:
        self._leave_timer.stop()
        if self._pinned_pin is not None:
            return
        self._show_card_for_pin(chip_ref, pin_info, global_pos)

    def _on_pin_left(self) -> None:
        if self._pinned_pin is None:
            self._leave_timer.start()

    def _on_pin_clicked(self, chip_ref: str, pin_info: dict[str, Any], global_pos: QPoint) -> None:
        self._leave_timer.stop()
        self._pinned_pin = (chip_ref, pin_info)
        self._show_card_for_pin(chip_ref, pin_info, global_pos)

    def _on_canvas_clicked(self) -> None:
        self.dismiss_card()

    def dismiss_card(self) -> None:
        self._pinned_pin = None
        self._active_hover = None
        self.card.hide()
        self.canvas.clear_ghost()

    def _maybe_hide_card(self) -> None:
        if self._pinned_pin is not None:
            return
        if self.card.isVisible() and self.card.underMouse():
            self._leave_timer.start()
            return
        self.card.hide()
        self.canvas.clear_ghost()

    def _show_card_for_pin(self, chip_ref: str, pin_info: dict[str, Any], global_pos: QPoint) -> None:
        if not self.engine.models_loaded or not self.current_design:
            return
        self._active_hover = (chip_ref, pin_info)
        payload = self.engine.suggest_for_pin(
            self.current_design, self.chips_info, chip_ref, pin_info["pin_key"]
        )
        self.card.set_data(payload)

        vp = self.canvas.viewport()
        local_pt = vp.mapFromGlobal(global_pos)
        x = local_pt.x() + 14
        y = local_pt.y() + 14

        if x + self.card.width() > vp.width() - 8:
            x = max(8, local_pt.x() - self.card.width() - 14)
        if y + self.card.height() > vp.height() - 8:
            y = max(8, vp.height() - self.card.height() - 8)

        self.card.move(x, y)
        self.card.show()
        self.card.raise_()

    def _on_card_row_hovered(self, item: dict[str, Any]) -> None:
        if not self._active_hover:
            return
        chip_ref, pin_info = self._active_hover
        chip = self.chips_info.get(chip_ref, {})
        xs = [p["x"] for p in chip.get("pins", []) if "x" in p]
        center_x = sum(xs) / len(xs) if xs else pin_info["x"]
        self.canvas.show_ghost(pin_info, item, center_x)

    def _on_card_row_clicked(self, item: dict[str, Any]) -> None:
        if not self._active_hover or not self.current_path:
            return
        chip_ref, pin_info = self._active_hover
        if self._apply_callback is not None:
            self._apply_callback(self.current_path, chip_ref, pin_info, item)
        else:
            self.show_toast(f"Selected {item['label']['raw']} on {chip_ref}.{pin_info['pin_key']}")

    def _apply_index(self, idx: int) -> None:
        if not self.card.isVisible():
            return
        item = self.card.item_at(idx)
        if item:
            self._on_card_row_clicked(item)

    def _apply_suggestion_to_file(
        self,
        target_path: Path,
        chip_ref: str,
        pin_info: dict[str, Any],
        item: dict[str, Any],
    ) -> None:
        label = item["label"]["raw"]
        try:
            res = apply_suggestion(target_path, chip_ref, pin_info["pin_key"], label, mode="file")
            if not res.applied:
                self.show_toast(res.message)
                return
            if res.backup_path:
                self._undo_stack.append((target_path, res.backup_path))
            self.dismiss_card()
            self.load_file(target_path, preserve_view=True)
            kicad_note = " · File → Revert in KiCad to reload" if is_open_in_kicad(target_path) else ""
            self.show_toast(f"{res.message} · Ctrl+Z to undo{kicad_note}")
        except Exception as e:
            self.show_toast(f"Apply failed: {e}")

    def _undo_last(self) -> None:
        if not self._undo_stack:
            self.show_toast("Nothing to undo")
            return
        target_path, backup_path = self._undo_stack.pop()
        if Path(backup_path).exists():
            restore_backup(target_path, Path(backup_path))
            self.load_file(target_path, preserve_view=True)
            self.show_toast(f"Undid last change to {target_path.name}")


def launch_desktop_app(
    schematic_path: Path | None = None,
    frameless: bool = False,
    always_on_top: bool = False,
) -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    win = PinPointerWindow(
        schematic_path=schematic_path,
        frameless=frameless,
        always_on_top=always_on_top,
    )
    win.show()
    return app.exec()
