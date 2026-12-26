"""The user's own browser, used by cursor and keyboard: what agentd sees there, and when it has to ask.

Opens an ordinary Edge or Chrome window with a throwaway profile, never the browser of whoever runs the tests."""
import asyncio
import os
import re
import shutil
import subprocess
import sys
import time

import pytest
import pytest_asyncio

if sys.platform != "win32":
    pytest.skip("Windows only", allow_module_level=True)
pytest.importorskip("uiautomation")
psutil = pytest.importorskip("psutil")

from agentd.computer import desktop, web_window  # noqa: E402
from agentd.safety.gate import ActionGate  # noqa: E402

PAGE = """<!doctype html><meta charset=utf-8><title>Test mail %s</title>
<h1>Inbox</h1><p>You have 3 letters, अंकित जी</p>
<a href="#sent" onclick="document.title='moved %s'">Sent letters</a>
<input aria-label="To" value="friend@example.com"><input type=password aria-label="Password" value="hunter-two">
<input aria-label="Search mail" onkeydown="if(event.key=='Enter')o.textContent='searched '+value">
<textarea aria-label="Message" onkeydown="if(event.key=='Enter'){o.textContent='sent '+value;event.preventDefault()}"></textarea>
<button onclick="o.textContent='sent by button'">Send</button><button onclick="o.textContent='menu open'">Menu</button>
<button onclick="o.textContent='archived'">Archive</button>
<p id=o role=status>nothing yet</p><div style="height:4000px"></div><table><tr><td>People</td></tr><tr><td>City</td><td>2,405,665</td></tr></table>
<p>The treasure is under the old tree</p><button onclick="o.textContent='dug up'">Open the chest</button>"""


# A question panel as job and chat sites build it: no real buttons or boxes, only blocks that react
PANEL = """<!doctype html><meta charset=utf-8><title>Panel %s</title><style>.off{opacity:.4;pointer-events:none}.ed{border:1px solid;min-height:28px;width:300px}
input[type=radio]{position:absolute;left:-9999px}.b{width:120px;cursor:pointer}</style><h1>Developer</h1><ul id=log></ul><div id=form></div><div class=b tabindex=0 onclick="log('paid')"><span>Pay now</span></div>
<script>const Q=[["Years of experience?"],["Expected pay?","skip"],["Will you move?","Yes","No"]];let i=0;const got=[],$=(t,c)=>{const e=document.createElement(t);e.className=c||'';return e};
const log=t=>{const l=$('li');l.textContent=t;document.getElementById('log').append(l)};
function next(a){if(a){got.push(a);log(a)}const f=document.getElementById('form');f.innerHTML='';if(i>=Q.length){log('Applied with '+got.join(' + '));return}
const q=Q[i++];log(q[0]);let v='';const s=$('div','b off');s.textContent='Save';s.tabIndex=0;s.onclick=()=>next(v);
if(q.length>2)q.slice(1).forEach((c,n)=>{const d=$('div');d.innerHTML=`<input type=radio name=r id=r${n}><label for=r${n}>${c}</label>`;d.firstChild.onchange=()=>{v=c;s.classList.remove('off')};f.append(d)});
else{const e=$('div','ed');e.contentEditable=true;e.oninput=()=>{v=e.textContent;s.classList.toggle('off',!v)};f.append(e)}
if(q[1]=='skip'){const c=$('div','b');c.innerHTML='<span>Skip this question</span>';c.onclick=()=>next('skipped');f.append(c)}f.append(s)}next()</script>"""


def _browser():
    try:
        return desktop._browser_program("edge")
    except ValueError:
        try:
            return desktop._browser_program("chrome")
        except ValueError:
            return None


