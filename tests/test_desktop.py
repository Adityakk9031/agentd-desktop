"""Desktop control (Windows UI Automation). Real-app tests use Notepad with a temporary file of their own."""

import asyncio
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid

import pytest

from agentd.computer import desktop
from agentd.computer.safety import Blocked
from agentd.safety.gate import ActionGate

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="desktop control is Windows-only for now")


def test_tools_are_not_offered_where_unsupported(monkeypatch):
    monkeypatch.setattr(desktop, "available", False)
    assert desktop.build_desktop_tools(ActionGate()) == []


def test_own_window_title_rule_is_exact():
    assert desktop.OWN_TITLES.search("agentd")
    assert not desktop.OWN_TITLES.search("agentd-notes.txt - Notepad")


@pytest.mark.parametrize("title", ["Windows Security", "Credential Manager", "Bitwarden", "Registry Editor"])
def test_password_and_security_windows_are_protected(title):
    assert desktop.PROTECTED_TITLES.search(title)


@pytest.mark.parametrize("keys, ok", [("{Ctrl}s", True), ("{Alt}{F4}", True), ("hello", True),
                                      ("{Ctrl}{Alt}{Del}", True), ("68*2.54{Enter}", True), ("100+18%=", True), ("{+}2450=", True), ("{%}", True), ("rm -rf /", False), ("<script>", False)])
def test_key_names_are_checked(keys, ok):
    assert bool(desktop._KEY.match(keys)) is ok


# ------------------------------------------------------------------- real app


@pytest.fixture
def notepad():
    if sys.platform != "win32":
        pytest.skip("Windows only")
    pytest.importorskip("uiautomation")
    path = os.path.join(tempfile.gettempdir(), f"agentd-test-{uuid.uuid4().hex[:8]}.txt")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("start\n")
    subprocess.Popen(["notepad.exe", path])
    name = os.path.basename(path)
    import uiautomation as auto

    for _ in range(40):
        if any(name in (c.Name or "") for c in auto.GetRootControl().GetChildren()):
            break
        time.sleep(0.25)
    else:
        pytest.skip("Notepad did not open")
    yield path, name
    desktop.worker().window = None
    _close_own_tab(auto, name)
    time.sleep(1)
    for _ in range(10):
        try:
            os.remove(path)
            break
        except OSError:
            time.sleep(0.3)


def _close_own_tab(auto, name):
    """Close the tab of our own test file, and only that one: it has to be the chosen tab, by name, right before the key."""
    def tabs(control, depth=0):
        for child in control.GetChildren():
            if child.ControlTypeName == "TabItemControl":
                yield child
            elif depth < 8:
                yield from tabs(child, depth + 1)

    def ours():
        return [(w, t) for w in auto.GetRootControl().GetChildren() if w.ClassName == "Notepad" for t in tabs(w) if t.Name.startswith(name)]

    def answer(window):
        """Notepad's own boxes: a test file that is gone already, or text that need not be kept."""
        for label in ("OK", "Don't save"):
            button = window.ButtonControl(Name=label, searchDepth=8)
            if button.Exists(0.3, 0.1):
                button.GetInvokePattern().Invoke()
                time.sleep(0.4)

    for _ in range(4):
        found = ours()
        if not found:
            return
        window, tab = found[0]
        try:
            window.SetActive()
            answer(window)
            choice = tab.GetSelectionItemPattern()
            choice.Select()
            time.sleep(0.5)
            answer(window)
            if not ours():
                return
            if not choice.IsSelected or auto.GetForegroundWindow() != window.NativeWindowHandle:
                continue
            auto.SendKeys("{Ctrl}w", waitTime=0.3)  # once: a second one could hit a tab of the user
            end = time.monotonic() + 5
            while ours() and time.monotonic() < end:
                answer(window)
        except Exception:
            time.sleep(0.5)


def tools(gate):
    return {t.name: t for t in desktop.build_desktop_tools(gate)}


@windows_only
@pytest.mark.asyncio
async def test_read_type_and_save_in_a_real_app(notepad):
    path, name = notepad
    t = tools(ActionGate(mode="auto"))

    shown = await t["desktop_switch"].ainvoke({"window_title": name})
    assert f"Window: {name}" in shown and "[ref=d" in shown and "information only" in shown
    box = re.search(r'(?:document|textbox) "[^"]*" \[ref=(d\d+)\]', shown).group(1)

    assert (await t["desktop_type"].ainvoke({"ref": box, "text": "typed by the agent"})).startswith("Typed")
    assert (await t["desktop_keys"].ainvoke({"keys": "{Ctrl}s"})).startswith("Pressed")
    for _ in range(20):
        time.sleep(0.25)
        if open(path, encoding="utf-8").read() == "typed by the agent":
            break
    assert open(path, encoding="utf-8").read() == "typed by the agent"


