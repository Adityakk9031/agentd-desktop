"""Working in the user's own browser: only in the agent's tabs, and only when the user lets it in.

The real-browser tests use a throwaway profile, never the browser of whoever runs them."""
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import pytest_asyncio

from agentd.computer import browser, own_browser
from agentd.computer.safety import Blocked, check_command
from agentd.safety.gate import ActionGate


def fake(tmp_path, monkeypatch, program="C:/nowhere/browser.exe"):
    it = own_browser.Browser("edge", "Microsoft Edge", "edge://inspect/#remote-debugging", (str(program),), (str(tmp_path),))
    monkeypatch.setattr(own_browser, "_known", lambda: {"edge": it})
    monkeypatch.setenv(own_browser.SETTING, "edge")
    return it


def test_the_separate_browser_is_the_default(monkeypatch):
    monkeypatch.delenv(own_browser.SETTING, raising=False)
    assert own_browser.chosen() is None
    monkeypatch.setenv(own_browser.SETTING, "netscape")
    assert own_browser.chosen() is None


def test_what_is_missing_is_said(tmp_path, monkeypatch):
    it = fake(tmp_path, monkeypatch)
    with pytest.raises(own_browser.NotReady, match="not installed"):
        own_browser.find(it)
    program = tmp_path / "browser.exe"
    program.write_text("")
    it = fake(tmp_path, monkeypatch, program)
    with pytest.raises(own_browser.NotReady, match="Only the user may do this"):
        own_browser.find(it)
    (tmp_path / "Local State").write_text(json.dumps({"devtools": {"remote_debugging": {"user-enabled": True}}}), encoding="utf-8")
    assert own_browser.switched_on(it)


@pytest.mark.parametrize("text", ["", "abc\n/devtools/browser/x", "9222\nhttp://evil", "99999999\n/devtools/browser/a-1", "1\n/devtools/browser/a-1"])
def test_a_broken_or_old_address_is_not_used(tmp_path, monkeypatch, text):
    it = fake(tmp_path, monkeypatch)
    (tmp_path / "DevToolsActivePort").write_text(text, encoding="ascii")
    assert own_browser.address(it) is None


def test_the_agent_cannot_open_the_door_itself():
    for command in ("Start-Process msedge --remote-debugging-port=9222", "Get-Content \"$env:LOCALAPPDATA\\Microsoft\\Edge\\User Data\\DevToolsActivePort\"",
                    "$s.devtools.remote_debugging.'user-enabled' = $true"):
        with pytest.raises(Blocked):
            check_command(command)
    from agentd.computer.desktop import _not_the_browsers_door

    class Part:
        def __init__(self, name, children=()):
            self.Name, self.children = name, children

        def GetChildren(self):
            return self.children

    _not_the_browsers_door(Part("Inbox - Edge", [Part("toolbar")]), Part("Allow"))
    for window, control in ((Part("Inbox - Edge", [Part("Allow remote debugging?")]), Part("Allow")),
                            (Part("Inspect - Edge"), Part("Allow remote debugging for this browser instance"))):
        with pytest.raises(Blocked, match="Only the user"):
            _not_the_browsers_door(window, control)


def test_the_choice_is_kept(tmp_path, monkeypatch):
    fake(tmp_path, monkeypatch)
    env = tmp_path / ".env"
    own_browser.choose("edge", env)
    assert "AGENTD_OWN_BROWSER=edge" in env.read_text() and own_browser.status()["use"] == "edge"
    own_browser.choose("", env)
    assert own_browser.chosen() is None
    with pytest.raises(ValueError):
        own_browser.choose("netscape", env)


