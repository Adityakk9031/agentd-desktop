"""A web page in an ordinary browser window, read the way a screen reader does.

This is how agentd uses the user's own Edge or Chrome with mouse and keyboard, signed in where they are, with nothing
to install or connect. Browsers describe their pages to Windows (UI Automation); asking for everything that is on the
screen in one request takes about a second, where going through it piece by piece takes minutes and gets lost in the
browser's own buttons. Runs on agentd's desktop thread.
"""
from __future__ import annotations

import re
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

BROWSERS = {"msedge.exe", "chrome.exe", "brave.exe", "vivaldi.exe", "opera.exe"}
MAX_REFS = 250
MAX_CHARS = 14000
WHOLE_REFS, WHOLE_CHARS = 450, 30000  # when the whole page is asked for at once
FAR_AWAY = -3000  # sites hide the real circle of a choice far outside the screen and draw a picture of it
MAX_FOUND = 12
MAX_AROUND = 4
READY_SECONDS = 10  # a page starts describing itself only once somebody asks

_NAME, _TYPE, _ID, _CLASS, _OFFSCREEN, _RECT, _VALUE, _PASSWORD, _FOCUSABLE, _ENABLED = (
    30005, 30003, 30011, 30012, 30022, 30001, 30045, 30019, 30009, 30010)
_ARIA, _CAN_PRESS = 30102, 30031  # what the page says about a part; whether pressing it does something
_ALL = (_NAME, _TYPE, _ID, _CLASS, _OFFSCREEN, _RECT, _VALUE, _PASSWORD, _FOCUSABLE, _ENABLED)
_DESCENDANTS = 4

# Kinds a person can act on; the last group only when the page lets the keyboard reach them
_KINDS = {50000: "button", 50031: "button", 50005: "link", 50004: "textbox", 50003: "combobox", 50002: "checkbox",
          50013: "radio", 50011: "menuitem", 50019: "tab", 50024: "treeitem", 50015: "slider", 50016: "spinner"}
_MAYBE = {50007: "listitem", 50029: "dataitem", 50026: "item", 50025: "item", 50020: "item"}
_TEXT, _IMAGE, _TAB, _CELL, _GROUP = 50020, 50006, 50019, 50029, 50026


def _client():
    import uiautomation as auto

    return auto.uiautomation._AutomationClient.instance().IUIAutomation


def _request(client):
    request = client.CreateCacheRequest()
    for number in _ALL:
        request.AddProperty(number)
    request.TreeScope = 1
    return request


def _page_request(client):
    request = _request(client)
    request.AddProperty(_ARIA)
    request.AddProperty(_CAN_PRESS)
    return request


_PLAIN = {50020, 50026, 50025, 50007, 50006}  # text, blocks, list items, pictures: what sites build their own buttons from
_BUTTON_AREA = 90000                           # larger things that react to a click are whole cards or sections


def _own_kind(elements: List[Any], at: int) -> Tuple[str, str]:
    """(kind, name) of a control a site has built itself from plain blocks, such as the answer box and the "Save" of a
    chat panel; ("", "") for ordinary text. Without this they could only be used from a picture."""
    element = elements[at]
    if element.CachedControlType not in _PLAIN:
        return "", ""
    aria = str(element.GetCachedPropertyValue(_ARIA) or "")
    if element.CachedIsKeyboardFocusable and "multiline=" in aria and "readonly=true" not in aria and element.CachedControlType == _GROUP:
        return "textbox", ""
    if not element.GetCachedPropertyValue(_CAN_PRESS):
        return "", ""
    box = _box(element)
    if not 60 < _area(box) < _BUTTON_AREA:
        return "", ""
    words = [" ".join((element.CachedName or "").split())]
    for other in elements[at + 1:at + 12]:
        inner = _box(other)
        if not (box[0] - 1 <= inner[0] and box[1] - 1 <= inner[1] and inner[2] <= box[2] + 1 and inner[3] <= box[3] + 1):
            break
        if other.CachedControlType in _KINDS:
            return "", ""  # it only holds a real control, which is listed itself
        name = " ".join((other.CachedName or "").split())
        if name and not any(name in said for said in words):
            words.append(name)
    name = " ".join(w for w in words if w)
    return ("button", name) if 0 < len(name) <= 80 else ("", "")


