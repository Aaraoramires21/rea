import ctypes
import threading

from .platform_win import IS_WINDOWS

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

HOTKEYS = {
    "record": ("R", 0x52),
    "pause": ("P", 0x50),
    "screenshot": ("S", 0x53),
    "screenshot_area": ("A", 0x41),
    "zoom": ("Z", 0x5A),
    "zoom_in": ("Seta para cima", 0x26),
    "zoom_out": ("Seta para baixo", 0x28),
}

PYNPUT_KEYS = {
    "record": "r",
    "pause": "p",
    "screenshot": "s",
    "screenshot_area": "a",
    "zoom": "z",
    "zoom_in": "<up>",
    "zoom_out": "<down>",
}


def describe(action):
    return f"Ctrl+Alt+{HOTKEYS[action][0]}"


class GlobalHotkeys:
    def __init__(self, callback):
        self.callback = callback
        self.failed = []
        self._thread = None
        self._thread_id = None
        self._listener = None

    def start(self):
        if IS_WINDOWS:
            ready = threading.Event()
            self._thread = threading.Thread(target=self._windows_loop, args=(ready,), daemon=True, name="hotkeys")
            self._thread.start()
            ready.wait(2)
            return
        try:
            from pynput import keyboard

            mapping = {
                f"<ctrl>+<alt>+{key}": (lambda action=action: self.callback(action))
                for action, key in PYNPUT_KEYS.items()
            }
            self._listener = keyboard.GlobalHotKeys(mapping)
            self._listener.start()
        except Exception:
            self.failed = list(HOTKEYS)

    def _windows_loop(self, ready):
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()
        actions = list(HOTKEYS)
        for index, action in enumerate(actions, start=1):
            if not user32.RegisterHotKey(None, index, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, HOTKEYS[action][1]):
                self.failed.append(action)
        ready.set()
        message = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.message == WM_HOTKEY and 1 <= message.wParam <= len(actions):
                self.callback(actions[message.wParam - 1])
        for index in range(1, len(actions) + 1):
            user32.UnregisterHotKey(None, index)

    def stop(self):
        if IS_WINDOWS and self._thread_id:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        if self._listener is not None:
            self._listener.stop()
