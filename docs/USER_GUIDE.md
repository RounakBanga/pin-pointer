# Pin-Pointer inside KiCad — user guide

Pin-Pointer is built into Eeschema (the schematic editor). Hover a pin of a supported chip and the editor suggests the
three parts most designers connect there; one key places the part, wires it, and adds its supply symbol.
Everything runs inside the editor: no second window, no clipboard, no helper process.

Supported chips: ESP32-WROOM-32, ATmega328P, STM32F103, RP2040, AMS1117. Suggestions come from 27,996 real
open-source schematics and are *statistics, not design advice*: always check them against the datasheet.

## Turning it on

| Where | How |
|---|---|
| Keyboard | `Ctrl+Shift+P` |
| Menu | View → Panels → Pin-Pointer (shows or hides the panel); the **On/Off** switch at the top of the panel turns the feature on |
| Panel | The On/Off toggle at the top. The choice is remembered between sessions. |

While it is **Off** the editor does no Pin-Pointer work at all.

## Using it

1. Move the pointer onto a pin of a supported chip. A few milliseconds later the panel lists up to three suggestions,
   each with the role of the part (pull-up, bypass ...), how many designs wire it that way ("Seen in N of M designs"), and datasheet notes. The suggestion for the first row is drawn on the canvas as a ghost: part, wires and
   supply symbol exactly where they would go.
   The order takes into account what the chip already carries on its other pins (a pin that has a pull-up is offered a
   bypass capacitor first, for example); the percentage is how often designs do it, so it need not be descending.
2. Hover a row in the panel to preview that suggestion instead.
3. Place it:
   * press **1**, **2** or **3** with the pointer still on the pin, or
   * click the row (implemented, but not covered by the automated tests: they cannot send mouse clicks).
4. **Esc** dismisses the ghost. **Ctrl+Z** removes a placed suggestion in one step (part, wires, supply symbol and
   junction together).

Pin-Pointer never changes the schematic until you place a suggestion, and never opens a dialog.

### What gets placed

* Part from KiCad's own libraries (Device, Switch, Connector_Generic, power), reference numbers filled in with the
  lowest free number across all sheets, a typical value (for example 10k for a pull-up) and footprint.
* Wires from the pin, bent at right angles; wires that would cross another part are avoided. Where an existing wire
  ends on the new wire a junction dot is added.
* Pull-ups hang from +3V3; pull-downs, bypass capacitors, crystal loads, ESD diodes and buttons go to GND, using real
  KiCad power symbols.
* On a crowded pin where no clean route exists, the part is put in free space and joined to the pin with a net label
  (for example `U1_GPIO22`), the way a person would do it. The ghost tells you ("via label").
* If the suggestion names a part that is not in the installed libraries, nothing is placed and the panel says why.

### Warnings

A second list ("Warnings") shows pins of the same chip that usually have a part you did not add — for example an
ESP32 `EN` pin without a pull-up — and datasheet constraints (strapping pins, input-only pins, flash pins).

## Installing

```bash
scripts/build_kicad.sh            # builds the pinned KiCad commit with the patch, installs to ~/.local/kicad-pp
```

The model file `pinpointer-model-v3.json` (`pinpointer-model-v2.json` also works) is looked up in `<install>/share/kicad/pinpointer/` or through the
`KICAD_PINPOINTER_MODEL` environment variable. Start `~/.local/kicad-pp/bin/eeschema`. It does not touch an existing
distribution KiCad, and it keeps its own settings if you point `KICAD_CONFIG_HOME` somewhere else.

## Limits (honest list)

* Only the five anchor chips above are recognised.
* Top-3 accuracy on unseen repositories is about 48 % (see `docs/RESULTS.md`): the right answer is in the three rows
  roughly every other time.
* The first hover of a session loads the model (about 20 ms); later hovers take about 2 ms.
* Suggestions for unnamed generic parts (shown as "Unnamed part") cannot be placed: no library symbol can be chosen.
* A part that needs no rail (for example a clamp diode) is placed with its second pin open; ERC will list it until you wire it.
