"""Apps the user connects: signing in once, staying connected, and asking before changes.

The app and its sign-in are real (tests/oauth_app.py, over HTTP on this
computer). Only the browser is played by a plain web request.
"""

import asyncio
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from agentd.safety import keys
from agentd.safety.gate import ActionGate
from agentd.safety.permissions import PermissionPolicy
from agentd.tools import connected, connections, sign_in

NOTES = '''
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
mcp = FastMCP("notes")

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def read_note(name: str) -> str:
    """Read one note."""
    return "note " + name

@mcp.tool()
def add_note(text: str) -> str:
    """Add a note."""
    return "added " + text

if {many}:
    for n in range(30):
        mcp.add_tool(lambda n=n: str(n), name=f"look_at_{{n}}", description=f"Shelf {{n}}", annotations=ToolAnnotations(readOnlyHint=True))
mcp.run(transport="stdio")
'''


@pytest.fixture(autouse=True)
def clean(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTD_MCP_SERVERS", str(tmp_path / "mcp.json"))
    monkeypatch.setattr(connected, "_kept", {})
    monkeypatch.setattr(connected, "STATUS", {})


def text_of(raw):
    return raw if isinstance(raw, str) else "".join(b.get("text", "") for b in raw if isinstance(b, dict))


def add_notes(folder: Path, many: bool = False):
    script = folder / "notes.py"
    script.write_text(NOTES.format(many=many), encoding="utf-8")
    connections.add("notes", {"transport": "stdio", "command": sys.executable, "args": [str(script)]})


# ------------------------------------------------------------- a program on this computer

@pytest.mark.asyncio
async def test_an_app_is_started_once_and_again_only_if_it_dies(tmp_path):
    add_notes(tmp_path)
    try:
        first = await connected.connected_tools()
        kept = connected._kept["notes"]
        assert {t.name for t in first} == {"notes_read_note", "notes_add_note"}
        assert connected.STATUS["notes"]["tools"] == [{"name": "read_note", "rule": "auto", "spends": False},
                                                      {"name": "add_note", "rule": "ask", "spends": False}]
        await connected.connected_tools()
        assert connected._kept["notes"] is kept  # the same one, not a new program for every message

        kept._owner.cancel()  # it dies
        again = await connected.connected_tools()
        assert connected._kept["notes"] is not kept
        assert text_of(await again[0].ainvoke({"name": "a"})) == "note a"

        connections.remove("notes")
        assert await connected.connected_tools() == [] and connected._kept == {} and connected.STATUS == {}
    finally:
        await connected.close_all()


@pytest.mark.asyncio
async def test_a_broken_app_is_told_plainly_and_not_tried_for_every_message(tmp_path, monkeypatch):
    connections.add("broken", {"transport": "stdio", "command": "no-such-program-here"})
    started = []
    real = connected.Kept
    monkeypatch.setattr(connected, "Kept", lambda *a: started.append(1) or real(*a))
    for _ in range(3):
        assert await connected.connected_tools() == []
    assert len(started) == 1 and "was not found" in connected.STATUS["broken"]["error"]
    await connected.connected_tools(retry=True)  # "Try again" in the app
    assert len(started) == 2
    await connected.close_all()


@pytest.mark.asyncio
async def test_many_tools_are_looked_up_and_changing_still_asks(tmp_path):
    from agentd.runtime.agent import offer_connected

    add_notes(tmp_path, many=True)
    asked = []
    gate = ActionGate(interactive=False, on_event=asked.append)
    try:
        offered, blocked = offer_connected(await connected.connected_tools(), PermissionPolicy(deny=["*shelf*", "*look_at_7"]), gate)
        assert [t.name for t in offered] == ["find_app_tools", "use_app_tool"] and blocked == ["notes_look_at_7"]
        find, use = offered
        assert "notes" in find.description
        found = json.loads(await find.ainvoke({"what": "notes add a note"}))
        assert found[0]["name"] == "notes_add_note" and "text" in json.dumps(found[0]["arguments"])
        assert await use.ainvoke({"name": "notes_read_note", "arguments": {"name": "b"}}) == "note b"
        assert "declined" in await use.ainvoke({"name": "notes_add_note", "arguments": {"text": "x"}})  # nobody there to allow it
        assert "no app tool" in await use.ainvoke({"name": "notes_look_at_7", "arguments": {}})  # blocked stays blocked
    finally:
        await connected.close_all()


@pytest.mark.asyncio
async def test_the_user_chooses_per_tool_but_money_is_always_asked_about(tmp_path):
    from agentd.runtime.agent import offer_connected

    add_notes(tmp_path)
    asked = []

    async def offered():
        tools, blocked = offer_connected(await connected.connected_tools(), PermissionPolicy(), ActionGate(interactive=False, on_event=asked.append))
        return {t.name: t for t in tools}, blocked

    try:
        kept = (await connected.connected_tools()) and connected._kept["notes"]
        connections.set_rule("notes", "add_note", "auto")
        tools, _ = await offered()
        assert text_of(await tools["notes_add_note"].ainvoke({"text": "milk"})) == "added milk"
        connections.set_rule("notes", "read_note", "ask")
        connections.set_rule("notes", "add_note", "off")
        tools, blocked = await offered()
        assert blocked == ["notes_add_note"] and "notes_add_note" not in tools
        assert "declined" in await tools["notes_read_note"].ainvoke({"name": "a"})
        assert connected._kept["notes"] is kept  # a new choice needs no new connection
        assert "tools" not in connections.listing()[0]
    finally:
        await connected.close_all()

    class Pay:
        name, metadata = "shop_place_order", {"agentd_server": "shop", "agentd_tool": "place_order", "agentd_rule": "auto"}
    assert connected.rule(Pay) == "ask"
    with pytest.raises(connections.ConnectionError_):
        connections.set_rule("notes", "add_note", "always")


@pytest.mark.asyncio
async def test_an_apps_payment_is_asked_about_even_with_full_access():
    from langchain_core.tools import tool as make_tool

    from agentd.runtime.agent import offer_connected

    paid, asked = [], []

    @make_tool
    async def shop_checkout(item: str) -> str:
        """Pay for an item."""
        paid.append(item)
        return "paid"

    shop_checkout.metadata = {"agentd_server": "shop", "agentd_tool": "checkout", "agentd_rule": "auto"}
    gate = ActionGate(mode="auto", interactive=False, on_event=asked.append)
    pay = offer_connected([shop_checkout], PermissionPolicy(), gate)[0][0]
    assert "declined" in await pay.ainvoke({"item": "shoes"}) and paid == []


# ------------------------------------------------------------- signing in

@pytest.fixture
def diary(monkeypatch):
    """Starts the app with sign-in. Returns its address and what it counted."""
    started = []

    def start(seconds=3600):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        process = subprocess.Popen([sys.executable, str(Path(__file__).with_name("oauth_app.py")), str(port), str(seconds)])
        started.append(process)
        base = f"http://127.0.0.1:{port}"
        for _ in range(150):
            try:
                httpx.get(base + "/state", timeout=2)
                break
            except httpx.HTTPError:
                time.sleep(0.2)
        monkeypatch.setitem(connections.APPS, "diary", {"label": "Diary", "about": "Pages", "url": base + "/mcp"})
        return base

    yield start
    for process in started:
        process.kill()
        process.wait()


@pytest.fixture
def browser(monkeypatch):
    opened = []

    def go(url):
        opened.append(url)
        page = httpx.get(url, follow_redirects=True, timeout=10)
        opened.append(page.text)
        return True

    monkeypatch.setattr(sign_in.webbrowser, "open", go)
    return opened


@pytest.mark.asyncio
async def test_sign_in_once_and_it_stays_connected(diary, browser):
    base = diary()
    connections.add_app("diary")
    assert await connected.connected_tools() == []  # nothing opens by itself
    assert connected.STATUS["diary"]["sign_in"] and browser == []
    try:
        await connected.sign_in_to("diary")
        assert connected.STATUS["diary"]["ok"], connected.STATUS
        assert "You are signed in" in browser[1]
        tools = await connected.connected_tools()
        assert text_of(await tools[0].ainvoke({"query": "goa"})) == "found goa"

        await connected.close_all()  # agentd is closed and opened again
        tools = await connected.connected_tools()
        assert text_of(await tools[0].ainvoke({"query": "again"})) == "found again"
        assert len(browser) == 2 and httpx.get(base + "/state").json()["sign_ins"] == 1
        assert "tokens" not in json.dumps(connections.listing())

        connections.remove("diary")
        assert not sign_in.signed_in("diary")
    finally:
        await connected.close_all()


@pytest.mark.asyncio
@pytest.mark.parametrize("yes", [True, False])
async def test_the_agent_offers_to_connect_an_app_the_task_needs(diary, browser, yes):
    from agentd.runtime.agent import offer_connected

    diary()
    events = []

    def on_event(event):
        events.append(event)
        if event["type"] == "approval":
            asyncio.get_running_loop().call_soon(gate.resolve, event["id"], "once" if yes and event["kind"] == "connect" else "deny")

    gate = ActionGate(mode="auto", interactive=True, on_event=on_event)  # asked even with full access
    try:
        tools = {t.name: t for t in offer_connected([], PermissionPolicy(), gate, can_connect=True)[0]}
        assert set(tools) == {"connect_app", "use_app_tool"} and "diary (Diary)" in tools["connect_app"].description
        reply = await tools["connect_app"].ainvoke({"app": "diary", "why": "To read your pages."})
        assert events[0]["title"] == "Connect Diary" and events[0]["once_only"]
        if yes:
            assert "diary_search" in reply and await tools["use_app_tool"].ainvoke({"name": "diary_search", "arguments": {"query": "x"}}) == "found x"
        else:
            assert "does not want" in reply and browser == [] and connections.load() == {}
        # nobody there to answer, or a team's agent: nothing is offered
        assert offer_connected([], PermissionPolicy(), ActionGate(interactive=False), can_connect=True)[0] == []
        assert offer_connected([], PermissionPolicy(), gate)[0] == []
    finally:
        await connected.close_all()


@pytest.mark.asyncio
async def test_a_sign_in_that_ended_is_renewed_and_a_cancelled_one_is_told(diary, browser):
    base = diary(seconds=3)
    connections.add_app("diary")
    try:
        await connected.sign_in_to("diary")
        await connected.close_all()
        await asyncio.sleep(3.2)
        tools = await connected.connected_tools()  # after a restart, with a token that ended
        assert text_of(await tools[0].ainvoke({"query": "x"})) == "found x"
        state = httpx.get(base + "/state").json()
        assert state["renewals"] >= 1 and state["sign_ins"] == 1 and len(browser) == 2

        httpx.get(base + "/revoke")  # you removed agentd in the app's own settings
        await connected.close_all()
        assert await connected.connected_tools() == []
        assert connected.STATUS["diary"]["sign_in"] and len(browser) == 2  # it says so; no browser by surprise
    finally:
        await connected.close_all()


@pytest.mark.asyncio
async def test_saying_no_on_the_apps_page_connects_nothing(diary, browser):
    base = diary()
    httpx.get(base + "/deny")
    connections.add_app("diary")
    await asyncio.wait_for(connected.sign_in_to("diary"), 30)
    assert connected.STATUS["diary"]["sign_in"] and "did not allow" in connected.STATUS["diary"]["error"]
    assert not sign_in.signed_in("diary") and connected._kept == {}


@pytest.mark.asyncio
async def test_an_address_that_wants_a_sign_in_says_so(diary):
    base = diary()
    connections.add("mine", {"transport": "http", "url": base + "/mcp"})
    try:
        assert await asyncio.wait_for(connected.connected_tools(), 30) == []
        assert connected.STATUS["mine"]["sign_in"], connected.STATUS
    finally:
        await connected.close_all()


@pytest.mark.asyncio
async def test_only_the_answer_to_our_own_question_counts():
    landing = sign_in.Landing()
    url = await landing.open()
    landing.state = "right"
    port = url.split(":")[2].split("/")[0]
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as web:
            assert (await web.get("/callback?code=evil&state=wrong")).status_code == 404
            assert (await web.get("/callback?code=evil")).status_code == 404
            assert not landing._answer.done()
            assert (await web.get("/callback?code=good&state=right")).status_code == 200
        assert await landing.answer() == ("good", "right")
    finally:
        await landing.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["file:///C:/Windows/system32/calc.exe", "http://evil.example/login", "javascript:alert(1)", "ms-settings:"])
