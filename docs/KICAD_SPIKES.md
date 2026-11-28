# KiCad 10 Integration Spikes (E1–E6)

> **Environment:** Linux (`XDG_SESSION_TYPE=wayland`), KiCad `10.0.8` (`kicad-cli 10.0.8`), Python `3.14.4`.

| ID | Question | Finding | Verdict |
|---|---|---|---|
| **E1** | Which schematic is open in KiCad? | Lock files (`~<name>.kicad_sch.lck`) appear next to open schematics; `psutil` inspects `kicad`/`eeschema` process command lines & open file descriptors (`/proc/<pid>/fd` or `psutil.Process.open_files()`); `~/.config/kicad/10.0/kicad_common.json` tracks MRU projects; fallback = most recently modified `.kicad_sch`. | **Go** — implement `discover_active_schematic()` in `src/pinpointer/kicad/discovery.py` using lock-file → `psutil` open files/cmdline → MRU/mtime fallback. |
| **E2** | Live selection from KiCad? | `ss -ltnp` shows no cross-probe TCP socket open by default; KiCad 10 IPC API does not expose schematic selection events. | **No-go** — document clearly; user hovers/clicks pins in Pin-Pointer companion window. |
| **E3** | Clipboard bridge | `wl-copy` / `wl-paste` (Wayland) and `QApplication.clipboard()` are available. KiCad copies/pastes `(kicad_sch ...)` S-expression fragments, though KiCad's internal clipboard format can vary by paste target. | **Go (secondary)** — support copying a `(kicad_sch ...)` fragment via `Ctrl+C` / button if desired, while **file write-back** is primary. |
| **E4** | Does KiCad notice file changes? | KiCad 10 holds schematics in memory and does **not** auto-reload disk edits until **File → Revert** (or reopening). | **Go (with clear UX)** — `file` write-back mode creates a `.pinpointer.bak.<timestamp>` backup, writes atomically, and notifies the user in the toast if the file is open in KiCad (`File → Revert` to reload in KiCad). |
| **E5** | Launch from inside KiCad? | No schematic action-plugin hook in KiCad 10. Desktop launcher (`pinpointer.desktop`) + `pinpointer app` CLI command is reliable on Wayland. | **Go (launcher)** — provide `pinpointer app` CLI + optional `.desktop` file. |
| **E6** | `kipy` for schematics | KiCad 10 IPC API (`kicad-python` / `kipy`) supports PCB editor only; schematic editor IPC commands are scheduled for KiCad 11. `kicad_common.json` has `api.enable_server`. | **No-go for schematics** — do not depend on `kipy` for schematic read/write; use our verified `.kicad_sch` parser + `kicad-cli 10.0.8` + `kicad/writer.py`. |

## Chosen Apply Mode
- **Primary mode: `file`** (safe atomic write-back with timestamped backups, collision check, `kicad-cli` verification, and `Ctrl+Z` undo).
- **SVG Export command (verified on KiCad 10.0.8):**
  ```bash
  kicad-cli sch export svg --exclude-drawing-sheet --no-background-color -o <out_dir> <file.kicad_sch>
  ```
