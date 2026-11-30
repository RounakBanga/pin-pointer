"""
Pin-Pointer CLI — serve, watch, and suggest commands.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import click
import uvicorn


@click.group()
def main():
    """Pin-Pointer: Pin-level component autocomplete for KiCad."""
    pass


@main.command()
@click.argument("schematic", type=click.Path(exists=True), required=False)
@click.option("--frameless", is_flag=True, help="Borderless window.")
@click.option("--always-on-top/--no-always-on-top", default=False,
              help="Keep Pin-Pointer above KiCad (off by default: it would cover KiCad's dialogs).")
@click.option("--compact/--full", default=True, help="Slim 360px side rail (default) or full hotspot canvas.")
@click.option("--launch-kicad/--no-launch-kicad", default=True, help="Open the schematic in real KiCad if it isn't running.")
@click.option("--live/--no-live", default=True, help="Live hover suggestions over real KiCad's canvas.")
@click.option("--rail/--no-rail", default=None, help="Show the side rail window (off by default in live mode).")
@click.option("--apply-mode", type=click.Choice(["paste", "file"]), default="paste",
              help="paste: attach the part to KiCad's cursor (no prompt, KiCad's own undo). "
                   "file: write the .kicad_sch and have KiCad revert (shows KiCad's Revert prompt).")
def app(schematic: str | None, frameless: bool, always_on_top: bool, compact: bool, launch_kicad: bool, live: bool, rail: bool | None, apply_mode: str):
    """Launch the Pin-Pointer companion overlay layer on top of KiCad."""
    from .desktop.main_window import launch_desktop_app

    sch_path = Path(schematic).resolve() if schematic else None
    raise SystemExit(
        launch_desktop_app(sch_path, frameless=frameless, always_on_top=always_on_top, compact=compact,
                           launch_kicad=launch_kicad, live=live, rail=rail, apply_mode=apply_mode)
    )


@main.command()
@click.argument("schematic", type=click.Path(exists=True), required=False)
@click.option("--host", default="127.0.0.1", help="Host to bind.")
@click.option("--port", default=8000, type=int, help="Port to bind.")
@click.option("--watch/--no-watch", default=True, help="Watch schematic file for saves.")
def serve(schematic: str | None, host: str, port: int, watch: bool):
    """Start the Pin-Pointer API server (auto-discovers active KiCad schematic if omitted)."""
    from .kicad.discovery import discover_active_schematic
    from .service.app import create_app

    app = create_app()
    state = app.state.pinpointer

    sch_path = Path(schematic).resolve() if schematic else discover_active_schematic([Path.cwd(), Path.cwd() / "demo"])
    if sch_path and sch_path.exists():
        content = sch_path.read_text(encoding="utf-8", errors="replace")
        did = state.register_design(content, file_name=sch_path.name, source_path=str(sch_path))
        click.echo(f"Loaded {sch_path.name} (design_id={did})")

        if watch:
            _start_watcher(sch_path, app)

    click.echo(f"Pin-Pointer service running at http://{host}:{port}")
    uvicorn.run(app, host=host, port=port, log_level="info")


@main.command("install-kicad")
def install_kicad():
    """Install the Pin-Pointer KiCad 10 scripting bridge into KiCad's plugin folders."""
    from .kicad.scripting_console_plugin import install_kicad_plugin

    paths = install_kicad_plugin()
    for p in paths:
        click.echo(f"Installed: {p}")
    click.echo("Usage from KiCad / Python: import pinpointer_kicad; pinpointer_kicad.suggest('U1', 'EN')")


def _start_watcher(sch_path: Path, app):
    """Watch a schematic file for changes and broadcast SSE updates."""
    from watchdog.events import FileSystemEventHandler
    from watchdog.observers import Observer

    state = app.state.pinpointer

    class _Handler(FileSystemEventHandler):
        def __init__(self):
            self._last_mtime = 0.0

        def on_modified(self, event):
            if Path(event.src_path).resolve() != sch_path:
                return
            now = time.time()
            if now - self._last_mtime < 0.5:
                return
            self._last_mtime = now
            try:
                content = sch_path.read_text(encoding="utf-8", errors="replace")
                did = state.register_design(content, file_name=sch_path.name, source_path=str(sch_path))
                for q in list(state.event_queues):
                    q.put_nowait({"event": "design_updated", "data": json.dumps({"design_id": did, "file_name": sch_path.name})})
                click.echo(f"[watch] Reloaded {sch_path.name}")
            except Exception as e:
                click.echo(f"[watch] Error reloading: {e}", err=True)

    observer = Observer()
    observer.schedule(_Handler(), str(sch_path.parent), recursive=False)
    observer.daemon = True
    observer.start()


