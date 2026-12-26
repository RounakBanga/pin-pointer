#!/bin/bash
# Start the invisible display (run in the background; stop it with: display.sh stop).
source "$(dirname "$0")/env.sh"
V=$W/vd
export HERE=$(cd "$(dirname "$0")" && pwd)
if [ "$1" = stop ]; then kill $(cat $V/xephyr*.pid $V/shell.pid 2>/dev/null) 2>/dev/null; exit 0; fi
if [ "$1" = second ]; then              # another virtual screen (:98) on the running compositor
    D=$(grep -oE "public X11 display :[0-9]+" $V/shell.log | grep -oE ":[0-9]+" | head -1)
    A=$(ls $V/run/.mutter-Xwaylandauth.* | head -1)
    echo $$ > $V/xephyr2.pid
    exec env DISPLAY=$D XAUTHORITY=$A Xephyr :98 -screen 2560x1440 -dpi 96 -nolisten tcp > $V/xephyr2.log 2>&1
fi
mkdir -p $V/{run,home,cfg,cache,data}; chmod 700 $V/run
rm -f $V/shell.log $V/run/.mutter-Xwaylandauth.*    # a key left by a crashed session would be picked up instead
unset DISPLAY WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS XAUTHORITY
export HOME=$V/home XDG_RUNTIME_DIR=$V/run XDG_CONFIG_HOME=$V/cfg XDG_CACHE_HOME=$V/cache XDG_DATA_HOME=$V/data V
exec dbus-run-session -- bash -c '
  gnome-shell --headless --wayland-display=pp-headless --virtual-monitor 2880x1800 > $V/shell.log 2>&1 &
  echo $! > $V/shell.pid
  for i in $(seq 60); do D=$(grep -oE "public X11 display :[0-9]+" $V/shell.log | grep -oE ":[0-9]+" | head -1); [ -n "$D" ] && break; sleep 0.5; done
  A=$(ls $V/run/.mutter-Xwaylandauth.* 2>/dev/null | head -1)
  DISPLAY=$D XAUTHORITY=$A Xephyr :99 -screen 2560x1440 -dpi 96 -nolisten tcp > $V/xephyr.log 2>&1 &
  echo $! > $V/xephyr.pid
  # without a window manager GTK can freeze half-painted (see tinywm.py)
  for i in $(seq 60); do DISPLAY=:99 xset q >/dev/null 2>&1 && break; sleep 0.5; done
  python3 "$HERE/tinywm.py" > $V/tinywm.log 2>&1 &
  wait
'
