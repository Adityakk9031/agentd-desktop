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
MAX_FOUND = 12
READY_SECONDS = 10  # a page starts describing itself only once somebody asks

_NAME, _TYPE, _ID, _CLASS, _OFFSCREEN, _RECT, _VALUE, _PASSWORD, _FOCUSABLE, _ENABLED = (
    30005, 30003, 30011, 30012, 30022, 30001, 30045, 30019, 30009, 30010)
_ALL = (_NAME, _TYPE, _ID, _CLASS, _OFFSCREEN, _RECT, _VALUE, _PASSWORD, _FOCUSABLE, _ENABLED)
_DESCENDANTS = 4

# Kinds a person can act on; the last group only when the page lets the keyboard reach them
_KINDS = {50000: "button", 50031: "button", 50005: "link", 50004: "textbox", 50003: "combobox", 50002: "checkbox",
          50013: "radio", 50011: "menuitem", 50019: "tab", 50024: "treeitem", 50015: "slider", 50016: "spinner"}
_MAYBE = {50007: "listitem", 50029: "dataitem", 50026: "item", 50025: "item", 50020: "item"}
_TEXT, _IMAGE, _EDIT, _TAB = 50020, 50006, 50004, 50019


def _client():
    import uiautomation as auto

    return auto.uiautomation._AutomationClient.instance().IUIAutomation


def _request(client):
    request = client.CreateCacheRequest()
    for number in _ALL:
        request.AddProperty(number)
    request.TreeScope = 1
    return request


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


def boxes_over(window, page) -> List[Any]:
    """Boxes the browser itself lays over the page (news about itself, offers, questions). They are pages of their own."""
    client = _client()
    left, top, right, bottom = _box(page)
    out = []
    for other in _each(window.Element.FindAllBuildCache(_DESCENDANTS, client.CreatePropertyCondition(_ID, "RootWebArea"), _request(client))):
        box = _box(other)
        middle = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
        if (not other.CachedIsOffscreen and other.CachedName and box != _box(page) and 10000 < _area(box) < 0.8 * _area(_box(page))
                and left + 40 < middle[0] < right - 40 and top - 60 < middle[1] < bottom):
            try:
                if client.CompareElements(client.GetRootElement(), other):
                    continue
                inside, walker = False, client.RawViewWalker  # a frame inside the page is part of it
                parent = walker.GetParentElement(other)
                for _ in range(40):
                    if not parent:
                        break
                    if client.CompareElements(parent, page):
                        inside = True
                        break
                    parent = walker.GetParentElement(parent)
                if not inside:
                    out.append(other)
            except Exception:
                continue
    return out


def page_of(window, wait: float = READY_SECONDS):
    """The page on show: the largest one, as side bars are pages too. None if the browser shows none."""
    client = _client()
    wanted, request, end = client.CreatePropertyCondition(_ID, "RootWebArea"), _request(client), time.monotonic() + wait
    while True:
        pages = [p for p in _each(window.Element.FindAllBuildCache(_DESCENDANTS, wanted, request)) if not p.CachedIsOffscreen]
        best = max(pages, key=lambda p: _area(_box(p)), default=None)
        if best is not None and _area(_box(best)) > 10000:
            return best
        if time.monotonic() > end:
            return None
        time.sleep(0.25)


def address_box(window):
    client = _client()
    boxes = _each(window.Element.FindAllBuildCache(_DESCENDANTS, client.CreatePropertyCondition(_CLASS, "OmniboxViewViews"), _request(client)))
    return boxes[0] if boxes else None


def tabs_of(window) -> List[Any]:
    client = _client()
    found = _each(window.Element.FindAllBuildCache(_DESCENDANTS, client.CreatePropertyCondition(_TYPE, _TAB), _request(client)))
    return [t for t in found if re.search(r"Tab$", t.CachedClassName or "") and t.CachedName]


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


def look(window, refs: Dict[str, Any], kinds: Dict[str, str], secret: Callable[[str], bool]) -> Optional[str]:
    """What is on the screen in this browser window. Fills refs (ref -> control) and kinds (refs on the page -> kind).
    None when the window shows no page."""
    def once() -> Optional[str]:
        refs.clear()
        kinds.clear()
        return _look(window, refs, kinds, secret)

    return _steady(once)


