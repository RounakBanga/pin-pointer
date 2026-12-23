"""Write-back verification tests (§9):
- Backup creation & byte-identical undo
- kicad-cli sch export netlist before/after
- Round-trip on synthetic demo + 10 real schematics
"""
import glob
import shutil
import subprocess
from pathlib import Path

from pinpointer.kicad.writer import apply_suggestion, restore_backup
from pinpointer.normalize.anchors import AnchorRegistry
from pinpointer.parse import parse_schematic
from tests._data import needs_corpus

ROOT = Path(__file__).resolve().parents[2]


def _kicad_netlist_ok(sch_path: Path, tmp_dir: Path) -> bool:
    out = tmp_dir / f"{sch_path.stem}.net"
    res = subprocess.run(
        ["kicad-cli", "sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(out), str(sch_path)],
        capture_output=True,
        text=True,
        timeout=15,
    )
    return res.returncode == 0 and out.exists()


def test_apply_and_undo_synthetic(tmp_path):
    src = ROOT / "demo" / "sample_esp32_audio.kicad_sch"
    work = tmp_path / "sample.kicad_sch"
    shutil.copy2(src, work)
    orig_bytes = work.read_bytes()

    assert _kicad_netlist_ok(work, tmp_path)

    res = apply_suggestion(work, "U1", "EN", "resistor:pullup:4.7k-10k")
    assert res.applied
    assert res.backup_path and Path(res.backup_path).exists()
    assert len(res.new_refs) >= 1
    assert _kicad_netlist_ok(work, tmp_path)

    parsed = parse_schematic(work.read_text(), file_name=work.name)
    assert not parsed.parse_errors
    assert any(p.ref == res.new_refs[0] for p in parsed.parts)

    restore_backup(work, Path(res.backup_path))
    assert work.read_bytes() == orig_bytes


def test_apply_connector_and_lint_cli(tmp_path):
    from click.testing import CliRunner

    from pinpointer.cli import main

    work = tmp_path / "sample.kicad_sch"
    shutil.copy2(ROOT / "demo" / "sample_esp32_audio.kicad_sch", work)
    res = apply_suggestion(work, "U1", "IO25", "connector:header_breakout")
    assert res.applied
    assert _kicad_netlist_ok(work, tmp_path)

    runner = CliRunner()
    out = runner.invoke(main, ["lint", str(work), "--json-out"])
    assert out.exit_code == 0
    assert "flags" in out.output


@needs_corpus(10)
def test_apply_10_real_schematics(tmp_path):
    anchors = AnchorRegistry(ROOT / "configs" / "anchors.yaml")
    candidates = sorted(glob.glob(str(ROOT / "demo" / "*.kicad_sch"))) + sorted(
        glob.glob(str(ROOT / "data" / "raw" / "*.kicad_sch"))
    )[:60]

    tested = 0
    for f in candidates:
        if tested >= 10:
            break
        p = Path(f)
        if "sample_" in p.name:
            continue
        text = p.read_text(errors="replace")
        design = parse_schematic(text, file_name=p.name)
        if design.parse_errors:
            continue

        # Find an anchor chip with at least one pin
        anchor_part = next(
            (pt for pt in design.parts if not pt.is_power and anchors.resolve_chip(pt.lib_id, pt.value, pt.ref)),
            None,
        )
        if not anchor_part:
            continue
        pin = next((pn for pn in design.pins if pn.part_id == anchor_part.part_id), None)
        if not pin:
            continue

        work = tmp_path / f"real_{tested}.kicad_sch"
        work.write_text(text, encoding="utf-8")
        if not _kicad_netlist_ok(work, tmp_path):
            continue

        orig_bytes = work.read_bytes()
        res = apply_suggestion(work, anchor_part.ref, pin.name or pin.number, "capacitor:bypass_to_gnd:100nF-1µF")
        assert res.applied
        assert _kicad_netlist_ok(work, tmp_path), f"kicad-cli failed after write on {p.name}"
        restore_backup(work, Path(res.backup_path))
        assert work.read_bytes() == orig_bytes
        tested += 1

    assert tested >= 10


def test_next_free_ref_reads_instance_references(tmp_path):
    """The reference KiCad 7+ really uses lives in (instances ...); a stale Reference property must not hide it."""
    from pinpointer.kicad.writer import _next_free_ref

    (tmp_path / "a.kicad_sch").write_text(
        '(kicad_sch\n'
        '  (symbol (lib_id "Device:R") (property "Reference" "R?" (at 0 0 0))\n'
        '    (instances (project "p" (path "/x" (reference "R1") (unit 1))))\n'
        '  )\n'
        '  (symbol (lib_id "Device:R") (property "Reference" "R2" (at 0 0 0)))\n'
        ')\n'
    )
    assert _next_free_ref(tmp_path, "R") == "R3"
    assert _next_free_ref(tmp_path, "C") == "C1"
