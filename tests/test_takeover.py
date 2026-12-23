"""Taking the computer back: waiting for the user, stopping on a double Esc, and steps done together."""

import asyncio
import re
import subprocess
import sys
import time

import pytest
from langchain_core.messages import AIMessage

from agentd.computer import desktop
from agentd.computer.takeover import ESC, Takeover, UserTookOver, takeover
from agentd.runtime.agent import STOPPED, Agent
from agentd.safety.gate import ActionGate
from agentd.safety.permissions import PermissionPolicy
from tests.test_context_and_vision import CONFIG, ToolModel, call
from tests.test_desktop import notepad, tools  # noqa: F401

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


def watcher(own=False):
    clock = Clock()
    return Takeover(clock=clock, own_window=lambda: own), clock


def test_the_agents_own_input_and_agentds_windows_do_not_count():
    t, _ = watcher()
    t.handle("button", injected=True)
    assert t.last_input is None
    own, _ = watcher(own=True)
    own.handle("button", injected=False)
    assert own.last_input is None


def test_real_input_counts_but_a_nudge_does_not():
    t, clock = watcher()
    t.handle("move", False, point=(100, 100))
    t.handle("move", False, point=(104, 103))
    assert t.last_input is None
    t.handle("move", False, point=(140, 100))
    assert t.last_input == clock.now
    with pytest.raises(UserTookOver):
        t.check(since=99.0)
    t.check(since=100.0)  # older than the action: fine


def test_double_esc_stops_and_two_slow_ones_do_not():
    t, clock = watcher(own=True)  # works from agentd's own windows too
    stopped = []
    stop = lambda: stopped.append(1)  # noqa: E731
    t._stoppers.append(stop)
    t.handle("key", False, key=ESC)
    clock.now += 3
    t.handle("key", False, key=ESC)
    assert stopped == []
    clock.now += 0.4
    t.handle("key", False, key=ESC)
    assert stopped == [1]
    t.handle("key", False, key=ESC)
    t.handle("key", False, key=None)  # another key in between
    t.handle("key", False, key=ESC)
    assert stopped == [1]


@pytest.mark.asyncio
async def test_the_agent_waits_for_you_and_gives_up_politely(monkeypatch):
    from agentd.computer import takeover as module

    monkeypatch.setattr(module, "IDLE_SECONDS", 0.2)
    monkeypatch.setattr(module, "MAX_WAIT_SECONDS", 0.5)
    t = Takeover(own_window=lambda: False)
    t.handle("button", False)
    started = time.monotonic()
    assert await t.wait_until_idle() and time.monotonic() - started >= 0.15

    async def keep_moving():
        while True:
            t.handle("button", False)
            await asyncio.sleep(0.05)

    busy = asyncio.create_task(keep_moving())
    await asyncio.sleep(0)
    assert await t.wait_until_idle() is False
    busy.cancel()


@windows_only
def test_the_listener_sees_input_and_marks_injected_events(monkeypatch):
    import ctypes

    monkeypatch.setenv("AGENTD_TAKEOVER", "1")
    seen = []
    t = Takeover(own_window=lambda: False)
    t.handle = lambda kind, injected, key=None, point=None: seen.append((kind, injected, key))
    stop = lambda: None  # noqa: E731
    t.watch(stop)
    try:
        for _ in range(100):
            if t._thread_id:
                break
            time.sleep(0.02)
        time.sleep(0.1)
        ctypes.windll.user32.keybd_event(0x87, 0, 0, 0)  # F24: no app reacts to it
        ctypes.windll.user32.keybd_event(0x87, 0, 2, 0)
        time.sleep(0.3)
    finally:
        thread = t._thread
        t.unwatch(stop)
    assert ("key", True, None) in seen  # other keys are never named
    thread.join(2)
    assert not thread.is_alive()


