"""A step fails: the agent gets fitting advice, tries another way by itself, and never works around a "no"."""

import sys

import httpx
import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import StructuredTool

from agentd.models.config import ModelsConfig, RoleConfig, parse_spec
from agentd.runtime import recovery
from agentd.runtime.agent import Agent, LoopGuard
from agentd.runtime.recovery import Recovery, failed, kind_of, passing
from agentd.safety.gate import ActionGate
from agentd.safety.permissions import PermissionPolicy
from tests.test_context_and_vision import CONFIG, ToolModel, call


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTD_WORKSPACE", str(tmp_path))
    monkeypatch.setattr(recovery, "MODEL_WAITS", (0, 0))
    return tmp_path


class Seen(ToolModel):
    """A scripted model that remembers what it was sent; a reply that is an exception is raised instead."""

    async def _agenerate(self, messages, *args, **kwargs):
        SENT.append(list(messages))
        if FAIL and (problem := FAIL.pop(0)):
            raise problem
        return self._generate(messages, *args, **kwargs)


SENT, FAIL = [], []


async def run(*replies, gate=None, config=CONFIG, factory=None):
    SENT.clear()
    model = Seen(messages=iter(replies))
    events = []
    result = await Agent(permissions=PermissionPolicy(), config=config, model_factory=factory or (lambda spec: model)).run(
        "do it", gate=gate or ActionGate(mode="auto"), on_event=events.append)
    return result, events


def checks():
    return [m for m in SENT[-1] if m.type == "human" and str(m.content).startswith("[A check by agentd")]


@pytest.mark.parametrize("text, kind", [
    ("ERROR: PermissionError: [WinError 32] The process cannot access the file because it is being used by another process: 'a.xlsx'", "in use"),
    ("ERROR: 'C:\\a.txt' already exists (5 bytes). Nothing was changed.", "exists"),
    ("ERROR: OSError: [Errno 28] No space left on device", "no room"),
    ("exit code 1\n[errors]\nffmpeg : The term 'ffmpeg' is not recognized as the name of a cmdlet", "no command"),
    ("ERROR: PermissionError: [Errno 13] Permission denied: 'C:\\x'", "no right"),
    ("[403] https://example.com\nAccess", "refuses"), ("[404] https://example.com\nNot found", "no page"),
    ("ERROR: 'C:\\b.txt' is not a file.", "no file"), ("ERROR: ValueError: There is no d121 now. Call desktop_read", "window changed"),
    ("The command was stopped after 120 seconds.", "too slow"), ("ERROR: ConnectionError: Could not find the website 'x.y'.", "no connection"),
    ("ERROR: something odd", "other")])
def test_each_kind_of_failure_is_known(text, kind):
    assert failed(text) and kind_of(text)[0] == kind and len(kind_of(text)[1]) > 40


@pytest.mark.parametrize("text", ["BLOCKED: 'x' is in a protected location.", "The user declined this action. Do not try it again", "NOT DONE: the user said something new",
                                  "PAUSED: The user took over.", "The user did not approve this.", "exit code 1\n(no output)", "exit code 0\nERROR in the log", "Saved a.txt", "[200] https://a.b\nERROR 404"])
def test_a_no_or_a_success_is_not_a_failure(text):
    assert not failed(text) and Recovery().after("run_command", {}, text) == ""


def test_a_misspelt_file_brings_the_names_near_it(home):
    (home / "report-2026.docx").write_text("x")
    assert "report-2026.docx" in Recovery().after("read_file", {"path": "raport-2026.docx"}, "ERROR: 'raport-2026.docx' is not a file.")
    (home / ".env").write_text("x")
    assert ".env" not in Recovery().after("read_file", {"path": ".enw"}, "ERROR: '.enw' is not a file.")


def test_the_same_tool_failing_in_many_ways_is_told_to_leave_that_road():
    r = Recovery()
    notes = [r.after("run_command", {"command": str(i)}, f"exit code 1\n[errors]\nproblem {i}") for i in range(3)]
    assert "failed" not in notes[1] and "failed 3 times in a row" in notes[2]
    r.after("run_command", {"command": "ok"}, "exit code 0\nfine")
    assert "times in a row" not in r.after("run_command", {"command": "z"}, "exit code 1\n[errors]\nx")


