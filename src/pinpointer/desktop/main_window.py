"""
Native PySide6 MainWindow for Pin-Pointer (§5–§7).
16:9 default (1280x720), slim top-left title + status pill, no heavy toolbars,
background model warm-up, QFileSystemWatcher sync, floating 3-row card,
ghost preview, and apply/undo toast.
"""
from __future__ import annotations

import logging
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QFileSystemWatcher, QPoint, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QFontDatabase, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QSplitter,
    QStatusBar,
    QToolBar,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..kicad.discovery import discover_active_schematic, is_open_in_kicad
from ..kicad.editor import (
    add_junction,
    add_label,
    add_no_connect,
    add_power_port,
    add_text,
    add_wire,
    create_blank_schematic,
    delete_item_near,
    place_symbol,
    search_installed_symbols,
)
from ..kicad.writer import apply_suggestion, restore_backup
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
    """Parses .kicad_sch, computes omissions, and runs kicad-cli SVG export in parallel off the GUI thread."""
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
            return design, crop_bbox, chips_info, omission_pins

        with ThreadPoolExecutor(max_workers=2) as pool:
            fut_svg = pool.submit(export_kicad_svg, content)
            fut_parse = pool.submit(_parse_and_analyze)
            svg_raw = fut_svg.result()
            design, crop_bbox, chips_info, omission_pins = fut_parse.result()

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
            "preserve_view": self.preserve_view,
        })


