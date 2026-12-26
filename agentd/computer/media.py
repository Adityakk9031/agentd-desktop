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
[Console]::OutputEncoding = [Text.Encoding]::UTF8
if ('ACTION' -eq 'now') {
  $about = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties, Windows.Media.Control, ContentType=WindowsRuntime]
  foreach ($s in $manager.GetSessions()) {
    if ("$($s.GetPlaybackInfo().PlaybackStatus)" -eq 'Playing') { $m = Wait-Result ($s.TryGetMediaPropertiesAsync()) $about; "True|$($s.SourceAppUserModelId)|$($m.Title) by $($m.Artist)" }
  }
} elseif ('ACTION' -in 'next', 'previous') {
  $about = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties, Windows.Media.Control, ContentType=WindowsRuntime]
  $s = @($manager.GetSessions() | Where-Object { "$($_.GetPlaybackInfo().PlaybackStatus)" -eq 'Playing' })[0]
  if (-not $s) { $s = $manager.GetCurrentSession() }
  if ($s) {
    $was = (Wait-Result ($s.TryGetMediaPropertiesAsync()) $about).Title; $now = $was; $state = 'False'
    $played = "$($s.GetPlaybackInfo().PlaybackStatus)" -eq 'Playing'
    # "Previous" first goes to the start of the same song; so does "next" while Spotify still fills its queue. The second time it moves.
    foreach ($try in 1..2) {
      $did = if ('ACTION' -eq 'next') { Wait-Result ($s.TrySkipNextAsync()) ([bool]) } else { Wait-Result ($s.TrySkipPreviousAsync()) ([bool]) }
      if (-not $did) { break }
      $state = 'Same'
      foreach ($i in 1..10) {
        Start-Sleep -Milliseconds 150
        $m = Wait-Result ($s.TryGetMediaPropertiesAsync()) $about
        if ($m.Title -and $m.Title -ne $was) { $state = 'True'; $now = $m.Title; break }
      }
      if ($state -eq 'True') { break }
    }
    if ($state -eq 'Same' -and $played) { [void](Wait-Result ($s.TryPlayAsync()) ([bool])) }  # a song without a next one stops there
    "$state|$($s.SourceAppUserModelId)|$now"
  }
} elseif ('ACTION' -eq 'pause') {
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
                          text=True, encoding="utf-8", errors="replace", timeout=20, stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    if done.returncode != 0:
        raise RuntimeError(done.stderr.strip()[:200] or "Windows did not say what is playing.")
    return [tuple(line.split("|", 1)) for line in done.stdout.split("\n") if "|" in line]  # type: ignore[misc]


def playing_in(app: str) -> str:
    """The song this app plays now, "" when it plays nothing."""
    return next((song.strip()[:160] for name, _, song in (rest.partition("|") for _, rest in _ask_windows("now")) if app in name.lower()), "")


def skip(which: str) -> str:
    """which: "next" or "previous". Says which song plays then, as Windows sees it."""
    if sys.platform != "win32":
        raise RuntimeError("This works on Windows only.")
    found = _ask_windows(which)
    if not found:
        return "Nothing is playing."
    state, (app, _, song) = found[0][0].strip().lower(), found[0][1].partition("|")
    song = song.strip()[:120]
    if state == "true":
        return f"Now: {song}."
    if state == "same":
        return f"{_name(app.strip())} started {song or 'the same song'} again; there is no {which} song."
    return f"{_name(app.strip())} has no {which} song now."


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
