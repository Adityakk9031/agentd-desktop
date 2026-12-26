"""Saying something while the agent works."""

import asyncio
import re
import sys

import pytest
from langchain_core.messages import AIMessage

from agentd.runtime.agent import Agent
from agentd.safety.gate import ActionGate
from agentd.safety.permissions import PermissionPolicy
from tests.test_context_and_vision import CONFIG, ToolModel, call
from tests.test_desktop import notepad, tools  # noqa: F401


class Watcher(ToolModel):
    """Records what the model is sent; ``before[n]`` runs while it writes its n-th reply."""

    async def _agenerate(self, messages, *args, **kwargs):
        SENT.append(list(messages))
        await asyncio.sleep(0)
        BEFORE.get(len(SENT), lambda: None)()
        return self._generate(messages, *args, **kwargs)


SENT, BEFORE = [], {}


@pytest.fixture(autouse=True)
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTD_WORKSPACE", str(tmp_path))
    SENT.clear()
    BEFORE.clear()
    return tmp_path


async def run(gate, *replies):
    events = []
    gate.on_event = events.append
    result = await Agent(permissions=PermissionPolicy(), config=CONFIG, model_factory=lambda spec: Watcher(messages=iter(replies))).run(
        "write a file", gate=gate, on_event=events.append)
    return result, events


def last_words():
    return [str(m.content) for m in SENT[-1]]


@pytest.mark.asyncio
async def test_planned_steps_are_dropped_when_you_change_your_mind(workspace):
    gate = ActionGate(mode="auto")
    BEFORE[1] = lambda: gate.say("no, call it b.txt")
    result, events = await run(gate, call("write_file", 1, path="a.txt", content="x"),
                               call("write_file", 2, path="b.txt", content="x"), AIMessage(content="Saved b.txt."))
    assert not (workspace / "a.txt").exists() and (workspace / "b.txt").exists()
    assert result["final_answer"] == "Saved b.txt."
    assert "[Said while you were working] no, call it b.txt" in last_words()
    assert {"type": "heard", "text": "no, call it b.txt"} in events and "no, call it b.txt" in gate.task
    for before, after in zip(SENT, SENT[1:]):  # only ever added to
        assert [m.content for m in after[:len(before)]] == [m.content for m in before]


@pytest.mark.asyncio
async def test_a_message_during_the_last_answer_is_not_lost():
    gate = ActionGate(mode="auto")
    BEFORE[1] = lambda: gate.say("in Hindi please")
    result, _ = await run(gate, AIMessage(content="Hello"), AIMessage(content="Namaste"))
    assert result["final_answer"] == "Namaste"
    assert gate.say("too late") is False  # the app then sends it as a new task


@pytest.mark.asyncio
async def test_a_new_instruction_replaces_a_waiting_question(workspace):
    gate = ActionGate(timeout_seconds=10)  # asks first

    async def speak():
        while not gate.pending:
            await asyncio.sleep(0.01)
        first = set(gate.pending)
        assert gate.say("use c.txt instead")
        while not set(gate.pending) - first:
            await asyncio.sleep(0.01)
        gate.resolve(next(iter(gate.pending)), "once")

    asyncio.create_task(speak())
    result, events = await run(gate, call("write_file", 1, path="a.txt", content="x"),
                               call("write_file", 2, path="c.txt", content="x"), AIMessage(content="ok"))
    assert not (workspace / "a.txt").exists() and (workspace / "c.txt").exists()
    words = " ".join(last_words())
    assert "instead of answering the question" in words and "declined" not in words
    assert [e["decision"] for e in events if e["type"] == "approval_resolved"] == ["changed", "once"]


def test_only_a_running_task_listens_and_nobody_can_answer_with_changed():
    gate = ActionGate()
    assert gate.say("hello") is False
    gate.listening = True
    assert gate.say("   ") is False and gate.say("x" * 9000) and len(gate.said[0]) == 4000
    gate.stopped = True
    assert gate.say("more") is False
    assert gate.resolve("nothing", "changed") is False


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
@pytest.mark.asyncio
async def test_typing_stops_and_says_how_far_it_got(notepad):  # noqa: F811
    _, name = notepad
    gate = ActionGate(mode="auto")
    gate.listening = True
    t = tools(gate)
    await t["desktop_switch"].ainvoke({"window_title": name})
    await t["desktop_click_at"].ainvoke({"x": 500, "y": 600})
    asyncio.get_running_loop().call_later(1.6, lambda: gate.say("stop, wrong place"))
    result = str(await t["desktop_type_text"].ainvoke({"text": "0123456789" * 20}))
    done = int(re.search(r"(\d+) of 200 characters", result)[1])
    assert result.startswith("PAUSED") and "said something new" in result and 0 < done < 200
    typed = len(re.search(r"(\d{8,})", await t["desktop_read"].ainvoke({})).group(1))
    assert typed == done


@pytest.mark.asyncio
@pytest.mark.parametrize("why", [{"stop_reason": "max_tokens"}, {"finish_reason": "length"}])
async def test_a_step_that_was_cut_off_is_never_carried_out(workspace, why):
    """Half a script looked like a whole one, or its text was missing: the same step failed nine times."""
    cut = call("write_file", 1, path="long.py", content="print(1)\nprin")
    cut.response_metadata = why
    result, _ = await run(ActionGate(mode="auto"), cut, call("write_file", 2, path="part1.py", content="print(1)"), AIMessage(content="Done."))
    assert not (workspace / "long.py").exists() and (workspace / "part1.py").exists()
    assert any("cut off because it was too long" in words for words in [str(m.content) for m in SENT[1]])
    assert result["final_answer"] == "Done."