def _each(found) -> List[Any]:
    return [found.GetElement(i) for i in range(found.Length)] if found else []


def _box(element) -> Tuple[int, int, int, int]:
    r = element.CachedBoundingRectangle
    return r.left, r.top, r.right, r.bottom


def _area(box) -> int:
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def is_browser(window, process_name: Callable[[Any], str]) -> bool:
    try:
        return (window.ClassName or "").startswith("Chrome_WidgetWin") and process_name(window) in BROWSERS
    except Exception:
        return False


class _Parts:
    """The pages, the address bar and the tabs of a browser window. Every search walks through the whole page, which
    takes about a second, so one search fetches them all."""

    def __init__(self, window) -> None:
        client = _client()
        wanted = client.CreateOrCondition(client.CreatePropertyCondition(_ID, "RootWebArea"), client.CreateOrCondition(
            client.CreatePropertyCondition(_CLASS, "OmniboxViewViews"), client.CreatePropertyCondition(_TYPE, _TAB)))
        self.pages: List[Any] = []
        self.tabs: List[Any] = []
        self.address = None
        for element in _each(window.Element.FindAllBuildCache(_DESCENDANTS, wanted, _request(client))):
            if element.CachedAutomationId == "RootWebArea":
                if not element.CachedIsOffscreen:
                    self.pages.append(element)
            elif element.CachedClassName == "OmniboxViewViews":
                self.address = self.address or element
            elif re.search(r"Tab$", element.CachedClassName or "") and element.CachedName:
                self.tabs.append(element)
        # Pages of other tabs can still be there, as large as the one on show. The right one has the title of the
        # window, or the address in the address bar.
        title = " ".join((window.Name or "").split()).lower()
        address = _plain(str(self.address.GetCachedPropertyValue(_VALUE) or "")) if self.address is not None else ""
        large = sorted((p for p in self.pages if _area(_box(p)) > 10000), key=lambda p: -_area(_box(p)))

        def fits(page) -> bool:
            name, url = " ".join((page.CachedName or "").split()).lower(), _plain(str(page.GetCachedPropertyValue(_VALUE) or ""))
            return bool(url and address and url == address) or bool(name and title.startswith(name))

        self.page = next((p for p in large if fits(p)), None)
        self.sure = self.page is not None
        if self.page is None and large:  # its title may just be changing
            self.page = large[0]

    def boxes_over(self) -> List[Any]:
        """Boxes the browser itself lays over the page (news about itself, offers, questions). They are pages of their own."""
        if self.page is None:
            return []
        client, out = _client(), []
        left, top, right, bottom = _box(self.page)
        for other in self.pages:
            box = _box(other)
            middle = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
            if (other is self.page or not other.CachedName or not 10000 < _area(box) < 0.8 * _area(_box(self.page))
                    or not (left + 40 < middle[0] < right - 40 and top - 60 < middle[1] < bottom)):
                continue
            parent, inside = other, False  # a frame inside the page is part of it
            for _ in range(40):
                parent = client.RawViewWalker.GetParentElement(parent)
                if not parent:
                    break
                if client.CompareElements(parent, self.page):
                    inside = True
                    break
            if not inside:
                out.append(other)
        return out


def _plain(url: str) -> str:
    """An address as the address bar shows it: without https://, www. and the last slash."""
    return re.sub(r"^(https?://)?(www\.)?", "", url.strip(), flags=re.IGNORECASE).split("#")[0].rstrip("/").lower()


def parts_of(window, wait: float = READY_SECONDS) -> _Parts:
    begun = time.monotonic()
    while True:
        parts, passed = _Parts(window), time.monotonic() - begun
        if parts.page is not None and (parts.sure or parts.address is None or passed > min(wait, 5)):
            return parts
        if passed > wait:
            return parts
        time.sleep(0.25)


