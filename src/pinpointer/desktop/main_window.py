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

from PySide6.QtCore import QFileSystemWatcher, QMimeData, QPoint, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QCursor, QFontDatabase, QGuiApplication, QIcon, QKeySequence, QShortcut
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

from ..kicad.discovery import discover_active_schematic, is_open_in_kicad, launch_in_kicad
from ..kicad.live_sync import kicad_has_unsaved
from ..kicad.writer import (
    apply_suggestion,
    build_kicad_clipboard_snippet,
    list_backups,
    mark_backup_used,
    restore_backup,
    validate_clipboard_payload,
)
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
from .live import LiveSync, RevertThread, paste_into_kicad

logger = logging.getLogger(__name__)


class ModelLoaderThread(QThread):
    loaded = Signal()

    def __init__(self, engine: PinPointerEngine, parent=None):
        super().__init__(parent)
        self.engine = engine

    def run(self):
        self.engine.load_models()
        self.loaded.emit()


class KicadPollThread(QThread):
    """Finds the schematic open in KiCad off the GUI thread (process scans can be slow)."""
    found = Signal(object)

    def __init__(self, roots: list[Path], current: Path | None, parent=None):
        super().__init__(parent)
        self.roots = roots
        self.current = current

    def run(self):
        try:
            p = discover_active_schematic(self.roots)
            if p and p != self.current and is_open_in_kicad(p):
                self.found.emit(p)
        except Exception:
            logger.debug("KiCad poll failed", exc_info=True)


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
            "svg_raw": svg_raw,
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
        compact: bool = True,
        root_dir: Path | None = None,
        live: bool = True,
        apply_mode: str = "paste",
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

        self.resize(360 if compact else 1180, 700)
        self.setWindowTitle("Pin-Pointer — KiCad Companion Layer")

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

        self._watcher = QFileSystemWatcher(self)
        self._watcher.fileChanged.connect(self._on_file_changed)

        # Auto-follow if the user opens a new schematic in real KiCad
        self._kicad_poll_timer = QTimer(self)
        self._kicad_poll_timer.setInterval(2500)
        self._kicad_poll_timer.timeout.connect(self._poll_active_kicad)
        self._kicad_poll_timer.start()

        self._leave_timer = QTimer(self)
        self._leave_timer.setSingleShot(True)
        self._leave_timer.setInterval(450)
        self._leave_timer.timeout.connect(self._maybe_hide_card)

        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.setInterval(4000)

        self._live_mode = live
        self._apply_mode = apply_mode  # "paste": attach to KiCad's cursor (no prompt); "file": write + Revert
        self._build_ui()
        self._setup_shortcuts()
        self._live = LiveSync(self)
        self._live.hovered.connect(self._on_live_hover)
        self._live.left.connect(self._on_pin_left)
        self._live.state_changed.connect(self._on_live_state)
        self._seen_kicad = False
        self._gone_timer = QTimer(self)
        self._gone_timer.setSingleShot(True)
        self._gone_timer.setInterval(10000)
        self._gone_timer.timeout.connect(self._quit_if_kicad_gone)
        if live:
            self._enable_live_card()
            self._live.start()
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

    def _set_title(self, text: str) -> None:
        self._title_lbl.setToolTip(text)
        self._title_lbl.setText(self._title_lbl.fontMetrics().elidedText(text, Qt.ElideMiddle, 140))

    def _load_bundled_fonts(self) -> None:
        fonts_dir = Path(__file__).parent / "assets" / "fonts"
        if fonts_dir.exists():
            for ttf in fonts_dir.glob("*.ttf"):
                QFontDatabase.addApplicationFont(str(ttf))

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

        # Slim Pin-Pointer Overlay Toolbar
        tb = QToolBar("Pin-Pointer Overlay", self)
        tb.setMovable(False)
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

        tb2 = QToolBar("Pin-Pointer Actions", self)
        tb2.setMovable(False)
        tb2.setStyleSheet(tb.styleSheet())
        self.addToolBarBreak(Qt.TopToolBarArea)
        self.addToolBar(Qt.TopToolBarArea, tb2)
        tb_first, tb = tb, tb2

        btn_open = QPushButton("Open…", tb)
        btn_open.setToolTip("Open schematic (Ctrl+O)")
        btn_open.clicked.connect(self._open_file_dialog)
        tb.addWidget(btn_open)

        btn_kicad = QPushButton("In KiCad", tb)
        btn_kicad.setToolTip("Launch / focus active schematic in KiCad Eeschema")
        btn_kicad.clicked.connect(self._open_in_kicad)
        tb.addWidget(btn_kicad)

        self._btn_compact = QPushButton("Rail", tb)
        self._btn_compact.setCheckable(True)
        self._btn_compact.setChecked(self._compact_mode)
        self._btn_compact.setToolTip("Toggle between 360px overlay rail and full schematic hotspot canvas")
        self._btn_compact.toggled.connect(self.set_compact_mode)
        tb.addWidget(self._btn_compact)

        self._btn_ontop = QPushButton("Top", tb)
        self._btn_ontop.setCheckable(True)
        self._btn_ontop.setChecked(self._always_on_top)
        self._btn_ontop.setToolTip("Keep Pin-Pointer floating above KiCad")
        self._btn_ontop.toggled.connect(self.set_always_on_top)
        tb.addWidget(self._btn_ontop)

        btn_copy = QPushButton("Copy", tb)
        btn_copy.setToolTip("Copy top suggestion as KiCad S-expression (Ctrl+C -> Ctrl+V in KiCad)")
        btn_copy.clicked.connect(self._copy_active_suggestion)
        tb.addWidget(btn_copy)

        btn_undo = QPushButton("Undo", tb)
        btn_undo.setToolTip("Undo last write-back (Ctrl+Z)")
        btn_undo.clicked.connect(self._undo_last)
        tb.addWidget(btn_undo)
        tb = tb_first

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
        self._splitter.addWidget(self.canvas)
        self._splitter.setSizes([290, 890])

        # Bottom Status Bar
        sb = QStatusBar(self)
        sb.setStyleSheet("QStatusBar { background: #EFE8D6; border-top: 1px solid #CFC6B2; color: #5C5447; font-size: 11px; }")
        self._coord_lbl = QLabel("X: 0.00 mm   Y: 0.00 mm   |   KiCad Layer Ready", sb)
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

    def _enable_live_card(self) -> None:
        """The suggestion card becomes a small popup that floats next to the hovered pin in KiCad."""
        self.card.hide()
        self.card.setParent(None)
        self.card.setWindowFlags(
            Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
        )

    def _quit_if_kicad_gone(self) -> None:
        """Headless mode has no window to close: exit when KiCad has been closed for a while."""
        if not self.isVisible() and self._live.state == "searching":
            QApplication.quit()

    def _on_live_state(self, state: str) -> None:
        if state == "searching" and self._seen_kicad:
            self._gone_timer.start()
        elif state != "searching":
            self._seen_kicad = True
            self._gone_timer.stop()
        text, bg, fg = {
            "live": ("Live hover", "#E5F3E9", "#246A3B"),
            "calibrating": ("Aligning…", "#FDF1DC", "#A65E00"),
            "lost": ("View lost", "#FBE4E4", "#841F27"),
            "searching": ("Waiting for KiCad", "#FDF1DC", "#A65E00"),
        }.get(state, (state, "#FDF1DC", "#A65E00"))
        self._set_status(text, bg, fg)
        if state == "live":
            self.show_toast("Hover a chip pin in KiCad to see suggestions")

    @staticmethod
    def _set_kicad_clipboard(payload: str) -> bool:
        """Publish *payload* the way KiCad's own Copy does (application/kicad + plain text).

        Refuses anything KiCad's Paste would not parse: KiCad pastes unparseable text as a giant Text object.
        """
        ok, _why = validate_clipboard_payload(payload)
        if not ok:
            return False
        md = QMimeData()
        md.setData("application/kicad", payload.encode("utf-8"))
        md.setText(payload)
        QApplication.clipboard().setMimeData(md)
        return True

    def _paste_into_kicad(self, target_path: Path, chip_ref: str, pin_info: dict[str, Any], label: str) -> None:
        """Default accept: put the complete part on the clipboard and paste it into KiCad's canvas.

        Nothing is written to the file and KiCad is not reloaded (no Revert prompt); the part attaches
        to the cursor, you click to place it, and KiCad's own Ctrl+Z undoes it.
        """
        res = None
        try:
            res = apply_suggestion(target_path, chip_ref, pin_info["pin_key"], label, mode="clipboard")
        except Exception as e:
            logger.debug("clipboard payload failed: %s", e)
        self.dismiss_card()
        if res is None or not res.clipboard_text or not self._set_kicad_clipboard(res.clipboard_text):
            why = res.message if res is not None else f"'{label.split(':')[0]}' can't be placed automatically"
            self._float_toast(f"{why}. Add it from KiCad's library.")
            return
        win = self._live.window
        if win is not None and paste_into_kicad(win.wid):
            self._float_toast(
                f"{res.message}. Move to the pin and click to place it. Esc cancels, Ctrl+Z undoes."
            )
        else:
            self._float_toast(f"{res.message}. Copied: click the KiCad canvas and press Ctrl+V.")

    def _request_kicad_reload(self, path: Path) -> None:
        """Ask the KiCad window that has *path* open to reload it (it confirms with the user)."""
        t = RevertThread(path, self)
        t.done.connect(lambda ok, p=path: self._on_revert_done(ok, p))
        self._revert_thread = t
        t.start()

    def _on_revert_done(self, result: str, path: Path) -> None:
        msg = getattr(self, "_applied_msg", "Done")
        if result == "ok":
            self._float_toast(f"{msg}. Press Undo to take it back.", undo=True)
        elif result == "prompt":
            self._float_toast(f"{msg}. In KiCad, click Yes on the Revert prompt to load it.", undo=True)
        elif result == "dirty":
            self._float_toast("KiCad has unsaved changes, so it was not reloaded. Save in KiCad, then File → Revert.", undo=True)
        else:
            self._float_toast(f"{msg}. In KiCad use File → Revert to load it.", undo=True)

    def _float_toast(self, msg: str, undo: bool = False) -> None:
        """Toast near the pointer (visible over KiCad), plus the rail toast. ``undo`` adds a button."""
        self.show_toast(msg)
        if not getattr(self, "_live_mode", False):
            return
        flags = Qt.ToolTip | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
        if getattr(self, "_ftoast", None) is None:
            self._ftoast = QLabel()
            self._ftoast.setWindowFlags(flags)
            self._ftoast.setAttribute(Qt.WA_ShowWithoutActivating, True)
            self._ftoast.setWordWrap(True)
            self._ftoast.setMaximumWidth(380)
            self._ftoast.setStyleSheet(
                "background: #221F1B; color: #F7F3E8; border-radius: 6px; padding: 8px 12px; font-size: 12px;"
            )
            self._ftoast_undo = QPushButton("Undo")
            self._ftoast_undo.setWindowFlags(flags)
            self._ftoast_undo.setAttribute(Qt.WA_ShowWithoutActivating, True)
            self._ftoast_undo.setCursor(Qt.PointingHandCursor)
            self._ftoast_undo.setStyleSheet(
                "QPushButton { background: #841F27; color: #FFFDF6; border: none; border-radius: 6px; "
                "padding: 6px 16px; font-size: 12px; font-weight: 600; } QPushButton:hover { background: #A0272F; }"
            )
            self._ftoast_undo.clicked.connect(self._on_toast_undo)
            self._ftoast_timer = QTimer(self)
            self._ftoast_timer.setSingleShot(True)
            self._ftoast_timer.timeout.connect(self._hide_float_toast)
        self._ftoast.setText(msg)
        self._ftoast.adjustSize()
        pos = QCursor.pos()
        self._ftoast.move(pos.x() + 16, pos.y() + 20)
        self._ftoast.show()
        if undo:
            self._ftoast_undo.adjustSize()
            self._ftoast_undo.move(pos.x() + 16, pos.y() + 24 + self._ftoast.height())
            self._ftoast_undo.show()
        else:
            self._ftoast_undo.hide()
        self._ftoast_timer.start(12000 if undo else 4500)

    def _hide_float_toast(self) -> None:
        self._ftoast.hide()
        self._ftoast_undo.hide()

    def _on_toast_undo(self) -> None:
        self._hide_float_toast()
        self._undo_last()

    def _on_live_hover(self, chip_ref: str, pin_info: dict[str, Any], screen_pos: QPoint) -> None:
        self._leave_timer.stop()
        self._last_live_hover = (chip_ref, pin_info, screen_pos)
        if not self._suggestions_enabled:
            return
        self._pinned_pin = None
        self._show_card_for_pin(chip_ref, pin_info, screen_pos)

    def _setup_shortcuts(self) -> None:
        QShortcut(QKeySequence("F"), self, self.canvas.fit_circuit)
        QShortcut(QKeySequence("Escape"), self, self.dismiss_card)
        QShortcut(QKeySequence("I"), self, self.card.toggle_evidence)
        QShortcut(QKeySequence("Ctrl+O"), self, self._open_file_dialog)
        QShortcut(QKeySequence("Ctrl+F"), self, self._find_pin_dialog)
        QShortcut(QKeySequence("Ctrl+C"), self, self._copy_active_suggestion)
        QShortcut(QKeySequence("Ctrl+Z"), self, self._undo_last)
        for idx in (1, 2, 3):
            QShortcut(QKeySequence(str(idx)), self, lambda i=idx - 1: self._apply_index(i))

    def set_compact_mode(self, compact: bool) -> None:
        self._compact_mode = compact
        self.canvas.setVisible(not compact)
        live_card = getattr(self, "_live_mode", False)
        if compact:
            if not live_card:
                self.card.setParent(self)
            self.resize(360, self.height())
        else:
            if not live_card:
                self.card.setParent(self.canvas)
            if self.width() < 700:
                self.resize(1180, self.height())

    def set_always_on_top(self, on_top: bool) -> None:
        self._always_on_top = on_top
        flags = self.windowFlags()
        if on_top:
            flags |= Qt.WindowStaysOnTopHint
        else:
            flags &= ~Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.show()

    def _open_in_kicad(self) -> None:
        if not self.current_path:
            self.show_toast("No schematic loaded")
            return
        if launch_in_kicad(self.current_path):
            self.show_toast(f"Opened {self.current_path.name} in KiCad Eeschema")
        else:
            self.show_toast("Could not launch eeschema")

    def _poll_active_kicad(self) -> None:
        """Auto-follow if the user opens a different schematic in real KiCad."""
        if getattr(self, "_poller", None) and self._poller.isRunning():
            return
        self._poller = KicadPollThread([self.root_dir / "demo", Path.cwd()], self.current_path, self)
        self._poller.found.connect(lambda p: self.load_file(p, async_load=True))
        self._poller.start()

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

    def _copy_active_suggestion(self) -> None:
        item = self.card.item_at(0)
        if not item:
            self.show_toast("Hover or click a pin first to copy its top suggestion")
            return
        raw_lbl = item["label"]["raw"]
        snippet = build_kicad_clipboard_snippet(raw_lbl)
        if self._active_hover and self.current_path:
            try:  # full part (library symbols + part + wires) placed at the hovered pin
                chip_ref, pin_info = self._active_hover
                res = apply_suggestion(self.current_path, chip_ref, pin_info["pin_key"], raw_lbl, mode="clipboard")
                snippet = res.clipboard_text or snippet
            except Exception:
                pass
        if not self._set_kicad_clipboard(snippet):
            self.show_toast(f"Can't build a valid KiCad paste for {raw_lbl}")
            return
        self.show_toast(f"Copied KiCad symbol '{raw_lbl}' — press Ctrl+V in KiCad")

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
            # user was already hovering a pin while the models were still loading: show it now
            last = getattr(self, "_last_live_hover", None)
            if last and getattr(self, "_live", None) is not None and self._live._active is not None:
                self._show_card_for_pin(*last)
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

        self._set_title(f"{path.name} (syncing…)")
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
        if result.get("svg_raw"):
            self._live.set_design(result["svg_raw"], list(chips_info.values()))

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

        linked = is_open_in_kicad(path)
        self._set_title(f"{path.name}" + (" (KiCad)" if linked else ""))
        self._populate_omission_list(omission_pins)
        self._populate_hierarchy_tree(path.name)
        if self.engine.models_loaded:
            ts = datetime.now().strftime("%H:%M")
            self._set_status(f"Synced {ts}", "#E5F3E9", "#246A3B")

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
        self._tree.expandAll()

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
        if self.card.isVisible() and self.card.isWindow():
            # Live mode: the card sits ~18px from the pin. Keep it open while the pointer travels
            # from the pin to the card (a generous zone around it), only hide once clearly away.
            near = self.card.geometry().adjusted(-40, -40, 40, 40)
            if near.contains(QCursor.pos()) or self.card.underMouse():
                self._leave_timer.start()
                return
        elif self.card.underMouse():
            return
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
        if self.card.isWindow():
            self.card.adjustSize()
            scr = QGuiApplication.screenAt(global_pos) or QGuiApplication.primaryScreen()
            geo = scr.availableGeometry()
            w, h = self.card.width(), self.card.height()
            x = global_pos.x() + 18
            if x + w > geo.right() - 4:
                x = global_pos.x() - w - 18
            y = max(geo.top() + 4, min(global_pos.y() - h // 2, geo.bottom() - h - 4))
            self.card.move(x, y)
            self.card.show()
            self.card.raise_()
            return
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
        if self._apply_mode == "paste" and is_open_in_kicad(target_path):
            self._paste_into_kicad(target_path, chip_ref, pin_info, label)
            return
        if is_open_in_kicad(target_path) and kicad_has_unsaved(target_path):
            self.dismiss_card()
            self._float_toast("KiCad has unsaved changes. Save (Ctrl+S) in KiCad, then click again.")
            return
        try:
            res = apply_suggestion(target_path, chip_ref, pin_info["pin_key"], label, mode="file")
            if not res.applied:
                self._float_toast(res.message)
                return
            if res.backup_path:
                self._undo_stack.append((target_path, res.backup_path))
            self.dismiss_card()
            invalidate_svg_cache_for_path(target_path)
            self.load_file(target_path, preserve_view=True)
            if is_open_in_kicad(target_path):
                self._applied_msg = res.message
                self._float_toast(f"{res.message}. Loading it into KiCad…", undo=True)
                self._request_kicad_reload(target_path)
            else:
                self.show_toast(f"{res.message} · Ctrl+Z to undo")
        except Exception as e:
            self.show_toast(f"Apply failed: {e}")

    def closeEvent(self, event) -> None:
        self._kicad_poll_timer.stop()
        self._live.stop()
        for thread in (getattr(self, "_loader", None), getattr(self, "_file_loader", None), getattr(self, "_poller", None)):
            if thread and thread.isRunning():
                thread.quit()
                thread.wait(1500)
        super().closeEvent(event)

    def _undo_last(self) -> None:
        """Undo Pin-Pointer's last write. Falls back to the backups on disk, so it still works
        after a restart (KiCad's own Ctrl+Z can't: File -> Revert clears its history)."""
        target: Path | None = None
        bak: Path | None = None
        while self._undo_stack:
            t, b = self._undo_stack.pop()
            if Path(b).exists():
                target, bak = Path(t), Path(b)
                break
        if target is None and self.current_path is not None:
            baks = list_backups(self.current_path)
            if baks:
                target, bak = self.current_path, baks[0]
        if target is None or bak is None:
            self._float_toast("Nothing to undo")
            return
        if is_open_in_kicad(target) and kicad_has_unsaved(target):
            if (target, bak) not in self._undo_stack:
                self._undo_stack.append((target, bak))  # keep it so Undo still works after saving
            self._float_toast("KiCad has unsaved changes. Save (Ctrl+S) in KiCad, then press Undo again.")
            return
        restore_backup(target, bak)
        mark_backup_used(bak)
        invalidate_svg_cache_for_path(target)
        self.load_file(target, preserve_view=True)
        if is_open_in_kicad(target):
            self._applied_msg = f"Undid the last change to {target.name}"
            self._float_toast(f"{self._applied_msg}. Reloading KiCad…")
            self._request_kicad_reload(target)
        else:
            self._float_toast(f"Undid the last change to {target.name}")


def launch_desktop_app(
    schematic_path: Path | None = None,
    frameless: bool = False,
    always_on_top: bool = False,
    compact: bool = True,
    launch_kicad: bool = True,
    live: bool = True,
    rail: bool | None = None,
    apply_mode: str = "paste",
) -> int:
    import os
    import signal

    if live:
        # Live hover needs XWayland: real KiCad is an X11 client and we position popups absolutely.
        os.environ.setdefault("QT_QPA_PLATFORM", "xcb")

    from ..kicad.discovery import kicad_running

    os.environ.setdefault("QT_ACCESSIBILITY", "0")  # Qt's AT-SPI bridge is unused and can crash with xcb
    os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.wayland.textinput=false")
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    os.environ.setdefault("TQDM_DISABLE", "1")
    root = Path(__file__).resolve().parents[3]
    if schematic_path is None and (root / "demo" / "esp32_wroom_32_67c7c4b729df48c2.kicad_sch").exists():
        schematic_path = root / "demo" / "esp32_wroom_32_67c7c4b729df48c2.kicad_sch"
    if launch_kicad and schematic_path and not kicad_running():
        launch_in_kicad(Path(schematic_path))
    app = QApplication.instance() or QApplication(sys.argv)
    win = PinPointerWindow(
        schematic_path=schematic_path,
        frameless=frameless,
        always_on_top=always_on_top,
        compact=compact,
        live=live,
        apply_mode=apply_mode,
    )
    show_rail = (not live) if rail is None else rail
    if show_rail:
        win.show()
    else:
        # No second window: real KiCad is the UI; Pin-Pointer is only the hover card, badge and toasts.
        app.setQuitOnLastWindowClosed(False)
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        app.aboutToQuit.connect(win.close)  # stops the worker threads cleanly
        print("[pinpointer] running over KiCad: hover a chip pin. Ctrl+C here (or closing KiCad) quits.", flush=True)
    return app.exec()
