# Pin-Pointer → KiCad companion app: the agent prompt

**How to use (human steps, 2 minutes)**
1. Save this file in the existing repo as `docs/KICAD_APP_PROMPT.md` (`/home/rounak-banga/pin-pointer`).
2. Save your mockup image as `docs/design/mockup.png` (the agent must compare its screenshots against it).
3. In the CLI, paste this launch line:

```
/goal Execute docs/KICAD_APP_PROMPT.md end to end on the EXISTING pin-pointer repo (do not start a new project). Replace the browser viewer with a native desktop KiCad-companion app: redesigned UI matching docs/design/mockup.png, KiCad file/selection sync, and safe write-back of accepted suggestions into the .kicad_sch. Work in checkpointed phases, keep docs/STATUS.md current, verify with screenshots and tests, and never claim something works without evidence.
```

Everything below this line is the prompt.

---

# PROMPT

## 1. Mission

You are upgrading the **existing** Pin-Pointer application. Do **not** create a new project, repo, or package. Reuse what exists (parser, normaliser, Stage 1/2 models, rules, omission detector, FastAPI service, CLI, tests).

Pin-Pointer suggests the three components most likely to belong on a pin of an anchor chip (ESP32, ATmega328P, STM32F103, RP2040, AMS1117), learned from ~28K real KiCad schematics. The current version is a browser viewer. The user's verdict: **"it does not look right at all", "I don't want a web-based app", "do it in KiCad", "just UPDATE the app, not make a new one", "you can just edit the local KiCad and make the changes right there."**

Deliver an app that feels like part of the user's KiCad workflow:
1. A **native desktop window** (no browser, no address bar, no tabs) that sits beside KiCad, shows the user's open schematic in a clean, zoomed-in, warm engineering-paper style, and shows a floating 3-row suggestion card when the cursor is on a pin.
2. **KiCad sync**: it discovers and follows the schematic open in KiCad, picks up saves, and (where KiCad allows) picks up what the user has selected in KiCad.
3. **Accept a suggestion → it appears in the schematic** (component + wire placed at the pin), safely, with undo.

## 2. Non-negotiable constraints (from the user)

- Update the existing app; do not start over.
- No browser-based UX. The default `pinpointer app` command opens a native window. (`pinpointer serve` may remain as a headless API for tests; mark the old web viewer **deprecated**, do not silently delete it until the native app passes Gate G1.)
- Editing the user's local `.kicad_sch` is **approved**, with the safety rules in §9.
- Aesthetics matter as much as function. The previous attempt failed on looks, so visual verification (§7.6) is mandatory.
- The user does not need a report or deck. Do **not** spend time on documentation beyond: `README.md` quick start, `docs/STATUS.md`, `docs/KICAD_SPIKES.md`, `docs/RESULTS.md` (one short page).

## 3. Ground truth: what exists, and what is NOT yet trustworthy

**Environment (from the earlier session):** Linux, 16 cores, ~14 GB RAM, ~175 GB free, Python 3.14, KiCad installed (the session saw KiCad 10; the user said 8/9 — run `kicad-cli --version` and record it).

**Built earlier (treat as real but unverified until you re-run it):**
- Data pipeline over `bshada/open-schematics`: 27,996 unique `.kicad_sch` ingested, 27,993 parsed; anchor census passed (AMS1117 820, RP2040 613, ESP32-WROOM-32 431, STM32F103 267, ATmega328P 251 groups); 219,357 / 45,831 / 42,905 train/val/test hide events.
- Parser cross-checked against `kicad-cli` on 30 files (95.9% exact multi-pin net match).
- Stage 1 shortlist (val: recall@20 84.8%, top-3 54.5%), Stage 2 LightGBM ranker (val top-1 30.9%; **top-3 not reported; baselines B0/B1 never reported**), rules + omission detector, FastAPI service, CLI, 8 passing tests.
- `demo/sample_esp32_audio.kicad_sch` is a **hand-written synthetic** schematic, not a real design. Label it "synthetic demo" everywhere it is shown.

