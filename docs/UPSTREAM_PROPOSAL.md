# Draft: proposal for an Eeschema "suggestion provider" extension point

**Status: draft written for the maintainer's review. Nothing has been submitted to KiCad.** KiCad's contribution
policy requires an issue that the lead team has assigned before a merge request is opened; this text is meant to be
pasted into such an issue, and acceptance cannot be promised.

## Problem

Several useful features need to react to *what the pointer is over* in the schematic editor and to add items as one
undoable step: pin-level part suggestions, design-rule hints, datasheet look-ups, learning aids. Today:

* the IPC API is request/reply only (no asynchronous notifications), exposes no hover/cursor/selection events,
  and cannot add dock panels;
* a plugin can therefore only poll or run as a separate window beside the editor, aligning its own picture of the
  canvas to the editor's, which is fragile and cannot place items natively.

## What a working prototype needed (all inside `eeschema/`: about 2,800 lines of integration code, plus a separate 3,200-line engine library)

| Need | Touch point used in the prototype |
|---|---|
| a dock panel with an on/off switch | `SCH_EDIT_FRAME` AUI pane (as `m_gitCommitPane`), setting in `EESCHEMA_SETTINGS::AUI_PANELS`, View → Panels entry |
| hover | one call at the end of the motion branch of `SCH_SELECTION_TOOL::Main`, guarded by an "enabled" flag so an inactive feature costs one branch |
| facts about the pin's net | `SCH_PIN`, the connectivity facade (`GetConnectionName`, subgraphs), cached and dropped from `SCH_EDIT_FRAME::OnModify` |
| a ghost preview | `KIGFX::VIEW::AddToPreview` / `ClearPreview` |
| placement | one `SCH_COMMIT` (`Add`, `Remove`, `Push`) so a single Ctrl+Z reverts everything |
| hotkeys | ordinary `TOOL_ACTION`s (`1`, `2`, `3`, Escape) |

The prototype's source is a patch of the pinned commit (`kicad/patches/0001-pin-pointer-eeschema.patch`).

## Proposal

Do not merge the prototype. Instead discuss a small, general extension point:

1. `SCH_SELECTION_TOOL` publishes a *pin hover* event (symbol KIID, pin number, position) to registered
   listeners, off by default.
2. A *panel provider* interface lets a module contribute a dock panel with a persistent on/off setting.
3. Providers may return a *proposal* (items to add, items to remove, a title) that the editor previews as a ghost and
   commits as one `SCH_COMMIT` when accepted.

A machine-learning suggester would be one provider; so could a rule checker or a datasheet viewer. The statistical
model used by the prototype is **not** part of the proposal (it is trained on third-party schematics and is
shipped separately under its own licence, see `docs/MODEL_CARD.md`).

## Measured cost of the prototype (this machine, RelWithDebInfo build)

* feature off: no work per mouse motion beyond one boolean test;
* feature on, warm hover: median about 2 ms from pointer to panel, including the ghost; first hover of a session 21 ms
  (model load);
* one undo step per placement, verified on 21 placements, and KiCad's own connectivity kept every existing
  connection in each.

## Open questions for the maintainers

* Should hover be an event on the tool framework (`TOOL_EVENT`) instead of a direct call?
* Is a provider interface the right abstraction, or should this stay out of tree?
* Icon pipeline: the prototype adds one icon (SVG sources in both themes plus PNGs rendered with inkscape and pngcrush), registered by hand in `bitmaps_list.h` and `common/bitmap_info.cpp`; is that the preferred route for contributed icons?
