"""Instant commands: plain requests done on the spot, without asking an AI.

"Open Notepad", "scroll down", "volume up", "new tab": there is nothing to think
about, so agentd does them at once, with no key, no cost and no waiting. Anything
with more to it ("open the report and fix the totals") goes to the agent as before.

What is matched is what the user literally said, so it is not asked about again.
The list is short on purpose: nothing here deletes, sends, pays or runs a command,
and the fixed rules (no password boxes, no security windows) still apply. Closing
only asks the app to close, as its X button does, so it can still offer to save.

Freefall and Opensky (both MIT) have the same idea; the grammar here is our own.
Set AGENTD_INSTANT=0 to switch it off.
"""

import asyncio
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote, quote_plus, urlparse

from agentd.computer import apps, desktop, sounds
from agentd.computer.safety import Blocked


@dataclass(frozen=True)
class Instant:
    kind: str       # app | site | search | folder | scroll | keys | type | media | window | switch | close | tab | screenshot | playing | song
    value: str
    amount: int = 0


# These act on whatever window is in front, so they only make sense from the
# floating bar or by voice; in the chat window "undo" means something else.
IN_FRONT = {"scroll", "keys", "type", "window", "search", "close", "tab"}

SITES = {
    "youtube": "https://www.youtube.com", "google": "https://www.google.com", "gmail": "https://mail.google.com",
    "github": "https://github.com", "whatsapp web": "https://web.whatsapp.com", "chatgpt": "https://chatgpt.com",
    "linkedin": "https://www.linkedin.com", "google maps": "https://maps.google.com", "google drive": "https://drive.google.com",
    "google calendar": "https://calendar.google.com", "amazon": "https://www.amazon.com", "flipkart": "https://www.flipkart.com",
    "netflix": "https://www.netflix.com", "wikipedia": "https://www.wikipedia.org", "reddit": "https://www.reddit.com",
}
# Opened as a website when the app itself is not installed
WEB_APPS = {
    "spotify": "https://open.spotify.com", "whatsapp": "https://web.whatsapp.com", "telegram": "https://web.telegram.org",
    "instagram": "https://www.instagram.com", "facebook": "https://www.facebook.com", "discord": "https://discord.com/app",
    "slack": "https://app.slack.com", "notion": "https://www.notion.so", "outlook": "https://outlook.live.com",
    "x": "https://x.com", "twitter": "https://x.com", "canva": "https://www.canva.com", "figma": "https://www.figma.com",
}
SEARCH = {
    "google": "https://www.google.com/search?q=", "youtube": "https://www.youtube.com/results?search_query=",
    "amazon": "https://www.amazon.com/s?k=", "flipkart": "https://www.flipkart.com/search?q=",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search=", "github": "https://github.com/search?q=",
    "spotify": "https://open.spotify.com/search/", "google maps": "https://www.google.com/maps/search/", "maps": "https://www.google.com/maps/search/",
}
BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe"}
FOLDERS = ("downloads", "documents", "desktop", "pictures", "music", "videos")
KEYS = {
    r"(?:reopen|restore)(?: the)?(?: last| closed)* tab": "{Ctrl}{Shift}t",
    r"(?:open )?(?:a )?new tab": "{Ctrl}t", r"next tab": "{Ctrl}{Tab}", r"(?:previous|last) tab": "{Ctrl}{Shift}{Tab}",
    r"go back|back": "{Alt}{Left}", r"go forward": "{Alt}{Right}", r"(?:refresh|reload)(?: (?:the |this )?page)?": "{Ctrl}r",
    r"undo(?: that| it)?": "{Ctrl}z", r"redo(?: that| it)?": "{Ctrl}y", r"copy(?: that| it| this)?": "{Ctrl}c",
    r"paste(?: that| it)?(?: here)?": "{Ctrl}v", r"select all": "{Ctrl}a", r"save(?: it| this| the file)?": "{Ctrl}s",
    r"zoom in": "{Ctrl}{Add}", r"zoom out": "{Ctrl}{Subtract}",
    r"(?:scroll|go) to (?:the )?top": "{Ctrl}{Home}", r"(?:scroll|go) to (?:the )?bottom": "{Ctrl}{End}",
    r"(?:press )?escape": "{Esc}",
}
MEDIA = {
    r"(?:turn (?:the )?)?volume up|louder|(?:turn it|sound) up|a+wa+[zj] (?:badha|barha)o|आवा[जज़]़? (?:बढ़ाओ|बढ़ाओ|बढाओ|तेज़? करो)": ("volume up", 0xAF, 4),
    r"(?:turn (?:the )?)?volume down|quieter|(?:turn it|sound) down|a+wa+[zj] kam karo|आवा[जज़]़? (?:कम|धीमी) करो": ("volume down", 0xAE, 4),
    r"(?:un)?mute?(?: the (?:sound|volume))?": ("mute", 0xAD, 1),
    r"(?:(?:play|go to) )?(?:the )?next (?:song|track)|skip(?: (?:this|the))? (?:song|track)|agla (?:gaana|gana)(?: (?:chalao|bajao))?|अगला गाना(?: (?:चलाओ|बजाओ))?":
        ("next track", 0xB0, 1),
    r"(?:(?:play|go (?:back )?to) )?(?:the )?previous (?:song|track)|(?:pichla|pichhla) (?:gaana|gana)(?: (?:chalao|bajao))?|पिछला गाना(?: (?:चलाओ|बजाओ))?":
        ("previous track", 0xB1, 1),
}
WINDOW = {
    r"minimi[sz]e(?: (?:this|that|the|it)(?: window)?)?": "minimise", r"maximi[sz]e(?: (?:this|that|the|it)(?: window)?)?": "maximise",
    r"(?:move|put|snap)(?: (?:this|it|the window))? (?:to the )?left": "left",
    r"(?:move|put|snap)(?: (?:this|it|the window))? (?:to the )?right": "right",
    r"show (?:me )?(?:the )?desktop": "show desktop",
}
# Words that show there is more to the request than one plain command
_MORE = re.compile(r"\b(and|then|with|for|from|about|after|before|until|so|that|which|if|aur|phir)\b|[,;:?\n]", re.I)
_POLITE = re.compile(r"^(?:(?:hey |ok |okay )?agentd[, ]+|please |can you |could you |zara )+", re.I)
# Common endings only: "open readme.md" or "open report.pdf" is a file, not a website
_DOMAIN = re.compile(r"^(?:https?://)?(?:[a-z0-9-]+\.)+(?:com|org|net|in|io|dev|ai|app|co|uk|edu|gov|info|tv|me|us|eu|de|fr)/?$", re.I)


