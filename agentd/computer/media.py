"""Pause and play what is really playing. The keyboard's play/pause key only switches between the two, and reaches
whichever app Windows picks; Windows itself knows which apps are playing and can pause exactly those."""
from __future__ import annotations

import re
import subprocess
import sys
from typing import List, Tuple

_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$as = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Wait-Result($op, $type) { $t = $as.MakeGenericMethod($type).Invoke($null, @($op)); [void]$t.Wait(4000); $t.Result }
$kind = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType=WindowsRuntime]
$manager = Wait-Result ($kind::RequestAsync()) $kind
if ('ACTION' -eq 'pause') {
  foreach ($s in $manager.GetSessions()) {
    if ("$($s.GetPlaybackInfo().PlaybackStatus)" -eq 'Playing') { "$(Wait-Result ($s.TryPauseAsync()) ([bool]))|$($s.SourceAppUserModelId)" }
  }
} else {
  $s = $manager.GetCurrentSession()
  if ($s) {
    if ("$($s.GetPlaybackInfo().PlaybackStatus)" -eq 'Playing') { "already|$($s.SourceAppUserModelId)" }
    else { "$(Wait-Result ($s.TryPlayAsync()) ([bool]))|$($s.SourceAppUserModelId)" }
  }
}
"""
_NAMES = {"spotify": "Spotify", "msedge": "Edge", "chrome": "Chrome", "vlc": "VLC", "zunemusic": "Media Player", "firefox": "Firefox"}


def _name(app: str) -> str:
    low = app.lower()
    return next((name for part, name in _NAMES.items() if part in low), re.split(r"[_!.\\]", app)[0] or "the player")


def _ask_windows(action: str) -> List[Tuple[str, str]]:
    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _SCRIPT.replace("ACTION", action)], capture_output=True,
                          text=True, errors="replace", timeout=20, stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    if done.returncode != 0:
        raise RuntimeError(done.stderr.strip()[:200] or "Windows did not say what is playing.")
    return [tuple(line.split("|", 1)) for line in done.stdout.split("\n") if "|" in line]  # type: ignore[misc]


def control(action: str) -> str:
    """action: "pause" or "play". Says what really happened."""
    if sys.platform != "win32":
        raise RuntimeError("This works on Windows only.")
    found = [(state.strip().lower(), _name(app.strip())) for state, app in _ask_windows(action)]
    worked = list(dict.fromkeys(name for state, name in found if state == "true"))
    if action == "pause":
        if not found:
            return "Nothing is playing."
        return f"Paused {' and '.join(worked)}." if worked else f"{found[0][1]} did not let me pause it."
    if not found:
        return "There is nothing to play yet. Tell me what you would like to hear."
    if found[0][0] == "already":
        return f"{found[0][1]} is already playing."
    return f"Playing again in {worked[0]}." if worked else f"{found[0][1]} did not start playing."
