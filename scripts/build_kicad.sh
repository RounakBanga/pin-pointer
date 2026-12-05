#!/bin/bash
# Build KiCad (pinned commit) with the Pin-Pointer integration and install it next to any distribution KiCad.
#
#   scripts/build_kicad.sh [WORKDIR]      default WORKDIR: $HOME/src/pp-kicad
#
# Needs the packages listed in kicad/README.md ("Build dependencies").  Takes roughly one hour the first time.
# The result is installed under $PREFIX (default $HOME/.local/kicad-pp); nothing in /usr is touched.
set -euo pipefail

HERE=$(cd "$(dirname "$0")/.." && pwd)
WORK=${1:-$HOME/src/pp-kicad}
PREFIX=${PREFIX:-$HOME/.local/kicad-pp}
JOBS=${JOBS:-$(( $(nproc) / 2 ))}
SHA=$(cat "$HERE/kicad/PINNED_KICAD_SHA")

mkdir -p "$WORK"
if [ ! -d "$WORK/kicad/.git" ]; then
    git clone https://gitlab.com/kicad/code/kicad.git "$WORK/kicad"
fi
git -C "$WORK/kicad" checkout --detach "$SHA"

# Sources: either the patch (reviewable, applies to the pinned commit) or the drop-in script (same result).
if git -C "$WORK/kicad" apply --check "$HERE/kicad/patches/0001-pin-pointer-eeschema.patch" 2>/dev/null; then
    git -C "$WORK/kicad" apply "$HERE/kicad/patches/0001-pin-pointer-eeschema.patch"
else
    python3 "$HERE/kicad/apply_pin_pointer.py" "$WORK/kicad"      # already applied, or a newer tree: idempotent
fi

cmake -S "$WORK/kicad" -B "$WORK/build" -G Ninja \
      -DCMAKE_BUILD_TYPE=RelWithDebInfo -DKICAD_IPC_API=ON -DCMAKE_INSTALL_PREFIX="$PREFIX"
cmake --build "$WORK/build" -j "$JOBS"
cmake --install "$WORK/build"

# The model bundle is looked up here (or through KICAD_PINPOINTER_MODEL).
install -D -m 0644 "$HERE/models/v2/pinpointer-model-v2.json" "$PREFIX/share/kicad/pinpointer/pinpointer-model-v2.json"

cat <<MSG

Installed.  Start it with:
  KICAD_PINPOINTER_MODEL=$PREFIX/share/kicad/pinpointer/pinpointer-model-v2.json $PREFIX/bin/eeschema <sheet.kicad_sch>
MSG
