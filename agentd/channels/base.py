"""Channel layer — one agent brain, many doors.

Telegram, Discord and Slack all route through :class:`ChannelManager`: an
inbound message becomes a task, the agent runs, and its questions arrive as
cards with Approve/Reject buttons.

Only linked people (see linking.py) can give tasks or answer questions. The
manager checks that, so no channel can forget to.
"""

import asyncio
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set

from agentd.channels.linking import LinkedPeople, NotLinked, Person

logger = logging.getLogger("agentd.channels.base")

LINKED_REPLY = "Linked. This bot now does what you ask, on the computer where agentd is running. Send me a task to begin."
PRIVATE_REPLY = ("This bot is private. If it is yours, open agentd, go to Tools, "
                 "click Link my account, and send me the code it shows.")
NOT_YOURS = "Only people linked to this bot in agentd can answer that."


def format_task_reply(task: str, result: Dict[str, Any]) -> str:
    """The message a finished task is answered with."""
    return str(result.get("final_answer") or f"Task completed: {task}")[:3500]


@dataclass
class ActionCard:
    """A question from a running agent, shown with Approve / Reject buttons."""

    id: str
    chat_ref: str
    task: str                      # what the agent wants to do
    final_answer: Optional[str]    # the detail (command, file contents, ...)


def format_approval_card(card: ActionCard) -> str:
    """The text shown above Approve/Reject buttons on every channel."""
    lines = [f"\U0001F512 The agent wants to: {str(card.task)[:300]}"]
    if card.final_answer:
        lines += ["", str(card.final_answer)[:1500]]
    lines += ["", "Approve to let it continue, reject to skip this step."]
    return "\n".join(lines)


class MessagingChannel(ABC):
    """Base class for every notification/chat integration."""

    name: str = "channel"

    def __init__(self):
        self.manager: Optional["ChannelManager"] = None
        self.about: Any = None   # the bot's name and page (channels.bots.About), once known
        self.problem: str = ""   # why it is not working right now, in words for the person
        self.logger = logging.getLogger(f"channels.{self.name}")

    def attach(self, manager: "ChannelManager") -> None:
        self.manager = manager

    @abstractmethod
    async def start(self) -> None:
        """Begin receiving events (no-op when unconfigured)."""

    @abstractmethod
    async def stop(self) -> None:
        """Disconnect cleanly."""

    @abstractmethod
    async def send_text(self, chat_ref: str, text: str) -> None:
        """Send a plain message to a chat/channel reference."""

    async def send_private(self, person_id: str, text: str) -> None:
        """Write to one person. On most services their private chat goes by their own id."""
        await self.send_text(person_id, text)

    @abstractmethod
    async def send_approval(self, approval) -> None:
        """Show a question from the agent with Approve/Reject buttons."""