def enabled() -> bool:
    return os.getenv("AGENTD_INSTANT", "1") not in ("0", "false", "no")


# How the plain commands are said, to find the one a misheard sentence was meant to be. Closing needs a closer match.
_PHRASES = ("new tab", "next tab", "previous tab", "scroll down", "scroll up", "volume up", "volume down", "mute", "pause the music", "play the music",
            "next song", "previous song", "take a screenshot", "minimise this window", "maximise this window", "go back", "gaana band karo")
_CLOSING = ("close this tab", "close this window")
# Real names that sound like something else here. When they are not installed, the agent says so instead of opening that.
_OTHER_APPS = {"photoshop", "excel", "word", "powerpoint", "zoom", "steam", "firefox", "teams", "blender", "obs", "vlc", "access", "premiere", "illustrator"}


_WAKE = re.compile(r"^\W*(?:hey|hi|hello|ok|okay|hay)\W+agent[\s-]*(?:d|dee|di|de|t|tea|the)?\b[\s,.!?:-]*", re.I)


def _names() -> List[str]:
    short = [re.sub(r"^(google|microsoft|windows) ", "", name, flags=re.I) for name in apps.known_now()]
    return [*short, *WEB_APPS, *SITES, *FOLDERS]


def heard_as(text: str) -> str:
    """A spoken sentence with a misheard name or plain command put right: "Open Spotty Pie." -> "open Spotify".
    Anything else comes back unchanged; longer requests are for the agent, which knows that words can be misheard."""
    said = _WAKE.sub("", (text or "").strip())
    plain = re.sub(r"\s+", " ", _POLITE.sub("", said)).rstrip(".!?। ").strip()
    one = re.sub(r"^(open|close|play|pause|search|scroll|volume|new|next|previous|go), ", r"\1 ", plain, flags=re.I)  # "Open, Notepad."
    text, plain = (one if one != plain else text), one
    if not plain or re.search(r"[,;:?\n]", plain) or (len(plain.split()) > 4 and _MORE.search(plain.casefold())):
        return text
    hindi = re.fullmatch(r"(.+?) (?:को )?(?:खोलो|खोल दो|खोलिए|ओपन करो|चालू करो)", plain)
    if hindi and len(hindi[1].split()) <= 3:
        found = sounds.meant(hindi[1], _names(), 0.6)
        return f"open {found}" if found else text
    opened = re.fullmatch(r"(open|launch|start)(?: up)?(?: the| my)? (.+)", plain, re.I)
    if opened and len(opened[2].split()) <= 3 and not re.match(r"(a|an|new|this|that|it)\b", opened[2], re.I):
        name = opened[2].strip()
        if name.casefold() in SITES or name.casefold() in FOLDERS or name.casefold() in WEB_APPS or apps.find(name, apps.known_now() or None):
            return text
        found = None if name.casefold() in _OTHER_APPS else sounds.meant(name, _names())
        return f"open {found}" if found else text
    if len(plain.split()) > 4:
        return text
    if re.match(r"close (this|the|that)\b", plain, re.I):
        return sounds.meant(plain, _CLOSING, 0.86, 0.08) or text
    return text if match(plain) else sounds.meant(plain, _PHRASES, 0.76, 0.05) or text