@windows_only
@pytest.mark.asyncio
async def test_actions_ask_first_and_a_no_changes_nothing(notepad):
    path, name = notepad
    events = []
    gate = ActionGate(on_event=events.append)
    t = tools(gate)
    shown = await t["desktop_switch"].ainvoke({"window_title": name})  # looking never asks
    assert events == []
    box = re.search(r'(?:document|textbox) "[^"]*" \[ref=(d\d+)\]', shown).group(1)

    async def deny():
        while not gate.pending:
            await asyncio.sleep(0.01)
        gate.resolve(next(iter(gate.pending)), "deny")

    asyncio.create_task(deny())
    result = await t["desktop_type"].ainvoke({"ref": box, "text": "should not appear"})
    assert "declined" in result and events[0]["kind"] == "desktop" and "should not appear" in events[0]["detail"]
    shown = await t["desktop_read"].ainvoke({})
    assert "should not appear" not in shown


@windows_only
@pytest.mark.asyncio
async def test_screenshot_returns_an_image(notepad):
    _, name = notepad
    t = tools(ActionGate(mode="auto"))
    await t["desktop_switch"].ainvoke({"window_title": name})
    message = await t["desktop_screenshot"].ainvoke({"type": "tool_call", "id": "1", "name": "desktop_screenshot", "args": {}})
    kinds = [block.get("type") for block in message.content]
    assert kinds == ["text", "image"] and len(message.content[1]["data"]) > 1000


@windows_only
@pytest.mark.asyncio
async def test_the_agent_cannot_control_its_own_window(monkeypatch):
    pytest.importorskip("uiautomation")

    class Window:
        Name = "agentd"
        ProcessId = 1

    with pytest.raises(Blocked):
        desktop._check_window(Window())

    class Vault:
        Name = "Bitwarden"
        ProcessId = 1

    with pytest.raises(Blocked):
        desktop._check_window(Vault())


@windows_only
@pytest.mark.asyncio
async def test_unknown_refs_and_bad_keys_are_refused(notepad):
    _, name = notepad
    t = tools(ActionGate(mode="auto"))
    await t["desktop_switch"].ainvoke({"window_title": name})
    assert "There is no d999" in await t["desktop_click"].ainvoke({"ref": "d999"})
    assert (await t["desktop_keys"].ainvoke({"keys": "rm -rf /"})).startswith("ERROR")


def test_the_installer_ships_what_desktop_control_needs():
    """Screenshots need Pillow and the password-manager check needs psutil; the installer bundles the desktop extra."""
    import re as _re
    from pathlib import Path

    pyproject = (Path(__file__).resolve().parent.parent / "pyproject.toml").read_text(encoding="utf-8")
    extra = _re.search(r"^desktop = \[(.*)\]$", pyproject, _re.M).group(1).lower()
    assert "uiautomation" in extra and "pillow" in extra and "psutil" in extra
    build = (Path(__file__).resolve().parent.parent / "desktop" / "build_runtime.py").read_text(encoding="utf-8")
    assert '"models,browser,desktop,channels,voice"' in build


@windows_only
@pytest.mark.asyncio
async def test_a_window_is_closed_only_when_allowed_and_only_that_one(notepad):
    _, name = notepad
    gate = ActionGate(on_event=lambda e: None, interactive=False)  # nobody there to say yes
    assert "declined" in await tools(gate)["desktop_close"].ainvoke({"window_title": name})
    t = tools(ActionGate(mode="auto"))
    assert "ERROR" in await t["desktop_close"].ainvoke({"window_title": "no window is called this"})
    assert await t["desktop_close"].ainvoke({"window_title": name}) == f"Closed {name}."


@windows_only
def test_closing_one_of_several_tabs_leaves_the_others(monkeypatch):
    class Window:
        Name = "shopping.txt - Notepad"

    monkeypatch.setattr(desktop, "_tab_names", lambda window: ["shopping.txt", "poem.txt"])
    assert desktop._closing(Window(), "shopping") == (True, "Close only the tab shopping.txt in Notepad")
    Window.Name = "Trains and 3 more pages - Personal - Microsoft Edge"
    monkeypatch.setattr(desktop, "_tab_names", lambda window: ["Trains", "News"])
    assert desktop._closing(Window(), "trains") == (True, "Close only the tab Trains in Microsoft Edge")
    Window.Name = "shopping.txt - Notepad"
    monkeypatch.setattr(desktop, "_tab_names", lambda window: ["shopping.txt", "poem.txt"])
    assert desktop._closing(Window(), "Notepad") == (False, "Close the window shopping.txt - Notepad with its 2 tabs")
    monkeypatch.setattr(desktop, "_tab_names", lambda window: ["shopping.txt"])
    assert desktop._closing(Window(), "shopping")[0] is False
    monkeypatch.setattr(desktop, "_tab_names", lambda window: ["Home", "Insert", "Layout"])  # a ribbon, as in Word
    assert desktop._closing(Window(), "shopping")[0] is False


