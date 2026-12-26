"""Find and start installed Windows apps by the name a person would use.

The list comes from the Start menu (``Get-StartApps``: desktop programs and Store
apps alike), so an app starts directly and exactly, instead of typing its name
into Start search and hoping the first result is right.
"""

import json
import re
import subprocess
import sys
import threading
import time
from difflib import SequenceMatcher
from typing import Dict, Optional, Tuple

CACHE_SECONDS = 600
ALIASES = {
    "chrome": "google chrome", "edge": "microsoft edge", "calc": "calculator", "vs code": "visual studio code",
    "vscode": "visual studio code", "code": "visual studio code", "explorer": "file explorer", "files": "file explorer",
    "my computer": "file explorer", "this pc": "file explorer", "ms paint": "paint", "ms word": "word",
    "microsoft word": "word", "ms excel": "excel", "microsoft excel": "excel", "powershell": "windows powershell",
    "microsoft teams": "teams", "store": "microsoft store",
}

# Another app for the same service, when the usual one is not installed
STAND_INS = {"telegram": "unigram"}

_lock = threading.Lock()
_apps: Dict[str, str] = {}
_loaded = 0.0


def _read_start_menu() -> Dict[str, str]:
    command = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
               "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress")
    out = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command], capture_output=True,
                         timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.decode("utf-8", "replace")
    data = json.loads(out or "[]")
    return {a["Name"].strip(): a["AppID"] for a in (data if isinstance(data, list) else [data]) if a.get("Name") and a.get("AppID")}


def opens_with(ending: str) -> Optional[str]:
    """The app that opens files with this ending (".pdf"), or None: then Windows would ask "Pick an app" and wait."""
    if sys.platform != "win32" or not ending:
        return ""
    import ctypes
    from ctypes import wintypes

    def ask(what: int) -> str:
        size, text = wintypes.DWORD(1024), ctypes.create_unicode_buffer(1024)
        ignore_unknown = 0x40
        done = ctypes.windll.shlwapi.AssocQueryStringW(ignore_unknown, what, ending, None, text, ctypes.byref(size))
        return text.value if done == 0 else ""

    program, name = ask(2), ask(4)
    if program.lower().endswith("openwith.exe") or not (program or name):
        return None
    return name or program


def known_now() -> Dict[str, str]:
    """What installed() found last, without waiting for it. Empty before the first time."""
    return dict(_apps or {})


def installed() -> Dict[str, str]:
    """Start menu name -> app id. Empty when it cannot be read."""
    global _apps, _loaded
    if sys.platform != "win32":
        return {}
    with _lock:
        if not _apps or time.monotonic() - _loaded > CACHE_SECONDS:
            try:
                _apps = _read_start_menu()
            except Exception:
                pass
            _loaded = time.monotonic()
        return dict(_apps)


def _plain(text: str) -> str:
    return re.sub(r"[^\w+]+", " ", text.casefold()).strip()


def find(name: str, apps: Optional[Dict[str, str]] = None) -> Optional[Tuple[str, str]]:
    """(Start menu name, app id) for a spoken or typed app name; None when it is unknown or ambiguous."""
    apps = installed() if apps is None else apps
    wanted = _plain(re.sub(r"\s+(app|application|program)$", "", name.strip(), flags=re.I))
    if not wanted:
        return None
    plain = {}
    for title, app_id in apps.items():
        plain.setdefault(_plain(title), (title, app_id))
    for candidate in dict.fromkeys((wanted, ALIASES.get(wanted, wanted))):
        if candidate in plain:
            return plain[candidate]
    # "photoshop" -> "Adobe Photoshop 2026", but never guess between two different apps
    words = ALIASES.get(wanted, wanted).split()
    hits = [value for title, value in plain.items()
            if all(w in title.split() for w in words) and not re.search(r"\b(uninstall|help|readme|website|manual)\b", title)]
    if len(hits) == 1:
        return hits[0]
    if hits:
        return None
    if STAND_INS.get(wanted) in plain:
        return plain[STAND_INS[wanted]]
    if len(wanted) < 5:
        return None
    # Speech is sometimes heard slightly wrong ("node pad"): take a clear near-match only
    scores = sorted(((SequenceMatcher(None, wanted.replace(" ", ""), title.replace(" ", "")).ratio(), title) for title in plain), reverse=True)
    if scores and scores[0][0] >= 0.84 and (len(scores) == 1 or scores[0][0] - scores[1][0] >= 0.05):
        return plain[scores[0][1]]
    return None


def near(name: str) -> list:
    """Installed apps that may be meant by a name find() does not know or finds twice."""
    words = [w for w in _plain(name).split() if len(w) > 2]
    return [title for title in installed() if any(w in _plain(title).split() for w in words)][:6]


def start(app_id: str) -> None:
    subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
