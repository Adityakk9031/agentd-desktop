"""Offline tests for the channel layer (no network)."""

import pytest

from agentd.channels.linking import Person
from agentd.channels.base import (
    ChannelManager,
    MessagingChannel,
    format_approval_card,
    format_task_reply,
)


ME = Person("fake", "1", "me", direct=True)


@pytest.fixture(autouse=True)
def i_am_linked(private_data):
    from agentd.channels.linking import LinkedPeople

    links = LinkedPeople()
    assert links.use_code(ME, links.new_code("fake"))


class FakeWorkflowService:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    async def run_agent(self, task, on_event=None, gate=None, history=None):
        self.calls.append(task)
        return self.results.pop(0) if self.results else {"final_answer": "Done."}


class FakeChannel(MessagingChannel):
    name = "fake"

    def __init__(self):
        super().__init__()
        self.sent = []
        self.approval_cards = []

    async def start(self):
        pass

    async def stop(self):
        pass

    async def send_text(self, chat_ref, text):
        self.sent.append((chat_ref, text))

    async def send_approval(self, approval):
        self.approval_cards.append(approval)


# ------------------------------------------------------------ formatting


def test_a_task_reply_is_the_answer_and_never_too_long():
    assert format_task_reply("x", {"final_answer": "22C"}) == "22C"
    assert "x" in format_task_reply("x", {})
    assert len(format_task_reply("x", {"final_answer": "a" * 9000})) <= 3500


# -------------------------------------------------------- channel manager


@pytest.mark.asyncio
async def test_manager_replies_with_the_answer():
    manager = ChannelManager(FakeWorkflowService([{"final_answer": "Fixed text."}]))
    channel = FakeChannel()
    manager.register(channel)
    assert await manager.handle_text(channel, "check grammar", "chat-1", ME) == "Fixed text."
    assert channel.approval_cards == []


@pytest.mark.asyncio
async def test_manager_unknown_approval_callback(tmp_path):
    service = FakeWorkflowService([])
    manager = ChannelManager(service)
    note = await manager.handle_approval_callback("nope", "approved", ME)
    assert "already answered" in note


@pytest.mark.asyncio
async def test_manager_ignores_blank_text(tmp_path):
    service = FakeWorkflowService([])
    manager = ChannelManager(service)
    assert await manager.handle_text(FakeChannel(), "   ", "c", ME) is None
    assert service.calls == []


# ------------------------------------------------- direct-answer graph path


class AgentService:
    """Workflow service whose agent asks before writing a file."""

    def __init__(self):
        self.histories = []

    async def run_agent(self, task, on_event=None, gate=None, history=None):
        self.histories.append(list(history or []))
        allowed = await gate.request("write", "Create file notes.txt", "hello")
        return {"final_answer": "Saved notes.txt" if allowed else "I did not write the file."}


@pytest.mark.asyncio
@pytest.mark.parametrize("decision, expected", [("approved", "Saved notes.txt"), ("rejected", "I did not write the file.")])
async def test_agent_question_is_answered_from_the_chat(tmp_path, decision, expected):
    import asyncio

    manager = ChannelManager(AgentService())
    channel = FakeChannel()
    manager.register(channel)

    run = asyncio.create_task(manager.handle_text(channel, "make a note", "chat-1", ME))
    while not channel.approval_cards:
        await asyncio.sleep(0.01)
    card = channel.approval_cards[0]
    assert "The agent wants to: Create file notes.txt" in format_approval_card(card) and not run.done()

    note = await manager.handle_approval_callback(card.id, decision, ME)
    reply = await run

    assert expected in reply and ("Allowed" in note or "Denied" in note)
    assert manager.pending_actions == {}


@pytest.mark.asyncio
async def test_chat_keeps_the_conversation_per_chat(tmp_path):
    import asyncio

    service = AgentService()
    manager = ChannelManager(service)
    channel = FakeChannel()
    manager.register(channel)

    for turn in range(2):
        run = asyncio.create_task(manager.handle_text(channel, "make a note", "chat-1", ME))
        while len(channel.approval_cards) <= turn:  # wait for this turn's question
            await asyncio.sleep(0.01)
        await manager.handle_approval_callback(channel.approval_cards[-1].id, "approved", ME)
        await run

    assert service.histories[0] == [] and len(service.histories[1]) == 2
