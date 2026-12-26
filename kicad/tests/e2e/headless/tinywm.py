#!/usr/bin/env python3
"""The least a window manager can do, for the capture display, which has none.

GTK stops repainting a window after asking for a new size until the server answers.  If the size does not change, the
X server says nothing: a real window manager then sends the answer itself (ICCCM 4.1.5).  Without one, labels and
buttons stay blank or are painted where they used to be.  This honours every request and always answers.
"""
import ctypes as C
import os

DISPLAY = os.environ.get("PP_DISPLAY", ":99")
assert DISPLAY not in (":0", ":0.0"), "never manage the real display"

X = C.CDLL("libX11.so.6")
Window, Long, Int = C.c_ulong, C.c_long, C.c_int


class Request(C.Structure):                                     # XConfigureRequestEvent / XMapRequestEvent
    _fields_ = [("type", Int), ("serial", C.c_ulong), ("send_event", Int), ("display", C.c_void_p),
                ("parent", Window), ("window", Window), ("x", Int), ("y", Int), ("width", Int), ("height", Int),
                ("border_width", Int), ("above", Window), ("detail", Int), ("value_mask", C.c_ulong)]


class Notify(C.Structure):                                      # XConfigureEvent
    _fields_ = [("type", Int), ("serial", C.c_ulong), ("send_event", Int), ("display", C.c_void_p),
                ("event", Window), ("window", Window), ("x", Int), ("y", Int), ("width", Int), ("height", Int),
                ("border_width", Int), ("above", Window), ("override_redirect", Int)]


class Event(C.Union):
    _fields_ = [("type", Int), ("request", Request), ("notify", Notify), ("pad", Long * 24)]


class Changes(C.Structure):
    _fields_ = [("x", Int), ("y", Int), ("width", Int), ("height", Int), ("border_width", Int), ("sibling", Window),
                ("stack_mode", Int)]


MAP_REQUEST, MAP, CONFIGURE_NOTIFY, CONFIGURE_REQUEST = 20, 19, 22, 23
X.XOpenDisplay.restype = C.c_void_p
X.XDefaultRootWindow.restype = Window
X.XDefaultRootWindow.argtypes = [C.c_void_p]
X.XSelectInput.argtypes = [C.c_void_p, Window, Long]
X.XNextEvent.argtypes = [C.c_void_p, C.POINTER(Event)]
X.XMapWindow.argtypes = [C.c_void_p, Window]
X.XConfigureWindow.argtypes = [C.c_void_p, Window, C.c_uint, C.POINTER(Changes)]
X.XGetGeometry.argtypes = [C.c_void_p, Window] + [C.c_void_p] * 7
X.XSendEvent.argtypes = [C.c_void_p, Window, Int, Long, C.POINTER(Event)]
X.XSync.argtypes = [C.c_void_p, Int]
ERRORS = C.CFUNCTYPE(Int, C.c_void_p, C.c_void_p)(lambda *_: 0)  # a window may be gone by the time we answer
X.XSetErrorHandler(ERRORS)


def main():
    d = X.XOpenDisplay(DISPLAY.encode())
    assert d, f"no display {DISPLAY}"
    root = X.XDefaultRootWindow(d)
    X.XSelectInput(d, root, (1 << 20) | (1 << 19))              # SubstructureRedirect | SubstructureNotify
    X.XSync(d, 0)
    event = Event()
    while True:
        X.XNextEvent(d, C.byref(event))
        r = event.request
        if event.type == MAP_REQUEST:
            X.XMapWindow(d, r.window)
        elif event.type == CONFIGURE_REQUEST:
            window = r.window
            changes = Changes(r.x, r.y, r.width, r.height, r.border_width, r.above, r.detail)
            X.XConfigureWindow(d, window, r.value_mask, C.byref(changes))
            root_return, x, y = Window(), Int(), Int()
            w, h, border, depth = C.c_uint(), C.c_uint(), C.c_uint(), C.c_uint()
            if X.XGetGeometry(d, window, C.byref(root_return), C.byref(x), C.byref(y), C.byref(w), C.byref(h),
                              C.byref(border), C.byref(depth)):
                answer = Event()
                answer.notify = Notify(CONFIGURE_NOTIFY, 0, 1, d, window, window, x.value, y.value, w.value,
                                       h.value, border.value, 0, 0)
                X.XSendEvent(d, window, 0, 1 << 17, C.byref(answer))  # StructureNotify
        X.XSync(d, 0)


if __name__ == "__main__":
    main()
