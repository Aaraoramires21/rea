import ctypes
import subprocess
import sys

import numpy as np

IS_WINDOWS = sys.platform == "win32"

WDA_EXCLUDEFROMCAPTURE = 0x11
VK_LBUTTON = 0x01
VK_RBUTTON = 0x02
CURSOR_SHOWING = 0x00000001
DI_NORMAL = 0x0003
SWP_NOACTIVATE = 0x0010
SWP_NOZORDER = 0x0004

NO_WINDOW_FLAGS = subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0

if IS_WINDOWS:
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

    class CURSORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("hCursor", wintypes.HANDLE),
            ("ptScreenPos", wintypes.POINT),
        ]

    class ICONINFO(ctypes.Structure):
        _fields_ = [
            ("fIcon", wintypes.BOOL),
            ("xHotspot", wintypes.DWORD),
            ("yHotspot", wintypes.DWORD),
            ("hbmMask", wintypes.HBITMAP),
            ("hbmColor", wintypes.HBITMAP),
        ]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    user32.GetCursorInfo.argtypes = [ctypes.POINTER(CURSORINFO)]
    user32.GetIconInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(ICONINFO)]
    user32.DrawIconEx.argtypes = [
        wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.HANDLE,
        ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.HBRUSH, wintypes.UINT,
    ]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC, ctypes.c_void_p, wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
    ]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteDC.argtypes = [wintypes.HDC]


def cursor_position():
    if IS_WINDOWS:
        point = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(point))
        return point.x, point.y
    from pynput.mouse import Controller

    x, y = Controller().position
    return int(x), int(y)


def mouse_buttons_down():
    if IS_WINDOWS:
        left = bool(user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000)
        right = bool(user32.GetAsyncKeyState(VK_RBUTTON) & 0x8000)
        return left, right
    return False, False


def exclude_from_capture(win_id):
    if IS_WINDOWS:
        user32.SetWindowDisplayAffinity(int(win_id), WDA_EXCLUDEFROMCAPTURE)


def place_window_physical(win_id, left, top, width, height):
    if IS_WINDOWS:
        user32.SetWindowPos(int(win_id), None, left, top, width, height, SWP_NOACTIVATE | SWP_NOZORDER)
        return True
    return False


class CursorSnapshot:
    __slots__ = ("x", "y", "image", "hot_x", "hot_y")

    def __init__(self, x, y, image, hot_x, hot_y):
        self.x = x
        self.y = y
        self.image = image
        self.hot_x = hot_x
        self.hot_y = hot_y


class CursorReader:
    def __init__(self):
        self._cache = {}

    def read(self):
        if not IS_WINDOWS:
            x, y = cursor_position()
            return CursorSnapshot(x, y, None, 0, 0)
        info = CURSORINFO()
        info.cbSize = ctypes.sizeof(CURSORINFO)
        if not user32.GetCursorInfo(ctypes.byref(info)):
            x, y = cursor_position()
            return CursorSnapshot(x, y, None, 0, 0)
        x, y = info.ptScreenPos.x, info.ptScreenPos.y
        if not (info.flags & CURSOR_SHOWING) or not info.hCursor:
            return CursorSnapshot(x, y, None, 0, 0)
        handle = int(info.hCursor)
        if handle not in self._cache:
            self._cache[handle] = self._render(info.hCursor)
        image, hot_x, hot_y = self._cache[handle]
        return CursorSnapshot(x, y, image, hot_x, hot_y)

    def _render(self, h_cursor):
        icon = ICONINFO()
        if not user32.GetIconInfo(h_cursor, ctypes.byref(icon)):
            return None, 0, 0
        hot_x, hot_y = icon.xHotspot, icon.yHotspot
        if icon.hbmMask:
            gdi32.DeleteObject(icon.hbmMask)
        if icon.hbmColor:
            gdi32.DeleteObject(icon.hbmColor)
        size = max(32, user32.GetSystemMetrics(13), user32.GetSystemMetrics(14))
        on_black = self._draw(h_cursor, size, 0x00)
        on_white = self._draw(h_cursor, size, 0xFF)
        if on_black is None or on_white is None:
            return None, hot_x, hot_y
        black = on_black[:, :, :3].astype(np.int16)
        white = on_white[:, :, :3].astype(np.int16)
        alpha = 255 - np.clip((white - black).max(axis=2), 0, 255)
        color = np.where(alpha[..., None] > 0, black * 255 // np.maximum(alpha[..., None], 1), 0)
        rgba = np.dstack([np.clip(color, 0, 255).astype(np.uint8), alpha.astype(np.uint8)])
        ys, xs = np.nonzero(alpha)
        if len(xs) == 0:
            return None, hot_x, hot_y
        return rgba, hot_x, hot_y

    @staticmethod
    def _draw(h_cursor, size, background):
        screen_dc = user32.GetDC(None)
        mem_dc = gdi32.CreateCompatibleDC(screen_dc)
        header = BITMAPINFOHEADER()
        header.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        header.biWidth = size
        header.biHeight = -size
        header.biPlanes = 1
        header.biBitCount = 32
        bits = ctypes.c_void_p()
        bitmap = gdi32.CreateDIBSection(screen_dc, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
        try:
            if not bitmap or not bits.value:
                return None
            old = gdi32.SelectObject(mem_dc, bitmap)
            ctypes.memset(bits, background, size * size * 4)
            user32.DrawIconEx(mem_dc, 0, 0, h_cursor, 0, 0, 0, None, DI_NORMAL)
            buffer = (ctypes.c_ubyte * (size * size * 4)).from_address(bits.value)
            pixels = np.frombuffer(buffer, dtype=np.uint8).reshape(size, size, 4).copy()
            gdi32.SelectObject(mem_dc, old)
            return pixels
        finally:
            if bitmap:
                gdi32.DeleteObject(bitmap)
            gdi32.DeleteDC(mem_dc)
            user32.ReleaseDC(None, screen_dc)
