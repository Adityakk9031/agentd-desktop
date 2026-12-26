"""Deleting so that it can be undone: files and folders go to the Recycle Bin (Trash on a Mac).

Windows itself asks the user when something is too big for the Recycle Bin and would be gone for good.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List

from agentd.computer import downloads

_DELETE, _UNDO, _NO_QUESTION, _NO_ERROR_BOX, _WARN_IF_GONE = 3, 0x40, 0x10, 0x400, 0x4000
_FIXED_DRIVE = 3


def bin_name() -> str:
    return "Recycle Bin" if sys.platform == "win32" else "Trash"


def too_much(path: Path) -> bool:
    """A drive, the home folder, what holds it, or one of its own folders such as Documents: never deleted as a whole."""
    home = Path.home().resolve()
    here = path.resolve()
    if here.parent == here or here == home or here in home.parents:
        return True
    return here.parent == home and here.is_dir() and here.name.lower() in {
        "desktop", "documents", "downloads", "music", "pictures", "videos", "movies", "appdata", "library", "onedrive"}


def recycle(paths: List[Path]) -> None:
    """Move these to the Recycle Bin. Raises OSError when that is not possible; then nothing is deleted another way."""
    if sys.platform == "win32":
        _windows(paths)
    elif sys.platform == "darwin":
        trash = Path.home() / ".Trash"
        for path in paths:
            shutil.move(str(path), str(downloads.free_path(trash / path.name)))
    else:
        done = subprocess.run(["gio", "trash", "--", *map(str, paths)], capture_output=True, text=True, timeout=120)
        if done.returncode:
            raise OSError(done.stderr.strip()[:300] or "The Trash could not be used.")


def _windows(paths: List[Path]) -> None:
    import ctypes
    from ctypes import wintypes

    for path in paths:
        if ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(path.anchor)) != _FIXED_DRIVE:
            raise OSError(f"{path.anchor} has no Recycle Bin (a USB stick or a network drive), so deleting '{path.name}' there would be for good.")

    class Operation(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", ctypes.c_void_p), ("pTo", ctypes.c_void_p),
                    ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL), ("hNameMappings", ctypes.c_void_p),
                    ("lpszProgressTitle", wintypes.LPCWSTR)]

    names = ctypes.create_unicode_buffer("\0".join(os.path.abspath(p) for p in paths) + "\0\0")
    job = Operation(None, _DELETE, ctypes.addressof(names), None, _UNDO | _NO_QUESTION | _NO_ERROR_BOX | _WARN_IF_GONE, False, None, None)
    shell = ctypes.WinDLL("shell32")
    code = shell.SHFileOperationW(ctypes.byref(job))
    if job.fAnyOperationsAborted:
        raise OSError("Not everything was deleted: it was cancelled.")
    if code:
        raise OSError(f"Windows could not move this to the Recycle Bin (code {code}). It may be open in another program.")