def test_going_round_in_a_circle_is_pointed_out_but_not_when_something_changes():
    r = Recovery()
    notes = [r.after(tool, {}, f"the same {tool}") for _ in range(3) for tool in ("desktop_click", "desktop_read")]
    assert not any(notes[:-1]) and "same 2 steps 3 times" in notes[-1]
    r = Recovery()
    assert not any(r.after(tool, {}, f"page {i}") for i in range(6) for tool in ("desktop_click", "desktop_read"))


@pytest.mark.asyncio
async def test_a_file_that_is_there_is_not_replaced_by_accident(home):
    (home / "notes.txt").write_text("important")
    result, _ = await run(call("write_file", 1, path="notes.txt", content="new"), call("write_file", 2, path="notes (1).txt", content="new"),
                          call("write_file", 3, path="notes (1).txt", content="newer"), AIMessage(content="Saved as notes (1).txt."))
    assert (home / "notes.txt").read_text() == "important" and (home / "notes (1).txt").read_text() == "newer"  # its own file it may write again
    said = next(str(m.content) for m in SENT[-1] if m.type == "tool")
    assert "already exists" in said and "'notes (1).txt' is free" in said and "[What to do:" in said
    assert [a["ok"] for a in result["actions"]] == [False, True, True] and not checks()
    await run(call("write_file", 1, path="notes.txt", content="new", replace=True), AIMessage(content="Replaced."))
    assert (home / "notes.txt").read_text() == "new"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows locks open files")
@pytest.mark.asyncio
async def test_a_file_another_program_holds_is_told_from_one_without_rights(home):
    import ctypes

    kernel = ctypes.windll.kernel32
    kernel.CreateFileW.restype = ctypes.c_void_p
    (home / "budget.txt").write_text("rent 9000")
    held = ctypes.c_void_p(kernel.CreateFileW(str(home / "budget.txt"), 0x80000000, 1, None, 3, 0, None))
    try:
        await run(call("edit_file", 1, path="budget.txt", find="9000", replace_with="9500"), AIMessage(content="x"), AIMessage(content="It is open elsewhere."))
        said = next(str(m.content) for m in SENT[-1] if m.type == "tool")
        assert "another program has it open" in said and "Save under another name" in said
    finally:
        kernel.CloseHandle(held)
    (home / "budget.txt").chmod(0o444)
    await run(call("edit_file", 1, path="budget.txt", find="9000", replace_with="9500"), AIMessage(content="x"), AIMessage(content="It is read-only."))
    assert "no right to do that" in next(str(m.content) for m in SENT[-1] if m.type == "tool")
    (home / "budget.txt").chmod(0o666)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows apps")
def test_an_app_that_is_not_installed_is_not_typed_into_the_start_menu(monkeypatch):
    pytest.importorskip("uiautomation")
    from agentd.computer import apps, desktop

    monkeypatch.setattr(apps, "installed", lambda: {"Paint": "p", "Paint 3D Viewer": "v"})
    monkeypatch.setattr(desktop, "_top_windows", lambda: [])
    with pytest.raises(ValueError, match="No app called 'Photoshop' is installed"):
        desktop._open_app("Photoshop")
    with pytest.raises(ValueError, match="like it: Paint 3D Viewer"):
        desktop._open_app("Super Viewer")
    assert kind_of("ERROR: ValueError: No app called 'Photoshop' is installed on this computer.")[0] == "no command"


@pytest.mark.asyncio
async def test_giving_up_after_a_failure_is_questioned_once_and_the_second_way_counts(home):
    result, _ = await run(call("read_file", 1, path="nowhere.txt"), AIMessage(content="I could not."),
                          call("write_file", 2, path="found.txt", content="x"), AIMessage(content="Done another way."))
    assert result["final_answer"] == "Done another way." and (home / "found.txt").exists()
    assert len(checks()) == 1 and "nowhere.txt" not in checks()[0].content  # words from outside are not repeated in it
    result, _ = await run(call("read_file", 1, path="nowhere.txt"), AIMessage(content="I could not."), AIMessage(content="It is not there."))
    assert result["final_answer"] == "It is not there." and len(checks()) == 1


