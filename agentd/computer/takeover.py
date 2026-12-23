"""You can always take the computer back.

While a task is using desktop apps, agentd listens for *your* mouse and keyboard
(input it sends itself is marked by Windows as injected and ignored):

- Use the mouse or keyboard and the agent waits until you have been still for a
  moment. Text it was in the middle of typing stops there.
- Press Esc twice within a second and the task stops at once.

Input that goes to agentd's own windows (answering a question, typing the next
message) does not count. Nothing is recorded: only the time of the last input and
whether Esc was pressed are kept, and never which other key it was.

Freefall (MIT) and DeskDive (MIT / Apache-2.0) work this way; the hook set-up below
follows Freefall's. Windows only; elsewhere the functions do nothing.
Set AGENTD_TAKEOVER=0 to switch it off.
"""

import asyncio
import os
import sys
import threading
import time
from typing import Callable, List, Optional

IDLE_SECONDS = 1.2        # how long you must be still before the agent goes on
MAX_WAIT_SECONDS = 45     # after this the agent is told you are busy, instead of waiting for ever
DOUBLE_ESC_SECONDS = 1.0
MOVE_DEADBAND = 14        # pixels; a nudged desk is not a takeover
ESC = 0x1B


class UserTookOver(Exception):
    """You used the mouse or keyboard while the agent was acting."""


def enabled() -> bool:
    return sys.platform == "win32" and os.getenv("AGENTD_TAKEOVER", "1") not in ("0", "false", "no")


class Takeover:
    def __init__(self, clock: Callable[[], float] = time.monotonic, own_window: Optional[Callable[[], bool]] = None):
        self.clock = clock
        self.own_window = own_window or _agentd_in_front
        self.last_input: Optional[float] = None
        self._last_esc: Optional[float] = None
        self._anchor = None               # where the pointer rested, to measure real movement
        self._anchor_time = 0.0
        self._stoppers: List[Callable[[], None]] = []
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._thread_id: Optional[int] = None

    # --- events from the hook (or a test)

    def handle(self, kind: str, injected: bool, key: Optional[int] = None, point=None) -> None:
        """One input event. kind: "key", "button", "wheel" or "move"."""
        if injected:
            return
        now = self.clock()
        if kind == "key" and key == ESC:  # stopping works from anywhere, agentd's own windows included
            if self._last_esc is not None and now - self._last_esc <= DOUBLE_ESC_SECONDS:
                self._last_esc = None
                self._stop_all()
            else:
                self._last_esc = now
        elif kind == "key":
            self._last_esc = None
        if kind == "move":
            if self._anchor is None or now - self._anchor_time > 1.0:
                self._anchor, self._anchor_time = point, now
                return
            if abs(point[0] - self._anchor[0]) + abs(point[1] - self._anchor[1]) < MOVE_DEADBAND:
                return
            self._anchor, self._anchor_time = point, now
        if self.own_window():
            return
        self.last_input = now

    def _stop_all(self) -> None:
        with self._lock:
            stoppers = list(self._stoppers)
        for stop in stoppers:
            try:
                stop()
            except Exception:
                pass

    # --- used by the desktop tools

    def used_since(self, moment: float) -> bool:
        return self.last_input is not None and self.last_input > moment

    def check(self, since: float) -> None:
        if self.used_since(since):
            raise UserTookOver("The user started using the mouse or keyboard, so this stopped part-way.")

    async def wait_until_idle(self) -> bool:
        """Wait while you are using the computer. False if you still are after MAX_WAIT_SECONDS."""
        deadline = self.clock() + MAX_WAIT_SECONDS
        while self.last_input is not None and self.clock() - self.last_input < IDLE_SECONDS:
            if self.clock() > deadline:
                return False
            await asyncio.sleep(0.1)
        return True

    # --- listening only while a task uses the desktop

    def watch(self, stop: Callable[[], None]) -> None:
        """Start listening for this task; ``stop`` is called on a double Esc."""
        with self._lock:
            if stop not in self._stoppers:
                self._stoppers.append(stop)
            start = enabled() and self._thread is None
            if start:
                self._thread = threading.Thread(target=self._run, name="agentd-takeover", daemon=True)
                self._thread.start()

    def unwatch(self, stop: Callable[[], None]) -> None:
        with self._lock:
            if stop in self._stoppers:
                self._stoppers.remove(stop)
            if self._stoppers or self._thread is None:
                return
            thread_id, self._thread, self._thread_id = self._thread_id, None, None
            self.last_input = self._last_esc = self._anchor = None
        if thread_id:
            import ctypes

            ctypes.windll.user32.PostThreadMessageW(thread_id, 0x0012, 0, 0)  # WM_QUIT

    def _run(self) -> None:
        try:
            _listen(self)
        except Exception:  # no takeover then, but the task itself still works
            pass


def _agentd_in_front() -> bool:
    if sys.platform != "win32":
        return False
    import ctypes

    user32 = ctypes.windll.user32
    title = ctypes.create_unicode_buffer(64)
    user32.GetWindowTextW(ctypes.c_void_p(user32.GetForegroundWindow()), title, 64)
    return title.value.strip().lower() == "agentd"


def _listen(takeover: Takeover) -> None:
    """Low-level hooks on this thread. They only look; every event is passed on unchanged."""
    import ctypes
    from ctypes import wintypes

    class Key(ctypes.Structure):
        _fields_ = [("vk", wintypes.DWORD), ("scan", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]

    class Mouse(ctypes.Structure):
        _fields_ = [("pt", wintypes.POINT), ("data", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]

    HOOK = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOK, wintypes.HINSTANCE, wintypes.DWORD]
    user32.SetWindowsHookExW.restype = wintypes.HANDLE
    user32.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
    user32.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    user32.CallNextHookEx.restype = ctypes.c_ssize_t
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE

    LLKHF_INJECTED, LLMHF_INJECTED = 0x10, 0x01
    BUTTONS, WHEELS = (0x0201, 0x0204, 0x0207, 0x020B), (0x020A, 0x020E)

    def on_key(code, wparam, lparam):
        if code >= 0 and wparam in (0x0100, 0x0104):  # key down
            try:
                info = Key.from_address(lparam)
                takeover.handle("key", bool(info.flags & LLKHF_INJECTED), key=ESC if info.vk == ESC else None)
            except Exception:
                pass
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def on_mouse(code, wparam, lparam):
        kind = "move" if wparam == 0x0200 else "button" if wparam in BUTTONS else "wheel" if wparam in WHEELS else ""
        if code >= 0 and kind:
            try:
                info = Mouse.from_address(lparam)
                takeover.handle(kind, bool(info.flags & LLMHF_INJECTED), point=(info.pt.x, info.pt.y))
            except Exception:
                pass
        return user32.CallNextHookEx(None, code, wparam, lparam)

    message = wintypes.MSG()
    user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)  # gives this thread a message queue
    callbacks = (HOOK(on_key), HOOK(on_mouse))  # keep references while the hooks are set
    module = kernel32.GetModuleHandleW(None)
    hooks = [h for h in (user32.SetWindowsHookExW(13, callbacks[0], module, 0),
                         user32.SetWindowsHookExW(14, callbacks[1], module, 0)) if h]
    me = threading.current_thread()
    with takeover._lock:
        wanted = takeover._thread is me
        if wanted:
            takeover._thread_id = kernel32.GetCurrentThreadId()
    try:
        while wanted and user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            pass
    finally:
        for hook in hooks:
            user32.UnhookWindowsHookEx(hook)


takeover = Takeover()