def address_box(window):
    """Only the address bar, for a quick look: it comes before the page, so this search ends early."""
    client = _client()
    return window.Element.FindFirstBuildCache(_DESCENDANTS, client.CreatePropertyCondition(_CLASS, "OmniboxViewViews"), _request(client)) or None


def _line(element, kind: str, ref: str, secret: Callable[[str], bool]) -> str:
    name = " ".join((element.CachedName or "").split())[:160]
    value = ""
    if kind in ("textbox", "combobox", "spinner", "slider"):
        try:
            value = str(element.GetCachedPropertyValue(_VALUE) or "").replace("\n", "⏎")[:300]
        except Exception:
            value = ""
        if value and (element.CachedIsPassword or secret(f"{name} {element.CachedAutomationId}")):
            value = "«hidden»"
    return f'- {kind} "{name}" [ref={ref}]' + (f": {value}" if value and value != name else "")


def _steady(doing: Callable[[], Any], tries: int = 6) -> Any:
    """While a page changes, its parts vanish in the middle of a question to them: ask again."""
    from comtypes import COMError

    for left in range(tries - 1, -1, -1):
        try:
            return doing()
        except (COMError, ValueError):  # ValueError: the part is gone altogether
            if not left:
                raise
            time.sleep(0.6)


def is_built_like_one(window) -> bool:
    """Spotify, WhatsApp, Discord, Slack and many other apps are web pages in a window of their own."""
    try:
        return (window.ClassName or "").startswith("Chrome_WidgetWin")
    except Exception:
        return False


def look(window, refs: Dict[str, Any], kinds: Dict[str, str], secret: Callable[[str], bool], wait: float = READY_SECONDS,
         whole: bool = False) -> Optional[str]:
    """What is on the screen in this browser window, or with ``whole`` all of the page that is loaded. Fills refs (ref -> control) and kinds (refs on the page -> kind).
    None when the window shows no page."""
    def once() -> Optional[str]:
        refs.clear()
        kinds.clear()
        return _look(window, refs, kinds, secret, wait, whole)

    return _steady(once)


def wait_for_change(window, seconds: float = 2.5) -> None:
    """After a click on a link: until another page is there, or for good if the link only changed this one."""
    def now() -> tuple:
        address = address_box(window)
        return window.Name, str(address.GetCachedPropertyValue(_VALUE)) if address is not None else ""

    before, end = _steady(now), time.monotonic() + seconds
    while time.monotonic() < end:
        time.sleep(0.3)
        if _steady(now) != before:
            time.sleep(0.7)
            return