@windows_only
def test_an_app_that_vanishes_while_closing_counts_as_closed(monkeypatch):
    class Gone:
        Name, NativeWindowHandle, ClassName = "Private title - App", 42, ""

        def GetChildren(self):
            return []

        def GetWindowPattern(self):
            raise OSError("no subscribers")

    monkeypatch.setattr(desktop, "_top_windows", lambda: [])
    assert desktop._close_window(Gone(), "app") == "Closed app."
    monkeypatch.setattr(desktop, "_top_windows", lambda: [Gone()])
    monkeypatch.setattr(desktop.time, "sleep", lambda s: None)
    with pytest.raises(OSError):
        desktop._close_window(Gone(), "app")
    desktop.worker().window = None


# ------------------------------------------------ typing that did not arrive


class _Box:
    """A text box that shows what it wants to show."""

    def __init__(self, shown):
        self.shown = shown

    def GetValuePattern(self):
        if self.shown is None:
            raise RuntimeError("cannot be read")
        return type("P", (), {"Value": self.shown})()


@pytest.mark.parametrize("shown, warns", [("hello world", False), ("Hello\r world ", False), (None, False),
                                          ("", True), ("hellllo wd", True)])
def test_typing_that_did_not_arrive_is_reported(monkeypatch, shown, warns):
    monkeypatch.setattr(desktop.time, "sleep", lambda s: None)
    assert ("WARNING" in desktop._arrived(_Box(shown), "hello world")) is warns


@windows_only
@pytest.mark.asyncio
async def test_difficult_text_arrives_whole_in_a_real_app(notepad):
    path, name = notepad
    text = "two\nlines  with   spaces\nनमस्ते 🙂 {Enter} + ^ % ~\n" + "\n".join(f"Line {i}: the quick brown fox." for i in range(6))
    t = {x.name: x for x in desktop.build_desktop_tools(ActionGate(mode="auto"))}
    for _ in range(8):  # a busy computer draws the window first and its text box a moment later
        snap = await t["desktop_switch"].ainvoke({"window_title": name})
        if 'document "' in str(snap):
            break
        time.sleep(0.5)
    ref = re.search(r'document "[^"]*" \[ref=(\w+)\]', str(snap))
    assert ref, str(snap)[:400]
    said = str(await t["desktop_type"].ainvoke({"ref": ref.group(1), "text": text}))
    assert "WARNING" not in said, said[:300]
    await t["desktop_keys"].ainvoke({"keys": "{Ctrl}s"})
    for _ in range(20):
        time.sleep(0.25)
        got = open(path, encoding="utf-8").read()
        if got.startswith("two"):
            break
    assert re.sub(r"[\r\n]+", "\n", got).strip() == text


@windows_only
@pytest.mark.asyncio
async def test_windows_lying_over_it_are_black_in_the_picture(notepad, tmp_path):
    """An editor showing a file with keys was in front of the browser, and went along in the picture."""
    import base64
    import io
    import subprocess
    import sys
    import time

    from PIL import Image

    _, name = notepad
    w = desktop.worker()
    t = tools(ActionGate(mode="auto"))
    await t["desktop_switch"].ainvoke({"window_title": name})
    left, top, right, bottom = await w.run(lambda: desktop._rect(desktop._current_window()))
    script = tmp_path / "over.py"
    script.write_text(f"""import tkinter as tk
r = tk.Tk(); r.title("private notes"); r.configure(bg="#ff0000"); r.attributes("-topmost", True)
r.geometry("300x200+{left + 60}+{top + 60}"); r.after(20000, r.destroy); r.mainloop()""", encoding="utf-8")

    def red(data):
        colours = Image.open(io.BytesIO(base64.b64decode(data))).convert("RGB").getdata()
        return sum(1 for r, g, b in colours if r > 200 and g < 60 and b < 60)

    over = subprocess.Popen([sys.executable, str(script)])
    try:
        for _ in range(40):
            await asyncio.sleep(0.25)
            if await w.run(lambda: desktop._covering(desktop._current_window())):
                break
        time.sleep(0.5)
        assert red(await w.run(desktop._picture)) == 0 and w.covered
        shot = await t["desktop_screenshot"].ainvoke({})
        assert "covered by other windows" in str(shot)[:900]
    finally:
        over.kill()
