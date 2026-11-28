"""Unit tests for KiCad S-expression parser and connectivity resolution."""
from pinpointer.parse import parse_schematic


SAMPLE_SCH = """(kicad_sch (version 20231120) (generator "eeschema")
  (title_block (title "Audio Parser") (comment 1 "ESP32 I2S board"))
  (lib_symbols
    (symbol "RF_Module:ESP32-WROOM-32" (in_bom yes) (on_board yes)
      (property "Reference" "U" (at 0 0 0))
      (property "Value" "ESP32-WROOM-32" (at 0 0 0))
      (symbol "ESP32-WROOM-32_1_1"
        (pin input line (at -10.16 5.08 0) (length 2.54) (name "EN") (number "3"))
        (pin bidirectional line (at -10.16 2.54 0) (length 2.54) (name "IO25") (number "10"))
        (pin power_in line (at 0 -10.16 90) (length 2.54) (name "GND") (number "1"))
      )
    )
    (symbol "Device:R" (in_bom yes) (on_board yes)
      (property "Reference" "R" (at 0 0 0))
      (property "Value" "R" (at 0 0 0))
      (symbol "R_0_1"
        (pin passive line (at 0 3.81 270) (length 1.27) (name "~") (number "1"))
        (pin passive line (at 0 -3.81 90) (length 1.27) (name "~") (number "2"))
      )
    )
    (symbol "power:+3V3" (power) (in_bom yes) (on_board yes)
      (property "Reference" "#PWR" (at 0 0 0))
      (property "Value" "+3V3" (at 0 0 0))
      (symbol "+3V3_0_1"
        (pin power_in line (at 0 0 90) (length 0) (name "+3V3") (number "1"))
      )
    )
  )
  (symbol (lib_id "RF_Module:ESP32-WROOM-32") (at 100 100 0) (unit 1)
    (property "Reference" "U1" (at 100 90 0))
    (property "Value" "ESP32-WROOM-32" (at 100 110 0))
  )
  (symbol (lib_id "Device:R") (at 80 91.11 0) (unit 1)
    (property "Reference" "R1" (at 82 91 0))
    (property "Value" "10k" (at 82 93 0))
  )
  (symbol (lib_id "power:+3V3") (at 80 87.3 0) (unit 1)
    (property "Reference" "#PWR01" (at 80 85 0))
    (property "Value" "+3V3" (at 80 84 0))
  )
  (wire (pts (xy 80 94.92) (xy 89.84 94.92)))
  (label "EN_SIG" (at 85 94.92 0))
)
"""


def test_parse_basic_schematic():
    design = parse_schematic(SAMPLE_SCH, design_uid="test1", file_name="audio_parser.kicad_sch")
    assert not design.parse_errors
    assert design.title == "Audio Parser"
    assert len(design.parts) == 3
    refs = {p.ref for p in design.parts}
    assert refs == {"U1", "R1", "#PWR01"}

    # Check pin connectivity: U1.EN is at (100 - 10.16, 100 - 5.08) = (89.84, 94.92)
    # R1 pin 2 is at (80, 91.11 - (-3.81)) = (80, 94.92)
    # Wire connects (80, 94.92) to (89.84, 94.92)
    u1 = next(p for p in design.parts if p.ref == "U1")
    r1 = next(p for p in design.parts if p.ref == "R1")
    u1_en = next(pin for pin in design.pins if pin.part_id == u1.part_id and pin.name == "EN")
    r1_p2 = next(pin for pin in design.pins if pin.part_id == r1.part_id and pin.number == "2")
    assert design.pin_net[u1_en.pin_id] == design.pin_net[r1_p2.pin_id]

    # Power pin R1.1 at (80, 91.11 - 3.81) = (80, 87.3) matches #PWR01 at (80, 87.3)
    pwr = next(p for p in design.parts if p.ref == "#PWR01")
    r1_p1 = next(pin for pin in design.pins if pin.part_id == r1.part_id and pin.number == "1")
    pwr_pin = next(pin for pin in design.pins if pin.part_id == pwr.part_id)
    assert design.pin_net[r1_p1.pin_id] == design.pin_net[pwr_pin.pin_id]
    net_by_id = {n.net_id: n for n in design.nets}
    assert net_by_id[design.pin_net[r1_p1.pin_id]].is_power_rail
