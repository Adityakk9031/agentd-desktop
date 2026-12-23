"""Action gate — the agent pauses and asks before it changes anything.

Every tool that writes a file, runs a command or opens something calls
``await gate.request(...)`` first. In "ask" mode the run waits there until a
person answers (allow once / allow for the rest of this task / deny). In
"auto" mode it proceeds without asking. In "smart" mode a reviewer model
(agentd.safety.reviewer) looks first: routine actions run, the rest ask.
Either way the hard rules in agentd.computer.safety are applied before the gate is even reached.

The gate lives outside the model: nothing the model writes can answer it.
"""

import asyncio
import contextvars
import uuid
from typing import Any, Awaitable, Callable, Dict, List, Optional

from agentd.safety.reviewer import REVIEWABLE  # logins, services, purchases and hand-overs always ask

ASK, AUTO, SMART = "ask", "auto", "smart"
MODES = (ASK, AUTO, SMART)
ONCE, ALWAYS, DENY = "once", "always", "deny"
CHANGED = "changed"  # the user gave a new instruction instead of answering
MAX_SAID = 4000
# Set around one tool call by agentd.runtime.steering, to learn that its question was dropped
SUPERSEDED: contextvars.ContextVar = contextvars.ContextVar("agentd_superseded", default=None)


class ActionGate:
    def __init__(
        self,
        mode: str = ASK,
        on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
        interactive: bool = True,
        audit_log: Any = None,
        timeout_seconds: float = 900,
        reviewer: Optional[Callable[..., Awaitable[str]]] = None,
        task: str = "",
    ):
        self.mode = mode if mode in MODES else ASK
        self.reviewer = reviewer            # smart mode: async (kind, title, detail, task) -> approve|deny|escalate
        self.task = task                    # what the user asked for, so the reviewer can check the action fits
        self.on_event = on_event
        self.interactive = interactive      # False: nobody is there to answer (automations)
        self.audit = audit_log
        self.timeout = timeout_seconds
        self.pending: Dict[str, asyncio.Future] = {}
        self.allowed_kinds: set = set()     # kinds the user allowed for the rest of this task
        self.stopped = False                # the user stopped the task (Esc twice)
        self.on_stop: Optional[Callable[[], None]] = None
        self.said: List[str] = []           # what the user said during the task and the agent has not read yet
        self.listening = False              # True while the agent can still take in something new

    def _emit(self, event: Dict[str, Any]) -> None:
        if self.on_event:
            try:
                self.on_event(event)
            except Exception:
                pass

    def _record(self, kind: str, title: str, outcome: str) -> None:
        if self.audit is not None:
            self.audit.log(node="gate", event=f"{kind}: {title}"[:500], value=outcome, outcome=outcome)

    async def request(self, kind: str, title: str, detail: str = "", force: bool = False) -> bool:
        """True when the action may run. ``force`` asks even with full access (payments, handing over to the user)."""
        if self.stopped:
            return False
        if not force and (self.mode == AUTO or kind in self.allowed_kinds):
            self._record(kind, title, "allowed")
            return True
        if not force and self.mode == SMART and kind in REVIEWABLE and await self._reviewed(kind, title, detail):
            return True
        if not self.interactive:
            self._record(kind, title, "declined-unattended")
            return False

        action_id = uuid.uuid4().hex[:12]
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self.pending[action_id] = future
        self._emit({"type": "approval", "id": action_id, "kind": kind, "title": title, "detail": detail[:4000],
                    "once_only": force})
        try:
            decision = await asyncio.wait_for(future, timeout=self.timeout)
        except asyncio.TimeoutError:
            decision = DENY
        finally:
            self.pending.pop(action_id, None)
        if decision == ALWAYS and not force:
            self.allowed_kinds.add(kind)
        self._emit({"type": "approval_resolved", "id": action_id, "decision": decision})
        if decision == CHANGED and SUPERSEDED.get() is not None:
            SUPERSEDED.get()["superseded"] = True
        self._record(kind, title, "approved" if decision in (ONCE, ALWAYS) else "denied")
        return decision in (ONCE, ALWAYS)

    async def _reviewed(self, kind: str, title: str, detail: str) -> bool:
        """True when the reviewer approved. Anything else falls through to asking the user."""
        reviewer = self.reviewer
        if reviewer is None:
            from agentd.safety.reviewer import review as reviewer
        try:
            outcome = await reviewer(kind, title, detail, self.task)
        except Exception:
            outcome = "escalate"
        if outcome != "approve":
            return False
        self._record(kind, title, "allowed-by-reviewer")
        self._emit({"type": "reviewed", "kind": kind, "title": title})
        return True

    def resolve(self, action_id: str, decision: str) -> bool:
        """Answer a pending request. False if there is no such request."""
        return decision in (ONCE, ALWAYS, DENY) and self._settle(action_id, decision)

    def _settle(self, action_id: str, decision: str) -> bool:
        future = self.pending.get(action_id)
        if future is None or future.done():
            return False
        future.get_loop().call_soon_threadsafe(lambda: future.done() or future.set_result(decision))
        return True

    def say(self, text: str) -> bool:
        """Give the running task something new to take into account. False when it can no longer take it in."""
        text = text.strip()[:MAX_SAID]
        if not text or self.stopped or not self.listening:
            return False
        self.said.append(text)
        self.task += f"\nLater the user added: {text}"  # the reviewer judges actions against this too
        self._emit({"type": "heard", "text": text})
        for action_id in list(self.pending):
            self._settle(action_id, CHANGED)
        return True

    def take_said(self) -> List[str]:
        said, self.said = self.said, []
        return said

    def stop(self) -> None:
        """End the task now: refuse what is waiting and anything after it. Safe to call from any thread."""
        self.stopped = True
        self.cancel_all()
        if self.on_stop:
            self.on_stop()

    def cancel_all(self) -> None:
        for action_id in list(self.pending):
            self.resolve(action_id, DENY)