**Known problems to fix (do not assume they are fixed):**
1. The viewer looks wrong (cluttered, giant A4 frame/title block makes the chip tiny, KiCad's default colours clash, card has too many badges per row).
2. Suggestions for plain GPIO pins (e.g. GPIO25, GPIO34) were dominated by low-value `connector:header_breakout` results.
3. The earlier "Tier 1 hover, aligned 1:1" claim was never visually verified.
4. Stage 2 has not been shown to beat Stage 1 on top-3.

## 4. Platform reality about KiCad (verified by web search on 2026-11-28 — design around it)

- KiCad's developer docs state that KiCad 9 and 10 support IPC API plugins **only in the PCB editor**; schematic-editor plugin support arrives in **KiCad 11**. (https://dev-docs.kicad.org/en/apis-and-binding/ipc-api/for-addon-developers/index.html)
- Third-party notes report that the KiCad 10 branch defines **no schematic IPC commands**, and that a change made to a `.kicad_sch` on disk does **not** reach KiCad's in-memory copy by itself; KiCad re-reads the file only when told to. (https://github.com/lucatib/kicad-mcp)
- `kicad-python` (`kipy`) talks only to a **running** KiCad with the API enabled. The preference's menu wording differs between sources (Scripting vs Plugins) — check the real menu.

**Consequences (binding):**
- There is **no supported way** to draw hover overlays inside KiCad's schematic canvas or to receive mouse-hover events from it. Do not claim otherwise, and do not build features that depend on it.
- "In KiCad" therefore means: a native companion window that follows the real file, optionally follows the user's selection, and writes results back into the real file/clipboard.
- The earlier plan's `kicad_ipc.py` idea ("`get_open_documents()` finds the open schematic") is **unproven for schematics**. Treat it as spike E6 only.

## 5. Target architecture

```
KiCad (user edits .kicad_sch) ──file save / lock files / selection (spikes)──▶ Pin-Pointer app (PySide6)
                                                                                │
        pinpointer.parse → graph ─▶ pinpointer.service.engine (Stage1 + Stage2 + rules + omission)
                                                                                │
        QGraphicsView: recoloured, cropped schematic + pin hotspots + ghost preview + card
                                                                                │
        Apply ▶ kicad_writer (backup → patch → verify → undo)  OR  clipboard fragment  OR  patch file
```

Rules:
- The Qt app imports `pinpointer` **in-process** (no HTTP round-trip). Keep the FastAPI service working for tests and headless use, sharing the same engine functions.
- UI toolkit: **PySide6** (QtWidgets + QtSvg). Check wheel availability for Python 3.14 first. If missing, create a venv with Python 3.12/3.13 (`uv venv --python 3.12` or system packages) and update the Makefile/README accordingly. Do not break the existing install.
- Model loading (LightGBM, `all-MiniLM-L6-v2`) happens in a background thread at startup; the window must appear in < 3 s with a "warming up" pill, and hover must work after warm-up. Cache hint embeddings per design version.
- Check `echo $XDG_SESSION_TYPE`. Frameless / always-on-top / window snapping behave differently on Wayland vs X11; implement what works, degrade gracefully, and note it in `docs/KICAD_SPIKES.md`.
- New command: `pinpointer app [path.kicad_sch] [--watch-project] [--frameless] [--always-on-top]`. With no path it runs the discovery chain (spike E1). Keep `pinpointer suggest` unchanged.
- Package new code under `src/pinpointer/desktop/` (UI), `src/pinpointer/kicad/` (discovery, writer, clipboard, hooks). Tests under `tests/`.

## 6. Experience spec: what "done" feels like

1. The user runs `pinpointer app` (or launches it from KiCad if spike E5 allows). A 16:9 native window opens beside KiCad and shows the **same schematic KiCad has open**, in Pin-Pointer's paper style, framed tightly on the circuit.
2. Moving the cursor over a pin of an anchor chip: the pin shows a small maroon ring and its name; within ~100 ms a **3-row card** appears beside the cursor (flips at screen edges; stays open while the cursor moves onto it; click pins it; Esc/click-away dismisses).
3. Hovering a **row** shows a **ghost preview** on the canvas: the suggested component and its wire stub drawn translucent at the pin, in the correct orientation.
4. Clicking a row (or pressing 1/2/3) applies it: the component + wire are placed at that pin (see §9), the view refreshes, a toast says what changed ("Added R12 10 kΩ pull-up EN → +3V3 · Ctrl+Z to undo").
5. Pins with omission flags (e.g. `EN` with no pull-up) carry a small hollow maroon marker visible **without hovering**; hovering shows the flag text above the 3 rows.
6. If the user saves in KiCad, the window refreshes within ~1 s, keeping zoom/pan.

## 7. Visual spec (the user's mockup, made concrete)

### 7.1 The user's own description of the target image (verbatim)
> "Clean, flat screenshot of a web-based electronics schematic viewer with a light warm off-white background. A microcontroller chip symbol drawn in dark red with labeled pins, green wires connecting to small resistor and capacitor symbols. A mouse cursor hovers over one pin, and a small rectangular suggestion card with a thin gray border appears next to it, containing three rows, each with a small component icon and blank gray placeholder lines instead of text. Professional engineering software look, no gradients, no dark mode. 16:9."

(Ignore "web-based" — the app is native; everything else stands. Look at `docs/design/mockup.png` and match it.)

### 7.2 Canvas
| Item | Spec |
|---|---|
| Window | native, 16:9 default 1280×720, resizable, remembers geometry; minimal chrome: a slim top-left title ("Pin-Pointer · <file>") and a small status pill (Ready / Warming up / Synced 12:04 / Not saved) — **no big toolbars/sidebars** |
| Paper | `#F7F3E8`; subtle grid 20 px screen-space, minor `#E8E0CC`, every 5th `#DDD3BB`, 1 px |
| Framing | **No sheet border, no title block.** Crop to the bounding box of symbols+wires+labels, pad 15 mm, zoom-to-fit so the content fills ≥ 80% of the shorter canvas side. Pan: drag; zoom: wheel (cursor-anchored); `F` = fit; double-click = fit |
| Chip / passives | outline dark red `#841F27`, chip body fill `#FFFDF6`, passives unfilled; pin lines the same red |
| Wires / junctions | green `#246A3B` |
| Net labels | blue `#2B5C8A` (default; confirm against mockup) |
| Text | pin names IBM Plex Mono 11 px, ink `#221F1B`; ref/value Public Sans 11 px. Bundle OFL fonts (Public Sans, IBM Plex Mono, Spectral) under `src/pinpointer/desktop/assets/fonts/` and register them with `QFontDatabase`; fall back cleanly if loading fails |
| Style | flat: no gradients, no glow, no blur except the card's soft shadow |

### 7.3 Getting KiCad's drawing into that style
- Export with `kicad-cli sch export svg`; check the **actual** flags with `--help` for the installed version (drawing-sheet exclusion, background removal, theme). Record the working command in `docs/KICAD_SPIKES.md`.
- KiCad SVGs carry colours as inline `style`/attributes, so CSS overrides are unreliable. **Recolour by parsing and rewriting the SVG XML** (map every stroke/fill to the palette above; drop the page background rect and any frame/title-block group; give the chip body the light fill).
- Render with `QGraphicsSvgItem` inside a `QGraphicsScene`. The previous session found the export is in millimetres and pin coordinates map 1:1 to the viewBox; **re-verify** (§7.6) and put the pin hotspots in the **same scene coordinates**, so crop/zoom/pan can never desynchronise them.
- If the SVG route cannot reach the mockup's quality (bad text, odd strokes), fall back to the moonshot custom renderer (§12) instead of piling on hacks.

### 7.4 Suggestion card
| Item | Spec |
|---|---|
| Size | ~300 px wide; header 28 px; 3 rows × 48 px; 8 px padding |
| Surface | white `#FFFFFF`, 1 px border `#CFC6B2`, radius 6 px, soft shadow (0 6 px 18 px rgba(34,31,27,.12)), no gradients |
| Placement | 14 px right/below the cursor; flips to stay on screen; never covers the hovered pin |
| Header | one mono line: `U1 ESP32-WROOM-32 · GPIO25` |
| Row | left: **line-art icon** (resistor, capacitor, LED/diode, button, crystal, IC) in dark red; middle: concise **title** ("10 kΩ pull-up", "100 nF bypass", "I2S microphone") + one small gray **subline** ("to +3V3" / "WS → GPIO25"); right: **seen-in %** |
| Evidence | `n` (designs) and the reason chips are **not** in the row; show them in a footer that appears on hover over the % or with `i`. The "X%" must come from the engine; never hard-code it. Show a muted "not enough examples for this pin" row when the engine abstains |
| Flags | if the pin has an omission flag, one extra gray line above the rows |
| Motion | none beyond a 80 ms fade; no bouncing |

### 7.5 Other UI
Ghost preview (translucent maroon symbol + dashed green wire), omission marker (hollow maroon ring), toast (bottom-left, flat, auto-hide 4 s), keyboard: `1/2/3` apply, `Esc` dismiss, `F` fit, `Ctrl+Z` undo last apply, `Ctrl+O` open.

### 7.6 Visual verification loop (mandatory, this is where the last attempt failed)
1. Render screenshots headlessly (`QT_QPA_PLATFORM=offscreen`, `QWidget.grab()`), saved to `docs/screens/NN-description.png`: idle, pin hover, card with flag, row hover ghost, after apply.
2. **View each screenshot** and the mockup. Score this checklist (all must be "yes"): paper colour; grid subtle; no frame/title block; chip fills the canvas; chip and passives dark red; wires green; labels legible; card has thin gray border and white fill; exactly 3 rows; each row has icon + title + subline + %; no badges in rows; no gradients; card does not hide the pin; text not clipped.
3. If any item is "no", fix and re-render. Repeat until all are "yes". Only then show the user.
4. Numeric check: for ≥ 20 real sample sheets, every pin hotspot lies within 0.1 mm of the matching pin end found in the SVG geometry (or the test fails). Add it to `pytest`.

## 8. KiCad integration spikes (time-box each ≤ 45 min; write results in `docs/KICAD_SPIKES.md` as Go / No-go + exact commands + what you will ship)

| ID | Question | How | Pass means |
|---|---|---|---|
| E1 | Which schematic is open in KiCad? | check KiCad lock files next to open schematics (`~*.lck`, verify the naming), `psutil` process command lines (`kicad`, `eeschema`), window titles (`wmctrl -l` / `xdotool getwindowname` on X11), fallback = most recently modified `.kicad_sch` | correct file found in 3/3 scenarios: opened from project manager, standalone eeschema, two projects open |
| E2 | Can we learn the user's selection from KiCad? | **Unverified idea:** KiCad's eeschema/pcbnew cross-probe has historically used local TCP sockets (ports around 4242/4243). Run `ss -ltnp` while KiCad runs, try listening/sending, check whether KiCad 10 still supports it and whether a preference enables it | companion receives the selected ref/pin from KiCad, or can make KiCad highlight a symbol. Record the real protocol |
| E3 | Clipboard as a bridge | select items in KiCad → Ctrl+C → read clipboard text (expect a `(kicad_sch …)` S-expression with the selected items). Reverse: put a generated `(kicad_sch …)` fragment on the clipboard → Ctrl+V in KiCad | (a) selection readable on demand; (b) paste yields a correctly connected R/C at the cursor, with undo in KiCad |
| E4 | Does KiCad notice file changes? | modify a copy of an open schematic on disk; observe prompts; try File → Revert; if on X11 test sending the shortcut with `xdotool` | defines the "apply" workflow: auto-reload / manual revert / paste |
| E5 | Launch from inside KiCad? | investigate the schematic editor's BOM-generator-script entry (Tools → Generate Legacy BOM, if present in this version), Jobsets, or external tool entries; fallback `.desktop` launcher + shell command | a one-click entry in KiCad **or** a documented launcher |
| E6 | `kipy` for schematics (expected: unsupported) | with KiCad running and the API enabled, call the document listing for a schematic and record the exact error/behaviour; also test project discovery via an open PCB editor | document facts; use only for PCB-editor-based project discovery if it works |

Choose the **apply mode** from results: `clipboard` (if E3b passes — safest, keeps KiCad's undo), `file` (direct write, default when KiCad is closed or reload is safe), `patch` (writes a `.pinpointer.patch.kicad_sch` fragment + shows a diff). The UI always shows which mode is active.

## 9. Write-back spec (`src/pinpointer/kicad/writer.py`)

API: `apply_suggestion(design_path, chip_ref, pin, label, *, mode, dry_run) -> ApplyResult` (diff, new refs, undo token). Supported out of the box: resistor, capacitor, LED, diode (+ `+3V3`/`GND` power symbols). ICs/modules are supported only if the symbol exists in KiCad's **installed** symbol libraries (look under the KiCad install's `symbols/*.kicad_sym`); otherwise the row's Apply is disabled with a tooltip ("symbol not in your libraries — copy name").

**Must handle:**
- Copy the file's `version`/`generator` stamps style; new items get fresh UUIDs; add the `instances` block (project name, path, reference, unit) so the reference shows correctly; embed missing `lib_symbols` entries (`Device:R`, `Device:C`, `Device:LED`, `Device:D`, `power:+3V3`, `power:GND`) copied from the installed libraries.
- Place on the 1.27 mm grid; orient the passive **away from the chip along the pin direction**; wire from pin end to the part, other end to a power symbol (pull-up → +3V3, bypass/pull-down → GND); series parts continue the net.
- **Collision check** against existing wires/pins in the parsed geometry; if a placement would touch an existing conductor, shift along the pin direction or refuse (never silently merge nets).
- Reference designators unique across the **whole project** (scan all sheets in the same project folder), next free `R#/C#/D#`.
- Value policy: bucket → modal value from the training data (e.g. pull-up `4.7k–10k` → `10k`); default footprints from `configs/footprints.yaml` (e.g. `Resistor_SMD:R_0603_1608Metric`, `Capacitor_SMD:C_0603_1608Metric`, `LED_SMD:LED_0603_1608Metric`, `Diode_SMD:D_SOD-123`).

**Safety rules (binding):**
1. Before any write: copy to `<name>.kicad_sch.pinpointer.bak.<timestamp>`; keep the last 20.
2. Write to a temp file in the same directory, `fsync`, then atomic rename.
3. Show a dry-run diff in the toast/detail view on request (`d`); `Ctrl+Z` restores the backup (own undo stack).
4. If E1 shows the file is open in KiCad, say so in the UI and tell the user how to reload (per E4); never write without an up-to-date backup.
5. Never touch files outside the project folder; never run on the user's real project during development — use copies in `demo/`.

**Verification (must pass in `tests/test_write/`, not just "re-parses"):**
- `kicad-cli sch export netlist` before/after: the **only** differences are the intended new connections; every other net is identical.
- `kicad-cli sch erc` before/after: no new violations other than expected ones (e.g. unconnected pins of the new part, documented).
- Round trip through our parser and `kicad-cli` load without errors, on at least 10 real schematics (varied KiCad file versions, include a KiCad-10-format file) and on the synthetic demo.
- Undo restores byte-identical content.

## 10. Suggestion quality pass (before showing the UI to the user)

The best UI is worthless if the top 3 are junk.
1. Re-run the engine on 20 real unseen anchor-chip designs (not synthetic) for EN, a free GPIO, an I2S pin, an input-only pin, a strapping pin. Read the outputs.
2. Suppress low-information roles by default (`connector:header_breakout`, test points, mounting holes) unless the pin is genuinely connector-like (USB, SWD, programming). Add `configs/suggest_filters.yaml`.
3. Add **diversity** to the top 3 (avoid three variants of the same role, e.g. 4.7k/10k/22k pull-up) with a simple MMR-style re-rank over role/family.
4. Keep datasheet constraints as hard filters (input-only pins never get output loads).
5. **Eval sanity (≤ 1 h, one run on the test split, no tuning on it):** report top-1/top-3 for baselines B0 (most common label for the pin's function class), B1 (most common for chip+pin), Stage 1, Stage 1+2 (+rules), with bootstrap CIs over groups. Put the table in `docs/RESULTS.md`. If Stage 2 does not beat Stage 1 on top-3, ship Stage 1 + rules and say so; do not hide it.

## 11. Phased plan with gates (≈ 25–30 focused hours; checkpoint after every phase)

| Phase | Work | Time | Gate |
|---|---|---|---|
| P0 | Audit: run `pytest`, start the old app, screenshot it, record `kicad-cli --version`, Python/Qt availability, session type; create branch `kicad-app`; create `docs/STATUS.md` | 0.5 h | baseline recorded; old behaviour reproducible |
| P1 | **Native UI** (PySide6): window, SVG export + recolour + crop, scene with pin hotspots, card, ghost preview, markers, keyboard, file watcher refresh, `pinpointer app` | 6–8 h | **G1:** §7.6 checklist all "yes" on 3 real + 1 synthetic schematic; hotspot test passes; hover→card ≤ 100 ms p95 after warm-up |
| P2 | KiCad spikes E1–E6 | 3–4 h | `docs/KICAD_SPIKES.md` complete; apply mode chosen |
| P3 | Suggestion quality pass + eval sanity (§10) | 3–4 h | top-3 for the 5 probe pin types is sensible on real designs; `docs/RESULTS.md` written |
| P4 | Write-back (§9) + undo + tests; wire the Apply flow into the UI | 6–8 h | **G2:** all §9 verification tests pass on ≥ 10 real files; undo byte-identical |
| P5 | KiCad hooks per spike results: discovery in `pinpointer app`, selection sync (E2/E3 if Go), launcher/KiCad entry (E5), reload helper (E4) | 3–4 h | the app finds the open schematic in the 3 scenarios; selection sync works or is documented as No-go |
| P6 | Polish and handoff: README quick start, `make app`, final screenshots, short demo script (3 beats: hover with ghost preview; accept and see it appear in KiCad; omission marker), cleanup | 2–3 h | **G3:** a fresh terminal can run `pinpointer app demo/…` following only the README |

If time runs short, cut in this order: moonshots → E5 → E2 → keyboard extras. **Never cut** the visual verification loop, the write-back safety rules, or honest labelling.

## 12. Moonshots (only after G3)

- **Custom Qt renderer** drawing symbols/wires/labels directly from the parsed lib_symbols (crisper than SVG, constant-width cosmetic pens, exact control of ghost previews and hit-testing).
- Hierarchical sheets: sheet tabs/navigation; multi-sheet project view.
- An experimental click-through overlay window aligned to KiCad's canvas — **only** if spikes show a reliable way to learn zoom/pan; otherwise skip (do not use screen-scraping hacks that break on pan/zoom).
- Per-pin "why" popover with the datasheet rule text and the training examples count.
- A `pinpointer lint project/` command listing all omission flags.

## 13. Working rules (binding)

- **Quota resilience:** the last session stopped at an individual quota limit. Work in small checkpointed steps; commit after every meaningful step (`git commit -m "P1: …"`); update `docs/STATUS.md` (done / next / blockers / exact resume command) at least every hour and before long jobs. Avoid dumping huge outputs into the context; truncate logs.
- **Evidence over claims:** every "works" needs a command output, a test, or a screenshot you have actually looked at. Never report a visual as fixed without viewing it.
- **No fabrication:** the percentages, counts, and reasons on the card come from the engine. No hard-coded demo values. Label synthetic files as synthetic.
- **No test-set tuning.** The frozen test split is used once for §10 step 5.
- **Safety:** backups before writes; work on copies in `demo/`; never delete user files; never run destructive commands outside the repo.
- **Don't re-litigate** KiCad's limits (§4); design around them. If a spike contradicts §4, record the evidence and adapt.
- **Reuse before rewrite:** change interfaces only with a note in `docs/STATUS.md`; keep the 8 existing tests green and add new ones.
- **Ask the user only if blocked**, at most one question at a time, in this format, and keep working meanwhile:
  ```
  NEEDS USER: <one line>
  Why it matters: …  Options: A) … B) … (recommended: X)
  ```
  Likely questions: confirm the mockup details you cannot see; which apply mode they prefer after E3/E4; permission to run on their real project.

## 14. Definition of done and handoff

Done = G1, G2, G3 passed; `pytest` green (old + new tests); screenshots in `docs/screens/` match the mockup checklist; `docs/KICAD_SPIKES.md` and `docs/RESULTS.md` written; `pinpointer app` documented in the README; old web viewer clearly marked deprecated.

**Final message to the user must contain (short):**
1. How to start: the exact command(s).
2. What works inside the KiCad workflow, and **what KiCad 10 does not allow** (no in-canvas hover; reload behaviour) in plain words.
3. The apply mode chosen and how to undo.
4. The honest numbers from `docs/RESULTS.md` (B0/B1/S1/S1+2 top-3).
5. Known limitations and what you would do next.