@pytest.mark.asyncio
async def test_stopping_ends_the_task_and_keeps_what_was_done(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTD_WORKSPACE", str(tmp_path))
    gate = ActionGate(mode="auto")

    class Slow(ToolModel):
        async def _agenerate(self, messages, *args, **kwargs):
            if any(getattr(m, "type", "") == "tool" for m in messages):
                asyncio.get_running_loop().call_later(0.05, gate.stop)
                await asyncio.sleep(30)
            return self._generate(messages, *args, **kwargs)

    model = Slow(messages=iter([call("write_file", 1, path="a.txt", content="x"), AIMessage(content="never")]))
    started = time.monotonic()
    result = await Agent(permissions=PermissionPolicy(), config=CONFIG, model_factory=lambda spec: model).run("write", gate=gate)
    assert time.monotonic() - started < 10
    assert result["final_answer"] == STOPPED and (tmp_path / "a.txt").exists()
    assert await gate.request("write", "anything") is False  # nothing more runs, even with full access


# ------------------------------------------------------------ in a real app

def box_of(shown):
    return re.search(r'(?:document|textbox) "[^"]*" \[ref=(d\d+)\]', shown).group(1)


@windows_only
@pytest.mark.asyncio
async def test_several_steps_run_in_one_go_after_one_question(notepad):  # noqa: F811
    path, name = notepad
    events = []
    gate = ActionGate(on_event=events.append)
    t = tools(gate)
    box = box_of(await t["desktop_switch"].ainvoke({"window_title": name}))

    async def allow():
        while not gate.pending:
            await asyncio.sleep(0.01)
        gate.resolve(next(iter(gate.pending)), "once")

    asyncio.create_task(allow())
    result = await t["desktop_do"].ainvoke({"steps": [
        {"action": "type", "ref": box, "text": "done in one go"}, {"action": "keys", "keys": "{Ctrl}s"}, {"action": "wait", "seconds": 0.5}]})
    assert result.startswith("1. Typed.\n2. Pressed {Ctrl}s.\n3. Waited.")
    questions = [e for e in events if e["type"] == "approval"]
    assert len(questions) == 1 and "done in one go" in questions[0]["detail"] and "2. Press {Ctrl}s" in questions[0]["detail"]
    for _ in range(20):
        if open(path, encoding="utf-8").read() == "done in one go":
            break
        time.sleep(0.25)
    assert open(path, encoding="utf-8").read() == "done in one go"


@windows_only
@pytest.mark.asyncio
async def test_a_bad_step_means_no_step_runs(notepad):  # noqa: F811
    _, name = notepad
    t = tools(ActionGate(mode="auto"))
    box = box_of(await t["desktop_switch"].ainvoke({"window_title": name}))
    result = await t["desktop_do"].ainvoke({"steps": [
        {"action": "type", "ref": box, "text": "must not appear"}, {"action": "click", "ref": "d999"}]})
    assert result.startswith("ERROR")
    assert "must not appear" not in await t["desktop_read"].ainvoke({})


@windows_only
@pytest.mark.asyncio
async def test_typing_stops_where_the_user_takes_over(notepad):  # noqa: F811
    _, name = notepad
    t = tools(ActionGate(mode="auto"))
    await t["desktop_switch"].ainvoke({"window_title": name})
    await t["desktop_click_at"].ainvoke({"x": 500, "y": 600})
    asyncio.get_running_loop().call_later(1.6, lambda: setattr(takeover, "last_input", takeover.clock()))
    try:
        result = await t["desktop_type_text"].ainvoke({"text": "0123456789" * 20})
    finally:
        takeover.last_input = None
    assert str(result).startswith("PAUSED")
    shown = await t["desktop_read"].ainvoke({})
    typed = len(re.search(r"(\d{8,})", shown).group(1))
    assert 8 <= typed < 200


@windows_only
@pytest.mark.asyncio
async def test_waiting_for_text_and_pointing_out(notepad, monkeypatch):  # noqa: F811
    path, name = notepad
    shown_at = []
    monkeypatch.setattr(desktop, "point_at", lambda rect, label: shown_at.append((rect, label)))
    t = tools(ActionGate(interactive=False))  # neither needs permission
    box = box_of(await t["desktop_switch"].ainvoke({"window_title": name}))
    assert "is showing" in await t["desktop_wait_for"].ainvoke({"text": "start", "timeout_seconds": 5})
    assert "did not appear" in await t["desktop_wait_for"].ainvoke({"text": "zebra crossing", "timeout_seconds": 1})
    await t["desktop_point_out"].ainvoke({"label": "Write here", "ref": box})
    rect, label = shown_at[0]
    assert label == "Write here" and rect[2] > rect[0] and rect[3] > rect[1]


@windows_only
def test_password_boxes_are_blacked_out_in_pictures():
    script = ("Add-Type -AssemblyName System.Windows.Forms; $f=New-Object Windows.Forms.Form; $f.Text='agentd mask test'; "
              "$t=New-Object Windows.Forms.TextBox; $t.UseSystemPasswordChar=$true; $t.Text='hunter2'; $t.Width=200; $t.Top=40; $t.Left=20; "
              "$f.Controls.Add($t); $f.TopMost=$true; $k=New-Object Windows.Forms.Timer; $k.Interval=20000; $k.add_Tick({$f.Close()}); $k.Start(); "
              "[void]$f.ShowDialog()")
    window_process = subprocess.Popen(["powershell", "-NoProfile", "-STA", "-Command", script], creationflags=subprocess.CREATE_NO_WINDOW)

    def look():
        import base64
        import io

        from PIL import Image

        window = next((w for w in desktop._top_windows() if w.Name == "agentd mask test"), None)
        if window is None:
            return None
        time.sleep(0.5)
        desktop.worker().window = window
        boxes = desktop._password_boxes(window)
        image = Image.open(io.BytesIO(base64.b64decode(desktop._picture())))
        left, top, right, bottom = desktop._rect(window)
        b = boxes[0]
        middle = ((b[0] + b[2]) / 2 - left) / (right - left), ((b[1] + b[3]) / 2 - top) / (bottom - top)
        spots = [image.getpixel((int(middle[0] * image.width) + dx, int(middle[1] * image.height))) for dx in (-9, -5, 5, 9)]
        return len(boxes), spots

    try:
        for _ in range(40):
            found = desktop.worker().pool.submit(look).result(20)
            if found:
                break
            time.sleep(0.25)
        assert found, "the test window did not open"
        count, spots = found
        assert count == 1 and sum(1 for r, g, b in spots if r + g + b < 200) >= 3  # black, apart from a grid line
    finally:
        desktop.worker().window = None
        window_process.kill()
