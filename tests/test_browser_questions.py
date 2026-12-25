"""What websites really do: ask OK / Cancel, take files, drag, open menus on pointing, and send things to other people."""
import asyncio
import re

import pytest
import pytest_asyncio

pytest.importorskip("playwright")

from agentd.computer import browser  # noqa: E402
from agentd.safety.gate import ActionGate  # noqa: E402

PAGE = """<title>Shop</title>
<button onclick="out.textContent = confirm('Remove 3 photos?') ? 'removed' : 'kept'">Clear photos</button>
<button onclick="out.textContent = confirm('Pay now 500 rupees?') ? 'paid' : 'not paid'">Continue</button>
<button onclick="out.textContent = 'hello ' + prompt('Your name?', 'nobody')">Greet</button>
<button onclick="alert('Saved for later'); out.textContent = 'after alert'">Keep</button>
<button onclick="setTimeout(() => { out.textContent = confirm('Still there?') ? 'here' : 'gone' }, 700)">Later</button>
<button onclick="out.textContent = confirm('One?') && confirm('Two?') ? 'both' : 'no'">Twice</button>
<input type=file aria-label="Your CV" onchange="out.textContent = 'got ' + this.files[0].name">
<button onclick="pick.click()">Attach</button><input type=file id=pick hidden onchange="out.textContent = 'attached ' + this.files[0].name">
<textarea aria-label="Message" onkeydown="if (event.key === 'Enter') out.textContent = 'sent ' + value"></textarea>
<textarea aria-label="Search the site" onkeydown="if (event.key === 'Enter') out.textContent = 'searched'"></textarea>
<button onclick="out.textContent = 'sent by button'">Send</button><button onclick="out.textContent = 'filtered'">Remove filter</button>
<div id=a draggable=true role=button aria-label="Card A" ondragstart="event.dataTransfer.setData('text', 'A')">A</div>
<div role=button aria-label="Box B" ondragover="event.preventDefault()" ondrop="out.textContent = 'dropped ' + event.dataTransfer.getData('text')">B</div>
<button onmouseenter="menu.hidden = false">Menu</button><div id=menu hidden><a href="#x">Orders</a></div>
<p id=out>nothing yet</p>"""