def match(text: str, in_front: bool = True) -> Optional[Instant]:
    """The instant command this is, or None when it is for the agent."""
    said = (text or "").strip()
    if not said or len(said) > 300 or "\n" in said:
        return None
    said = re.sub(r"[, ]+please[.!]*$", "", _POLITE.sub("", said), flags=re.I).strip()

    typed = re.fullmatch(r"type\s+(.+)", said, re.I)
    if typed:
        body = typed[1].strip()
        quoted = re.fullmatch(r"[\"“'](.+)[\"”']", body)
        # Unquoted words are typed only when they cannot be a request ("type a reply to Anna")
        if quoted or not (_MORE.search(body) or re.match(r"(a|an|the|my|some|this|in|into|to)\b", body, re.I)):
            return Instant("type", quoted[1] if quoted else body) if in_front else None
        return None

    plain = re.sub(r"\s+", " ", said).rstrip(".!। ").strip()
    low = plain.casefold()
    search = _search(plain) if in_front else None
    if search:
        return search
    if _MORE.search(low):
        return None

    found = _playing(low) or _song(plain) or _open(plain) or _close(plain) or _scroll(low) or _fixed(low)
    return found if found and (in_front or found.kind not in IN_FRONT) else None


def is_complete(text: str) -> bool:
    """Whether what was said so far is a whole command, so there is no need to wait for more words."""
    command = match(text)
    return command is not None and command.kind not in ("type", "search")


def _search(plain: str) -> Optional[Instant]:
    """"Search YouTube for lofi music": opens the results. Anything to do with them is for the agent."""
    sites = "|".join(sorted(SEARCH, key=len, reverse=True))
    m = re.fullmatch(rf"search (?:on )?(?P<site>{sites}) for (?P<what>.+)", plain, re.I) \
        or re.fullmatch(rf"search (?:for )?(?P<what>.+) (?:on|in) (?P<site>{sites})", plain, re.I) \
        or re.fullmatch(rf"(?P<site>{sites}) (?:par|pe|me|mein) (?P<what>.+) (?:search|dhundo|khojo)(?: karo| kar do)?", plain, re.I)
    if not m or re.search(r"\b(and|then|aur|phir)\b|[,;:?]", m["what"], re.I):
        return None
    return Instant("search", SEARCH[m["site"].casefold()] + quote_plus(m["what"].strip()))


def _close(plain: str) -> Optional[Instant]:
    m = re.fullmatch(r"close(?: down)? (.+)", plain, re.I) or re.fullmatch(r"(.+?) (?:band karo|band kar do|बंद करो|बंद कर दो)", plain, re.I)
    if not m:
        return None
    what = re.sub(r"^(the|my) ", "", m[1].casefold())
    if re.fullmatch(r"(?:(?:this|current|ye|yeh) )?tab", what):
        return Instant("tab", "close")
    if re.fullmatch(r"(?:(?:this|current|ye|yeh) )?(?:window|app)|this|it", what):
        return Instant("close", "")
    if re.search(r"\b(all|every|everything|other|others|tabs|windows|apps|account|file|files|deal|laptop|computer|pc)\b", what) \
            or not re.fullmatch(r"[\w .+&'-]{2,40}", what) or len(what.split()) > 3:
        return None
    return Instant("close", re.sub(r" (app|window)$", "", what))


