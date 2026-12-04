#!/usr/bin/env python3
"""Drive the real pointer and keyboard through GNOME Mutter's RemoteDesktop D-Bus API.

Used by the end-to-end checks of the Pin-Pointer Eeschema integration: unlike XTEST (xdotool), these
events go through the compositor, so they reach Xwayland and native Wayland windows the same way real
input does.  Absolute pointer motion uses a ScreenCast monitor stream linked to the RemoteDesktop session.

  mutter_input.py move X Y        move the pointer to screen X,Y
  mutter_input.py click X Y       move, then left click
  mutter_input.py wheel X Y STEPS [MOD]  move, then scroll (negative = up = zoom in)
  mutter_input.py key KEYSYM...   e.g. key Control_L+Shift_L+p  (use + for chords)
"""
import sys
import time

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

BTN_LEFT = 0x110
KEYSYMS = {"Control_L": 0xFFE3, "Shift_L": 0xFFE1, "Alt_L": 0xFFE9, "Escape": 0xFF1B, "Return": 0xFF0D,
           "Left": 0xFF51, "Up": 0xFF52, "Right": 0xFF53, "Down": 0xFF54, "F1": 0xFFBE, "F2": 0xFFBF,
           "Home": 0xFF50}


class _Input:
    """A RemoteDesktop session linked to a ScreenCast monitor stream (needed for absolute pointer motion)."""

    def __init__(self):
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        rd = self._proxy("/org/gnome/Mutter/RemoteDesktop", "org.gnome.Mutter.RemoteDesktop")
        self.rd_path = rd.call_sync("CreateSession", None, Gio.DBusCallFlags.NONE, 3000, None).unpack()[0]
        self.rd = self._proxy(self.rd_path, "org.gnome.Mutter.RemoteDesktop.Session")
        session_id = self.rd.get_cached_property("SessionId").unpack()
        sc = self._proxy("/org/gnome/Mutter/ScreenCast", "org.gnome.Mutter.ScreenCast")
        sc_path = sc.call_sync("CreateSession", GLib.Variant("(a{sv})", ({"remote-desktop-session-id":
                                                                         GLib.Variant("s", session_id)},)),
                               Gio.DBusCallFlags.NONE, 3000, None).unpack()[0]
        self.sc = self._proxy(sc_path, "org.gnome.Mutter.ScreenCast.Session")
        self.stream = self.sc.call_sync("RecordMonitor", GLib.Variant("(sa{sv})", ("", {})),
                                        Gio.DBusCallFlags.NONE, 3000, None).unpack()[0]
        self.rd.call_sync("Start", None, Gio.DBusCallFlags.NONE, 5000, None)

    def _proxy(self, path, iface):
        return Gio.DBusProxy.new_sync(self.bus, Gio.DBusProxyFlags.NONE, None, "org.gnome.Mutter."
                                      + iface.split(".")[3], path, iface, None)

    def call(self, name, sig, *args):
        self.rd.call_sync(name, GLib.Variant(sig, args), Gio.DBusCallFlags.NONE, 3000, None)

    def stop(self):
        self.rd.call_sync("Stop", None, Gio.DBusCallFlags.NONE, 3000, None)


def move(s, x, y):
    s.call("NotifyPointerMotionAbsolute", "(sdd)", s.stream, float(x), float(y))
    time.sleep(0.15)
    return True


def click(s):
    for pressed in (True, False):
        s.call("NotifyPointerButton", "(ib)", BTN_LEFT, pressed)
        time.sleep(0.05)


def wheel(s, steps, modifier=None):
    """Scroll the wheel; steps < 0 scrolls up (zooms in on the canvas under the pointer).

    With a modifier keysym name (Control_L, Shift_L) held, KiCad pans instead of zooming."""
    if modifier:
        s.call("NotifyKeyboardKeysym", "(ub)", KEYSYMS[modifier], True)
    for _ in range(abs(steps)):
        s.call("NotifyPointerAxisDiscrete", "(ui)", 0, 1 if steps > 0 else -1)
        time.sleep(0.15)
    if modifier:
        s.call("NotifyKeyboardKeysym", "(ub)", KEYSYMS[modifier], False)


def key(s, chord):
    syms = [KEYSYMS[p] if p in KEYSYMS else ord(p) for p in chord.split("+")]
    for pressed in (True, False):
        for sym in (syms if pressed else reversed(syms)):
            s.call("NotifyKeyboardKeysym", "(ub)", sym, pressed)
            time.sleep(0.03)


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__)
    s = _Input()
    try:
        if argv[1] == "move":
            sys.exit(0 if move(s, int(argv[2]), int(argv[3])) else 1)
        elif argv[1] == "click":
            ok = move(s, int(argv[2]), int(argv[3]))
            time.sleep(0.1)
            click(s)
            sys.exit(0 if ok else 1)
        elif argv[1] == "wheel":
            move(s, int(argv[2]), int(argv[3]))
            wheel(s, int(argv[4]), argv[5] if len(argv) > 5 else None)
        elif argv[1] == "key":
            for chord in argv[2:]:
                key(s, chord)
        else:
            sys.exit(__doc__)
    finally:
        s.stop()


if __name__ == "__main__":
    main(sys.argv)
