# Pin-Pointer — Final Polish & CI Plan

## Goal Description
Everything in the core application, ML pipeline, KiCad 10 UI, write-back/undo, and GitHub repo is working and passing 13/13 tests. This optional polish pass cleans up the remaining repo hygiene, linting, CI automation, and desktop launcher items.

## Proposed Changes

### 1. Repo Hygiene (`demo/`, `git`)
- Restore `demo/esp32_wroom_32_67c7c4b729df48c2.kicad_sch` to its clean unseen test-set state (`git checkout -- demo/esp32_wroom_32_67c7c4b729df48c2.kicad_sch`).
- Commit the removal of the 2 old `.bak` files from `demo/`.

### 2. Code Quality & GitHub Actions CI
#### [MODIFY] `src/` & `tests/`
- Run `ruff check --fix src tests` and resolve any remaining unused imports or formatting issues.
#### [NEW] `.github/workflows/ci.yml`
- Run `ruff check src tests` and unit tests (`tests/test_normalize`, `tests/test_rules`, `tests/test_service`, `tests/test_parse/test_parser.py`) on every push and PR to `main`.

### 3. Ubuntu `.desktop` Launcher & `REPRODUCE.md`
#### [NEW] `scripts/pinpointer.desktop`
- Standard Linux `.desktop` entry using KiCad's `eeschema` icon so `Pin-Pointer` can be launched directly from the Ubuntu application menu.
#### [NEW] `REPRODUCE.md`
- Concise 4-command reproduction guide (`ingest.py` → `build_dataset.py` → `train_models.py` → `eval_sanity.py`).

## Verification Plan
- `ruff check src tests` exits 0
- `pytest -v` passes 13/13
- `git status` clean, pushed to `feat/polish-ci` and merged to `main`.