@pytest_asyncio.fixture
async def page(tmp_path, request):
    program = _browser()
    if not program:
        pytest.skip("no Edge or Chrome")
    mark = f"t{os.getpid()}{int(time.time()) % 100000}"
    (tmp_path / "page.html").write_text(getattr(request, "param", None) and request.param % mark or PAGE % (mark, mark), encoding="utf-8")
    profile = tmp_path / "profile"
    process = subprocess.Popen([program, f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-sync",
                                "--inprivate" if "edge" in program.lower() else "--incognito",  # else Edge signs in with the account of Windows
                                "--window-size=1100,800", (tmp_path / "page.html").as_uri()])

    def ours():
        import uiautomation as auto

        return next((c for c in auto.GetRootControl().GetChildren() if mark in (c.Name or "")), None)

    w = desktop.worker()
    for _ in range(60):
        window = await w.run(ours)
        if window is not None:
            break
        await asyncio.sleep(0.3)
    else:
        process.kill()
        pytest.skip("the browser did not open")
    w.window, w.typed = window, ""
    yield mark
    w.window = None
    for child in psutil.process_iter(["name", "cmdline"]):
        if str(profile) in " ".join(child.info["cmdline"] or []):
            try:
                child.kill()
            except psutil.Error:
                pass
    for _ in range(20):
        shutil.rmtree(profile, ignore_errors=True)
        if not profile.exists():
            break
        time.sleep(0.2)


class Person:
    def __init__(self, says):
        self.says, self.asked, self.gate = says, [], ActionGate()
        self.gate.request = self.request
        self.tools = {t.name: t for t in desktop.build_desktop_tools(self.gate)}

    async def request(self, kind, title, detail, force=False):
        self.asked.append((kind, title, detail))
        return self.says

    async def use(self, tool, **what):
        return await asyncio.wait_for(self.tools[tool].ainvoke(what), 60)

    async def ref(self, label):
        seen = await self.use("desktop_read")
        found = re.search(rf'- \w+ "{label}" \[ref=(\w+)\]', seen)
        assert found, seen
        return found.group(1)


@pytest.mark.asyncio
async def test_the_page_is_read_not_the_browsers_buttons(page):
    me = Person(True)
    seen = await me.use("desktop_read")
    assert "You have 3 letters, अंकित जी" in seen and 'link "Sent letters"' in seen and 'textbox "To"' in seen and "friend@example.com" in seen
    assert "hunter-two" not in seen and "«hidden»" in seen
    assert "Address bar" in seen and "Favorites" not in seen and "treasure" not in seen  # that is further down
    found = await me.use("desktop_find", text="TREASURE")
    assert "1 place(s)" in found and "under the old tree" in found.split("The page now")[1] and not me.asked
    assert "not on this page" in await me.use("desktop_find", text="elephant")
    assert "2,405,665" in (await me.use("desktop_find", text="people")).split("The page now")[0]  # what stands beside a word


@pytest.mark.asyncio
async def test_moving_around_is_free_and_sending_is_not(page):
    no = Person(False)
    assert "menu open" in await no.use("desktop_click", ref=await no.ref("Menu"))
    assert "Typed" in await no.use("desktop_type", ref=await no.ref("Search mail"), text="tea", press_enter=True)
    assert "searched tea" in await no.use("desktop_read") and not no.asked

    box = await no.ref("Message")
    assert "nothing was sent" in await no.use("desktop_type", ref=box, text="I quit", press_enter=True)
    assert "Typed" in await no.use("desktop_type", ref=await no.ref("Message"), text="I quit today")  # writing it is fine
    assert "nothing was sent" in await no.use("desktop_click", ref=await no.ref("Send"))
    kind, title, detail = no.asked[-1]
    assert kind == "send" and 'Click "Send"' in title and "friend@example.com" in detail and "I quit today" in detail and "hunter-two" not in detail
    assert "declined" in await no.use("desktop_click", ref=await no.ref("Archive")) and no.asked[-1][0] == "desktop"
    assert "searched tea" in await no.use("desktop_read")  # nothing of all that happened

    yes = Person(True)
    assert "sent by button" in await yes.use("desktop_click", ref=await yes.ref("Send"))