class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        body = ("<title>%s</title><p>This is %s</p><a href=/linked target=_blank>Open more</a>" % ((self.path[1:],) * 2)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest_asyncio.fixture
async def users_browser(tmp_path, monkeypatch):
    """A browser started like a user's, with one tab of theirs open. It listens at once, so nobody has to press Allow."""
    pytest.importorskip("playwright")
    program = next((own_browser.program(b) for b in own_browser._known().values() if own_browser.program(b)), None)
    if not program:
        pytest.skip("no Edge or Chrome")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    site = f"http://127.0.0.1:{server.server_port}"
    profile = tmp_path / "profile"
    process = subprocess.Popen([program, f"--user-data-dir={profile}", "--remote-debugging-port=0", "--headless=new", "--no-first-run",
                                "--no-default-browser-check", "--disable-extensions", site + "/private-mail"])
    it = own_browser.Browser("edge", "Microsoft Edge", "edge://inspect", (program,), (str(profile),))
    monkeypatch.setattr(own_browser, "_known", lambda: {"edge": it})
    monkeypatch.setenv(own_browser.SETTING, "edge")
    monkeypatch.setattr(browser, "check_url", lambda url: url)
    monkeypatch.setattr(browser, "_check_landed", lambda page: None)
    for _ in range(100):
        if own_browser.address(it):
            break
        await asyncio.sleep(0.2)
    else:
        process.kill()
        pytest.skip("the browser did not start")
    yield site, process
    await browser.close_browser()
    server.shutdown()
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True)
    else:
        process.kill()
    for _ in range(20):
        shutil.rmtree(profile, ignore_errors=True)
        if not os.path.exists(profile):
            break
        time.sleep(0.25)


def person(says):
    asked, gate = [], ActionGate()

    async def request(kind, title, detail, force=False):
        asked.append((kind, title))
        return says
    gate.request = request
    return {t.name: t for t in browser.build_browser_tools(gate)}, asked


@pytest.mark.asyncio
async def test_the_agent_works_in_its_own_tabs_of_the_users_browser(users_browser):
    site, process = users_browser
    yes, asked = person(True)
    no, _ = person(False)
    page = await yes["browser_open"].ainvoke({"url": site + "/work"})
    assert "This is work" in page and "private-mail" not in page
    listed = await yes["browser_tabs"].ainvoke({"action": "list"})
    assert "1. work" in listed and "2." not in listed and not asked  # the user's tab is not even mentioned

    # a tab its own page opens is the agent's; one the user opens is not
    ref = re.search(r'link "Open more".*?\[ref=(\w+)\]', page).group(1)
    await yes["browser_click"].ainvoke({"ref": ref})
    await asyncio.sleep(1)
    assert "This is linked" in await yes["browser_read"].ainvoke({})
    theirs = browser.session().users_tabs()
    assert [t.url for t in theirs] == [site + "/private-mail"]

    # the user's own question boxes are left to the user
    box = asyncio.ensure_future(theirs[0].evaluate("confirm('mine to answer?')"))
    await asyncio.sleep(1)
    assert not box.done() and "waits for an answer" not in await yes["browser_read"].ainvoke({})
    box.cancel()


@pytest.mark.asyncio
async def test_a_tab_of_the_user_needs_a_yes_and_stays_open(users_browser):
    site, process = users_browser
    yes, asked = person(True)
    no, _ = person(False)
    assert "declined" in await no["browser_tabs"].ainvoke({"action": "theirs"})
    assert "ERROR" in await no["browser_tabs"].ainvoke({"action": "take", "tab": 1})
    assert "1. private-mail" in await yes["browser_tabs"].ainvoke({"action": "theirs"})
    refused = await no["browser_tabs"].ainvoke({"action": "take", "tab": 1})
    assert "declined" in refused and "This is private-mail" not in refused
    assert "This is private-mail" in await yes["browser_tabs"].ainvoke({"action": "take", "tab": 1})
    assert [kind for kind, _ in asked] == ["tabs", "tabs"]

    await yes["browser_tabs"].ainvoke({"action": "new", "url": site + "/work"})
    assert "Leave it open" in await yes["browser_tabs"].ainvoke({"action": "close", "tab": 1})
    assert "stays open" in await yes["browser_close"].ainvoke({})
    await browser.close_browser()  # agentd quits
    await asyncio.sleep(1)
    assert process.poll() is None and own_browser.address(own_browser.chosen())  # the user's browser goes on
    page = await yes["browser_open"].ainvoke({"url": site + "/again"})
    assert "This is again" in page
    assert [t.url for t in browser.session().users_tabs()] == [site + "/private-mail"]
