#!/bin/bash
# Regenerate patches/0001-pin-pointer-eeschema.patch from a KiCad clone that has the sources applied
# (python3 kicad/apply_pin_pointer.py <clone>).  The patch is against the commit in PINNED_KICAD_SHA.
set -euo pipefail
CLONE=${1:?usage: make_patches.sh <kicad-clone>}
HERE=$(cd "$(dirname "$0")" && pwd)
cd "$CLONE"
[ "$(git rev-parse HEAD)" = "$(cat "$HERE/PINNED_KICAD_SHA")" ] || { echo "clone is not at the pinned commit" >&2; exit 1; }
git add -N eeschema/pin_pointer eeschema/widgets/panel_pin_pointer.cpp eeschema/widgets/panel_pin_pointer.h
git ls-files --others --exclude-standard resources | xargs -r git add -N
git diff HEAD --binary > "$HERE/patches/0001-pin-pointer-eeschema.patch"
git reset -q
echo "wrote $HERE/patches/0001-pin-pointer-eeschema.patch ($(wc -l < "$HERE/patches/0001-pin-pointer-eeschema.patch") lines)"