def _open(plain: str) -> Optional[Instant]:
    switch = re.fullmatch(r"(?:switch|go) to ([\w .+&'-]{2,50})", plain, re.I)
    if switch and not re.search(r"\b(tab|top|bottom|page|next|previous|settings?)\b", switch[1], re.I):
        return Instant("switch", switch[1])
    opened = re.fullmatch(r"(?:open|launch|start)(?: up)?(?: the| my)? (.+)", plain, re.I) \
        or re.fullmatch(r"(.+?) (?:kholo|khol do|open karo|खोलो|खोल दो)", plain, re.I)
    if not opened:
        return None
    name = opened[1].strip()
    if _DOMAIN.match(name):
        return Instant("site", name if "://" in name else "https://" + name)
    low = re.sub(r" folder$", "", name.casefold())
    if low in FOLDERS:
        return Instant("folder", low)
    if low in SITES:
        return Instant("site", SITES[low])
    if len(name.split()) > 4 or not re.fullmatch(r"[\w .+&'()-]+", name) or re.match(r"(a|an|new|this|that|it)\b", low) \
            or re.search(r"\.[a-z0-9]{1,5}$", low):  # a file name
        return None
    return Instant("app", name)


def _scroll(low: str) -> Optional[Instant]:
    m = re.fullmatch(r"scroll (up|down)(?: (a (?:little|bit|little bit)|a lot|more|(\d{1,2})(?: times)?|(?:a |one )?page))?", low)
    if m:
        size = m[2] or ""
        amount = int(m[3]) if m[3] else 12 if "lot" in size else 2 if "little" in size or "bit" in size else 8 if "page" in size else 5
        return Instant("scroll", m[1], max(1, min(amount, 30)))
    m = re.fullmatch(r"page (up|down)", low)
    if m:
        return Instant("scroll", m[1], 8)
    m = re.fullmatch(r"(neeche|niche|upar|oopar|नीचे|ऊपर)(?: scroll| स्क्रॉल)?(?: karo| करो)", low)
    if m:
        return Instant("scroll", "down" if m[1] in ("neeche", "niche", "नीचे") else "up", 5)
    return None


_WHAT = r"(?: (?:the )?(?:music|song|video|it)(?: (?:in|on) (?:spotify|youtube))?)?"
PAUSE = re.compile(r"pause" + _WHAT + r"|stop the (?:music|song|video)|(?:gaana|gana|music) (?:band|roko)(?: karo| kar do)?|(?:गाना|म्यूज़िक|म्यूजिक) (?:बंद|रोको)(?: करो| कर दो)?")
PLAY = re.compile(r"(?:play|resume|continue)" + _WHAT + r"|(?:gaana|gana) (?:chalao|bajao)|गाना (?:चलाओ|बजाओ)")


def _playing(low: str) -> Optional[Instant]:
    if PAUSE.fullmatch(low):
        return Instant("playing", "pause")
    return Instant("playing", "play") if PLAY.fullmatch(low) else None


def _song(plain: str) -> Optional[Instant]:
    """"Play Kesariya on Spotify". Without "on Spotify", or for "my playlist" and the like, the agent finds out what is meant."""
    m = re.fullmatch(r"play (.+) (?:on|in) spotify", plain, re.I) or re.fullmatch(r"spotify (?:par|pe|me|mein) (.+?) (?:chalao|bajao|play karo|laga do)", plain, re.I) \
        or re.fullmatch(r"(?:स्पॉटिफाई|स्पॉटीफाई|स्पोटिफाई) (?:पर|पे|में) (.+?) (?:चलाओ|बजाओ|लगाओ|चला दो)", plain)
    if not m or re.match(r"(my|some|something|any|a|an|this|that|it|next|previous|liked|music|songs?)\b", m[1], re.I):
        return None
    return Instant("song", re.sub(r"^the song ", "", m[1], flags=re.I).strip())


def _start_song(name: str) -> bool:
    """Search in the Spotify app and press Play beside the first result, which also fills the queue. False when that is not this song."""
    query, again, shown = name, True, 0.0
    os.startfile("spotify:search:" + quote(query))  # noqa: S606 - the installed app's own address
    until = time.monotonic() + 14
    while time.monotonic() < until:
        time.sleep(0.6)
        windows = desktop._called("Spotify")
        if len(windows) != 1:
            continue
        desktop.worker().window = windows[0]
        found = _song_found(desktop._snapshot(), query, name)
        if found is None:
            continue
        ref, artist = found
        if ref:
            desktop.worker().refs[ref].GetInvokePattern().Invoke()
            return True
        shown = shown or time.monotonic()
        if time.monotonic() - shown < 3:  # the new heading stands over the old results for a moment
            continue
        if not (artist and again):
            return False
        query, again, shown = f"{name} {artist}", False, 0.0  # with its singer, the song itself comes first
        os.startfile("spotify:search:" + quote(query))  # noqa: S606
    return False


