"""Only linked people can use the chat bots: strangers' messages and button presses do nothing."""

import asyncio
import json
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock

import httpx
import pytest

from agentd.channels import linking
from agentd.channels.base import ChannelManager, LINKED_REPLY, PRIVATE_REPLY
from agentd.channels.linking import LinkedPeople, NotLinked, Person

OWNER, STRANGER = 111, 666


class AskingService:
    """An agent that asks before writing a file, and counts the tasks it was given."""

    def __init__(self):
        self.tasks, self.gates = [], []

    async def run_agent(self, task, on_event=None, gate=None, history=None):
        self.tasks.append(task)
        self.gates.append(gate)
        allowed = await gate.request("write", "Create file notes.txt", "hello")
        return {"final_answer": "written" if allowed else "not written", "verification": {}}


@pytest.fixture
def manager():
    return ChannelManager(AskingService(), approval_queue=None)


async def until(check):
    for _ in range(300):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("waited too long")


def soon(work):
    """A stranger who is wrongly obeyed would wait here for an approval: fail quickly instead."""
    return asyncio.wait_for(work, timeout=3)


# --------------------------------------------------------------- the codes


def test_a_code_links_one_account_once():
    links = LinkedPeople()
    code = links.new_code("telegram")
    me, other = Person("telegram", "1", "@me"), Person("telegram", "2", "@me")  # same name, different account
    assert not links.is_linked(me)
    assert links.use_code(me, f" /start {code.lower().replace('-', ' ')} ")
    assert not links.use_code(other, code)
    assert links.is_linked(me) and not links.is_linked(other)
    assert LinkedPeople().is_linked(me)  # still so after a restart
    assert not links.is_linked(Person("discord", "1"))  # the same number elsewhere is someone else


def test_wrong_old_replaced_and_foreign_codes_do_nothing(monkeypatch):
    links, me = LinkedPeople(), Person("telegram", "1")
    assert not links.use_code(me, "") and not links.use_code(me, "ABCD-EFGH")  # no code was asked for
    first = links.new_code("telegram")
    second = links.new_code("telegram")
    assert not links.use_code(me, first)
    assert not links.use_code(Person("discord", "1"), second)
    assert not links.use_code(Person("telegram", ""), second)
    assert not links.use_code(me, f"please {second}") and not links.use_code(me, "ünïcode")
    now = linking.time.monotonic()
    monkeypatch.setattr(linking.time, "monotonic", lambda: now + linking.CODE_MINUTES * 60 + 1)
    assert not links.use_code(me, second)
    assert links.people("telegram") == []


@pytest.mark.parametrize("content", ["", "not json", "[]", '{"telegram": "1"}', '{"telegram": [{"name": "x"}, 5]}'])
def test_a_damaged_file_means_nobody_is_linked(content):
    linking.store_path().write_text(content, encoding="utf-8")
    assert LinkedPeople().people("telegram") == [] and not LinkedPeople().is_linked(Person("telegram", ""))


# ------------------------------------------------------------- the manager


@pytest.mark.asyncio
async def test_a_stranger_is_told_once_in_private_and_never_in_a_group(manager):
    channel = Obj(name="telegram")
    private, group = Person("telegram", "666", direct=True), Person("telegram", "667")
    assert await soon(manager.handle_text(channel, "delete everything", "5", private)) == PRIVATE_REPLY
    assert await soon(manager.handle_text(channel, "delete everything", "5", private)) is None
    assert await soon(manager.handle_text(channel, "delete everything", "5", group)) is None
    assert manager.workflow_service.tasks == []
    with pytest.raises(NotLinked):
        await manager.handle_approval_callback("any", "approved", private)


@pytest.mark.asyncio
async def test_unlinking_stops_what_the_person_started(manager):
    me = Person("telegram", "1", direct=True)
    channel = Obj(name="telegram", send_approval=AsyncMock())
    assert await manager.handle_text(channel, manager.links.new_code("telegram"), "5", me) == LINKED_REPLY
    run = asyncio.create_task(manager.handle_text(channel, "write it", "5", me))
    await until(lambda: channel.send_approval.await_count)
    assert manager.unlink("telegram", "1") and not manager.unlink("telegram", "1")
    assert "not written" in await run
    assert manager.workflow_service.gates[0].stopped and manager.running == {}
    await soon(manager.handle_text(channel, "again", "5", me))
    assert len(manager.workflow_service.tasks) == 1


# ------------------------------------------------- the real bots, no network


