"""Connecting a chat bot by pasting its token: checked first, started at once, kept in the keychain, never shown."""

import asyncio
import os
from types import SimpleNamespace

import httpx
import pytest

from agentd.channels import bots
from agentd.channels.base import ChannelManager, MessagingChannel
from agentd.channels.linking import Person
from agentd.safety import keys

TELEGRAM = "123456789:" + "A" * 35
DISCORD = "M" * 24 + ".abcdef." + "x" * 38


class Quiet(MessagingChannel):
    """A bot that only notes whether it is on."""

    name = "telegram"

    def __init__(self, token):
        super().__init__()
        self.token, self.on, self.configured = token, False, True

    async def start(self):
        self.on = True

    async def stop(self):
        self.on = False

    async def send_text(self, chat_ref, text): ...

    async def send_approval(self, approval): ...


def fake_web(reply):
    """httpx for channels.bots only, with every request answered by reply."""
    client = lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(reply))  # noqa: E731
    return SimpleNamespace(AsyncClient=client, HTTPError=httpx.HTTPError)


@pytest.fixture
def service(monkeypatch):
    """The services' answers: path ending -> (status, data). Notes what was asked."""
    answers, asked = {}, []

    def reply(request):
        asked.append(request)
        for ending, (status, data) in answers.items():
            if request.url.path.endswith(ending):
                return httpx.Response(status, json=data)
        return httpx.Response(404, json={"ok": False})

    monkeypatch.setattr(bots, "httpx", fake_web(reply))
    answers["getMe"] = (200, {"ok": True, "result": {"username": "my_pc_bot"}})
    answers["getWebhookInfo"] = (200, {"ok": True, "result": {"url": ""}})
    answers["applications/@me"] = (200, {"id": "42", "name": "PC", "flags": 1 << 19, "bot": {"username": "pc"}})
    return answers, asked


@pytest.fixture
def manager(monkeypatch, tmp_path):
    from agentd import channels

    monkeypatch.setattr(channels, "make_channel", lambda name, token: Quiet(token))
    monkeypatch.setattr(keys, "_env_file", lambda: tmp_path / ".env")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    return ChannelManager(None)


@pytest.mark.asyncio
async def test_a_good_token_starts_the_bot_and_is_kept(service, manager, tmp_path):
    about = await bots.connect(manager, "telegram", f"  {TELEGRAM}\n")
    assert (about.name, about.url) == ("@my_pc_bot", "https://t.me/my_pc_bot")
    first = manager.channels["telegram"]
    assert first.on and first.token == TELEGRAM and os.environ["TELEGRAM_BOT_TOKEN"] == TELEGRAM
    assert TELEGRAM in (tmp_path / ".env").read_text(encoding="utf-8")  # the tests have no keychain

    await bots.connect(manager, "telegram", TELEGRAM[:-1] + "B")  # a new token takes the old one's place
    assert not first.on and manager.channels["telegram"].on


@pytest.mark.asyncio
async def test_disconnecting_forgets_the_token_and_the_people_and_stops_their_tasks(service, manager, tmp_path):
    await bots.connect(manager, "telegram", TELEGRAM)
    bot = manager.channels["telegram"]
    assert manager.links.use_code(Person("telegram", "7", "@me"), manager.links.new_code("telegram"))

    class Gate:
        stopped = False

        def stop(self):
            self.stopped = True

    manager.running[("telegram", "7")] = {gate := Gate()}
    await bots.disconnect(manager, "telegram")
    assert not bot.on and gate.stopped and "telegram" not in manager.channels and manager.links.people("telegram") == []
    assert "TELEGRAM_BOT_TOKEN" not in os.environ and TELEGRAM not in (tmp_path / ".env").read_text(encoding="utf-8")


@pytest.mark.asyncio
@pytest.mark.parametrize("name, token, answer, says", [
    ("telegram", "hello", None, "does not look like"),
    ("telegram", "123456789:AAA/../../x?y=" + "A" * 30, None, "does not look like"),
    ("telegram", TELEGRAM, ("getMe", (401, {"ok": False})), "does not accept"),
    ("telegram", TELEGRAM, ("getMe", (502, {})), "busy"),
    ("telegram", TELEGRAM, ("getWebhookInfo", (200, {"ok": True, "result": {"url": "https://x.test"}})), "Another program"),
    ("discord", "nope", None, "does not look like"),
    ("discord", DISCORD, ("applications/@me", (401, {})), "does not accept"),
    ("discord", DISCORD, ("applications/@me", (200, {"id": "42", "flags": 0})), "Message Content Intent"),
    ("slack", "xoxb-1", None, "cannot be set up"),
])
async def test_a_wrong_token_is_explained_and_never_kept(service, manager, tmp_path, name, token, answer, says):
    answers, asked = service
    if answer:
        answers.update([answer])
    with pytest.raises(bots.BotError) as error:
        await bots.connect(manager, name, token)
    assert says in str(error.value) and token not in str(error.value)
    assert not manager.channels and not (tmp_path / ".env").exists()
    assert answer or not asked  # what is no token is not even sent