def _same_song(title: str, name: str, singers: str = "") -> bool:
    """Whether a result is the song asked for: "Kesariya (From "Brahmastra")" is "Kesaria", "Tum Hi Ho Bandhu" is not "Tum Hi Ho".
    The singer may be part of the name: "Tum Hi Ho Arijit Singh"."""
    import difflib

    def plain(text: str) -> str:
        return re.sub(r"[\W_]+", " ", re.split(r" \(| \[| - | by ", text.casefold())[0]).strip()

    a, b = plain(title), plain(name)
    for singer in singers.split("\n"):
        if plain(singer) and b.endswith(" " + plain(singer)) and b != a:
            b = b[: -len(plain(singer))].strip()
    return bool(a and b) and difflib.SequenceMatcher(None, a, b).ratio() >= 0.82


def _song_found(page: str, query: str, name: str) -> Optional[tuple]:
    """(Play button of the first result, "") when that is the song; ("", its singer) when the song stands lower down;
    ("", "") when it is not there; None while the page still loads or shows an earlier search."""
    heading = re.search(r'"Search for ([^\n]+) \| Spotify"', page)
    if not heading or heading[1].replace("+", " ").casefold() != query.casefold():
        return None
    results = page[heading.end():]
    first = re.search(r'link "([^\n]+)" \[ref=d\d+\]\n((?:- link [^\n]*\n)*)- button "Play" \[ref=(d\d+)\]', results)
    if not first:
        return None
    if _same_song(first[1], name, "\n".join(re.findall(r'link "([^\n]+)" \[ref', first[2]))):
        return first[3], ""
    for row in re.finditer(r'- button "Play [^\n]+\n- link "([^\n]+)" \[ref=d\d+\]\n- link "([^\n]+)" \[ref', results):
        if _same_song(row[1], name, row[2]):
            return "", row[2]
    return "", ""


def _fixed(low: str) -> Optional[Instant]:
    if re.fullmatch(r"(?:take|save)(?: a)? screenshot|screenshot(?: lo)?", low):
        return Instant("screenshot", "")
    for pattern, keys in KEYS.items():
        if re.fullmatch(pattern, low):
            return Instant("keys", keys)
    for pattern, (name, _, _) in MEDIA.items():
        if re.fullmatch(pattern, low):
            return Instant("media", name)
    for pattern, action in WINDOW.items():
        if re.fullmatch(pattern, low):
            return Instant("window", action)
    return None


# ---------------------------------------------------------------- doing it (desktop worker thread)

def _press(code: int, times: int) -> None:
    import ctypes

    for _ in range(times):
        ctypes.windll.user32.keybd_event(code, 0, 0, 0)
        ctypes.windll.user32.keybd_event(code, 0, 2, 0)


def _front():
    """The window the user is looking at (behind the bar), not the one a past task used."""
    desktop.worker().window = None
    window = desktop._current_window()
    desktop._check_window(window)
    desktop.worker().window = window
    return window


def _named(title: str) -> list:
    """Open windows with this title or of this program, never agentd's own."""
    return desktop._called(title)


