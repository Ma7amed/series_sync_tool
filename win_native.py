"""Small Windows integrations for the app window (plain ctypes, no extra packages):
taskbar progress, taskbar flashing, finding our window, and the Windows light/dark setting.
Everything here is cosmetic: on other systems, or if a call fails, it quietly does nothing."""
import ctypes
import logging
import os
import queue
import threading
from ctypes import wintypes

IS_WINDOWS = os.name == "nt"
log = logging.getLogger("seriessync.win")


def main_window(pid: int, title: str):
    """Handle of the visible top-level window of process `pid` with this title (or None)."""
    if not IS_WINDOWS:
        return None
    u32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        owner = wintypes.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and u32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(256)
            u32.GetWindowTextW(hwnd, buf, 256)
            if buf.value == title:
                found.append(hwnd)
                return False
        return True
    u32.EnumWindows(each, 0)
    return found[0] if found else None


def is_foreground(hwnd) -> bool:
    return bool(IS_WINDOWS and hwnd and ctypes.windll.user32.GetForegroundWindow() == hwnd)


class _FLASHWINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.DWORD),
                ("uCount", wintypes.UINT), ("dwTimeout", wintypes.DWORD)]


def flash_until_focused(hwnd):
    """Flash the taskbar button until the user switches to the window (like a finished download)."""
    if not (IS_WINDOWS and hwnd):
        return
    info = _FLASHWINFO(ctypes.sizeof(_FLASHWINFO), hwnd, 0x2 | 0xC, 0, 0)  # FLASHW_TRAY | FLASHW_TIMERNOFG
    ctypes.windll.user32.FlashWindowEx(ctypes.byref(info))


def windows_uses_light_theme() -> bool:
    if not IS_WINDOWS:
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return bool(winreg.QueryValueEx(k, "AppsUseLightTheme")[0])
    except OSError:
        return True


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]

    @classmethod
    def parse(cls, s: str):
        g = cls()
        ctypes.oledll.ole32.CLSIDFromString(s, ctypes.byref(g))
        return g


class TaskbarProgress:
    """The green progress bar on the app's taskbar button (ITaskbarList3).
    COM wants its own thread, so calls are queued to one worker thread."""
    NONE, INDETERMINATE, NORMAL, ERROR, PAUSED = 0, 1, 2, 4, 8

    def __init__(self):
        self._q = queue.Queue()
        if IS_WINDOWS:
            threading.Thread(target=self._run, daemon=True, name="taskbar").start()

    def set(self, hwnd, state: int, done: int = 0, total: int = 0):
        if IS_WINDOWS and hwnd:
            self._q.put((hwnd, state, done, total))

    def _run(self):
        try:
            ctypes.oledll.ole32.CoInitialize(None)
            obj = ctypes.c_void_p()
            ctypes.oledll.ole32.CoCreateInstance(
                ctypes.byref(_GUID.parse("{56FDF344-FD6D-11d0-958A-006097C9A090}")), None, 1,  # CLSCTX_INPROC_SERVER
                ctypes.byref(_GUID.parse("{EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF}")), ctypes.byref(obj))
            vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents

            def method(index, *argtypes):
                return ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *argtypes)(vtbl[index])
            hr_init = method(3)
            set_value = method(9, wintypes.HWND, ctypes.c_ulonglong, ctypes.c_ulonglong)
            set_state = method(10, wintypes.HWND, ctypes.c_int)
            hr_init(obj)
        except Exception:
            log.exception("Taskbar progress unavailable")
            return
        while True:
            hwnd, state, done, total = self._q.get()
            try:
                set_state(obj, hwnd, state)
                if state in (self.NORMAL, self.ERROR, self.PAUSED) and total:
                    set_value(obj, hwnd, done, total)
                log.debug("taskbar state %s %s/%s on %s", state, done, total, hwnd)
            except Exception:
                log.exception("Taskbar progress")
