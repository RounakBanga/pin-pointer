"""
Pin-Pointer — Companion Overlay Layer on top of KiCad 10.
Auto-attaches to the active KiCad schematic, live-reloads on Ctrl+S in KiCad,
and provides two modes:
  - Compact Rail (360px wide, always-on-top) docked beside/above real KiCad
  - Full Hotspot Canvas (zoomable schematic + omission rings + 3-row card + ghost preview)
"""
from __future__ import annotations

import logging
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QFileSystemWatcher, QPoint, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QFontDatabase, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStatusBar,
    QToolBar,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..kicad.discovery import discover_active_schematic
from ..kicad.editor import (
    add_junction,
    add_label,
    add_no_connect,
    add_power_port,
    add_wire,
    create_blank_schematic,
    delete_item_near,
    place_symbol,
    search_installed_symbols,
)
from ..kicad.writer import ApplyResult, apply_suggestion, restore_backup
from ..omission.detector import detect_omissions
from ..parse import ParsedDesign, parse_schematic
from ..service.engine import (
    PinPointerEngine,
    collect_chip_pin_attachments,
    export_kicad_svg,
    invalidate_svg_cache_for_path,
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


class FileLoaderThread(QThread):
    """Parses .kicad_sch, computes omissions, and exports SVG in parallel off the GUI thread."""
    finished_load = Signal(object)

    def __init__(self, path: Path, engine: PinPointerEngine, preserve_view: bool, parent=None):
        super().__init__(parent)
        self.path = path
        self.engine = engine
        self.preserve_view = preserve_view

    def run(self):
        from .svg_style import compute_circuit_bbox_mm, recolor_kicad_svg

        content = self.path.read_text(encoding="utf-8", errors="replace")

        def _parse_and_analyze():
            design = parse_schematic(content, file_name=self.path.name)
            crop_bbox = compute_circuit_bbox_mm(design, pad_mm=15.0)
            chips_info = collect_chip_pin_attachments(design, self.engine.anchors)
            omission_pins: set[tuple[str, str]] = set()
            omission_items: list[dict[str, Any]] = []
            if self.engine.models_loaded:
                for c in chips_info.values():
                    flags = detect_omissions(
                        chip_key=c["chip_key"],
                        chip_ref=c["chip_ref"],
                        pin_attachments=c["attachments_by_pin"],
                        rules_engine=self.engine.rules,
                        stage1_model=self.engine.stage1,
                    )
                    for fl in flags:
                        omission_pins.add((c["chip_ref"], fl["pin"]))
                        omission_items.append({"chip_ref": c["chip_ref"], **fl})
            return design, crop_bbox, chips_info, omission_pins, omission_items

        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_svg = pool.submit(export_kicad_svg, content)
            fut_parse = pool.submit(_parse_and_analyze)
            svg_raw = fut_svg.result()
            design, crop_bbox, chips_info, omission_pins, omission_items = fut_parse.result()

        if not svg_raw:
            self.finished_load.emit({"ok": False, "path": self.path})
            return

        svg_styled = recolor_kicad_svg(svg_raw)
        self.finished_load.emit({
            "ok": True,
            "path": self.path,
            "design": design,
            "svg": svg_styled,
            "crop_bbox": crop_bbox,
            "chips_info": chips_info,
            "omission_pins": omission_pins,
            "omission_items": omission_items,
            "preserve_view": self.preserve_view,
        })


class PinPointerWindow(QMainWindow):
    """Lightweight always-on-top Pin-Pointer companion layer for KiCad 10."""

    def __init__(
        self,
        schematic_path: Path | None = None,
        frameless: bool = False,
        always_on_top: bool = False,
        compact: bool = False,
        root_dir: Path | None = None,
    ):
        super().__init__()
        self.root_dir = root_dir or Path(__file__).resolve().parents[3]
        self._load_bundled_fonts()

        self._always_on_top = always_on_top
        self._compact_mode = compact
        flags = self.windowFlags()
        if frameless:
            flags |= Qt.FramelessWindowHint
        if always_on_top:
            flags |= Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)

        self.resize(360 if compact else 1280, 780)
        self.setWindowTitle("Pin-Pointer — Schematic Editor")

        self.engine = PinPointerEngine(self.root_dir)
        self.current_path: Path | None = None
        self.current_design: ParsedDesign | None = None
        self.chips_info: dict[str, dict[str, Any]] = {}
        self._omission_items: list[dict[str, Any]] = []
        self._pinned_pin: tuple[str, dict[str, Any]] | None = None
        self._active_hover: tuple[str, dict[str, Any]] | None = None
        self._undo_stack: list[tuple[Path, str]] = []
        self._suggestions_enabled = True
        self._apply_callback = self._apply_suggestion_to_file
        self._file_loader: FileLoaderThread | None = None
        self._tool_mode: str = "select"
        self._selected_symbol: tuple[str, str, Path | None] = ("Device", "R", None)
        self._selected_power_rail: str = "GND"
        self._selected_label_text: str = "NET_1"
        self._tool_actions: dict[str, QAction] = {}

        self._watcher = QFileSystemWatcher(self)
        self._watcher.fileChanged.connect(self._on_file_changed)

        self._leave_timer = QTimer(self)
        self._leave_timer.setSingleShot(True)
        self._leave_timer.setInterval(450)
        self._leave_timer.timeout.connect(self._maybe_hide_card)

        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.setInterval(4000)

        self._build_ui()
        self._setup_shortcuts()
        if compact:
            self.set_compact_mode(True)

        self._set_status("Warming up", "#FDF1DC", "#A65E00")
        self._loader = ModelLoaderThread(self.engine, self)
        self._loader.loaded.connect(self._on_models_loaded)
        self._loader.start()

        if schematic_path and Path(schematic_path).exists():
            QTimer.singleShot(10, lambda: self.load_file(Path(schematic_path), async_load=True))
        else:
            discovered = discover_active_schematic([self.root_dir / "demo", Path.cwd()])
            if discovered:
                QTimer.singleShot(10, lambda p=discovered: self.load_file(p, async_load=True))

    def _load_bundled_fonts(self) -> None:
        fonts_dir = Path(__file__).parent / "assets" / "fonts"
        if fonts_dir.exists():
            for ttf in fonts_dir.glob("*.ttf"):
                QFontDatabase.addApplicationFont(str(ttf))

    def _kicad_icon(self, filename: str) -> QIcon:
        p = Path(__file__).parent / "assets" / "kicad_icons" / filename
        return QIcon(str(p)) if p.exists() else QIcon()

    def _build_ui(self) -> None:
        self.setStyleSheet(
            "QMainWindow { background: #F7F3E8; color: #221F1B; }"
            "QPushButton { background: #FFFFFF; color: #221F1B; border: 1px solid #CFC6B2; "
            "border-radius: 4px; padding: 4px 9px; font-size: 11px; font-weight: 500; }"
            "QPushButton:hover { background: #EFE8D6; border-color: #841F27; }"
            "QPushButton:checked { background: #841F27; color: #FFFDF6; border-color: #841F27; }"
        )
        eeschema_png = Path("/usr/share/icons/hicolor/48x48/apps/eeschema.png")
        if eeschema_png.exists():
            self.setWindowIcon(QIcon(str(eeschema_png)))

        # Top Editor Toolbar
        tb = QToolBar("Schematic Editor", self)
        tb.setMovable(False)
        tb.setIconSize(QSize(16, 16))
        tb.setStyleSheet(
            "QToolBar { background: #EFE8D6; border-bottom: 1px solid #CFC6B2; spacing: 5px; padding: 4px 8px; }"
        )
        self.addToolBar(Qt.TopToolBarArea, tb)

        brand = QLabel("Pin-Pointer", tb)
        brand.setStyleSheet("color: #841F27; font-size: 12px; font-weight: 700; padding-right: 4px;")
        tb.addWidget(brand)

        self._title_lbl = QLabel("No schematic", tb)
        self._title_lbl.setStyleSheet("color: #5C5447; font-size: 11px; padding-right: 6px;")
        tb.addWidget(self._title_lbl)

        for text, icon_name, tip, slot in [
            ("New", "sheetset.svg", "New blank schematic (Ctrl+N)", self._new_schematic_dialog),
            ("Open…", "small_folder.svg", "Open schematic (Ctrl+O)", self._open_file_dialog),
            ("Save As…", "save.svg", "Save a copy (Ctrl+Shift+S)", self._save_as_dialog),
            ("Undo", "undo.svg", "Undo last edit (Ctrl+Z)", self._undo_last),
            ("Fit", "zoom_area.svg", "Zoom to fit circuit (F)", lambda: self.canvas.fit_circuit()),
            ("Find Pin", "find.svg", "Find chip pin (Ctrl+F)", self._find_pin_dialog),
            ("ERC / Lint", "erc.svg", "Show omission & ERC warnings", self._show_all_omissions_toast),
        ]:
            btn = QPushButton(self._kicad_icon(icon_name), text, tb)
            btn.setToolTip(tip)
            btn.clicked.connect(slot)
            tb.addWidget(btn)

        self._btn_ai = QPushButton("AI Suggest", tb)
        self._btn_ai.setCheckable(True)
        self._btn_ai.setChecked(True)
        self._btn_ai.setToolTip("Toggle inline Pin-Pointer AI suggestions on hover/click")
        self._btn_ai.toggled.connect(self._toggle_suggestions)
        tb.addWidget(self._btn_ai)

        spacer = QWidget(tb)
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)

        self._status_pill = QLabel("Warming up", tb)
        self._status_pill.setStyleSheet(
            "color: #A65E00; background: #FDF1DC; border-radius: 4px; padding: 2px 8px; "
            "font-family: 'IBM Plex Mono', monospace; font-size: 10px; font-weight: 600;"
        )
        tb.addWidget(self._status_pill)
        self._hud = tb

        # Right Vertical Schematic Drawing Toolbar (Eeschema-style)
        draw_tb = QToolBar("Drawing Tools", self)
        draw_tb.setMovable(False)
        draw_tb.setOrientation(Qt.Vertical)
        draw_tb.setIconSize(QSize(20, 20))
        draw_tb.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        draw_tb.setStyleSheet(
            "QToolBar { background: #EFE8D6; border-left: 1px solid #CFC6B2; spacing: 4px; padding: 6px 4px; }"
            "QToolButton { color: #221F1B; font-size: 10px; padding: 5px 4px; border-radius: 4px; min-width: 54px; }"
            "QToolButton:hover { background: #E3DAC3; }"
            "QToolButton:checked { background: #841F27; color: #FFFDF6; }"
        )
        self.addToolBar(Qt.RightToolBarArea, draw_tb)
        self._tool_group = QActionGroup(self)
        self._tool_group.setExclusive(True)
        for mode, label, icon_name, tip in [
            ("select", "Select", "cursor.svg", "Select & inspect pins (Esc)"),
            ("wire", "Wire", "add_line.svg", "Draw orthogonal wire (W)"),
            ("symbol", "Symbol", "add_component.svg", "Place component symbol (A)"),
            ("power", "Power", "add_power.svg", "Place power port GND/+3V3/+5V (P)"),
            ("label", "Label", "add_glabel.svg", "Place net label (L)"),
            ("junction", "Junction", "add_junction.svg", "Place wire junction (J)"),
            ("noconnect", "No-Conn", "noconn.svg", "Place no-connect flag (Q)"),
            ("delete", "Delete", "delete.svg", "Delete wire/symbol/label near click (X)"),
        ]:
            act = QAction(self._kicad_icon(icon_name), label, self)
            act.setCheckable(True)
            act.setToolTip(tip)
            act.setChecked(mode == "select")
            act.triggered.connect(lambda _checked, m=mode: self._activate_tool(m))
            self._tool_group.addAction(act)
            draw_tb.addAction(act)
            self._tool_actions[mode] = act

        # Main workspace: Companion Rail (left) + Hotspot Canvas (right)
        central = QWidget(self)
        self.setCentralWidget(central)
        outer = QHBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._splitter = QSplitter(Qt.Horizontal, central)
        self._splitter.setStyleSheet("QSplitter::handle { background: #CFC6B2; width: 2px; }")
        outer.addWidget(self._splitter, 1)

        # Companion Rail (always visible; sole pane in Compact Rail mode)
        self._rail = QWidget(self._splitter)
        self._rail.setMinimumWidth(250)
        self._rail.setStyleSheet("background: #F7F3E8; color: #221F1B;")
        rail_lay = QVBoxLayout(self._rail)
        rail_lay.setContentsMargins(0, 0, 0, 0)
        rail_lay.setSpacing(0)

        hdr_style = (
            "background: #EFE8D6; color: #221F1B; padding: 5px 10px; font-size: 11px; "
            "font-weight: 600; border-top: 1px solid #CFC6B2; border-bottom: 1px solid #CFC6B2;"
        )

        # 1. Omission Checklist
        om_hdr = QLabel("Omission Warnings", self._rail)
        om_hdr.setStyleSheet(hdr_style)
        rail_lay.addWidget(om_hdr)
        self._omission_list = QListWidget(self._rail)
        self._omission_list.setMaximumHeight(140)
        self._omission_list.setStyleSheet(
            "QListWidget { background: #FFFDF6; color: #841F27; border: none; font-size: 11px; padding: 2px; }"
            "QListWidget::item:selected { background: #841F27; color: #FFFDF6; }"
        )
        self._omission_list.itemClicked.connect(self._on_omission_clicked)
        rail_lay.addWidget(self._omission_list)

        # 2. Pin Inspector / Active Info
        prop_hdr = QLabel("Pin Inspector", self._rail)
        prop_hdr.setStyleSheet(hdr_style)
        rail_lay.addWidget(prop_hdr)
        self._prop_lbl = QLabel("Hover or click any chip pin", self._rail)
        self._prop_lbl.setWordWrap(True)
        self._prop_lbl.setStyleSheet("color: #5C5447; padding: 8px 10px; font-size: 11px; background: #FFFDF6;")
        self._prop_lbl.setMinimumHeight(70)
        self._prop_lbl.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        rail_lay.addWidget(self._prop_lbl)

        # 3. Anchor Chips & Pins Tree
        hier_hdr = QLabel("Chips & Pins (click pin for suggestions)", self._rail)
        hier_hdr.setStyleSheet(hdr_style)
        rail_lay.addWidget(hier_hdr)
        self._tree = QTreeWidget(self._rail)
        self._tree.setHeaderHidden(True)
        self._tree.setStyleSheet(
            "QTreeWidget { background: #FFFFFF; color: #221F1B; border: none; font-size: 11px; padding: 2px; }"
            "QTreeWidget::item:selected { background: #841F27; color: #FFFFFF; }"
            "QTreeWidget::item:hover { background: #EFE8D6; }"
        )
        self._tree.itemClicked.connect(self._on_tree_item_clicked)
        rail_lay.addWidget(self._tree, 1)

        # 4. Overlay Layer Filters
        filt_hdr = QLabel("Overlay Layers", self._rail)
        filt_hdr.setStyleSheet(hdr_style)
        rail_lay.addWidget(filt_hdr)
        filt_box = QFrame(self._rail)
        filt_lay = QHBoxLayout(filt_box)
        filt_lay.setContentsMargins(8, 6, 8, 6)
        filt_lay.setSpacing(10)
        for fname, cb_fn in [
            ("Omissions", lambda on: self.canvas.set_omissions_visible(on)),
            ("Hotspots", lambda on: self.canvas.set_hotspots_visible(on)),
            ("Ghosts", lambda on: self.canvas.set_ghosts_enabled(on)),
            ("Grid", lambda on: self.canvas.set_grid_visible(on)),
        ]:
            cb = QCheckBox(fname, filt_box)
            cb.setChecked(True)
            cb.setStyleSheet("color: #221F1B; font-size: 11px;")
            cb.toggled.connect(cb_fn)
            filt_lay.addWidget(cb)
        rail_lay.addWidget(filt_box)

        self._splitter.addWidget(self._rail)

        # Hotspot Canvas (right pane)
        self.canvas = SchematicCanvas(self._splitter)
        self.canvas.pin_hovered.connect(self._on_pin_hovered)
        self.canvas.pin_left.connect(self._on_pin_left)
        self.canvas.pin_clicked.connect(self._on_pin_clicked)
        self.canvas.canvas_clicked.connect(self._on_canvas_clicked)
        self.canvas.cursor_moved_mm.connect(self._on_cursor_moved)
        self.canvas.wire_completed.connect(self._on_wire_completed)
        self.canvas.tool_clicked_mm.connect(self._on_tool_clicked)
        self.canvas.tool_cancelled.connect(lambda: self._activate_tool("select"))
        self._splitter.addWidget(self.canvas)
        self._splitter.setSizes([290, 990])

        # Bottom Status Bar
        sb = QStatusBar(self)
        sb.setStyleSheet("QStatusBar { background: #EFE8D6; border-top: 1px solid #CFC6B2; color: #5C5447; font-size: 11px; }")
        self._coord_lbl = QLabel("X: 0.00 mm   Y: 0.00 mm   |   Tool: Select", sb)
        self._coord_lbl.setStyleSheet("color: #5C5447; font-size: 11px; background: transparent;")
        sb.addWidget(self._coord_lbl)
        self.setStatusBar(sb)

        # Floating 3-row suggestion card (child of canvas; or shown over rail in compact mode)
        self.card = SuggestionCard(self.canvas)
        self.card.row_hovered.connect(self._on_card_row_hovered)
        self.card.row_unhovered.connect(self.canvas.clear_ghost)
        self.card.row_clicked.connect(self._on_card_row_clicked)
        self.card.card_entered.connect(self._leave_timer.stop)
        self.card.card_left.connect(self._on_pin_left)

        # Bottom-left flat toast
        self._toast = QLabel(self)
        self._toast.setStyleSheet(
            "background: #221F1B; color: #F7F3E8; border-radius: 5px; padding: 7px 12px; "
            "font-family: 'Public Sans', sans-serif; font-size: 12px;"
        )
        self._toast.hide()
        self._toast_timer.timeout.connect(self._toast.hide)

    def _setup_shortcuts(self) -> None:
        QShortcut(QKeySequence("F"), self, self.canvas.fit_circuit)
        QShortcut(QKeySequence("Escape"), self, self._on_escape)
        QShortcut(QKeySequence("I"), self, self.card.toggle_evidence)
        QShortcut(QKeySequence("Ctrl+N"), self, self._new_schematic_dialog)
        QShortcut(QKeySequence("Ctrl+O"), self, self._open_file_dialog)
        QShortcut(QKeySequence("Ctrl+Shift+S"), self, self._save_as_dialog)
        QShortcut(QKeySequence("Ctrl+F"), self, self._find_pin_dialog)
        QShortcut(QKeySequence("Ctrl+Z"), self, self._undo_last)
        for key, mode in [
            ("W", "wire"),
            ("A", "symbol"),
            ("P", "power"),
            ("L", "label"),
            ("J", "junction"),
            ("Q", "noconnect"),
            ("X", "delete"),
        ]:
            QShortcut(QKeySequence(key), self, lambda m=mode: self._activate_tool(m))
        for idx in (1, 2, 3):
            QShortcut(QKeySequence(str(idx)), self, lambda i=idx - 1: self._apply_index(i))

    def _on_escape(self) -> None:
        self.dismiss_card()
        if self._tool_mode != "select":
            self._activate_tool("select")

    def _toggle_suggestions(self, enabled: bool) -> None:
        self._suggestions_enabled = enabled
        if not enabled:
            self.dismiss_card()

    def _activate_tool(self, mode: str) -> None:
        if mode == "symbol" and self._tool_mode != "symbol":
            if not self._pick_symbol_dialog():
                mode = "select"
        elif mode == "power" and self._tool_mode != "power":
            if not self._pick_power_dialog():
                mode = "select"
        elif mode == "label" and self._tool_mode != "label":
            if not self._pick_label_dialog():
                mode = "select"

        self._tool_mode = mode
        if mode in self._tool_actions:
            self._tool_actions[mode].setChecked(True)
        self.canvas.set_tool_mode(mode)
        if mode != "select":
            self.dismiss_card()
        self._coord_lbl.setText(f"Tool: {mode.capitalize()}   (Right-click or Esc to cancel)")

    def _pick_symbol_dialog(self) -> bool:
        query, ok = QInputDialog.getText(
            self,
            "Place Symbol",
            "Search symbol (e.g. R, C, LED, ESP32, AMS1117):",
            text=self._selected_symbol[1],
        )
        if not ok or not query.strip():
            return False
        hits = search_installed_symbols(query.strip(), limit=60)
        if not hits:
            self.show_toast(f"No KiCad symbols matched '{query.strip()}'")
            return False
        labels = [f"{lib}:{sym}" for lib, sym, _ in hits]
        choice, ok2 = QInputDialog.getItem(self, "Choose Symbol", "Symbol:", labels, 0, False)
        if not ok2 or choice not in labels:
            return False
        self._selected_symbol = hits[labels.index(choice)]
        return True

    def _pick_power_dialog(self) -> bool:
        rails = ["GND", "+3V3", "+5V", "VCC", "+12V"]
        idx = rails.index(self._selected_power_rail) if self._selected_power_rail in rails else 0
        choice, ok = QInputDialog.getItem(self, "Place Power Port", "Power rail:", rails, idx, False)
        if not ok or not choice:
            return False
        self._selected_power_rail = choice
        return True

    def _pick_label_dialog(self) -> bool:
        text, ok = QInputDialog.getText(self, "Place Net Label", "Net name:", text=self._selected_label_text)
        if not ok or not text.strip():
            return False
        self._selected_label_text = text.strip()
        return True

    def _commit_editor_result(self, res: ApplyResult) -> None:
        if not res.applied:
            self.show_toast(res.message)
            return
        if self.current_path and res.backup_path:
            self._undo_stack.append((self.current_path, res.backup_path))
        if self.current_path:
            invalidate_svg_cache_for_path(self.current_path)
            self.load_file(self.current_path, preserve_view=True)
        self.show_toast(f"{res.message} · Ctrl+Z to undo")

    def _on_wire_completed(self, x1: float, y1: float, x2: float, y2: float) -> None:
        if not self.current_path:
            return
        self._commit_editor_result(add_wire(self.current_path, x1, y1, x2, y2, orthogonal=True))

    def _on_tool_clicked(self, x: float, y: float) -> None:
        if not self.current_path:
            return
        mode = self._tool_mode
        if mode == "symbol":
            lib_name, sym_name, sym_file = self._selected_symbol
            res = place_symbol(self.current_path, lib_name, sym_name, x, y, sym_file=sym_file)
        elif mode == "power":
            res = add_power_port(self.current_path, x, y, rail=self._selected_power_rail)
        elif mode == "label":
            res = add_label(self.current_path, x, y, self._selected_label_text)
        elif mode == "junction":
            res = add_junction(self.current_path, x, y)
        elif mode == "noconnect":
            res = add_no_connect(self.current_path, x, y)
        elif mode == "delete":
            res = delete_item_near(self.current_path, x, y)
        else:
            return
        self._commit_editor_result(res)

    def _new_schematic_dialog(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "New Schematic",
            str(self.root_dir / "untitled.kicad_sch"),
            "KiCad Schematic (*.kicad_sch)",
        )
        if not path:
            return
        p = Path(path)
        if p.suffix != ".kicad_sch":
            p = p.with_suffix(".kicad_sch")
        create_blank_schematic(p)
        self.load_file(p)

    def _save_as_dialog(self) -> None:
        if not self.current_path or not self.current_path.exists():
            self.show_toast("No schematic loaded")
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Save Schematic As",
            str(self.current_path),
            "KiCad Schematic (*.kicad_sch)",
        )
        if not path:
            return
        p = Path(path)
        if p.suffix != ".kicad_sch":
            p = p.with_suffix(".kicad_sch")
        p.write_text(self.current_path.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
        self.load_file(p, preserve_view=True)
        self.show_toast(f"Saved {p.name}")

    def set_compact_mode(self, compact: bool) -> None:
        self._compact_mode = compact
        self.canvas.setVisible(not compact)
        if compact:
            self.card.setParent(self)
            self.resize(360, self.height())
        else:
            self.card.setParent(self.canvas)
            if self.width() < 700:
                self.resize(1280, self.height())

    def set_always_on_top(self, on_top: bool) -> None:
        self._always_on_top = on_top
        flags = self.windowFlags()
        if on_top:
            flags |= Qt.WindowStaysOnTopHint
        else:
            flags &= ~Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.show()

    def _find_pin_dialog(self) -> None:
        if not self.chips_info:
            self.show_toast("Load a schematic first")
            return
        options = []
        lookup: dict[str, tuple[str, dict[str, Any]]] = {}
        for cref, cinfo in self.chips_info.items():
            for p in cinfo.get("pins", []):
                pk = p["pin_key"]
                label = f"{cref}.{pk} ({cinfo['chip_key']})"
                if label not in lookup:
                    options.append(label)
                    lookup[label] = (cref, p)
        if not options:
            return
        choice, ok = QInputDialog.getItem(self, "Find Chip Pin", "Jump to pin:", options, 0, False)
        if ok and choice in lookup:
            cref, pinfo = lookup[choice]
            self._jump_to_pin(cref, pinfo)

    def _set_status(self, text: str, bg: str, fg: str) -> None:
        self._status_pill.setText(text)
        self._status_pill.setStyleSheet(
            f"color: {fg}; background: {bg}; border-radius: 4px; padding: 2px 8px; "
            f"font-family: 'IBM Plex Mono', monospace; font-size: 10px; font-weight: 600;"
        )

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
        self._toast.move(14, max(44, self.height() - self._toast.height() - 34))
        self._toast.show()
        self._toast.raise_()
        self._toast_timer.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._toast.isVisible():
            self._toast.move(14, max(44, self.height() - self._toast.height() - 34))

    def _open_file_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open KiCad Schematic", str(self.root_dir), "KiCad Schematic (*.kicad_sch)"
        )
        if path:
            self.load_file(Path(path))

    def load_file(self, path: Path, preserve_view: bool = False, async_load: bool = False) -> None:
        path = Path(path).resolve()
        if not path.exists():
            self.show_toast(f"File not found: {path.name}")
            return

        self._title_lbl.setText(f"{path.name} (syncing…)")
        if self._file_loader and self._file_loader.isRunning():
            self._file_loader.finished_load.disconnect()
            self._file_loader.quit()
            self._file_loader.wait(500)
        self._file_loader = FileLoaderThread(path, self.engine, preserve_view, self)
        self._file_loader.finished_load.connect(self._on_file_loaded)
        self._file_loader.start()

    def _on_file_loaded(self, result: dict[str, Any]) -> None:
        if not result.get("ok"):
            self.show_toast("kicad-cli SVG export failed")
            return
        path: Path = result["path"]
        design: ParsedDesign = result["design"]
        svg_styled: str = result["svg"]
        crop_bbox = result["crop_bbox"]
        chips_info = result["chips_info"]
        preserve_view: bool = result["preserve_view"]

        self.current_path = path
        self.current_design = design
        self.chips_info = chips_info

        existing = self._watcher.files()
        if existing:
            self._watcher.removePaths(existing)
        self._watcher.addPath(str(path))

        omission_pins = result.get("omission_pins")
        omission_items = result.get("omission_items")
        if omission_pins is None:
            omission_pins = self._compute_omission_pins() if self.engine.models_loaded else set()
        self._omission_items = omission_items or []

        self.canvas.load_schematic_view(
            svg_text=svg_styled,
            crop_bbox=crop_bbox,
            chips=list(chips_info.values()),
            omission_pins=omission_pins,
            preserve_view=preserve_view,
        )

        self._title_lbl.setText(path.name)
        self._populate_omission_list(omission_pins)
        self._populate_hierarchy_tree(path.name)
        if self.engine.models_loaded:
            ts = datetime.now().strftime("%H:%M")
            self._set_status(f"Ready {ts}", "#E5F3E9", "#246A3B")

    def _populate_omission_list(self, omission_pins: set[tuple[str, str]]) -> None:
        self._omission_list.clear()
        if not omission_pins:
            item = QListWidgetItem("✓ 0 omission warnings")
            item.setFlags(Qt.NoItemFlags)
            self._omission_list.addItem(item)
            return
        for cref, pk in sorted(omission_pins):
            it = QListWidgetItem(f"⚠ {cref}.{pk} — check missing attachment")
            it.setData(Qt.UserRole, (cref, pk))
            self._omission_list.addItem(it)

    def _on_omission_clicked(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.UserRole)
        if not data:
            return
        cref, pk = data
        cinfo = self.chips_info.get(cref, {})
        pinfo = next((p for p in cinfo.get("pins", []) if p["pin_key"] == pk), None)
        if pinfo:
            self._jump_to_pin(cref, pinfo)

    def _jump_to_pin(self, cref: str, pin_info: dict[str, Any]) -> None:
        if not self._compact_mode:
            self.canvas.centerOn(pin_info["x"], pin_info["y"])
            vp_pt = self.canvas.mapFromScene(pin_info["x"], pin_info["y"])
            g_pt = self.canvas.viewport().mapToGlobal(vp_pt)
        else:
            g_pt = self.mapToGlobal(QPoint(20, 260))
        self._pinned_pin = (cref, pin_info)
        self._show_card_for_pin(cref, pin_info, g_pt)

    def _show_all_omissions_toast(self) -> None:
        if not self.chips_info:
            self.show_toast("No anchor chips detected in schematic")
            return
        om = self._compute_omission_pins()
        if not om:
            self.show_toast("Omission Check: 0 omissions detected")
        else:
            pins_str = ", ".join(f"{c}.{p}" for c, p in sorted(om)[:6])
            self.show_toast(f"Omission Check: {len(om)} flags ({pins_str})")

    def _on_cursor_moved(self, x_mm: float, y_mm: float) -> None:
        self._coord_lbl.setText(f"X: {x_mm:.2f} mm   Y: {y_mm:.2f} mm   |   KiCad Overlay Active")

    def _populate_hierarchy_tree(self, file_name: str) -> None:
        self._tree.clear()
        root_item = QTreeWidgetItem([file_name])
        root_item.setExpanded(True)
        self._tree.addTopLevelItem(root_item)
        for cref, cinfo in self.chips_info.items():
            chip_node = QTreeWidgetItem([f"{cref} ({cinfo['chip_key']})"])
            chip_node.setExpanded(True)
            root_item.addChild(chip_node)
            seen = set()
            for pin in cinfo.get("pins", []):
                pk = pin["pin_key"]
                if pk in seen:
                    continue
                seen.add(pk)
                pnode = QTreeWidgetItem([pk])
                pnode.setData(0, Qt.UserRole, (cref, pin))
                chip_node.addChild(pnode)

    def _on_tree_item_clicked(self, item: QTreeWidgetItem, col: int) -> None:
        data = item.data(0, Qt.UserRole)
        if not data:
            return
        cref, pin_info = data
        self._jump_to_pin(cref, pin_info)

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
        p = Path(changed_path)
        invalidate_svg_cache_for_path(p)
        QTimer.singleShot(150, lambda: self.load_file(p, preserve_view=True))

    def _on_pin_hovered(self, chip_ref: str, pin_info: dict[str, Any], global_pos: QPoint) -> None:
        self._leave_timer.stop()
        if not self._suggestions_enabled or self._pinned_pin is not None:
            return
        self._show_card_for_pin(chip_ref, pin_info, global_pos)

    def _on_pin_left(self) -> None:
        if self._pinned_pin is None:
            self._leave_timer.start()

    def _on_pin_clicked(self, chip_ref: str, pin_info: dict[str, Any], global_pos: QPoint) -> None:
        self._leave_timer.stop()
        if not self._suggestions_enabled:
            return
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
        if not self.card.underMouse():
            self.dismiss_card()

    def _show_card_for_pin(self, chip_ref: str, pin_info: dict[str, Any], global_pos: QPoint) -> None:
        if not self.current_design or not self.engine.models_loaded:
            return
        self._active_hover = (chip_ref, pin_info)
        funcs = ", ".join(pin_info.get("functions") or ["GPIO"])
        self._prop_lbl.setText(
            f"<b>{chip_ref}.{pin_info['pin_key']}</b><br>"
            f"Functions: {funcs}<br>"
            f"Pos: ({pin_info['x']:.2f}, {pin_info['y']:.2f}) mm"
        )
        try:
            payload = self.engine.suggest_for_pin(
                self.current_design,
                self.chips_info,
                chip_ref,
                pin_info["pin_key"],
            )
        except Exception as e:
            logger.debug(f"suggest_for_pin failed: {e}")
            return

        self.card.set_data(payload)
        parent_w = self if self._compact_mode else self.canvas
        local_pt = parent_w.mapFromGlobal(global_pos)
        x = local_pt.x() + 14
        y = local_pt.y() - 24
        if x + self.card.width() > parent_w.width() - 8:
            x = max(8, local_pt.x() - self.card.width() - 6)
        if y + self.card.height() > parent_w.height() - 8:
            y = max(8, parent_w.height() - self.card.height() - 8)

        self.card.move(max(8, x), max(40, y))
        self.card.show()
        self.card.raise_()

    def _on_card_row_hovered(self, item: dict[str, Any]) -> None:
        if not self._active_hover or self._compact_mode:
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
            self.dismiss_card()
            self._commit_editor_result(res)
        except Exception as e:
            self.show_toast(f"Apply failed: {e}")

    def closeEvent(self, event) -> None:
        for thread in (getattr(self, "_loader", None), getattr(self, "_file_loader", None)):
            if thread and thread.isRunning():
                thread.quit()
                thread.wait(1500)
        super().closeEvent(event)

    def _undo_last(self) -> None:
        if not self._undo_stack:
            self.show_toast("Nothing to undo")
            return
        target_path, backup_path = self._undo_stack.pop()
        if Path(backup_path).exists():
            restore_backup(target_path, Path(backup_path))
            invalidate_svg_cache_for_path(target_path)
            self.load_file(target_path, preserve_view=True)
            self.show_toast(f"Undid last change to {target_path.name}")


def launch_desktop_app(
    schematic_path: Path | None = None,
    frameless: bool = False,
    always_on_top: bool = False,
    compact: bool = False,
) -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    win = PinPointerWindow(
        schematic_path=schematic_path,
        frameless=frameless,
        always_on_top=always_on_top,
        compact=compact,
    )
    win.show()
    return app.exec()
