"""Live KiCad sync: view transform, pin hit-testing and canvas registration."""
from __future__ import annotations

import numpy as np

from pinpointer.kicad.live_sync import SheetReference, ViewTransform, nearest_pin, register_canvas

SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="80mm" viewBox="0 0 100 80">'
    '<rect x="10" y="10" width="30" height="20" fill="none" stroke="black" stroke-width="0.6"/>'
    '<rect x="55" y="40" width="25" height="30" fill="none" stroke="black" stroke-width="0.6"/>'
    '<line x1="40" y1="20" x2="55" y2="55" stroke="black" stroke-width="0.6"/>'
    '<circle cx="25" cy="60" r="6" fill="none" stroke="black" stroke-width="0.6"/>'
    "</svg>"
)


def test_view_transform_roundtrip():
    t = ViewTransform(scale=12.5, ox=-300.0, oy=-120.0)
    x, y = t.to_mm(*t.to_px(42.5, 17.25))
    assert abs(x - 42.5) < 1e-9 and abs(y - 17.25) < 1e-9


def test_nearest_pin_hit_and_miss():
    chips = [{"chip_ref": "U1", "pins": [{"pin_key": "EN", "x": 10.0, "y": 10.0}, {"pin_key": "IO0", "x": 10.0, "y": 12.54}]}]
    assert nearest_pin(chips, 10.3, 10.2)[1]["pin_key"] == "EN"
    assert nearest_pin(chips, 10.1, 12.3)[1]["pin_key"] == "IO0"
    assert nearest_pin(chips, 30.0, 30.0) is None


def test_register_canvas_recovers_pan_and_zoom():
    ref = SheetReference(SVG)
    true = ViewTransform(scale=9.0, ox=-120.0, oy=-40.0)
    canvas = ref.raster(true.scale, 700, 500, true.ox, true.oy)
    got = register_canvas(canvas, ref)
    assert got is not None
    assert abs(got.scale - true.scale) / true.scale < 0.02
    # a point on the sheet must land within a couple of pixels of the truth
    gx, gy = got.to_px(40.0, 20.0)
    tx, ty = true.to_px(40.0, 20.0)
    assert abs(gx - tx) < 3 and abs(gy - ty) < 3


def test_register_canvas_returns_none_on_blank():
    ref = SheetReference(SVG)
    got = register_canvas(np.full((300, 400), 255, np.uint8), ref)
    assert got is None or got.score < 0.35
