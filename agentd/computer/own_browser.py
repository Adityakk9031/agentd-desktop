"""The user's own Edge or Chrome, with their sign-ins, instead of a separate browser that is signed in nowhere.

Uses the switch both browsers have for this since version 144: "Allow remote debugging for this browser instance" on
edge://inspect/#remote-debugging. The user turns it on, and the browser asks them "Allow remote debugging?" whenever
agentd connects. Only the user may do either: see the guards in desktop.py and safety.py.
The way to find a running browser follows Chrome DevTools MCP (Apache-2.0); no code was copied.
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

SETTING = "AGENTD_OWN_BROWSER"  # "edge", "chrome", or empty for the separate browser
ALLOW_SECONDS = 120             # how long the user has to press Allow


@dataclass(frozen=True)
class Browser:
    id: str
    name: str
    switch_page: str
    programs: tuple
    data: tuple


def _home(*parts: str) -> str:
    return str(Path.home().joinpath(*parts))


def _known() -> Dict[str, Browser]:
    local = os.getenv("LOCALAPPDATA") or _home("AppData", "Local")
    files = [os.getenv(n) or d for n, d in (("ProgramFiles(x86)", "C:/Program Files (x86)"), ("ProgramFiles", "C:/Program Files"))] + [local]
    if sys.platform == "win32":
        edge = tuple(f"{f}/Microsoft/Edge/Application/msedge.exe" for f in files), (f"{local}/Microsoft/Edge/User Data",)
        chrome = tuple(f"{f}/Google/Chrome/Application/chrome.exe" for f in files), (f"{local}/Google/Chrome/User Data",)
    elif sys.platform == "darwin":
        support = _home("Library", "Application Support")
        edge = ("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",), (f"{support}/Microsoft Edge",)
        chrome = ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",), (f"{support}/Google/Chrome",)
    else:
        edge = ("/usr/bin/microsoft-edge", "/usr/bin/microsoft-edge-stable"), (_home(".config", "microsoft-edge"),)
        chrome = ("/usr/bin/google-chrome", "/usr/bin/google-chrome-stable"), (_home(".config", "google-chrome"),)
    return {"edge": Browser("edge", "Microsoft Edge", "edge://inspect/#remote-debugging", *edge),
            "chrome": Browser("chrome", "Google Chrome", "chrome://inspect/#remote-debugging", *chrome)}


class NotReady(RuntimeError):
    """The user's browser cannot be used yet, with what they have to do."""


def chosen() -> Optional[Browser]:
    return _known().get(os.getenv(SETTING, "").strip().lower())


def program(browser: Browser) -> Optional[str]:
    return next((p for p in browser.programs if os.path.isfile(p)), None)


def switched_on(browser: Browser) -> bool:
    """Whether the user has turned the switch on. Reads only that one setting."""
    for folder in browser.data:
        try:
            state = json.loads((Path(folder) / "Local State").read_text(encoding="utf-8"))
            return bool(state["devtools"]["remote_debugging"]["user-enabled"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return False


def address(browser: Browser) -> Optional[str]:
    """Where the running browser listens, or None. The file stays behind after a crash, so the port is tried too."""
    for folder in browser.data:
        try:
            port, path = (Path(folder) / "DevToolsActivePort").read_text(encoding="ascii").split("\n")[:2]
            if not re.fullmatch(r"/devtools/browser/[\w-]+", path.strip()) or not 0 < int(port) < 65536:
                continue
            with socket.create_connection(("127.0.0.1", int(port)), timeout=1):
                return f"ws://127.0.0.1:{int(port)}{path.strip()}"
        except (OSError, ValueError):
            continue
    return None


def steps(browser: Browser) -> List[str]:
    return [f"In {browser.name}, open {browser.switch_page}",
            'Tick "Allow remote debugging for this browser instance".',
            f'When agentd first uses it, {browser.name} asks "Allow remote debugging?". Press Allow.']


def find(browser: Browser) -> str:
    """The address of the user's browser; starts the browser if it is closed. Raises NotReady with what is missing."""
    if not program(browser):
        raise NotReady(f"{browser.name} is not installed on this computer.")
    found = address(browser)
    if found:
        return found
    if not switched_on(browser):
        raise NotReady(f"agentd may not use the user's own {browser.name} yet. Ask the user to do this, once: open {browser.switch_page} in "
                       f'{browser.name} and tick "Allow remote debugging for this browser instance". Only the user may do this. '
                       "Or they can choose the separate browser under Tools.")
    subprocess.Popen([program(browser)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    end = time.monotonic() + 20
    while time.monotonic() < end:
        time.sleep(0.4)
        found = address(browser)
        if found:
            return found
    raise NotReady(f"{browser.name} does not answer. Ask the user to close all its windows, open it again, and try once more.")


def status() -> Dict[str, Any]:
    """For the Tools page."""
    now = chosen()
    return {"use": now.id if now else "", "browsers": [
        {"id": b.id, "name": b.name, "installed": bool(program(b)), "switched_on": switched_on(b), "running": address(b) is not None,
         "switch_page": b.switch_page, "steps": steps(b)} for b in _known().values()]}


def choose(browser_id: str, env_path: Optional[Path] = None) -> None:
    from dotenv import set_key

    from agentd.models.settings import env_file_path

    if browser_id and browser_id not in _known():
        raise ValueError("Unknown browser.")
    path = Path(env_path) if env_path else env_file_path()
    path.touch(exist_ok=True)
    set_key(str(path), SETTING, browser_id, quote_mode="never")
    os.environ[SETTING] = browser_id
