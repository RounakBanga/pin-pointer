# Shared settings of the headless editor scripts.  Everything runs on an invisible display: a headless GNOME hosting Xephyr :99.
# Nothing here touches the real screen, pointer or keyboard.
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)
W=${PP_CAPTURE_DIR:-$HOME/src/scratch/demo_capture}
KICAD_BUILD=${KICAD_BUILD:-$HOME/src/kicad-build}
export REPO W KICAD_BUILD