@pytest_asyncio.fixture
async def page(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTD_BROWSER_PROFILE", str(tmp_path / "profile"))
    monkeypatch.setenv("AGENTD_BROWSER_HEADLESS", "1")
    monkeypatch.setenv("AGENTD_WORKSPACE", str(tmp_path))
    try:
        current = await browser.session().page()
    except RuntimeError as exc:
        pytest.skip(f"no browser available: {exc}")
    await current.set_content(PAGE)
    yield current
    await browser.close_browser()


class Person:
    """Answers every question the same way and remembers them."""

    def __init__(self, says):
        self.says, self.asked = says, []
        self.gate = ActionGate()
        self.gate.request = self.request
        self.tools = {t.name: t for t in browser.build_browser_tools(self.gate)}

    async def request(self, kind, title, detail, force=False):
        self.asked.append((kind, title, detail, force))
        return self.says

    async def use(self, tool, **what):
        return await asyncio.wait_for(self.tools[tool].ainvoke(what), 25)

    async def ref(self, label):
        listing = await self.use("browser_read")
        return re.search(r"\[ref=(\w+)\]", next(line for line in listing.splitlines() if f'"{label}"' in line)).group(1)

    async def click(self, label):
        return await self.use("browser_click", ref=await self.ref(label))


@pytest.mark.asyncio
async def test_a_question_of_the_page_reaches_the_agent(page):
    yes, no = Person(True), Person(False)
    said = await yes.click("Clear photos")
    assert 'waits for an answer: "Remove 3 photos?"' in said and "browser_answer" in said
    assert "Remove 3 photos?" in await yes.use("browser_read")  # nothing else works until it is answered
    assert "removed" in await yes.use("browser_answer", accept=True)
    assert yes.asked == [("send", 'Answer OK to "Remove 3 photos?" on this page', "", False)]

    await no.click("Clear photos")
    assert "declined" in await no.use("browser_answer", accept=True) and "kept" in await no.use("browser_read")
    await no.click("Clear photos")
    assert "Answered Cancel" in await no.use("browser_answer", accept=False) and len(no.asked) == 1  # Cancel needs no permission
    assert "not asking" in await yes.use("browser_answer", accept=True)


@pytest.mark.asyncio
async def test_other_kinds_of_questions(page):
    yes = Person(True)
    await yes.click("Continue")
    assert "paid" in await yes.use("browser_answer", accept=True) and yes.asked[-1][0] == "purchase" and yes.asked[-1][3] is True
    assert "asks for a text" in await yes.click("Greet")
    assert "hello chai" in await yes.use("browser_answer", accept=True, text="chai")
    said = await yes.click("Keep")
    assert 'showed a message: "Saved for later"' in said and "after alert" in said + await yes.use("browser_read")
    await yes.click("Later")
    await asyncio.sleep(1)
    assert "Still there?" in await yes.use("browser_read")  # it came between two steps
    await yes.use("browser_answer", accept=True)
    await yes.click("Twice")
    assert '"Two?"' in await yes.use("browser_answer", accept=True)
    assert "both" in await yes.use("browser_answer", accept=True)


@pytest.mark.asyncio
async def test_files_are_given_only_after_asking(page, tmp_path):
    (tmp_path / "cv.txt").write_text("me", encoding="utf-8")
    (tmp_path / ".env").write_text("KEY=1", encoding="utf-8")
    yes, no = Person(True), Person(False)
    assert "declined" in await no.use("browser_upload", ref=await no.ref("Your CV"), paths=["cv.txt"])
    assert "nothing yet" in await no.use("browser_read")
    assert "got cv.txt" in await yes.use("browser_upload", ref=await yes.ref("Your CV"), paths=["cv.txt"])
    assert "attached cv.txt" in await yes.use("browser_upload", ref=await yes.ref("Attach"), paths=[str(tmp_path / "cv.txt")])
    assert yes.asked[0][0] == "upload" and str(tmp_path / "cv.txt") in yes.asked[0][2]
    assert "BLOCKED" in await yes.use("browser_upload", ref=await yes.ref("Attach"), paths=[".env"])


@pytest.mark.asyncio
async def test_nothing_is_sent_to_others_without_asking(page):
    no, yes = Person(False), Person(True)
    box = await no.ref("Message")
    assert "not sent" in await no.use("browser_type", ref=box, text="I quit", press_enter=True)
    assert "declined" in await no.use("browser_press", key="Enter")
    assert "declined" in await no.click("Send")
    assert "nothing yet" in await no.use("browser_read") and all(a[0] == "send" and "I quit" in a[2] for a in no.asked) and len(no.asked) == 3
    assert "sent I quit" in await yes.use("browser_type", ref=box, text="I quit", press_enter=True)
    # ordinary steps stay free of questions
    before = len(yes.asked)
    assert "searched" in await yes.use("browser_type", ref=await yes.ref("Search the site"), text="shoes", press_enter=True)
    assert "filtered" in await yes.click("Remove filter") and len(yes.asked) == before


@pytest.mark.parametrize("label, asks", [
    ("Send", True), ("Post", True), ("➤ Send", True), ("Publish post", True), ("Create your account", True), ("Delete chat", True), ("भेजें", True),
    ("Search", False), ("Sending options", False), ("Postcards", False), ("Comments (12)", False), ("Submit filters", False), ("Send OTP", False), ("Next", False)])
def test_which_buttons_ask(label, asks):
    assert bool(browser.COMMITS.search(label) and not browser.NOT_A_COMMIT.search(label)) == asks


@pytest.mark.asyncio
async def test_dragging_pointing_and_old_framed_pages(page, tmp_path, monkeypatch):
    yes = Person(True)
    assert "dropped A" in await yes.use("browser_drag", from_ref=await yes.ref("Card A"), to_ref=await yes.ref("Box B"))
    assert "Orders" not in await yes.use("browser_read")
    assert "Orders" in await yes.use("browser_hover", ref=await yes.ref("Menu"))
    (tmp_path / "left.html").write_text("LEFT words", encoding="utf-8")
    (tmp_path / "old.html").write_text("<frameset cols='50%,50%'><frame src=left.html><frame src=left.html></frameset>", encoding="utf-8")
    monkeypatch.setattr(browser, "_check_landed", lambda page: None)
    await page.goto((tmp_path / "old.html").as_uri())
    assert "LEFT words" in await yes.use("browser_read")


@pytest.mark.asyncio
async def test_a_page_that_moves_on_while_it_is_read(page, monkeypatch):
    real, calls = browser._read_lines, []

    async def moving(p):
        calls.append(1)
        if len(calls) < 3:
            raise RuntimeError("Page.evaluate: Execution context was destroyed, most likely because of a navigation")
        return await real(p)

    monkeypatch.setattr(browser, "_read_lines", moving)
    assert "Clear photos" in await Person(True).use("browser_read") and len(calls) == 3
