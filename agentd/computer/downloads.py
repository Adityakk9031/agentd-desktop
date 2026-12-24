"""Files that come from the internet: where they go, what they are called, and how Windows is told where they came from."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Optional
from urllib.parse import unquote, urlparse

from agentd.computer.safety import workspace

MAX_DOWNLOAD = 2_000_000_000  # bytes
# Opening one of these runs it
PROGRAMS = {".exe", ".msi", ".msix", ".appx", ".bat", ".cmd", ".com", ".scr", ".ps1", ".vbs", ".js", ".jse", ".wsf", ".hta", ".lnk", ".reg",
            ".jar", ".dmg", ".pkg", ".sh", ".deb", ".rpm", ".appimage", ".iso", ".img"}
_RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)$", re.IGNORECASE)


def folder() -> Path:
    chosen = os.getenv("AGENTD_DOWNLOADS")
    if chosen:
        return Path(chosen).expanduser().resolve()
    usual = Path.home() / "Downloads"
    return usual if usual.is_dir() else workspace()


def safe_name(name: str) -> str:
    """A plain file name: a website must not choose the folder, or a name Windows cannot hold."""
    name = re.split(r"[\\/]", unquote(name or ""))[-1]
    name = re.sub(r'[<>:"|?*\x00-\x1f\u202a-\u202e\u2066-\u2069]', "_", name).strip(" .")  # also signs that hide the real ending
    stem, dot, ending = name.rpartition(".")
    if len(name) > 150:
        name = f"{stem[:140]}{dot}{ending[:9]}" if stem else name[:150]
    if not name or _RESERVED.match(name.split(".")[0]):
        name = f"download-{name}" if name else "download"
    return name


def name_from(url: str, disposition: str = "") -> str:
    found = re.search(r"filename\*\s*=\s*[\w-]*'[^']*'([^;]+)", disposition, re.IGNORECASE) or re.search(
        r'filename\s*=\s*"?([^";]+)', disposition, re.IGNORECASE)
    return safe_name(found.group(1) if found else urlparse(url).path)


def free_path(path: Path) -> Path:
    """The same path, or 'name (1).pdf' when that is taken: a download never replaces a file."""
    number, wanted = 0, path
    while path.exists():
        number += 1
        path = wanted.with_name(f"{wanted.stem} ({number}){wanted.suffix}")
    return path


def warning(path: Path) -> str:
    return ("\nThis is a program: opening it can change this computer. Keep it only if you trust this site."
            if path.suffix.lower() in PROGRAMS else "")


def size_text(size: Optional[int]) -> str:
    if not size:
        return "unknown"
    return f"{size / 1e6:.1f} MB" if size >= 100_000 else f"{max(1, round(size / 1000))} KB"


def mark_from_web(path: Path, url: str) -> None:
    """Windows then warns before a downloaded program runs, as it does for a browser's downloads."""
    if sys.platform != "win32":
        return
    try:
        with open(f"{path}:Zone.Identifier", "w", encoding="utf-8") as stream:
            stream.write(f"[ZoneTransfer]\nZoneId=3\nHostUrl={urlparse(url).scheme}://{urlparse(url).netloc}/\n")
    except OSError:  # a disk that cannot hold the mark
        pass