@pytest.mark.asyncio
async def test_a_yes_counts_only_for_the_button_that_was_shown(page):
    yes, w = Person(True), desktop.worker()
    ref = await yes.ref("Send")
    other = await yes.ref("Archive")

    async def renumbered(kind, title, detail, force=False):  # the page is read again while the user thinks
        w.refs[ref] = w.refs[other]
        return True

    yes.gate.request = renumbered
    assert "sent by button" in await yes.use("desktop_click", ref=ref)


@pytest.mark.asyncio
async def test_the_address_bar_opens_only_websites(page):
    me = Person(True)
    seen = await me.use("desktop_read")
    bar = re.search(r"Address bar \[ref=(\w+)\]", seen).group(1)
    for bad in ("edge://settings/passwords", "file:///C:/Users", "javascript:alert(1)", "http://127.0.0.1:8080/admin"):
        assert "BLOCKED" in await me.use("desktop_type", ref=bar, text=bad, press_enter=True), bad
    assert "BLOCKED" in await me.use("desktop_open_page", url="http://192.168.1.1/")


@pytest.mark.parametrize("keys, free", [("{PageDown}", True), ("{Esc}{PageDown}", True), ("{Ctrl}t", True), ("{Ctrl}w", False), ("{Enter}", False),
                                        ("{Alt}{F4}", False), ("{Ctrl}{Enter}", False), ("{Alt}{Left}", True)])
def test_which_keys_are_free_on_a_page(keys, free):
    assert bool(desktop.FREE_KEYS.match(keys)) == free


def test_the_agent_is_told_which_browser_to_use(monkeypatch):
    from agentd.runtime.agent import web_guide

    monkeypatch.delenv("AGENTD_OWN_BROWSER", raising=False)
    assert "the user's own browser" in web_guide(True) and "{PageDown}" in web_guide(True)
    assert "browser_open" in web_guide(False)  # an automation nobody watches does not take over the screen
    monkeypatch.setenv("AGENTD_OWN_BROWSER", "0")
    assert "desktop_open_page" not in web_guide(True)


@pytest.mark.asyncio
async def test_an_app_built_like_a_browser_is_read_too_but_asks_for_clicks(page, monkeypatch):
    """Spotify, WhatsApp and Discord are web pages in a window of their own."""
    monkeypatch.setattr(web_window, "BROWSERS", set())
    no = Person(False)
    seen = await no.use("desktop_read")
    assert "You have 3 letters" in seen and "Address bar" not in seen and "«hidden»" in seen
    assert "declined" in await no.use("desktop_click", ref=await no.ref("Menu")) and no.asked[-1][:1] == ("desktop",)


@pytest.mark.asyncio
async def test_a_click_by_position_says_what_it_is_on(page, monkeypatch):
    no = Person(False)
    monkeypatch.setattr(desktop, "_describe_point", lambda x, y: 'pane "PaneControl"')
    await no.use("desktop_click_at", x=500, y=500, what="Log in button")
    assert 'what looks like "Log in button"' in no.asked[-1][1] and no.asked[-1][0] == "desktop"
    await no.use("desktop_click_at", x=500, y=500, what="Send")
    assert no.asked[-1][0] == "send"
    await no.use("desktop_click_at", x=500, y=500, what="Pay now")
    assert no.asked[-1][0] == "purchase"


@pytest.mark.parametrize("label, asks", [("Continue with Google", True), ("Sign in with Apple", True), ("Continue", False), ("Continue reading", False)])
def test_signing_in_with_an_account_asks(label, asks):
    from agentd.computer.browser import COMMITS, NOT_A_COMMIT

    assert bool(COMMITS.search(label) and not NOT_A_COMMIT.search(label)) == asks


def test_web_window_kinds_are_known():
    assert set(web_window._KINDS.values()) | set(web_window._MAYBE.values()) >= desktop.HARMLESS_KINDS