def _do(command: Instant) -> str:
    import uiautomation as auto

    kind, value = command.kind, command.value
    if kind == "app":
        return desktop._open_app(value, look=False)
    if kind == "switch":
        titles = _named(value)
        desktop._check_window(titles[0])
        titles[0].SetActive()
        return f"Switched to {titles[0].Name}."
    if kind == "close":
        window = _front() if not value else _named(value)[0]
        desktop._check_window(window)
        return desktop._close_window(window, value or "the window")
    if kind == "tab":
        window = _front()
        if desktop._process_name(window) not in BROWSERS:
            raise ValueError("the window in front is not a browser.")
        window.SetFocus()
        auto.SendKeys("{Ctrl}w", waitTime=0.1)
        return "Closed the tab. Say “reopen tab” to get it back."
    if kind == "scroll":
        window = _front()
        left, top, right, bottom = desktop._rect(window)
        x, y = auto.GetCursorPos()
        if not (left < x < right and top < y < bottom):  # scroll where the pointer is, else in the middle
            auto.MoveTo((left + right) // 2, (top + bottom) // 2, moveSpeed=0, waitTime=0.02)
        (auto.WheelUp if value == "up" else auto.WheelDown)(wheelTimes=command.amount, interval=0.01, waitTime=0.05)
        return f"Scrolled {value}."
    if kind == "keys":
        _front()
        desktop.worker().window.SetFocus()
        auto.SendKeys(value, waitTime=0.1)
        return "Done."
    if kind == "type":
        _front().SetFocus()
        return desktop._type_text(value, False)
    if kind == "media":
        code, times = next((c, t) for name, c, t in MEDIA.values() if name == value)
        _press(code, times)
        return value.capitalize() + "."
    if kind == "window":
        if value == "show desktop":
            auto.SendKeys("{Win}d", waitTime=0.1)
            return "Showing the desktop."
        window = _front()
        if value == "minimise":
            window.Minimize()
        elif value == "maximise":
            window.Maximize()
        else:
            window.SetFocus()
            auto.SendKeys("{Win}{Left}" if value == "left" else "{Win}{Right}", waitTime=0.3)
            auto.SendKeys("{Esc}", waitTime=0)  # closes the "pick another window" helper
        return {"minimise": "Minimised.", "maximise": "Maximised."}.get(value, f"Moved to the {value}.")
    if kind == "screenshot":
        from PIL import ImageGrab

        folder = Path.home() / "Pictures" / "agentd"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / time.strftime("Screenshot %Y-%m-%d %H-%M-%S.png")
        ImageGrab.grab(all_screens=True).save(path)
        return f"Saved the screenshot to {path}."
    raise ValueError(kind)


def _possible(command: Instant) -> bool:
    """Whether this can be done exactly here; if not, the agent gets the request."""
    if command.kind == "app":
        return apps.find(command.value) is not None
    if command.kind == "song":
        return apps.find("spotify") is not None
    if command.kind == "switch" or (command.kind == "close" and command.value):
        return len(_named(command.value)) == 1
    if command.kind == "site":
        from agentd.safety.lookalike import check

        return check(command.value) is None
    return True


async def play_song(name: str) -> str:
    """Start this song in the Spotify app and say what plays then; "" when that is not possible here."""
    from agentd.computer import media

    worker = desktop.worker()
    if apps.find("spotify") is None or not await worker.run(_start_song, name):
        return ""
    for _ in range(4):
        await asyncio.sleep(0.8)
        song = await asyncio.to_thread(media.playing_in, "spotify")
        if song:
            return f"Playing {song} in Spotify."
    return "I pressed Play in Spotify, but it is not playing yet."


async def run(text: str, in_front: bool = True) -> Optional[Dict[str, Any]]:
    """Do it and return {"answer", "ok", "kind", "seconds"}; None when this is a task for the agent."""
    if not (desktop.available and enabled()):
        return None
    command = match(text, in_front)
    if command is None:
        return None
    started = time.perf_counter()
    worker = desktop.worker()
    try:
        if not await worker.run(_possible, command):
            web = WEB_APPS.get(command.value.casefold()) if command.kind == "app" else None
            if web is None:
                return None
            command = Instant("site", web)
        if command.kind in ("site", "search", "folder"):
            target = command.value if command.kind != "folder" else str(Path.home() / command.value.capitalize())
            if command.kind == "folder" and not Path(target).is_dir():
                return None
            await asyncio.to_thread(os.startfile, target)  # noqa: S606 - the user's own browser or file explorer
            answer = (f"Opened {command.value.capitalize()}." if command.kind == "folder"
                      else f"{'Searched' if command.kind == 'search' else 'Opened'} {urlparse(target).hostname}.")
        elif command.kind == "song":
            answer = await play_song(command.value)
            if not answer:
                return None
        elif command.kind == "playing" or command.value in ("next track", "previous track"):
            from agentd.computer import media

            answer = await asyncio.to_thread(media.control if command.kind == "playing" else media.skip, command.value.split()[0])
        else:
            answer = await worker.run(_do, command)
        ok = True
    except Blocked as exc:
        answer, ok = str(exc), False
    except Exception as exc:
        answer, ok = f"That did not work: {str(exc)[:200]}", False
    return {"answer": answer, "ok": ok, "kind": command.kind, "seconds": round(time.perf_counter() - started, 2)}