@pytest.mark.asyncio
async def test_a_no_from_the_user_is_never_questioned():
    result, _ = await run(call("write_file", 1, path="a.txt", content="x"), AIMessage(content="You said no, so I stopped."), gate=ActionGate(interactive=False))
    assert result["final_answer"].startswith("You said no") and not checks()


@pytest.mark.asyncio
async def test_a_web_page_is_tried_once_more_when_the_connection_fails(monkeypatch):
    async def quick(_):
        return None

    monkeypatch.setattr("agentd.runtime.agent.asyncio.sleep", quick)
    tries = []

    async def fetch_url(url: str) -> str:
        """Fetch."""
        tries.append(url)
        return "ERROR: ConnectError: no route" if len(tries) == 1 else "[200] fine"

    async def run_command(command: str) -> str:
        """Run."""
        tries.append(command)
        return "ERROR: ConnectError: no route"

    wrap = lambda f: LoopGuard().wrap(StructuredTool.from_function(coroutine=f, name=f.__name__, description="x"))
    assert await wrap(fetch_url).ainvoke({"url": "a"}) == "[200] fine" and len(tries) == 2
    await wrap(run_command).ainvoke({"command": "send"})
    assert tries.count("send") == 1  # what may change something is never repeated by itself


TWO = ModelsConfig(roles={"default": RoleConfig(parse_spec("openai:first"), [parse_spec("openai:second")])})


@pytest.mark.asyncio
async def test_a_provider_that_fails_mid_task_is_asked_again_and_then_replaced(home):
    busy = httpx.ConnectError("overloaded")
    FAIL[:] = [None, busy, busy]  # works, then fails twice, then answers
    result, events = await run(call("write_file", 1, path="a.txt", content="x"), AIMessage(content="Saved."))
    assert result["final_answer"] == "Saved." and sum("Trying again" in e.get("text", "") for e in events) == 2

    first = Seen(messages=iter([call("write_file", 1, path="b.txt", content="x")]))
    second = ToolModel(messages=iter([AIMessage(content="Saved by the second.")]))
    FAIL[:] = [None, ValueError("invalid x-api-key")]  # no use waiting for that one
    result, events = await run(config=TWO, factory=lambda spec: first if spec.model == "first" else second)
    assert result["final_answer"] == "Saved by the second." and result["model"] == "openai:second" and len(result["actions"]) == 1
    assert any("Going on with second" in e.get("text", "") for e in events)


@pytest.mark.parametrize("problem, may_pass", [(httpx.ReadTimeout("x"), True), (Exception("Overloaded"), True), (Exception("insufficient_quota"), False), (Exception("invalid x-api-key"), False), (KeyError("bug"), False)])
def test_only_passing_troubles_are_waited_for(problem, may_pass):
    assert passing(problem) is may_pass


def test_what_was_done_after_the_last_picture_is_looked_at_once():
    """In Paint, Esc after pasting threw the drawing away, and the agent said it was there."""
    steps = Recovery()
    for name in ("desktop_open_app", "desktop_screenshot", "desktop_keys", "desktop_screenshot"):
        steps.after(name, {}, "ok")
    assert steps.before_finishing() == ""
    steps.after("desktop_keys", {"keys": "{Esc}"}, "Pressed {Esc}.")
    assert "desktop_screenshot" in steps.before_finishing()
    assert steps.before_finishing() == ""  # only once


@pytest.mark.parametrize("names", [
    ("desktop_read", "desktop_click"),                                 # the list after a click shows how it ended
    ("desktop_screenshot", "desktop_click_at", "desktop_close"),       # nothing left to look at
    ("desktop_screenshot", "desktop_click_at", "desktop_screenshot"),
    ("desktop_screenshot", "desktop_music")])
def test_no_extra_look_where_none_is_needed(names):
    steps = Recovery()
    for name in names:
        steps.after(name, {}, "ok")
    assert steps.before_finishing() == ""