def _look(window, refs: Dict[str, Any], kinds: Dict[str, str], secret: Callable[[str], bool], wait: float, whole: bool = False) -> Optional[str]:
    import uiautomation as auto

    client = _client()
    parts = parts_of(window, wait)
    page, address = parts.page, parts.address
    if page is None:
        if address is None:
            return None  # not a window with websites: a dialog, or an app built like a browser
        refs["d1"] = auto.Control.CreateControlFromElement(address)
        return (f"Address bar [ref=d1]: {address.GetCachedPropertyValue(_VALUE) or ''}\n"
                "(The page cannot be read yet. It may still be loading: read again in a moment, or use desktop_screenshot.)")
    on_screen = client.CreatePropertyCondition(_OFFSCREEN, False)
    choices = client.CreateOrCondition(client.CreatePropertyCondition(_TYPE, 50013), client.CreatePropertyCondition(_TYPE, 50002))
    wanted = client.CreateTrueCondition() if whole else client.CreateOrCondition(on_screen, choices)
    elements: List[Any] = []
    for _ in range(6):  # a page that is still loading has next to nothing on it
        elements = _each(page.FindAllBuildCache(_DESCENDANTS, wanted, _page_request(client)))
        if len(elements) > 8:
            break
        time.sleep(0.6)
        page = parts_of(window, 1).page or page
    most_refs, most_chars, (_, page_top, _, page_bottom) = (WHOLE_REFS, WHOLE_CHARS, _box(page)) if whole else (MAX_REFS, MAX_CHARS, _box(page))

    def add(element, kind: str, on_page: bool = True, built: bool = False) -> str:
        ref = f"d{len(refs) + 1}"
        refs[ref] = auto.Control.CreateControlFromElement(element)
        refs[ref].agentd_built = kind if built else ""  # its words are in the parts inside it: see words_of
        if on_page:
            kinds[ref] = kind
        return ref

    top = []
    if address is not None:
        top.append(f'Address bar [ref={add(address, "address", False)}]: {address.GetCachedPropertyValue(_VALUE) or ""}')
    tabs = parts.tabs
    if tabs:
        top.append("Tabs: " + " | ".join(f'{re.sub(r" - Memory usage.*$", "", " ".join(t.CachedName.split()))[:50]} [ref={add(t, "tab")}]' for t in tabs[:15])
                   + (f" | and {len(tabs) - 15} more" if len(tabs) > 15 else ""))

    for box in parts.boxes_over():
        top.append("The browser itself shows a box over the page. Deal with it first; until then the page takes no clicks or typing:")
        for part in _each(box.FindAllBuildCache(_DESCENDANTS, on_screen, _request(client)))[:60]:
            name = " ".join((part.CachedName or "").split())[:200]
            kind = _KINDS.get(part.CachedControlType)
            if kind and name:
                top.append(f'  - {kind} "{name}" [ref={add(part, kind, False)}]')
            elif part.CachedControlType == _TEXT and name:
                top.append(f"  - {name}")

    lines: List[str] = []
    text: List[str] = []
    holder, holder_name, holder_kind = (0, 0, 0, 0), "", ""

    def flush() -> None:
        if text:
            lines.append("- " + " ".join(text))
            text.clear()

    cut = False
    for at, element in enumerate(elements):
        box, number = _box(element), element.CachedControlType
        if _area(box) < 9:
            continue
        if not whole and element.CachedIsOffscreen and not (box[0] < FAR_AWAY and page_top <= box[1] <= page_bottom and element.CachedName):
            continue
        name = " ".join((element.CachedName or "").split())
        kind = _KINDS.get(number) or (_MAYBE.get(number) if element.CachedIsKeyboardFocusable and name else None)
        if kind and number == _TEXT:
            kind = None  # a paragraph that can be focused is still only text
        own = ""
        if not kind:
            own, words = _own_kind(elements, at)
            kind, name = own or kind, words or name
        middle = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
        inside = holder[0] <= middle[0] <= holder[2] and holder[1] <= middle[1] <= holder[3]
        if kind:
            if inside and name and name == holder_name and kind == holder_kind:
                continue  # the same thing twice, as with a link in a cell
            if len(kinds) >= most_refs:
                cut = True
                break
            flush()
            lines.append((f'- {kind} "{name}" [ref={add(element, kind, built=True)}]' if own else _line(element, kind, add(element, kind), secret)) + ("" if element.CachedIsEnabled else " (switched off)"))
            holder, holder_name, holder_kind = box, name, kind
        elif (number == _TEXT or (number == 50007 and not _holds_more(elements, at))) and name:
            if inside and name.lower() in holder_name.lower():
                continue  # already said by the link or button it is in
            text.append(name)
            if sum(map(len, text)) > 400:
                flush()
        elif number == _IMAGE and len(name) > 2 and not (inside and name.lower() in holder_name.lower()):
            flush()
            lines.append(f"- picture: {name[:120]}")
    flush()
    out, size = [], 0
    for line in lines:
        size += len(line) + 1
        if size > most_chars:
            cut = True
            break
        out.append(line)
    title = " ".join((page.CachedName or "").split())[:120]
    return (f"Web page: {title}\n" + "\n".join(top) + "\n"
            + ("[This is the whole page as far as it has loaded. The refs work without scrolling.]\n" if whole else
               "[Only the part on the screen is listed. {PageDown} with desktop_keys shows the next part; desktop_find looks in the whole page; "
               "desktop_read with whole_page lists all of it at once, best for lists of results.]\n")
            + "\n".join(out) + ("\n[...more than fits]" if cut else ""))