class SymbolPickerDialog(QDialog):
    """Fast searchable symbol picker across all installed KiCad .kicad_sym libraries."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Choose Symbol (KiCad Libraries)")
        self.resize(440, 460)
        self.selected: tuple[str, str, Path] | None = None

        lay = QVBoxLayout(self)
        self._search = QLineEdit(self)
        self._search.setPlaceholderText("Search e.g. R, C, ESP32, AMS1117, STM32, LED, USB_C…")
        self._search.textChanged.connect(self._refresh)
        lay.addWidget(self._search)

        self._list = QListWidget(self)
        self._list.itemDoubleClicked.connect(lambda _: self.accept())
        lay.addWidget(self._list, 1)

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

        self._refresh("")
        self._search.setFocus()

    def _refresh(self, query: str) -> None:
        self._list.clear()
        for lib, sym, path in search_installed_symbols(query, limit=100):
            item = QListWidgetItem(f"{lib}:{sym}")
            item.setData(Qt.UserRole, (lib, sym, path))
            self._list.addItem(item)
        if self._list.count() > 0:
            self._list.setCurrentRow(0)

    def accept(self) -> None:
        cur = self._list.currentItem()
        if cur is not None:
            self.selected = cur.data(Qt.UserRole)
        super().accept()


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
        self._suggestions_enabled = True
        self._pending_symbol: tuple[str, str, Path] | None = None
        self._pending_power_rail: str = "GND"
        self._tool_buttons: dict[str, QToolButton] = {}
        self._apply_callback = self._apply_suggestion_to_file
        self._file_loader: FileLoaderThread | None = None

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

        # Warm up models in background so window opens in < 1s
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

    def _build_ui(self) -> None:
        self.setWindowTitle("Schematic Editor — Pin-Pointer")
        self.setStyleSheet(
            "QMainWindow { background: #EFEFEF; color: #1E1E1E; }"
            "QMenuBar { background: #EFEFEF; color: #1E1E1E; border-bottom: 1px solid #C8C8C8; font-size: 12px; }"
            "QMenuBar::item:selected { background: #DADADA; }"
            "QMenu { background: #FFFFFF; color: #1E1E1E; border: 1px solid #C0C0C0; }"
            "QMenu::item:selected { background: #E06C1F; color: #FFFFFF; }"
        )

        # KiCad-style Menu Bar
        menubar = self.menuBar()
        m_file = menubar.addMenu("&File")
        m_file.addAction("Open Schematic…\tCtrl+O", self._open_file_dialog)
        m_file.addAction("Revert to Saved", lambda: self.current_path and self.load_file(self.current_path))
        m_file.addSeparator()
        m_file.addAction("Quit", self.close)

        m_edit = menubar.addMenu("&Edit")
        m_edit.addAction("Undo Last Apply\tCtrl+Z", self._undo_last)

        m_view = menubar.addMenu("&View")
        m_view.addAction("Zoom In", lambda: self.canvas.scale(1.2, 1.2))
        m_view.addAction("Zoom Out", lambda: self.canvas.scale(1 / 1.2, 1 / 1.2))
        m_view.addAction("Zoom to Fit\tF", lambda: self.canvas.fit_circuit())

        menubar.addMenu("&Place")
        menubar.addMenu("&Inspect")
        m_tools = menubar.addMenu("&Tools")
        m_tools.addAction("Toggle Evidence Counts (i)", lambda: self.card.toggle_evidence())
        menubar.addMenu("&Preferences")
        menubar.addMenu("&Help")

        # KiCad 10 Dark Top Toolbar using literal KiCad SVG icons
        icons_dir = Path(__file__).parent / "assets" / "kicad_icons"
        eeschema_png = Path("/usr/share/icons/hicolor/48x48/apps/eeschema.png")
        if eeschema_png.exists():
            self.setWindowIcon(QIcon(str(eeschema_png)))

        def _kicon(name: str) -> QIcon:
            p = icons_dir / f"{name}.svg"
            return QIcon(str(p)) if p.exists() else QIcon()

        tb = QToolBar("Main Toolbar", self)
        tb.setMovable(False)
        tb.setIconSize(QSize(20, 20))
        tb.setStyleSheet(
            "QToolBar { background: #EFEFEF; border-bottom: 1px solid #C8C8C8; spacing: 2px; padding: 3px 6px; }"
            "QToolButton { background: transparent; color: #1E1E1E; border: 1px solid transparent; border-radius: 3px; padding: 3px; }"
            "QToolButton:hover { background: #DEDEDE; border-color: #BDBDBD; }"
            "QToolButton:checked { background: #FDE8D7; border-color: #E06C1F; }"
        )
        self.addToolBar(Qt.TopToolBarArea, tb)

        top_buttons = [
            ("add_document", "New Schematic", self._new_schematic_dialog),
            ("small_folder", "Open Schematic (Ctrl+O)", self._open_file_dialog),
            ("save", "Revert / Reload from Disk", lambda: self.current_path and self.load_file(self.current_path)),
            ("sheetset", "Page Settings", None),
            ("print_button", "Print", None),
            None,
            ("copy", "Copy Top Suggestion (Ctrl+C)", self._copy_active_suggestion),
            ("paste", "Paste", None),
            ("undo", "Undo Last Apply (Ctrl+Z)", self._undo_last),
            ("redo", "Redo", None),
            None,
            ("find", "Find Chip / Pin (Ctrl+F)", self._find_pin_dialog),
            ("refresh", "Reload Schematic", lambda: self.current_path and self.load_file(self.current_path, preserve_view=True)),
            ("zoom_in", "Zoom In", lambda: self.canvas.scale(1.2, 1.2)),
            ("zoom_out", "Zoom Out", lambda: self.canvas.scale(1 / 1.2, 1 / 1.2)),
            ("zoom_fit_in_page", "Zoom to Fit (F)", lambda: self.canvas.fit_circuit()),
            ("zoom_area", "Zoom Area", None),
            None,
            ("erc", "Pin-Pointer Omission Check", self._show_all_omissions_toast),
            ("annotate", "Annotate Schematic", None),
            ("icon_cvpcb", "Assign Footprints", None),
            ("file_bom", "Generate BOM", None),
            ("export_to_pcbnew", "Switch to PCB Editor", self._launch_pcbnew),
            ("preference", "Preferences", None),
        ]
        for entry in top_buttons:
            if entry is None:
                tb.addSeparator()
                continue
            icon_name, tip, cb = entry
            b = QToolButton(tb)
            b.setIcon(_kicon(icon_name))
            b.setToolTip(tip)
            if cb:
                b.clicked.connect(cb)
            tb.addWidget(b)

        spacer = QWidget(tb)
        from PySide6.QtWidgets import QCheckBox, QSizePolicy
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)

        self._title_lbl = QLabel("untitled.kicad_sch", tb)
        self._title_lbl.setStyleSheet("color: #444444; font-size: 11px; padding-right: 8px; background: transparent;")
        tb.addWidget(self._title_lbl)

        self._status_pill = QLabel("Warming up", tb)
        self._status_pill.setStyleSheet(
            "color: #A65E00; background: #FDF1DC; border-radius: 3px; padding: 2px 8px; "
            "font-family: 'IBM Plex Mono', monospace; font-size: 10px; font-weight: 600;"
        )
        tb.addWidget(self._status_pill)
        self._hud = tb

        # Main workspace: Left KiCad Dock (Properties / Hierarchy / Filter) + Left Strip + Canvas + Right Strip
        central = QWidget(self)
        self.setCentralWidget(central)
        outer = QHBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        splitter = QSplitter(Qt.Horizontal, central)
        splitter.setStyleSheet("QSplitter::handle { background: #C8C8C8; width: 2px; }")
        outer.addWidget(splitter, 1)

        # Left Dock matching KiCad 10 Light Mode (Properties + Schematic Hierarchy + Selection Filter)
        left_dock = QWidget(splitter)
        left_dock.setMinimumWidth(200)
        left_dock.setMaximumWidth(275)
        left_dock.setStyleSheet("background: #F7F7F7; color: #1E1E1E;")
        ld_lay = QVBoxLayout(left_dock)
        ld_lay.setContentsMargins(0, 0, 0, 0)
        ld_lay.setSpacing(0)

        hdr_style = "background: #E4E4E4; color: #1E1E1E; padding: 4px 8px; font-size: 11px; font-weight: 600; border-top: 1px solid #C8C8C8; border-bottom: 1px solid #C8C8C8;"

        prop_hdr = QLabel("Properties", left_dock)
        prop_hdr.setStyleSheet(hdr_style)
        ld_lay.addWidget(prop_hdr)
        self._prop_lbl = QLabel("Hover or click any chip pin", left_dock)
        self._prop_lbl.setWordWrap(True)
        self._prop_lbl.setStyleSheet("color: #555555; padding: 8px; font-size: 11px; background: #F7F7F7;")
        self._prop_lbl.setMinimumHeight(85)
        self._prop_lbl.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        ld_lay.addWidget(self._prop_lbl)

        hier_hdr = QLabel("Schematic Hierarchy", left_dock)
        hier_hdr.setStyleSheet(hdr_style)
        ld_lay.addWidget(hier_hdr)
        self._tree = QTreeWidget(left_dock)
        self._tree.setHeaderHidden(True)
        self._tree.setStyleSheet(
            "QTreeWidget { background: #FFFFFF; color: #1E1E1E; border: none; font-size: 11px; padding: 2px; }"
            "QTreeWidget::item:selected { background: #E06C1F; color: #FFFFFF; }"
            "QTreeWidget::item:hover { background: #EFEFEF; }"
        )
        self._tree.itemClicked.connect(self._on_tree_item_clicked)
        ld_lay.addWidget(self._tree, 1)

        filt_hdr = QLabel("Selection Filter", left_dock)
        filt_hdr.setStyleSheet(hdr_style)
        ld_lay.addWidget(filt_hdr)
        filt_box = QWidget(left_dock)
        filt_lay = QVBoxLayout(filt_box)
        filt_lay.setContentsMargins(8, 6, 8, 8)
        filt_lay.setSpacing(3)
        for fname in ("Anchor Chips", "Pin Hotspots", "Omission Markers", "Ghost Previews"):
            cb = QCheckBox(fname, filt_box)
            cb.setChecked(True)
            cb.setStyleSheet("color: #1E1E1E; font-size: 11px;")
            if fname == "Omission Markers":
                cb.toggled.connect(lambda on: self.canvas.set_omissions_visible(on))
            elif fname == "Pin Hotspots":
                cb.toggled.connect(lambda on: self.canvas.set_hotspots_visible(on))
            elif fname == "Ghost Previews":
                cb.toggled.connect(lambda on: self.canvas.set_ghosts_enabled(on))
            elif fname == "Anchor Chips":
                cb.toggled.connect(lambda on: (self.canvas.set_hotspots_visible(on), self.canvas.set_omissions_visible(on)))
            filt_lay.addWidget(cb)
        ld_lay.addWidget(filt_box)

        splitter.addWidget(left_dock)

        # Left-inner KiCad options strip (literal KiCad SVG icons)
        left_strip = QFrame(central)
        left_strip.setFixedWidth(30)
        left_strip.setStyleSheet(
            "QFrame { background: #EFEFEF; border-left: 1px solid #C8C8C8; border-right: 1px solid #C8C8C8; }"
            "QToolButton { background: transparent; border: 1px solid transparent; border-radius: 3px; padding: 3px; }"
            "QToolButton:hover { background: #DEDEDE; }"
            "QToolButton:checked { background: #FDE8D7; border-color: #E06C1F; }"
        )
        ls_lay = QVBoxLayout(left_strip)
        ls_lay.setContentsMargins(2, 6, 2, 6)
        ls_lay.setSpacing(3)
        for icon_name, tip, checkable, checked, cb in [
            ("grid", "Toggle Grid", True, True, lambda on: self.canvas.set_grid_visible(on)),
            ("polar_coord", "Polar Coordinates", False, False, None),
            ("unit_mm", "Millimeters", True, True, None),
            ("cursor_shape", "Full-Window Crosshair", True, False, lambda on: self.canvas.set_crosshair_visible(on)),
            ("hidden_pin", "Show Hidden Pins", False, False, None),
            ("pin2pin", "Pin-Pointer Suggestions Active", True, True, self._set_suggestions_enabled),
        ]:
            lb = QToolButton(left_strip)
            lb.setIcon(_kicon(icon_name))
            lb.setIconSize(QSize(18, 18))
            lb.setToolTip(tip)
            lb.setCheckable(checkable)
            if checkable:
                lb.setChecked(checked)
            if cb:
                lb.toggled.connect(cb)
            ls_lay.addWidget(lb)
        ls_lay.addStretch(1)

        center_wrap = QWidget(splitter)
        cw_lay = QHBoxLayout(center_wrap)
        cw_lay.setContentsMargins(0, 0, 0, 0)
        cw_lay.setSpacing(0)
        cw_lay.addWidget(left_strip)

        self.canvas = SchematicCanvas(center_wrap)
        self.canvas.pin_hovered.connect(self._on_pin_hovered)
        self.canvas.pin_left.connect(self._on_pin_left)
        self.canvas.pin_clicked.connect(self._on_pin_clicked)
        self.canvas.canvas_clicked.connect(self._on_canvas_clicked)
        self.canvas.cursor_moved_mm.connect(self._on_cursor_moved)
        self.canvas.wire_completed.connect(self._on_wire_completed)
        self.canvas.tool_clicked_mm.connect(self._on_tool_clicked_mm)
        self.canvas.tool_cancelled.connect(lambda: self._activate_tool("select"))
        cw_lay.addWidget(self.canvas, 1)

        splitter.addWidget(center_wrap)
        splitter.setSizes([225, 1020])

        # Right KiCad-style vertical drawing tool strip (literal KiCad SVG icons)
        right_strip = QFrame(central)
        right_strip.setFixedWidth(32)
        right_strip.setStyleSheet(
            "QFrame { background: #EFEFEF; border-left: 1px solid #C8C8C8; }"
            "QToolButton { background: transparent; border: 1px solid transparent; border-radius: 3px; padding: 3px; }"
            "QToolButton:hover { background: #DEDEDE; }"
            "QToolButton:checked { background: #FDE8D7; border-color: #E06C1F; }"
        )
        r_lay = QVBoxLayout(right_strip)
        r_lay.setContentsMargins(2, 6, 2, 6)
        r_lay.setSpacing(3)
        self._tool_group = QButtonGroup(self)
        self._tool_group.setExclusive(True)
        right_tools = [
            ("cursor", "Select / Hover Pins (Esc)", "select", True),
            ("net_highlight_schematic", "Highlight Net", "net_highlight", False),
            ("add_component", "Add Symbol (A)", "place_symbol", False),
            ("add_power", "Add Power Port (P)", "power", False),
            ("add_line", "Draw Wire (W)", "wire", False),
            ("add_bus", "Draw Bus (uses Wire)", "wire", False),
            ("add_glabel", "Add Global Label", "glabel", False),
            ("add_hierar_pin", "Add Label", "label", False),
            ("add_junction", "Add Junction (J)", "junction", False),
            ("noconn", "Add No-Connect Flag (Q)", "noconn", False),
            ("text", "Add Text (T)", "text", False),
            ("delete", "Delete Item (Del)", "delete", False),
        ]
        for icon_name, tip, mode, checked in right_tools:
            rb = QToolButton(right_strip)
            rb.setIcon(_kicon(icon_name))
            rb.setIconSize(QSize(20, 20))
            rb.setToolTip(tip)
            rb.setCheckable(True)
            if checked:
                rb.setChecked(True)
            if mode not in self._tool_buttons:
                self._tool_buttons[mode] = rb
            self._tool_group.addButton(rb)
            rb.clicked.connect(lambda _=False, m=mode: self._activate_tool(m))
            r_lay.addWidget(rb)
        r_lay.addStretch(1)
        outer.addWidget(right_strip)

        # Bottom KiCad Light Status Bar
        sb = QStatusBar(self)
        sb.setStyleSheet("QStatusBar { background: #EFEFEF; border-top: 1px solid #C8C8C8; color: #1E1E1E; font-size: 11px; }")
        self._coord_lbl = QLabel("X 0.00   Y 0.00   |   grid 1.27 mm   |   mm", sb)
        self._coord_lbl.setStyleSheet("color: #1E1E1E; font-size: 11px; background: transparent;")
        sb.addWidget(self._coord_lbl)
        self.setStatusBar(sb)

        # Floating 3-row suggestion card (child of canvas, NOT viewport, so ScrollHandDrag never steals clicks)
        self.card = SuggestionCard(self.canvas)
        self.card.row_hovered.connect(self._on_card_row_hovered)
        self.card.row_unhovered.connect(self.canvas.clear_ghost)
        self.card.row_clicked.connect(self._on_card_row_clicked)
        self.card.card_entered.connect(self._leave_timer.stop)
        self.card.card_left.connect(self._on_pin_left)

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
        QShortcut(QKeySequence("Escape"), self, lambda: (self.dismiss_card(), self._activate_tool("select")))
        QShortcut(QKeySequence("I"), self, self.card.toggle_evidence)
        QShortcut(QKeySequence("W"), self, lambda: self._activate_tool("wire"))
        QShortcut(QKeySequence("A"), self, lambda: self._activate_tool("place_symbol"))
        QShortcut(QKeySequence("P"), self, lambda: self._activate_tool("power"))
        QShortcut(QKeySequence("J"), self, lambda: self._activate_tool("junction"))
        QShortcut(QKeySequence("Q"), self, lambda: self._activate_tool("noconn"))
        QShortcut(QKeySequence("T"), self, lambda: self._activate_tool("text"))
        QShortcut(QKeySequence("Delete"), self, lambda: self._activate_tool("delete"))
        QShortcut(QKeySequence("Ctrl+O"), self, self._open_file_dialog)
        QShortcut(QKeySequence("Ctrl+F"), self, self._find_pin_dialog)
        QShortcut(QKeySequence("Ctrl+C"), self, self._copy_active_suggestion)
        QShortcut(QKeySequence("Ctrl+Z"), self, self._undo_last)
        for idx in (1, 2, 3):
            QShortcut(QKeySequence(str(idx)), self, lambda i=idx - 1: self._apply_index(i))

    def _find_pin_dialog(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        if not self.chips_info:
            self.show_toast("No anchor chips in schematic")
            return
        query, ok = QInputDialog.getText(self, "Find Chip / Pin", "Enter pin or chip (e.g. EN, GPIO25, U5.EN):")
        if not ok or not query.strip():
            return
        q = query.strip().upper()
        for cref, cinfo in self.chips_info.items():
            for pin in cinfo.get("pins", []):
                full = f"{cref}.{pin['pin_key']}".upper()
                if q == full or q in pin["pin_key"].upper() or q == cref.upper():
                    self.canvas.centerOn(pin["x"], pin["y"])
                    vp_pt = self.canvas.mapFromScene(pin["x"], pin["y"])
                    g_pt = self.canvas.viewport().mapToGlobal(vp_pt)
                    self._pinned_pin = (cref, pin)
                    self._show_card_for_pin(cref, pin, g_pt)
                    return
        self.show_toast(f"No pin matching '{query}'")

    def _copy_active_suggestion(self) -> None:
        item = self.card.item_at(0)
        if not item:
            self.show_toast("Hover a pin first to copy its suggestion")
            return
        QApplication.clipboard().setText(item["label"]["raw"])
        self.show_toast(f"Copied '{item['label']['raw']}' to clipboard")

    def _launch_pcbnew(self) -> None:
        import subprocess
        if not self.current_path:
            return
        pcb = self.current_path.with_suffix(".kicad_pcb")
        if pcb.exists():
            subprocess.Popen(["pcbnew", str(pcb)], start_new_session=True)
            self.show_toast(f"Opened {pcb.name} in PCB Editor")
        else:
            self.show_toast(f"No matching {pcb.name} found")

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

    def _new_schematic_dialog(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Create New KiCad Schematic", str(self.root_dir / "untitled.kicad_sch"),
            "KiCad Schematic (*.kicad_sch)",
        )
        if path:
            p = Path(path)
            if p.suffix != ".kicad_sch":
                p = p.with_suffix(".kicad_sch")
            create_blank_schematic(p)
            self.load_file(p)
            self.show_toast(f"Created {p.name}")

    def _activate_tool(self, mode: str) -> None:
        if mode == "place_symbol":
            dlg = SymbolPickerDialog(self)
            if dlg.exec() == QDialog.Accepted and dlg.selected is not None:
                self._pending_symbol = dlg.selected
                lib, sym, _ = dlg.selected
                self.show_toast(f"Click canvas to place {lib}:{sym} (Esc/right-click to cancel)")
            else:
                mode = "select"
        elif mode == "power":
            rails = ["GND", "+3V3", "+5V", "VCC", "+3.3V", "VBUS"]
            rail, ok = QInputDialog.getItem(self, "Add Power Port", "Power rail:", rails, 0, True)
            if ok and rail.strip():
                self._pending_power_rail = rail.strip()
                self.show_toast(f"Click canvas to place {self._pending_power_rail} (Esc to cancel)")
            else:
                mode = "select"
        elif mode == "wire":
            self.show_toast("Wire tool: click start & end points (Esc/right-click to finish)")
        elif mode == "delete":
            self.show_toast("Delete tool: click near a wire, label, or symbol to remove")
        elif mode == "net_highlight":
            self.show_toast("Highlight Net: click a pin to highlight its net")

        btn = self._tool_buttons.get(mode)
        if btn and not btn.isChecked():
            btn.setChecked(True)
        self.canvas.set_tool_mode(mode)

    def _apply_editor_result(self, res) -> None:
        if not res.applied:
            self.show_toast(res.message)
            return
        if res.backup_path and self.current_path:
            self._undo_stack.append((self.current_path, res.backup_path))
        if self.current_path:
            invalidate_svg_cache_for_path(self.current_path)
            self.load_file(self.current_path, preserve_view=True)
        self.show_toast(f"{res.message} · Ctrl+Z to undo")

    def _on_wire_completed(self, x1: float, y1: float, x2: float, y2: float) -> None:
        if not self.current_path:
            self.show_toast("Open or create a schematic first")
            return
        try:
            res = add_wire(self.current_path, x1, y1, x2, y2, orthogonal=True)
            self._apply_editor_result(res)
        except Exception as e:
            self.show_toast(f"Wire failed: {e}")

    def _on_tool_clicked_mm(self, x_mm: float, y_mm: float) -> None:
        if not self.current_path:
            self.show_toast("Open or create a schematic first")
            return
        mode = self.canvas._tool_mode
        try:
            if mode == "place_symbol" and self._pending_symbol is not None:
                lib, sym, spath = self._pending_symbol
                self._apply_editor_result(place_symbol(self.current_path, x_mm, y_mm, lib, sym, spath))
            elif mode == "power":
                self._apply_editor_result(add_power_port(self.current_path, x_mm, y_mm, self._pending_power_rail))
            elif mode in ("glabel", "label"):
                txt, ok = QInputDialog.getText(self, "Add Net Label", "Label name:")
                if ok and txt.strip():
                    self._apply_editor_result(add_label(self.current_path, x_mm, y_mm, txt, global_label=(mode == "glabel")))
            elif mode == "junction":
                self._apply_editor_result(add_junction(self.current_path, x_mm, y_mm))
            elif mode == "noconn":
                self._apply_editor_result(add_no_connect(self.current_path, x_mm, y_mm))
            elif mode == "text":
                txt, ok = QInputDialog.getText(self, "Add Text", "Text:")
                if ok and txt.strip():
                    self._apply_editor_result(add_text(self.current_path, x_mm, y_mm, txt))
            elif mode == "delete":
                self._apply_editor_result(delete_item_near(self.current_path, x_mm, y_mm))
            elif mode == "net_highlight":
                self._highlight_net_at(x_mm, y_mm)
        except Exception as e:
            self.show_toast(f"Edit failed: {e}")

    def _highlight_net_at(self, x_mm: float, y_mm: float) -> None:
        if not self.current_design:
            return
        best_pin = None
        best_d = 6.0
        for p in self.current_design.pins:
            d = ((p.x - x_mm) ** 2 + (p.y - y_mm) ** 2) ** 0.5
            if d < best_d:
                best_d = d
                best_pin = p
        if best_pin is None or best_pin.pin_id not in self.current_design.pin_net:
            self.canvas.show_net_highlight([])
            self.show_toast("No connected net found at cursor")
            return
        net_id = self.current_design.pin_net[best_pin.pin_id]
        pts = [
            (p.x, p.y)
            for p in self.current_design.pins
            if self.current_design.pin_net.get(p.pin_id) == net_id
        ]
        self.canvas.show_net_highlight(pts)
        self.show_toast(f"Highlighted net ({len(pts)} pins)")

    def _open_file_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open KiCad Schematic", str(self.root_dir), "KiCad Schematic (*.kicad_sch)")
        if path:
            self.load_file(Path(path))

    def load_file(self, path: Path, preserve_view: bool = False, async_load: bool = False) -> None:
        path = Path(path).resolve()
        if not path.exists():
            self.show_toast(f"File not found: {path.name}")
            return

        # Always run off-thread — this keeps the UI responsive and prevents
        # the kicad-cli "not responding" force-stop dialog on slow machines.
        self._title_lbl.setText(f"{path.name} (loading…)")
        # Kill any in-flight loader for a previous file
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

        # Update watcher
        existing = self._watcher.files()
        if existing:
            self._watcher.removePaths(existing)
        self._watcher.addPath(str(path))

        omission_pins = result.get("omission_pins")
        if omission_pins is None:
            omission_pins = self._compute_omission_pins() if self.engine.models_loaded else set()
        self.canvas.load_schematic_view(
            svg_text=svg_styled,
            crop_bbox=crop_bbox,
            chips=list(chips_info.values()),
            omission_pins=omission_pins,
            preserve_view=preserve_view,
        )

        self._title_lbl.setText(f"{path.name}")
        self._populate_hierarchy_tree(path.name)
        if self.engine.models_loaded:
            ts = datetime.now().strftime("%H:%M")
            self._set_status(f"Synced {ts}", "#E5F3E9", "#246A3B")

    def _show_all_omissions_toast(self) -> None:
        if not self.chips_info:
            self.show_toast("No anchor chips detected in schematic")
            return
        om = self._compute_omission_pins()
        if not om:
            self.show_toast("ERC / Omission Check: 0 omissions detected")
        else:
            pins_str = ", ".join(f"{c}.{p}" for c, p in sorted(om)[:6])
            self.show_toast(f"Omission Check: {len(om)} flags ({pins_str})")

    def _on_cursor_moved(self, x_mm: float, y_mm: float) -> None:
        self._coord_lbl.setText(f"X: {x_mm:.2f} mm   Y: {y_mm:.2f} mm   |   Grid: 1.27 mm   |   Units: mm")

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
        self.canvas.centerOn(pin_info["x"], pin_info["y"])
        vp_pt = self.canvas.mapFromScene(pin_info["x"], pin_info["y"])
        g_pt = self.canvas.viewport().mapToGlobal(vp_pt)
        self._pinned_pin = (cref, pin_info)
        self._show_card_for_pin(cref, pin_info, g_pt)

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
        # KiCad atomic saves replace the file; invalidate the SVG cache so we
        # re-render the updated content, then re-add the path to the watcher.
        p = Path(changed_path)
        invalidate_svg_cache_for_path(p)
        # Short delay so KiCad finishes writing before we read the file
        QTimer.singleShot(150, lambda: self.load_file(p, preserve_view=True))

    def _set_suggestions_enabled(self, enabled: bool) -> None:
        self._suggestions_enabled = enabled
        if not enabled:
            self.dismiss_card()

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
        if self.card.isVisible() and self.card.underMouse():
            self._leave_timer.start()
            return
        self.card.hide()
        self.canvas.clear_ghost()

    def _show_card_for_pin(self, chip_ref: str, pin_info: dict[str, Any], global_pos: QPoint) -> None:
        if not self.current_design:
            return
        if not self.engine.models_loaded:
            self.show_toast("Warming up ML models — hover again in a moment")
            return
        self._active_hover = (chip_ref, pin_info)
        payload = self.engine.suggest_for_pin(
            self.current_design, self.chips_info, chip_ref, pin_info["pin_key"]
        )
        tgt = payload["target"]
        self._prop_lbl.setText(
            f"Ref: {tgt['chip_ref']}\nChip: {tgt['chip_key']}\nPin: {tgt['pin']}\n"
            f"Functions: {', '.join(tgt['functions'][:4])}\n"
            f"Pos: ({pin_info['x']:.2f}, {pin_info['y']:.2f}) mm"
        )
        self.card.set_data(payload)

        self.canvas.viewport()
        local_pt = self.canvas.mapFromGlobal(global_pos)
        x = local_pt.x() + 6
        y = local_pt.y() + 6

        if x + self.card.width() > self.canvas.width() - 8:
            x = max(8, local_pt.x() - self.card.width() - 6)
        if y + self.card.height() > self.canvas.height() - 8:
            y = max(8, self.canvas.height() - self.card.height() - 8)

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
