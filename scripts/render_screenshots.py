#!/usr/bin/env python3
"""Render headless screenshots of PinPointerWindow for visual verification (§7.6)."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import sys
from pathlib import Path
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication

from pinpointer.desktop.main_window import PinPointerWindow

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "screens"
OUT.mkdir(parents=True, exist_ok=True)


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    win = PinPointerWindow(root_dir=ROOT)
    # Load models synchronously for deterministic screenshots
    win.engine.load_models()
    win._on_models_loaded()
    win.show()
    app.processEvents()

    # 1. Synthetic demo idle + hover card + ghost preview
    syn = ROOT / "demo" / "sample_esp32_audio.kicad_sch"
    win.load_file(syn)
    app.processEvents()
    win.grab().save(str(OUT / "01-synthetic-idle.png"))

    # Trigger card on U1.EN
    u1_en = next(p for p in win.chips_info["U1"]["pins"] if p["pin_key"] == "EN")
    vp_pt = win.canvas.mapFromScene(u1_en["x"], u1_en["y"])
    g_pt = win.canvas.viewport().mapToGlobal(vp_pt)
    win._show_card_for_pin("U1", u1_en, g_pt)
    app.processEvents()
    win.grab().save(str(OUT / "02-hover-card.png"))

    # Trigger ghost preview for row 0
    item0 = win.card.item_at(0)
    if item0:
        win._on_card_row_hovered(item0)
        app.processEvents()
    win.grab().save(str(OUT / "03-row-ghost.png"))

    # 2. Real unseen ESP32 schematic
    win.dismiss_card()
    real_esp = ROOT / "demo" / "esp32_wroom_32_67c7c4b729df48c2.kicad_sch"
    win.load_file(real_esp)
    app.processEvents()
    win.grab().save(str(OUT / "04-real-esp32.png"))

    # 3. Real unseen RP2040 schematic with hover card
    real_rp = ROOT / "demo" / "rp2040_f091e2f8a097cb5a.kicad_sch"
    win.load_file(real_rp)
    app.processEvents()
    u3_pins = win.chips_info.get("U3", {}).get("pins", [])
    if u3_pins:
        p0 = next((p for p in u3_pins if p["pin_key"] == "RUN"), u3_pins[0])
        vp_pt = win.canvas.mapFromScene(p0["x"], p0["y"])
        g_pt = win.canvas.viewport().mapToGlobal(vp_pt)
        win._show_card_for_pin("U3", p0, g_pt)
        app.processEvents()
    win.grab().save(str(OUT / "05-real-rp2040-hover.png"))
    print("Saved screenshots to", OUT)


if __name__ == "__main__":
    main()