def words_of(control) -> str:
    """What a control that a site built itself says right now, for the question to the user and the rules about paying and sending."""
    client = _client()
    words: List[str] = []
    for part in _each(control.Element.FindAllBuildCache(7, client.CreateTrueCondition(), _request(client)))[:12]:  # it and all in it
        name = " ".join((part.CachedName or "").split())
        if name and not any(name in said for said in words):
            words.append(name)
    return " ".join(words)


def _holds_more(elements: List[Any], at: int) -> bool:
    """Whether what follows is inside this one. A list item with nothing in it carries its text itself."""
    if at + 1 >= len(elements):
        return False
    box, inner = _box(elements[at]), _box(elements[at + 1])
    return box[0] <= inner[0] and box[1] <= inner[1] and inner[2] <= box[2] and inner[3] <= box[3] and box != inner


def find(window, wanted: str) -> Tuple[int, List[str]]:
    return _steady(lambda: _find(window, wanted))


def _beside(client, element, page) -> str:
    """The words next to a short find, such as the number after "Population": the rest of its row, then the next rows."""
    own = " ".join((element.CachedName or "").split())
    if len(own) > 80 or element.CachedControlType == _GROUP:
        return ""
    walker, request, out = client.ControlViewWalker, _request(client), []
    wanted = client.CreateOrCondition(client.CreatePropertyCondition(_TYPE, _TEXT), client.CreatePropertyCondition(_TYPE, _CELL))

    def words(node) -> None:
        for part in _each(node.FindAllBuildCache(7, wanted, request))[:25]:  # the node and all in it
            name = " ".join((part.CachedName or "").split())
            if name and name != own and name not in out:
                out.append(name)

    try:
        node = element
        for _ in range(4):
            after = node
            for _ in range(3):
                after = walker.GetNextSiblingElement(after)
                if not after:
                    break
                words(after)
                if sum(map(len, out)) > 160:
                    break
            if sum(map(len, out)) > 12:
                break
            node = walker.GetParentElement(node)
            if not node or client.CompareElements(node, page):
                break
    except Exception:
        pass
    return " ".join(out)[:200]


def _find(window, wanted: str) -> Tuple[int, List[str]]:
    """Look for words in the whole page and bring the first place onto the screen: (how many places, what they say)."""
    client = _client()
    page = parts_of(window).page
    if page is None:
        return 0, []
    any_case_anywhere = 3  # IgnoreCase | MatchSubstring
    condition = client.CreatePropertyConditionEx(_NAME, wanted, any_case_anywhere)
    found = [e for e in _each(page.FindAllBuildCache(_DESCENDANTS, condition, _request(client))) if _area(_box(e)) or e.CachedIsOffscreen]
    said: List[str] = []
    for element in found:
        name = " ".join((element.CachedName or "").split())[:200]
        if name and name not in said:
            said.append(name)
    for element in found[:MAX_AROUND]:
        beside = _beside(client, element, page)
        name = " ".join((element.CachedName or "").split())[:200]
        if beside and name in said:
            said[said.index(name)] = f"{name}  [beside it: {beside}]"
    for element in found:
        if not element.CachedIsOffscreen and _area(_box(element)):
            break  # it is on the screen already
        try:
            import comtypes.gen.UIAutomationClient as types

            pattern = element.GetCurrentPattern(10017).QueryInterface(types.IUIAutomationScrollItemPattern)
            pattern.ScrollIntoView()
            for _ in range(12):
                time.sleep(0.2)
                if not element.CurrentIsOffscreen:
                    break
            time.sleep(0.2)
            break
        except Exception:
            continue
    return len(found), said[:MAX_FOUND]