class ChannelManager:
    """Routes inbound messages to the agent and its questions back out."""

    def __init__(self, workflow_service):
        self.workflow_service = workflow_service
        self.channels: Dict[str, MessagingChannel] = {}
        self.pending_actions: Dict[str, Any] = {}          # question id -> the run's gate
        self.histories: Dict[str, List[Dict[str, str]]] = {}  # per chat, so follow-ups make sense
        self.links = LinkedPeople()
        self.running: Dict[Any, Set[Any]] = {}  # (channel, person id) -> the gates of their running tasks
        self._told: Set[Any] = set()            # strangers who were already told the bot is private
        self.logger = logging.getLogger("agentd.channels.manager")

    def register(self, channel: MessagingChannel) -> None:
        channel.attach(self)
        self.channels[channel.name] = channel
        self.logger.info(f"Registered channel: {channel.name}")

    async def start_all(self) -> None:
        for channel in self.channels.values():
            try:
                await channel.start()
            except Exception as exc:  # one bot that cannot start must not keep agentd from starting
                channel.problem = "Could not start. Check the bot token."
                self.logger.warning(f"Could not start {channel.name}: {type(exc).__name__}")

    async def replace(self, name: str, channel: Optional[MessagingChannel]) -> None:
        """Put a bot in place of the one now running under this name, or only stop that one (None)."""
        before = self.channels.pop(name, None)
        if before is not None:
            try:
                await before.stop()
            except Exception as exc:
                self.logger.warning(f"Error stopping {name}: {type(exc).__name__}")
        if channel is not None:
            self.register(channel)
            await channel.start()

    async def stop_all(self) -> None:
        for channel in self.channels.values():
            try:
                await channel.stop()
            except Exception as exc:
                self.logger.warning(f"Error stopping {channel.name}: {exc}")

    # ------------------------------------------------------------- inbound

    async def handle_text(
        self, channel: MessagingChannel, text: str, chat_ref: str, person: Person
    ) -> Optional[str]:
        """
        Give an inbound message to the agent, if a linked person sent it.

        Returns the reply to send, or None when there is nothing to say.
        """
        text = (text or "").strip()
        if not text:
            return None
        if self.links.use_code(person, text):
            return LINKED_REPLY
        if not self.links.is_linked(person):
            return self._turn_away(person)

        from agentd.services.automations import AutomationStore
        from agentd.services.reminders import set_reminder

        reminder = await asyncio.to_thread(lambda: set_reminder(text, AutomationStore(), phone=True))
        if reminder:
            return reminder
        self.logger.info(f"[{channel.name}] Task from chat {chat_ref}: {text[:80]}")
        return await self._run_agent(channel, text, chat_ref, person)

    def _turn_away(self, person: Person) -> Optional[str]:
        """A stranger hears once, and only in private, that the bot is not for them."""
        key = (person.channel, person.id)
        if key in self._told:
            return None
        if len(self._told) > 1000:
            self._told.clear()
        self._told.add(key)
        self.logger.info(f"[{person.channel}] Ignored a message from an account that is not linked ({person.id})")
        return PRIVATE_REPLY if person.direct else None

    async def tell_linked(self, text: str) -> int:
        """Send something to every linked person, on every bot that is running. Returns how many it was sent to."""
        sent = 0
        for channel in list(self.channels.values()):
            for person in self.links.people(channel.name):
                try:
                    await channel.send_private(person["id"], text)
                    sent += 1
                except Exception as exc:
                    self.logger.warning(f"Could not write to a {channel.name} account: {type(exc).__name__}")
        return sent

    def unlink(self, channel: str, person_id: str) -> bool:
        """Forget a person, and stop what they started."""
        gone = self.links.unlink(channel, person_id)
        for gate in list(self.running.get((channel, person_id), ())):
            gate.stop()
        return gone

    async def _run_agent(self, channel: MessagingChannel, text: str, chat_ref: str, person: Person) -> Optional[str]:
        """Run the tool-using agent; its questions arrive in the chat as buttons."""
        from agentd.safety.gate import ActionGate

        loop = asyncio.get_running_loop()
        key = f"{channel.name}:{chat_ref}"
        history = self.histories.setdefault(key, [])
        asked: List[str] = []

        def on_event(event: Dict[str, Any]) -> None:
            if event.get("type") != "approval":
                return
            self.pending_actions[event["id"]] = gate
            asked.append(event["id"])
            card = ActionCard(id=event["id"], chat_ref=chat_ref, task=event["title"], final_answer=event.get("detail"))
            loop.create_task(channel.send_approval(card))

        gate = ActionGate(mode="ask", on_event=on_event, interactive=True)
        theirs = self.running.setdefault((person.channel, person.id), set())
        theirs.add(gate)
        try:
            result = await self.workflow_service.run_agent(text, on_event=on_event, gate=gate, history=list(history))
        finally:
            theirs.discard(gate)
            if not theirs:
                self.running.pop((person.channel, person.id), None)
            for action_id in asked:
                self.pending_actions.pop(action_id, None)
        history += [{"role": "user", "content": text}, {"role": "assistant", "content": result.get("final_answer") or ""}]
        del history[:-12]
        return format_task_reply(text, result)

    async def handle_approval_callback(
        self, approval_id: str, decision: str, person: Person
    ) -> str:
        """Resolve an approval from a button tap. Raises NotLinked when a stranger pressed it."""
        if not self.links.is_linked(person):
            raise NotLinked(NOT_YOURS)
        gate = self.pending_actions.pop(approval_id, None)
        if gate is not None:  # a question from an agent that is still running
            allowed = decision == "approved"
            if not gate.resolve(approval_id, "once" if allowed else "deny"):
                return "That question is no longer waiting for an answer."
            return "Allowed. The agent is continuing." if allowed else "Denied. The agent will skip that step."
        return "That question was already answered or is too old."