def wait_for_change(window, seconds: float = 2.5) -> None:
    """After a click on a link: until another page is there, or for good if the link only changed this one."""
    def now() -> tuple:
        page, address = page_of(window, 1), address_box(window)
        return (page.CachedName if page else "", str(address.GetCachedPropertyValue(_VALUE)) if address is not None else "")

    before, end = _steady(now), time.monotonic() + seconds
    while time.monotonic() < end:
        time.sleep(0.3)
        if _steady(now) != before:
            time.sleep(0.7)
            return


def _look(window, refs: Dict[str, Any], kinds: Dict[str, str], secret: Callable[[str], bool]) -> Optional[str]:
    import uiautomation as auto

    client = _client()
    page = page_of(window)
    if page is None:
        address = address_box(window)
        if address is None:
            return None  # not a window with websites: a dialog, or an app built like a browser
        refs["d1"] = auto.Control.CreateControlFromElement(address)
        return (f"Address bar [ref=d1]: {address.GetCachedPropertyValue(_VALUE) or ''}\n"
                "(The page cannot be read yet. It may still be loading: read again in a moment, or use desktop_screenshot.)")
    on_screen = client.CreatePropertyCondition(_OFFSCREEN, False)
    elements: List[Any] = []
    for _ in range(6):  # a page that is still loading has next to nothing on it
        elements = _each(page.FindAllBuildCache(_DESCENDANTS, on_screen, _request(client)))
        if len(elements) > 8:
            break
        time.sleep(0.6)
        page = page_of(window, 1) or page

    def add(element, kind: str, on_page: bool = True) -> str:
        ref = f"d{len(refs) + 1}"
        refs[ref] = auto.Control.CreateControlFromElement(element)
        if on_page:
            kinds[ref] = kind
        return ref

    address = address_box(window)
    top = []
    if address is not None:
        top.append(f'Address bar [ref={add(address, "address", False)}]: {address.GetCachedPropertyValue(_VALUE) or ""}')
    tabs = tabs_of(window)
    if tabs:
        top.append("Tabs: " + " | ".join(f'{re.sub(r" - Memory usage.*$", "", " ".join(t.CachedName.split()))[:50]} [ref={add(t, "tab")}]' for t in tabs[:15])
                   + (f" | and {len(tabs) - 15} more" if len(tabs) > 15 else ""))

    for box in boxes_over(window, page):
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
    for element in elements:
        box, number = _box(element), element.CachedControlType
        if _area(box) < 9:
            continue
        name = " ".join((element.CachedName or "").split())
        kind = _KINDS.get(number) or (_MAYBE.get(number) if element.CachedIsKeyboardFocusable and name else None)
        if kind and number == _TEXT:
            kind = None  # a paragraph that can be focused is still only text
        middle = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
        inside = holder[0] <= middle[0] <= holder[2] and holder[1] <= middle[1] <= holder[3]
        if kind:
            if inside and name and name == holder_name and kind == holder_kind:
                continue  # the same thing twice, as with a link in a cell
            if len(kinds) >= MAX_REFS:
                cut = True
                break
            flush()
            lines.append(_line(element, kind, add(element, kind), secret) + ("" if element.CachedIsEnabled else " (switched off)"))
            holder, holder_name, holder_kind = box, name, kind
        elif number == _TEXT and name:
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
        if size > MAX_CHARS:
            cut = True
            break
        out.append(line)
    title = " ".join((page.CachedName or "").split())[:120]
    return (f"Web page: {title}\n" + "\n".join(top) + "\n"
            + "[Only the part on the screen is listed. {PageDown} with desktop_keys shows the next part; desktop_find looks in the whole page.]\n"
            + "\n".join(out) + ("\n[...more on this part of the screen than fits]" if cut else ""))


def find(window, wanted: str) -> Tuple[int, List[str]]:
    return _steady(lambda: _find(window, wanted))


def _find(window, wanted: str) -> Tuple[int, List[str]]:
    """Look for words in the whole page and bring the first place onto the screen: (how many places, what they say)."""
    client = _client()
    page = page_of(window)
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
