"""Global hotkeys on Windows through RegisterHotKey."""

from __future__ import annotations

import ctypes
import threading
from collections.abc import Callable
from ctypes import wintypes

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

_MODS = {"alt": MOD_ALT, "ctrl": MOD_CONTROL, "control": MOD_CONTROL,
         "shift": MOD_SHIFT, "win": MOD_WIN}
_KEYS = {f"f{n}": 0x6F + n for n in range(1, 25)} | {
    "space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "insert": 0x2D,
    "delete": 0x2E, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "pause": 0x13, "scrolllock": 0x91,
}


def parse_hotkey(text: str) -> tuple[int, int]:
    """Turn ``"ctrl+alt+d"`` into (modifier flags, virtual key code)."""
    parts = [p.strip().lower() for p in text.split("+") if p.strip()]
    if not parts:
        raise ValueError("empty hotkey")
    *mods, key = parts
    flags = 0
    for mod in mods:
        if mod not in _MODS:
            raise ValueError(f"unknown modifier {mod!r} in hotkey {text!r}")
        flags |= _MODS[mod]
    if key in _KEYS:
        vk = _KEYS[key]
    elif len(key) == 1 and key.isalnum():
        vk = ord(key.upper())
    else:
        raise ValueError(f"unknown key {key!r} in hotkey {text!r}")
    return flags, vk


class HotkeyListener:
    """Runs a message loop on its own thread and calls back on each hotkey."""

    def __init__(self) -> None:
        self._bindings: list[tuple[int, int, Callable[[], object], str]] = []
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._ready = threading.Event()
        self.failed: list[str] = []

    def add(self, text: str, callback: Callable[[], object]) -> None:
        flags, vk = parse_hotkey(text)
        self._bindings.append((flags, vk, callback, text))

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="hotkeys", daemon=True)
        self._thread.start()
        self._ready.wait(5)

    def stop(self) -> None:
        if self._thread_id:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)

    def _run(self) -> None:
        user32 = ctypes.windll.user32
        self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        callbacks: dict[int, Callable[[], object]] = {}
        for index, (flags, vk, callback, text) in enumerate(self._bindings, start=1):
            if user32.RegisterHotKey(None, index, flags | MOD_NOREPEAT, vk):
                callbacks[index] = callback
            else:
                self.failed.append(text)
        self._ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and msg.wParam in callbacks:
                callbacks[msg.wParam]()
        for index in callbacks:
            user32.UnregisterHotKey(None, index)
