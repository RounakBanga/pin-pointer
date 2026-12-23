#!/usr/bin/env python3
"""P6 gate: hover a chip pin in the built Eeschema, press 1/2/3 to place a suggestion, save, and compare the result
with the Python writer (apply_suggestion) run on a copy of the same sheet.

  place_probe.py SHEET CHIP_REF PIN_NUMBER RANK(1-3) [undo] [shot]

Works on COPIES in WORKDIR; never touches the original sheet.  Prints one JSON line with the verdict.
With `undo`: after placing, press Ctrl+Z, save, and check the sheet is connectivity-identical to the original.
With `shot`: save screenshots (ghost, after placing) next to the copies.
"""
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hover_matrix  # noqa: E402
import hover_sweep as hs  # noqa: E402
import mutter_input as mi  # noqa: E402

from pinpointer.kicad.writer import apply_suggestion  # noqa: E402
from pinpointer.parse.kicad_parser import parse_schematic  # noqa: E402

LAUNCHER = "/home/rounak-banga/src/run_pp_eeschema.sh"
WORKDIR = Path("/home/rounak-banga/src/scratch/p6")
LOG = WORKDIR / "run.log"
QUERY = re.compile(r"query (\S+) (\S+) board=(\d+) flags=(\S*) top=(.*?) byPin=")
QUERY_FULL = re.compile(r"query (\S+) (\S+) board=(\d+) flags=(\S*) top=(.*?) byPin=(.*)$", re.M)


def by_pin(text):
    out = {}
    for item in text.split(";"):
        if "=" in item:
            pin, labels = item.split("=", 1)
            out[pin] = sorted(x for x in labels.split("|") if x)
    return out


def client_window():
    out = subprocess.run("xwininfo -root -tree", shell=True, capture_output=True, text=True).stdout
    for line in out.splitlines():
        if "org.kicad.eeschema" in line and "Schematic" in line:
            return line.split()[0]
    return None


def screenshot(path):
    wid = client_window()
    if not wid:
        return
    from PIL import Image
    d = subprocess.run(["xwd", "-id", wid, "-silent"], capture_output=True).stdout
    h = struct.unpack(">25I", d[:100])
    hs_, w, hh, bpl, ncol = h[0], h[4], h[5], h[12], h[19]
    off = hs_ + ncol * 12
    Image.frombuffer("RGBA", (w, hh), d[off:off + bpl * hh], "raw", "BGRA", bpl, 1).convert("RGB").save(path)


def signature(sheet_text, name, hide=frozenset()):
    """Connectivity of a sheet as the Python parser sees it: parts by ref, and for every part pin the other
    members of its net (power rails by net name)."""
    d = parse_schematic(sheet_text, file_name=name)
    part = {p.part_id: p for p in d.parts}
    nets = {n.net_id: n for n in d.nets}
    members = {}
    for pin in d.pins:
        nid = d.pin_net.get(pin.pin_id)
        if nid:
            members.setdefault(nid, []).append((part[pin.part_id].ref, pin.number))
    parts = sorted((p.ref, p.lib_id, p.value) for p in d.parts if not p.is_power)
    conn = {}
    for pin in d.pins:
        p = part[pin.part_id]
        if p.is_power:
            continue
        nid = d.pin_net.get(pin.pin_id)
        if not nid:
            conn[(p.ref, pin.number)] = None
            continue
        net = nets[nid]
        others = sorted(m for m in members[nid] if m != (p.ref, pin.number)
                        and m[0] not in hide and not part_is_power(m[0], d))
        conn[(p.ref, pin.number)] = (net.name if net.is_power_rail else None, others)
    return parts, conn


def part_is_power(ref, d):
    return any(p.ref == ref and p.is_power for p in d.parts)


_BASE_CACHE = {}