@pytest.mark.parametrize("one, other, same", [
    ("https://www.example.com/a/", "example.com/a", True), ("https://example.com/a#part", "example.com/a", True),
    ("https://example.com/a?x=1", "example.com/a?x=2", False), ("http://127.0.0.1:9/done", "en.wikipedia.org/wiki/Nagpur", False)])
def test_addresses_are_compared_as_the_bar_shows_them(one, other, same):
    assert (web_window._plain(one) == web_window._plain(other)) == same


@pytest.mark.asyncio
async def test_the_page_in_front_is_read_not_one_of_another_tab(page, tmp_path):
    """Browsers keep pages of hidden tabs around, just as large."""
    program, profile = _browser(), tmp_path / "profile"
    (tmp_path / "second.html").write_text(f"<title>Second {page}</title><p>This is the second page</p>" + "<p>more</p>" * 20, encoding="utf-8")
    subprocess.Popen([program, f"--user-data-dir={profile}", "--inprivate" if "edge" in program.lower() else "--incognito",
                      (tmp_path / "second.html").as_uri()])
    me = Person(True)
    for _ in range(30):
        await asyncio.sleep(0.3)
        if await desktop.worker().run(lambda: (desktop.worker().window.Name or "").startswith("Second")):
            break
    seen = await me.use("desktop_read")
    assert "This is the second page" in seen and "You have 3 letters" not in seen
    first = re.search(r"Test mail [^|\[]*\[ref=(\w+)\]", seen).group(1)
    assert "You have 3 letters" in await me.use("desktop_click", ref=first) and not me.asked


@pytest.mark.asyncio
@pytest.mark.parametrize("page", [PANEL], indirect=True)
async def test_a_panel_built_from_plain_blocks_is_used_like_real_buttons(page):
    """The answer box, "Save", "Skip" and Yes/No of a job site were invisible: every answer took several pictures."""
    user = Person(True)
    shown = await user.use("desktop_read")
    assert "Years of experience?" in shown and 'textbox ""' in shown and 'button "Save"' in shown
    box, save = (re.search(rf'- {kind} "{name}" \[ref=(\w+)\]', shown)[1] for kind, name in (("textbox", ""), ("button", "Save")))
    shown = await user.use("desktop_do", steps=[{"action": "type", "ref": box, "text": "0"}, {"action": "click", "ref": save}])
    assert "Expected pay?" in shown and "Skip this question" in shown
    assert 'Type into "the text box": 0' in user.asked[-1][2] and 'Click "Save"' in user.asked[-1][2]
    before = len(user.asked)
    shown = await user.use("desktop_do", steps=[{"action": "click", "ref": re.search(r'"Skip this question" \[ref=(\w+)', shown)[1]}, {"action": "wait", "seconds": 0.5}])
    assert len(user.asked) == before  # a harmless click needs no question, sent with other steps or alone
    assert "Will you move?" in shown
    assert '- radio "Yes"' in shown, shown
    yes = re.search(r'- radio "Yes" \[ref=(\w+)', shown)[1]
    shown = await user.use("desktop_click", ref=yes)
    assert 'button "Save"' in shown, shown
    shown = await user.use("desktop_click", ref=re.search(r'- button "Save" \[ref=(\w+)', shown)[1])
    assert "Applied with 0 + skipped + Yes" in shown
    assert user.asked[-2][1].startswith('Click "Yes"')  # the question names the choice, although its circle is hidden far away
    # The rules about paying know such a button too
    user.says = False
    assert "did not approve" in await user.use("desktop_click", ref=await user.ref("Pay now")) and user.asked[-1][0] == "purchase"


@pytest.mark.asyncio
async def test_a_long_page_is_read_in_one_go_and_used_without_scrolling(page):
    me = Person(True)
    assert "treasure" not in await me.use("desktop_read")
    seen = await me.use("desktop_read", whole_page=True)
    assert "treasure is under the old tree" in seen and "You have 3 letters" in seen and "hunter-two" not in seen
    after = await me.use("desktop_click", ref=re.search(r'"Open the chest" \[ref=(\w+)', seen)[1])
    assert 'Clicked "Open the chest"' in after and "dug up" in await me.use("desktop_read", whole_page=True)


