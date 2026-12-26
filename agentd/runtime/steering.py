"""Change your mind while the agent works.

What you type or say during a task reaches the agent at once, inside the same
task, so it keeps what it already knows and has done:

- A question it was waiting on ("May I…?") is dropped: you said something else instead.
- Text it is typing on the desktop stops where it is.
- Steps it had planned but not started are not carried out.
- Then it reads your message and goes on from there.

A command or file change that is already running is allowed to finish; the Stop
button and Esc twice are for ending things. Messages are only ever added to the
conversation, never changed (see agentd.runtime.journal for why that matters).

AnyDive (Apache-2.0), localdive (Apache-2.0), Doppio (MIT) and MiniSkydive
(Apache-2.0) let you correct a running task too; this code is our own.
"""

from typing import Any, List

from langchain_core.messages import HumanMessage, ToolMessage

from agentd.safety.gate import SUPERSEDED, ActionGate

SKIPPED = "NOT DONE: the user said something new before this step started. Read their message, then decide what to do."
ASKED = "NOT DONE: instead of answering the question about this step, the user said something new. Read their message, then decide what to do."

CUT_OFF = ("ERROR: your message was cut off because it was too long, so this step was not carried out and nothing was changed. "
           "Do it in smaller parts: create the file with the first part, then add the rest with edit_file or in further files.")


def _cut_off(message: Any) -> bool:
    """The model reached its limit in the middle of this message. What it wanted to write is then only half there."""
    about = getattr(message, "response_metadata", None) or {}
    reason = about.get("stop_reason") or about.get("finish_reason") or about.get("done_reason")
    return str(reason).lower() in ("max_tokens", "length", "model_length")


def _heard(gate: ActionGate) -> List[HumanMessage]:
    return [HumanMessage(f"[Said while you were working] {text}") for text in gate.take_said()]


def steering(gate: ActionGate, recovery: Any = None) -> Any:
    """Middleware that hands the agent what the user says during the task."""
    from langchain.agents.middleware import AgentMiddleware, hook_config

    class Steering(AgentMiddleware):
        async def abefore_model(self, state, runtime):
            return {"messages": _heard(gate)} if gate.said else None

        @hook_config(can_jump_to=["model"])
        async def aafter_model(self, state, runtime):
            calls = getattr(state["messages"][-1], "tool_calls", None) or []
            if calls and not gate.said and _cut_off(state["messages"][-1]):
                return {"messages": [ToolMessage(CUT_OFF, tool_call_id=c["id"], name=c["name"], status="error") for c in calls], "jump_to": "model"}
            if not gate.said:
                if not calls:
                    check = recovery.before_finishing() if recovery is not None and not gate.stopped else ""
                    if check:  # its last step failed: another way first, or a plain word about it
                        return {"messages": [HumanMessage(check)], "jump_to": "model"}
                    gate.listening = False  # this was the final answer; what comes now is a new task
                return None
            skipped = [ToolMessage(SKIPPED, tool_call_id=c["id"], name=c["name"], status="error") for c in calls]
            return {"messages": [*skipped, *_heard(gate)], "jump_to": "model"}

        async def awrap_tool_call(self, request, handler):
            call = request.tool_call
            if gate.said:
                return ToolMessage(SKIPPED, tool_call_id=call["id"], name=call["name"], status="error")
            mark = {"superseded": False}
            token = SUPERSEDED.set(mark)  # the gate notes here that this very step's question was dropped
            try:
                result = await handler(request)
            finally:
                SUPERSEDED.reset(token)
            if mark["superseded"]:
                return ToolMessage(ASKED, tool_call_id=call["id"], name=call["name"], status="error")
            return result

    return Steering()