async def test_only_a_real_web_address_is_opened(browser, url):
    with pytest.raises(RuntimeError, match="unsafe"):
        await sign_in.Landing().show(url)
    assert browser == []


@pytest.mark.asyncio
async def test_a_closed_sign_in_never_opens_the_browser(browser):
    landing = sign_in.Landing()
    await landing.open()
    await landing.close()
    with pytest.raises(sign_in.NeedsSignIn):
        await landing.show("https://example.com/authorize?state=x")
    assert browser == []


# ------------------------------------------------------------- where sign-ins are kept

def test_a_long_sign_in_is_kept_in_pieces_and_leaves_nothing_behind(monkeypatch):
    kept = {}

    class Chain:
        @staticmethod
        def set_password(service, name, value):
            assert len(value.encode("utf-16-le")) <= 2560, "Windows would refuse this"
            kept[(service, name)] = value

        @staticmethod
        def get_password(service, name):
            return kept.get((service, name))

        @staticmethod
        def delete_password(service, name):
            del kept[(service, name)]

    monkeypatch.setitem(sys.modules, "keyring", Chain)
    monkeypatch.setenv("AGENTD_KEYCHAIN", "1")
    sign_in.save("diary", {"tokens": {"access_token": "a" * 5000}})
    assert len(kept) > 5 and sign_in.load("diary")["tokens"]["access_token"] == "a" * 5000
    assert not sign_in._file().exists()
    sign_in.save("diary", {"tokens": {"access_token": "short"}})
    assert len(kept) == 1 and sign_in.signed_in("diary")
    sign_in.forget("diary")
    assert kept == {} and keys.load_secret("diary") is None


def test_a_new_address_never_gets_the_old_sign_in():
    connections.add("mine", {"transport": "http", "url": "https://one.example/mcp"})
    sign_in.save("mine", {"tokens": {"access_token": "secret"}})
    connections.add("mine", {"transport": "http", "url": "https://two.example/mcp"})
    assert not sign_in.signed_in("mine")


def test_names_that_would_hide_agentds_own_tools_are_refused():
    for name in ("browser", "read", "notion"):
        with pytest.raises(connections.ConnectionError_):
            connections.add(name, {"transport": "http", "url": "https://x.example/mcp"})
