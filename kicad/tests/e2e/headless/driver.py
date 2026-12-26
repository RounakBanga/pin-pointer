"""Drive the eeschema on display :99: start it on a fresh sheet, map sheet millimetres to pixels, press and hover."""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path.insert(0, str(REPO / "src"))
from pinpointer.parse.kicad_parser import parse_schematic  # noqa: E402

W = Path(os.environ.get("PP_CAPTURE_DIR", Path.home() / "src" / "scratch" / "demo_capture"))
LOG = W / "kicad.log"
DISPLAY = os.environ.get("PP_DISPLAY", ":99")
assert DISPLAY not in (":0", ":0.0"), "the capture scripts never drive the real display"
os.environ["DISPLAY"] = DISPLAY


def x(*args):
    return subprocess.run(["xdotool", *map(str, args)], capture_output=True, text=True).stdout.strip()


def grab(path, wait=1.2):
    time.sleep(wait)
    subprocess.run(["import", "-window", "root", str(path)], check=True)


def window():
    ids = x("search", "--onlyvisible", "--name", "Schematic Editor").split()
    return ids[0] if ids else None


def close():
    w = window()
    if w:
        os.kill(int(x("getwindowpid", w)), 15)
        time.sleep(1.5)


def config():
    """A settings directory of our own: metric off, no hierarchy/properties panels, Pin-Pointer on."""
    cfg = W / "kcfg"
    if not cfg.exists():
        source = Path(os.environ.get("PP_KICAD_CONFIG", Path.home() / "src" / "scratch" / "cfg"))
        if not any(source.glob("*/eeschema.json")):
            raise RuntimeError(f"no KiCad settings in {source}: run the built eeschema once with KICAD_CONFIG_HOME set "
                               "to an empty folder, finish its first-start dialogs, and pass it as PP_KICAD_CONFIG")
        shutil.copytree(source, cfg)
    f = next(cfg.glob("*/eeschema.json"))
    d = json.loads(f.read_text())
    d["aui"].update(show_properties=False, show_schematic_hierarchy=False, pin_pointer_show=True,
                    pin_pointer_panel_docked_width=330)
    d["window"]["perspective"] = ""
    d["window"]["cursor"]["always_show_cursor"] = False
    d["system"]["file_history"] = []
    f.write_text(json.dumps(d, indent=2))


def start(zoom_clicks=4, chip="ESP32", frame=True):
    close()
    (W / "demo").mkdir(parents=True, exist_ok=True)
    config()
    sheet = W / "demo" / "demo.kicad_sch"
    for lock in sheet.parent.glob("~*.lck"):
        lock.unlink()
    subprocess.run(["python3", str(HERE / "make_sheet.py"), str(sheet), chip], check=True)
    (W / "demo" / "demo.kicad_pro").write_text('{"meta":{"filename":"demo.kicad_pro","version":3}}')

    def launch():
        for prl in sheet.parent.glob("*.kicad_prl"):            # KiCad restores the last zoom from it
            prl.unlink()
        subprocess.Popen([str(HERE / "eeschema.sh"), str(sheet)], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(90):
            if window():
                break
            time.sleep(1)
        x("windowmove", window(), 0, 0, "windowsize", window(), 2560, 1440)
        for _ in range(40):
            if x("search", "--onlyvisible", "--name", "demo.*Schematic Editor"):
                break
            time.sleep(1)
        time.sleep(2)

    launch()
    x("key", "ctrl+s")                                          # saved once in this KiCad's format: no upgrade banner
    time.sleep(1.5)
    close()
    launch()
    if not frame:                                               # fit the chip, then step back to leave room around it
        pins = parse_schematic(sheet.read_text(), file_name="demo").pins
        centre = tuple((min(v) + max(v)) / 2 for v in ([p.x for p in pins], [p.y for p in pins]))
        for _ in range(5):                                      # a key sent while the sheet still loads is lost
            x("mousemove", 938, 720)
            x("key", "ctrl+Home")
            time.sleep(1.5)
            px, py = mapping()(*centre)
            if abs(px - 938) < 300 and abs(py - 720) < 300:
                break
            time.sleep(2)
        else:
            raise RuntimeError("the chip never came into view")
        x("mousemove", 938, 720)
        for _ in range(zoom_clicks):
            x("click", 5)
            time.sleep(0.4)
        time.sleep(1)
        return
    x("mousemove", 938, 720)
    for _ in range(zoom_clicks):
        x("click", 4)
        time.sleep(0.4)
    time.sleep(1)
    for _ in range(12 if frame else 0):                         # shift+wheel pans; bring EN to row 543 whatever opened
        y = mapping()(132.08, 73.66)[1]
        if abs(y - 543) <= 75:
            break
        x("mousemove", 900, 700)
        x("keydown", "shift", "click", 4 if y < 543 else 5, "keyup", "shift")
        time.sleep(0.8)


def mapping():
    """pixel = a * millimetre + b, read from the editor's own motion trace at two pointer positions."""
    def at(px, py):
        for _ in range(10):                                     # no motion events while a sheet is still loading
            n = len(LOG.read_text())
            x("mousemove", px + 3, py + 3)
            x("mousemove", px, py)
            time.sleep(0.4)
            seen = re.findall(r"motion (-?[\d.]+),(-?[\d.]+)", LOG.read_text()[n:])
            if seen:
                return tuple(map(float, seen[-1]))
            time.sleep(1.5)
        raise RuntimeError("the editor reports no pointer motion")

    a, b = at(300, 300), at(1500, 1100)
    ax, ay = 1200 / (b[0] - a[0]), 800 / (b[1] - a[1])
    return lambda mx, my: (round(ax * mx + 300 - ax * a[0]), round(ay * my + 300 - ay * a[1]))


PARK = (200, 1180)


def park():
    x("mousemove", *PARK)


def reset_panel():
    park()
    x("key", "Escape")
    time.sleep(0.3)
    x("mousemove", 2500, 212, "click", 1)
    time.sleep(0.8)
    x("click", 1)
    time.sleep(0.8)
    park()
    x("key", "Escape")
    time.sleep(1.5)                                             # let the toggle's events drain before hovering


def trace(pattern=r"(?:placed|refused|ghost|suggest) .*"):
    return re.findall(r"\(KICAD_PIN_POINTER\) (" + pattern + ")", LOG.read_text())