@pytest.mark.asyncio
async def test_telegram_obeys_only_the_linked_account(manager):
    from agentd.channels.telegram import TelegramChannel

    calls = []

    def telegram(request):
        calls.append((request.url.path.rsplit("/", 1)[1], json.loads(request.content)))
        return httpx.Response(200, json={"ok": True})

    bot = TelegramChannel(token="t", allowed_chat_ids="")
    bot._client = httpx.AsyncClient(transport=httpx.MockTransport(telegram))
    manager.register(bot)
    sent = lambda: [body["text"] for method, body in calls if method == "sendMessage"]

    async def message(user, text, **extra):
        await bot._handle_update({"message": {"text": text, "from": {"id": user, "username": f"u{user}"},
                                              "chat": {"id": -5, "type": "group"}, **extra}})

    async def press(user, data):
        await bot._handle_update({"callback_query": {"id": "c", "data": data, "from": {"id": user, "username": f"u{user}"},
                                                     "message": {"message_id": 9, "chat": {"id": -5}}}})

    code = manager.links.new_code("telegram")
    await message(OWNER, code, sender_chat={"id": -5})  # an anonymous admin is nobody in particular
    await message(OWNER, code, **{"from": {"id": OWNER, "is_bot": True}})
    assert manager.links.people("telegram") == []
    await message(OWNER, code)
    await until(lambda: LINKED_REPLY in sent())
    await message(STRANGER, code)
    await message(STRANGER, "read my files")
    await asyncio.sleep(0.05)
    assert manager.workflow_service.tasks == []

    await message(OWNER, "write it")
    await until(lambda: any("wants to" in text for text in sent()))
    question = next(iter(manager.pending_actions))
    calls.clear()
    await press(STRANGER, f"approve:{question}")
    assert [method for method, _ in calls] == ["answerCallbackQuery"]  # told no; the buttons stay
    assert question in manager.pending_actions
    await press(OWNER, f"approve:{question}")
    await until(lambda: any("written" in text for text in sent()))
    assert "not written" not in " ".join(sent())
    await bot._client.aclose()


@pytest.mark.asyncio
async def test_discord_obeys_only_the_linked_account(manager):
    discord = pytest.importorskip("discord")
    from agentd.channels.discord import ApprovalView, DiscordChannel

    bot = DiscordChannel(token="t", allowed_channel_ids="7")
    manager.register(bot)

    def message(user, text, guild=None, webhook=None):
        author = Obj(id=user, bot=False, __str__=lambda self: "same name")
        return Obj(author=author, webhook_id=webhook, content=text, guild=guild, channel=Obj(id=7), reply=AsyncMock())

    code = manager.links.new_code("discord")
    forged = message(OWNER, code, guild=Obj(), webhook=3)  # a webhook can carry any name
    await bot._handle_message(forged)
    forged.reply.assert_not_awaited()
    linked = message(OWNER, code)
    await bot._handle_message(linked)
    linked.reply.assert_awaited_once_with(LINKED_REPLY)

    # A direct message skips the allowed channels, so it must not skip this
    await soon(bot._handle_message(message(STRANGER, "read my files")))
    await soon(bot._handle_message(message(STRANGER, "read my files", guild=Obj())))
    assert manager.workflow_service.tasks == []

    bot.send_approval = AsyncMock()
    run = asyncio.create_task(bot._handle_message(message(OWNER, "write it")))
    await until(lambda: bot.send_approval.await_count)
    view = ApprovalView(manager, next(iter(manager.pending_actions)))

    def press(user):
        return Obj(user=Obj(id=user), response=Obj(edit_message=AsyncMock(), send_message=AsyncMock()))

    stranger, owner = press(STRANGER), press(OWNER)
    await view._resolve(stranger, "approved")
    stranger.response.edit_message.assert_not_awaited()
    assert stranger.response.send_message.await_args.kwargs == {"ephemeral": True} and not run.done()
    await view._resolve(owner, "approved")
    owner.response.edit_message.assert_awaited_once()
    await run


@pytest.mark.asyncio
async def test_slack_obeys_only_the_linked_account_and_answers_slack_first(manager):
    from agentd.channels.slack import SlackChannel

    bot = SlackChannel(app_token="a", bot_token="b", allowed_channels="")
    posts, order = [], []
    bot._post = lambda channel, text, blocks=None: posts.append(text)
    manager.register(bot)
    client = Obj(send_socket_mode_response=lambda reply: order.append(len(manager.workflow_service.tasks)))

    async def event(user, text):
        payload = {"event": {"type": "message", "user": user, "text": text, "channel": "C1", "channel_type": "channel"}}
        await bot._handle_request(client, Obj(type="events_api", envelope_id="e", payload=payload))

    async def press(user, action):
        payload = {"user": {"id": user, "username": "same"}, "channel": {"id": "C1"}, "actions": [{"action_id": action}]}
        await bot._handle_request(client, Obj(type="interactive", envelope_id="e", payload=payload))

    await event("U1", manager.links.new_code("slack"))
    assert posts == [LINKED_REPLY]
    await soon(event("U6", "read my files"))
    assert manager.workflow_service.tasks == []

    order.clear()
    run = asyncio.create_task(event("U1", "write it"))
    await until(lambda: manager.pending_actions)
    assert order == [0]  # Slack had its answer before the task began, so it does not send it twice
    question = next(iter(manager.pending_actions))
    await press("U6", f"approve:{question}")
    assert question in manager.pending_actions and not run.done()
    await press("U1", f"approve:{question}")
    await run
    assert any(text.startswith("written") for text in posts)