@pytest.mark.asyncio
async def test_no_connection_is_said_without_the_token(manager, monkeypatch, caplog):
    def fail(request):
        raise httpx.ConnectError(f"no route to {request.url}")

    monkeypatch.setattr(bots, "httpx", fake_web(fail))
    with pytest.raises(bots.BotError, match="internet connection") as error:
        await bots.connect(manager, "telegram", TELEGRAM)
    assert TELEGRAM not in str(error.value) + caplog.text


@pytest.mark.asyncio
async def test_a_discord_bot_comes_with_its_invitation(service):
    about = await bots.check("discord", DISCORD)
    assert about.name == "pc" and "client_id=42&scope=bot&permissions=68608" in about.url
    assert service[1][0].headers["Authorization"] == f"Bot {DISCORD}"


@pytest.mark.asyncio
async def test_a_refused_telegram_bot_waits_and_says_why(monkeypatch):
    """It asked again at once, without end."""
    from agentd.channels import telegram

    bot, asked, waits = telegram.TelegramChannel(TELEGRAM), [], []

    def reply(request):
        asked.append(1)
        return httpx.Response(401, json={"ok": False, "error_code": 401})

    async def pause(seconds):
        waits.append(seconds)
        bot._running = len(waits) < 3

    bot._client, bot._running = httpx.AsyncClient(transport=httpx.MockTransport(reply)), True
    monkeypatch.setattr(telegram.asyncio, "sleep", pause)
    await asyncio.wait_for(bot._poll_loop(), 5)
    assert waits == [30, 30, 30] and len(asked) == 3 and "no longer accepts" in bot.problem


def test_a_blank_name_keeps_a_saved_bot_off(monkeypatch):
    """The test servers rely on this: an empty TELEGRAM_BOT_TOKEN must not wake the bot in the keychain."""
    import keyring

    monkeypatch.setattr(keys, "keychain_enabled", lambda: True)
    monkeypatch.setattr(keyring, "get_password", lambda service, name: "saved")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    monkeypatch.delenv("DISCORD_BOT_TOKEN", raising=False)
    assert keys.load_keys(["TELEGRAM_BOT_TOKEN", "DISCORD_BOT_TOKEN"], blank_means_off=True) == ["DISCORD_BOT_TOKEN"]
    monkeypatch.delenv("DISCORD_BOT_TOKEN")


def test_the_page_can_connect_and_disconnect_and_never_sees_the_token(service, monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from agentd import channels
    from agentd.server import app as module

    monkeypatch.setattr(channels, "make_channel", lambda name, token: Quiet(token))
    monkeypatch.setattr(keys, "_env_file", lambda: tmp_path / ".env")
    for name in ("TELEGRAM_BOT_TOKEN", "DISCORD_BOT_TOKEN", "SLACK_APP_TOKEN", "SLACK_BOT_TOKEN"):
        monkeypatch.setenv(name, "")
    monkeypatch.setattr(module, "API_TOKEN", "", raising=False)
    monkeypatch.setattr(module, "channel_manager", ChannelManager(None))
    client = TestClient(module.app, base_url="http://127.0.0.1")
    wrong = client.post("/api/chat-apps/telegram/token", json={"token": "hello"})
    assert wrong.status_code == 400 and "does not look like" in wrong.json()["detail"]
    said = client.post("/api/chat-apps/telegram/token", json={"token": TELEGRAM})
    assert said.status_code == 200 and said.json()["bot"] == "@my_pc_bot"
    listed = client.get("/api/chat-apps")
    telegram = listed.json()["apps"][0]
    assert telegram["running"] and telegram["bot"] == "@my_pc_bot" and not telegram["missing"]
    assert TELEGRAM not in said.text + listed.text
    assert client.post("/api/chat-apps/telegram/code").status_code == 200
    assert client.delete("/api/chat-apps/telegram/token").status_code == 200
    assert client.get("/api/chat-apps").json()["apps"][0]["missing"] == ["TELEGRAM_BOT_TOKEN"]
