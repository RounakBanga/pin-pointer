#!/usr/bin/env python3
"""The same pointer and keyboard interface as mutter_input.py, but on a virtual X display (PP_DISPLAY, default :99).

Use it to run the end-to-end checks without touching the real screen, pointer or keyboard.  It refuses display :0.
"""
import os
import subprocess
import time

DISPLAY = os.environ.get("PP_DISPLAY", ":99")
if DISPLAY in (":0", ":0.0"):
    raise SystemExit("virtual_input drives a virtual display only, never the real one")


def xdo(*args):
    env = dict(os.environ, DISPLAY=DISPLAY)
    env.pop("WAYLAND_DISPLAY", None)
    return subprocess.run(["xdotool", *map(str, args)], capture_output=True, text=True, env=env).stdout.strip()


class _Input:
    stream = "virtual"

    def call(self, name, sig, *args):
        if name != "NotifyPointerMotionAbsolute":
            raise NotImplementedError(name)
        xdo("mousemove", round(args[1]), round(args[2]))

    def stop(self):
        pass


def move(s, x, y):
    xdo("mousemove", round(x), round(y))
    time.sleep(0.15)
    return True


def key(s, chord):
    xdo("key", chord)