def kicad_roundtrip(path):
    """Open PATH in the built Eeschema and save it again, so a file is read in the form KiCad itself writes."""
    path = Path(path)
    before = path.stat().st_mtime_ns
    subprocess.run(["pkill", "-x", "eeschema"])
    time.sleep(2)
    proc = subprocess.Popen([LAUNCHER, str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    s = None
    try:
        time.sleep(15)
        hover_matrix.activate()
        s = mi._Input()
        mi.key(s, "Control_L+s")
        time.sleep(2.5)
    finally:
        if s:
            s.stop()
        proc.terminate()
        time.sleep(1)
    if path.stat().st_mtime_ns == before:
        raise RuntimeError("Eeschema did not rewrite " + path.name)
    return path.read_text()


def erc_counts(path):
    """ERC violation counts by type, from kicad-cli."""
    out = Path(path).with_suffix(".erc.json")
    subprocess.run(["kicad-cli", "sch", "erc", "--format", "json", "--severity-all", "-o", str(out), str(path)],
                   capture_output=True, text=True, timeout=120)
    data = json.loads(out.read_text())
    counts = {}
    for sh in data.get("sheets", []):
        for v in sh.get("violations", []):
            counts[v.get("type", "?")] = counts.get(v.get("type", "?"), 0) + 1
    return counts


def erc_delta(before, after):
    """Violation types that got worse after the placement (type -> increase); empty means ERC-neutral."""
    b, a = erc_counts(before), erc_counts(after)
    return {k: a[k] - b.get(k, 0) for k in a if a[k] > b.get(k, 0)}


def run(sheet, chip_ref, pin_number, rank, undo=False, shot=False):
    WORKDIR.mkdir(parents=True, exist_ok=True)
    live_dir, ref_dir = WORKDIR / "live", WORKDIR / "ref"
    for d in (live_dir, ref_dir):
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir()
        shutil.copy(sheet, d / Path(sheet).name)
        for sub in set(re.findall(r'"Sheet ?file" "([^"]+)"', Path(sheet).read_text())):   # only its own sub-sheets
            if (Path(sheet).parent / sub).exists():
                shutil.copy(Path(sheet).parent / sub, d / sub)
    live = live_dir / Path(sheet).name
    ref_copy = ref_dir / Path(sheet).name
    original = live.read_text()
    if str(sheet) not in _BASE_CACHE:
        base_dir = WORKDIR / "base"
        shutil.rmtree(base_dir, ignore_errors=True)
        base_dir.mkdir()
        for sub in set(re.findall(r'"Sheet ?file" "([^"]+)"', original)):
            if (Path(sheet).parent / sub).exists():
                shutil.copy(Path(sheet).parent / sub, base_dir / sub)
        shutil.copy(sheet, base_dir / Path(sheet).name)
        _BASE_CACHE[str(sheet)] = kicad_roundtrip(base_dir / Path(sheet).name)
    baseline = _BASE_CACHE[str(sheet)]

    design = parse_schematic(original, file_name=live.name)
    part_ids = {p.part_id for p in design.parts if p.ref == chip_ref}
    pin = next(p for p in design.pins if p.part_id in part_ids and p.number == pin_number)

    subprocess.run(["pkill", "-x", "eeschema"])
    time.sleep(2)
    proc = subprocess.Popen([LAUNCHER, str(live)], env=dict(os.environ, KICAD_ENABLE_WXTRACE="1"),
                            stdout=open(LOG, "w"), stderr=subprocess.STDOUT)
    result = {"sheet": Path(sheet).name, "chip": chip_ref, "pin": pin_number, "rank": rank}
    s = None
    try:
        time.sleep(15)
        hover_matrix.activate()
        s = mi._Input()
        mi.move(s, *hover_matrix.CENTRE)
        mi.key(s, "Control_L+Home")
        time.sleep(1.5)
        mapping = None
        for _attempt in range(3):          # the mapping reads `motion` traces; a slow start can miss them
            mapping = hs.exact_mapping(s, str(LOG), hover_matrix.CANVAS, out=lambda *a: None)
            if mapping:
                break
            time.sleep(2)
        if not mapping:
            result["error"] = "no screen-to-sheet mapping"
            return result
        ax, bx, ay, by = mapping
        x, y = round(ax * pin.x + bx), round(ay * pin.y + by)
        hs.hover(s, str(LOG), x, y, wait=0.5, park=(hover_matrix.CANVAS[0] + 1, hover_matrix.CANVAS[1] + 1))
        time.sleep(0.5)
        text = LOG.read_text(errors="replace")
        q = [m for m in QUERY.finditer(text) if m.group(1) == chip_ref]
        if not q:
            result["error"] = "no query for the pin"
            return result
        labels = q[-1].group(5).split()
        result["labels"] = labels
        hov = [m for m in re.finditer(r"hover (\S+) (\S+) at", text) if m.group(1) == chip_ref]
        result["hovered_pin"] = hov[-1].group(2) if hov else None
        ghost = re.findall(r"ghost (\d): (.*)", text)
        result["ghost"] = ghost[-1][1] if ghost else None
        if shot:
            screenshot(WORKDIR / "1_ghost.png")
        before_len = len(LOG.read_text(errors="replace"))
        hover_matrix.activate()
        mi.key(s, str(rank))
        time.sleep(1.0)
        text = LOG.read_text(errors="replace")
        # KiCad's own connectivity (the engine behind the panel), read before and after the placement
        pre = [m for m in QUERY_FULL.finditer(text[:before_len]) if m.group(1) == chip_ref]
        post = [m for m in QUERY_FULL.finditer(text[before_len:]) if m.group(1) == chip_ref]
        if pre and post:
            b, a_ = by_pin(pre[-1].group(6)), by_pin(post[-1].group(6))
            lost = {k: [x for x in v if x not in a_.get(k, [])] for k, v in b.items()}
            lost = {k: v for k, v in lost.items() if v}
            result["kicad_changed_pins"] = {k: [b.get(k, []), a_.get(k, [])] for k in sorted(set(b) | set(a_))
                                            if b.get(k, []) != a_.get(k, [])}
            result["kicad_lost_attachments"] = lost
            result["kicad_pin_gained"] = [x for x in a_.get(pre[-1].group(2), []) if x not in b.get(pre[-1].group(2), [])]
            result["kicad_keeps_connections"] = not lost
        placed = re.findall(r"placed (.*)", text)
        result["placed"] = placed[-1] if placed else None
        refused = re.findall(r"refused (.*)", text)
        result["refused"] = refused[-1] if refused and not placed else None
        if result["refused"]:
            result["blockers"] = sorted(set(re.sub(r"dx=[\d.]+: ", "", b) for b in re.findall(r"no room (.*)", text)))[:4]
        if shot:
            screenshot(WORKDIR / "2_placed.png")
        if undo:
            mi.key(s, "Control_L+z")
            time.sleep(1.0)
            if shot:
                screenshot(WORKDIR / "3_undone.png")
        mi.key(s, "Control_L+s")
        time.sleep(2.0)
    finally:
        if s:
            s.stop()
        proc.terminate()
        time.sleep(1)

    saved = live.read_text()
    keep = WORKDIR.parent / "p6_saved"                 # kept for later analysis (ERC with the matching kicad-cli)
    keep.mkdir(exist_ok=True)
    if not undo and result.get("placed"):
        (keep / f"{Path(sheet).stem}__{chip_ref}_{pin_number}_r{rank}.kicad_sch").write_text(saved)
        base_copy = keep / f"{Path(sheet).stem}__base.kicad_sch"
        if not base_copy.exists():
            base_copy.write_text((WORKDIR / "base" / Path(sheet).name).read_text())
    # ERC runs offline (erc_sweep.py) with a kicad-cli of the same version as the editor: the distribution's 10.x CLI
    # cannot read files saved by KiCad master.
    if undo:
        a, b = signature(baseline, "o"), signature(saved, "s")
        result["undo_restores_original"] = a == b
        return result

    if rank - 1 >= len(labels):
        result["error"] = "rank beyond suggestions"
        return result
    label = labels[rank - 1]
    result["label"] = label
    if result.get("refused"):
        result["native_refused"] = True      # no clean spot: deliberately nothing placed (not a failure)
        return result
    ref = apply_suggestion(ref_copy, chip_ref, result.get("hovered_pin") or pin_number, label, mode="file")
    result["python"] = ref.message
    if not ref.applied:
        result["both_declined"] = result.get("placed") is None
        if not result["both_declined"]:
            result["error"] = "python writer declined but native placed"
        return result
    native = signature(saved, "native")
    python = signature(kicad_roundtrip(ref_copy), "python")
    base = signature(baseline, "orig")
    new_native = sorted(p for p in native[0] if p not in base[0])
    new_python = sorted(p for p in python[0] if p not in base[0])
    result["new_parts_native"] = new_native
    result["new_parts_python"] = new_python

    # The reference implementation picks the next free number from the Reference *text* of every file; KiCad uses
    # the instance data.  When they disagree the numbers differ, so compare parts by (library symbol, value).
    rename = {}
    for pn in new_python:
        for nn in new_native:
            if nn[1:] == pn[1:] and nn[0] not in rename:
                rename[nn[0]] = pn[0]
                break
    result["same_new_parts"] = len(rename) == len(new_native) == len(new_python)
    result["same_refs"] = all(a == b for a, b in rename.items())

    def nets_of_new_parts(conn, refs, rename_map):
        """Per new part, the nets its pins sit on (rail name or the other members), order-insensitive: a switch or
        resistor wired the other way round is the same circuit."""
        out = {}
        for (r, n), v in conn.items():
            r2 = rename_map.get(r, r)
            if r2 not in refs:
                continue
            if v is not None:
                v = (v[0], tuple(sorted((rename_map.get(a, a), b) for a, b in v[1])))
            out.setdefault(r2, []).append(v)
        return {k: sorted(map(repr, v)) for k, v in out.items()}

    keep = set(rename.values())
    native_nets = nets_of_new_parts(native[1], keep, rename)
    python_nets = nets_of_new_parts(python[1], keep, {})
    result["same_connectivity"] = native_nets == python_nets
    result["diff_new"] = [[k, native_nets.get(k), python_nets.get(k)] for k in sorted(keep)
                          if native_nets.get(k) != python_nets.get(k)][:2]
    hide = {p[0] for p in native[0] if p not in base[0]}
    native_h = signature(saved, "native", hide=hide)
    changed = [(k, v, native_h[1].get(k)) for k, v in base[1].items() if native_h[1].get(k) != v]
    result["unchanged_elsewhere"] = not changed
    result["changed_elsewhere"] = [list(map(str, c)) for c in changed[:4]]
    return result


if __name__ == "__main__":
    a = sys.argv[1:]
    print(json.dumps(run(a[0], a[1], a[2], int(a[3]), "undo" in a[4:], "shot" in a[4:]), ensure_ascii=False))
