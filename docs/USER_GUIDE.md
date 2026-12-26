# Pin-Pointer inside KiCad — user guide

Pin-Pointer is built into Eeschema (the schematic editor). Hover a pin of a supported chip and the editor suggests the
the three parts designers most often connect there; one key places the part, wires it, and adds its supply symbol.
Everything runs inside the editor: no second window, no clipboard, no helper process.

Supported chips: ESP32-WROOM-32, ATmega328P, STM32F103, RP2040, AMS1117. Suggestions come from the 2,511
open-source designs that use these chips (of 27,996 schematics scanned). They are *statistics, not design advice*:
always check them against the datasheet.

## Turning it on

| Where | How |
|---|---|
| Keyboard | `Ctrl+Shift+P` |
| Menu | View → Panels → Pin-Pointer (shows or hides the panel); the **On** checkbox at the top of the panel turns the feature on |
| Panel | The **On** checkbox at the top. The choice is remembered between sessions. |

While it is **Off** the editor does no Pin-Pointer work at all.

## Using it

1. Move the pointer onto a pin of a supported chip. A few milliseconds later the panel lists up to three suggestions,
   each with the role of the part (pull-up, bypass ...), how often it is wired that way, and datasheet notes. The
   suggestion for the first row is drawn on the canvas as a ghost: part, wires and supply symbol exactly where they
   would go.
   * **"Seen in N of M designs"** counts designs that use this very chip pin. For a rarely used pin the panel says
     **"Seen on N of M similar pins"** instead: the count is then over pins with the same function.
   * **Order:** the ranking also looks at what is already on your sheet, so the percentages need not fall from row to
     row. The panel says so when that happens.
   * A pin whose net already has a pull-up is not offered another pull-up first (same for pull-downs), and parts
     Pin-Pointer cannot place are listed last.
2. Hover a row in the panel to preview that suggestion instead.
3. Place it:
   * press **1**, **2** or **3** with the pointer still on the pin, or
   * click the row.
4. **Esc** dismisses the ghost. **Ctrl+Z** removes a placed suggestion in one step (part, wires, supply symbol and
   junction together).

Pin-Pointer never changes the schematic until you place a suggestion or click the button below, and never opens a dialog.

### Wire the essentials

While a chip is missing support parts, a button under the suggestions reads **Wire the N essentials**. One click adds them
all, and one **Ctrl+Z** takes them all back. Point at the button to see the list and the documents it comes from.

The list does not come from the statistics. It is each maker's reference circuit: supply capacitors, reset and boot parts,
the power and ground connections, with their values (for the ESP32 module: 10k and 1uF on EN, 0.1uF and 10uF on the
supply, a boot button on IO0, ground). N counts only what your sheet does not have yet.

**Not included:** crystals and their capacitors, the RP2040's flash memory, USB connectors and protection. A board with
only these essentials is not necessarily a working board. Check the values against the datasheet for your design.

### What gets placed

* Part from KiCad's own libraries (Device, Switch, Connector_Generic, power), reference numbers filled in with the
  lowest free number across all sheets, a typical value (for example 10k for a pull-up) and footprint.
* Wires from the pin, bent at right angles; wires that would cross another part are avoided. Where an existing wire
  ends on the new wire a junction dot is added.
* Pull-ups hang from +3V3; pull-downs, bypass capacitors, crystal loads, ESD diodes and buttons go to GND, using real
  KiCad power symbols.
* A pin on the top or bottom of a chip is left straight up or down first, then sideways.
* On a crowded pin where no clean route exists, the part is put in free space and joined to the pin by name. If the
  pin's net already has a label or a power symbol, the part gets the same one; otherwise a label such as `U1_GPIO22` is
  added at both ends. The ghost and the status line tell you which.
* If the suggestion names a part that is not in the installed libraries, nothing is placed and the panel says why.

### Warnings

A second list ("Warnings") shows pins of the same chip that usually have a part you did not add — for example an
ESP32 `EN` pin without a pull-up. Datasheet constraints are shown on the pin itself (strapping pins, input-only pins).
On an ESP32 flash pin (SD0, SD1, SD2, SD3, CLK, CMD) nothing is suggested: the panel says to leave it unconnected.

## Installing

```bash
scripts/build_kicad.sh            # builds the pinned KiCad commit with the patch, installs to ~/.local/kicad-pp
```

The model file `pinpointer-model-v3.json` (`pinpointer-model-v2.json` also works) is looked up in `<install>/share/kicad/pinpointer/` or through the
`KICAD_PINPOINTER_MODEL` environment variable. Start `~/.local/kicad-pp/bin/eeschema`. It does not touch an existing
distribution KiCad, and it keeps its own settings if you point `KICAD_CONFIG_HOME` somewhere else.

## Limits (honest list)

* Only the five anchor chips above are recognised.
* Top-3 accuracy on unseen repositories is about one half (see `docs/RESULTS.md`): the right answer is in the three rows
  roughly every other time.
* The first hover of a session loads the model (about 20 ms); later hovers take about 2 ms.
* Some suggestions are a specific module or IC by part name; they can only be placed if a symbol of that name is in the
  installed libraries, and are placed unwired.
* A part that needs no rail (for example a clamp diode) is placed with its second pin open; ERC will list it until you wire it.
