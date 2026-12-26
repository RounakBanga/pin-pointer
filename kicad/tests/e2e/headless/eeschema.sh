#!/bin/bash
# The locally built eeschema on display :99 with its own settings.
source "$(dirname "$0")/env.sh"
V=$W/vd
unset WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS XAUTHORITY
export DISPLAY=${PP_DISPLAY:-:99} HOME=$V/home XDG_RUNTIME_DIR=$V/run XDG_CONFIG_HOME=$V/cfg XDG_CACHE_HOME=$V/cache XDG_DATA_HOME=$V/data
export GDK_SCALE=2 GDK_BACKEND=x11 KICAD_RUN_FROM_BUILD_DIR=1 KICAD_CONFIG_HOME=$W/kcfg
export KICAD_ENABLE_WXTRACE=1 WXTRACE=KICAD_PIN_POINTER
export KICAD_PINPOINTER_MODEL=$REPO/models/v3/pinpointer-model-v3.json
for v in KICAD KICAD10 KICAD11; do export ${v}_SYMBOL_DIR=/usr/share/kicad/symbols; done
export KICAD_FOOTPRINT_DIR=/usr/share/kicad/footprints
exec dbus-run-session -- $KICAD_BUILD/eeschema/eeschema "$@" > $W/kicad.log 2>&1