@main.command()
@click.argument("schematic", type=click.Path(exists=True))
@click.option("--ref", required=True, help="Chip reference designator, e.g. U1.")
@click.option("--pin", required=True, help="Pin name or number, e.g. GPIO25.")
@click.option("--json-out", is_flag=True, help="Output raw JSON.")
def suggest(schematic: str, ref: str, pin: str, json_out: bool):
    """Get top-3 component suggestions for a chip pin in a schematic."""
    from fastapi.testclient import TestClient

    from .service.app import create_app

    app = create_app()
    client = TestClient(app)
    sch_path = Path(schematic).resolve()
    res = client.post("/designs/load-path", json={"path": str(sch_path)})
    res.raise_for_status()
    did = res.json()["design_id"]

    s_res = client.post("/suggest", json={"design_id": did, "chip_ref": ref, "pin": pin})
    s_res.raise_for_status()
    data = s_res.json()

    if json_out:
        click.echo(json.dumps(data, indent=2))
        return

    tgt = data["target"]
    click.echo(f"\n{data['design']['file']} · {tgt['chip_ref']} ({tgt['chip_key']}) · {tgt['pin']} {tgt['functions']}")
    click.echo("-" * 60)
    if data["abstain"]:
        click.echo(f"Abstain: {data['reason']}")
    else:
        for item in data["top3"]:
            lbl = item["label"]["raw"]
            seen = item["seen_in"]
            pct = round(seen["fraction"] * 100)
            click.echo(f"  #{item['rank']}  {lbl}  —  seen in {pct}% (n={seen['n']}/{seen['denominator']}, {seen['backoff_level']})")
            for r in item["reasons"]:
                click.echo(f"       [{r['type']}] {r['text']}")
    if data["flags"]:
        click.echo("\nOmission Flags:")
        for fl in data["flags"]:
            click.echo(f"  ! [{fl['severity']}] {fl['pin']}: {fl['description']}")
    click.echo(f"\n({data['meta']['latency_ms']} ms)")


@main.command()
@click.argument("schematic", type=click.Path(exists=True))
@click.option("--json-out", is_flag=True, help="Output raw JSON.")
def lint(schematic: str, json_out: bool):
    """Run whole-schematic omission & datasheet lint on a .kicad_sch file."""
    from .omission.detector import detect_omissions
    from .parse import parse_schematic
    from .service.engine import PinPointerEngine, collect_chip_pin_attachments

    sch_path = Path(schematic).resolve()
    engine = PinPointerEngine()
    engine.load_models()
    design = parse_schematic(sch_path.read_text(encoding="utf-8", errors="replace"), file_name=sch_path.name)
    chips = collect_chip_pin_attachments(design, engine.anchors)

    all_flags = []
    for c in chips.values():
        flags = detect_omissions(
            chip_key=c["chip_key"],
            chip_ref=c["chip_ref"],
            pin_attachments=c["attachments_by_pin"],
            rules_engine=engine.rules,
            stage1_model=engine.stage1,
        )
        all_flags.extend(flags)

    if json_out:
        click.echo(json.dumps({"file": sch_path.name, "flags": all_flags}, indent=2))
        return

    click.echo(f"\n{sch_path.name} — {len(chips)} anchor chip(s), {len(all_flags)} omission flag(s)")
    click.echo("-" * 60)
    for fl in all_flags:
        prev = f" ({round(fl['prevalence']*100)}%)" if fl.get("prevalence") else ""
        click.echo(f"  [{fl['severity'].upper()}] {fl['chip_ref']}.{fl['pin']}: {fl['description']}{prev}")


if __name__ == "__main__":
    main()