KEYS = """<!doctype html><meta charset=utf-8><title>Notes %s</title><body style="background:#fff;font:20px monospace"><p>Shopping list</p>
<div><span style="background:#f00;color:#f00">XAI_API_KEY=</span><span style="background:#f00;color:#f00">xai-abcdefghijklmnop1234</span></div><div><span>MY_TOKEN</span><span>=</span><span style="background:#f00;color:#f00">oddvalue99</span></div>
<p style="background:#f00;color:#f00">ghp_abcdefghij0123456789ABCD</p><p>Milk</p>"""


@pytest.mark.asyncio
@pytest.mark.parametrize("page", [KEYS], indirect=True)
async def test_keys_on_the_screen_never_leave_the_computer(page):
    """A file with keys was open in the very window agentd looked at first."""
    import base64
    import io

    from PIL import Image

    me = Person(True)
    seen = await me.use("desktop_read")
    assert "Shopping list" in seen and "Milk" in seen and "abcdefghij" not in seen and "key hidden" in seen
    w = desktop.worker()
    picture = Image.open(io.BytesIO(base64.b64decode(await w.run(desktop._picture)))).convert("RGB")
    assert sum(1 for r, g, b in picture.getdata() if r > 200 and g < 60 and b < 60) < 40  # their rows are black


@pytest.mark.parametrize("text, key", [
    ("OPENAI_API_KEY=abc123def456", True), ("sk-ant-REDACTED", True), ("github_pat_11ABCDEFG0123456789ab", True),
    ("123456789:AAabcdefghijklmnopqrstuvwxyz0123456", True), ("Total: 5 KEY points", False), ("MONKEY = banana", False),
    ("https://www.naukri.com/job-listings-software-engineer-221226010572", False), ("sk-7", False),
])
def test_what_counts_as_a_key(text, key):
    from agentd.computer.safety import hide_keys, shows_key

    assert shows_key(text) is key and (hide_keys(text) != text) is key


@pytest.mark.parametrize("title, yes", [(".env - agentd - Visual Studio Code", True), ("● .env.local - Editor", True), ("server.pem - Notepad", True),
                                        ("environment.txt - Notepad", False), ("What is .envoy? - Edge", False)])
def test_windows_with_a_key_file_are_not_photographed(title, yes):
    from agentd.computer.safety import shows_key_file

    assert shows_key_file(title) is yes


SENDING = "<!doctype html><meta charset=utf-8><title>Test send %s</title><label>Message <input aria-label='Message'></label><button onclick=\"document.getElementById('r').textContent+=' sent'\">Send message</button><p id='r'>Log:</p>"


@pytest.mark.asyncio
@pytest.mark.parametrize("page", [SENDING], indirect=True)
async def test_steps_before_a_send_are_done_and_the_send_waits_for_its_own_question(page):
    """The whole list was refused, so filling in one message took three turns instead of one."""
    user = Person(True)
    shown = await user.use("desktop_read")
    box, send = re.search(r'textbox "Message" \[ref=(\w+)\]', shown)[1], re.search(r'button "Send message" \[ref=(\w+)\]', shown)[1]
    shown = await user.use("desktop_do", steps=[{"action": "type", "ref": box, "text": "hello"}, {"action": "click", "ref": send}])
    assert "Not done yet" in shown and "Send message" in shown and "Log: sent" not in shown
    assert not any(question[0] == "send" for question in user.asked)
    await user.use("desktop_click", ref=re.search(r'button "Send message" \[ref=(\w+)\]', shown)[1])
    assert user.asked[-1][0] == "send" and "Log: sent" in await user.use("desktop_read")
