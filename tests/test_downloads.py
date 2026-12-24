"""Files from the internet, PDFs made from text, and PDF pages joined together."""
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agentd.computer import browser, downloads
from agentd.computer import tools as computer
from agentd.computer.documents import DocumentError, page_numbers, read_document
from agentd.computer.safety import Blocked
from agentd.safety.gate import ActionGate


class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        send = {"/bill": ("application/pdf", 'attachment; filename="..\\..\\June bill.pdf"', self.server.pdf),
                "/setup.exe": ("application/octet-stream", "", b"MZ" + b"x" * 500),
                "/page": ("text/html; charset=utf-8", "", "<a href='/bill'>Get my bill</a><p>नमस्ते</p>".encode())}.get(self.path)
        if self.path == "/inside":
            self.send_response(302); self.send_header("Location", "http://localhost:1/secret"); self.end_headers(); return  # noqa: E702
        self.send_response(200 if send else 404)
        kind, disposition, body = send or ("text/html", "", b"missing")
        self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(body)))  # noqa: E702
        if disposition:
            self.send_header("Content-Disposition", disposition)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTD_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("AGENTD_DOWNLOADS", str(tmp_path / "Downloads"))
    return tmp_path


@pytest.fixture
def site(monkeypatch):
    from pypdf import PdfWriter
    import io

    pages, buffer = PdfWriter(), io.BytesIO()
    pages.add_blank_page(200, 200)
    pages.write(buffer)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    server.pdf = buffer.getvalue()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{server.server_port}"

    def check(url):  # this one server stands for the internet; the rest of this computer stays off limits
        if not url.startswith(address):
            raise Blocked("on this computer")
        return url

    monkeypatch.setattr(computer, "check_url", check)
    monkeypatch.setattr(browser, "check_url", check)
    monkeypatch.setattr(browser, "_check_landed", lambda page: None)
    yield address
    server.shutdown()


def gate_that(says, asked):
    gate = ActionGate()

    async def request(kind, title, detail, force=False):
        asked.append((kind, title, detail))
        return says
    gate.request = request
    return gate


def tools(says=True, asked=None):
    return {t.name: t for t in computer.build_computer_tools(gate_that(says, asked if asked is not None else []))}


@pytest.mark.asyncio
async def test_a_link_is_downloaded_after_asking_and_never_replaces_a_file(home, site):
    asked = []
    get = tools(True, asked)["download_file"]
    assert "June bill.pdf" in await get.ainvoke({"url": site + "/bill"})
    assert "June bill (1).pdf" in await get.ainvoke({"url": site + "/bill"})
    assert sorted(p.name for p in (home / "Downloads").iterdir()) == ["June bill (1).pdf", "June bill.pdf"]  # not ..\..
    assert asked[0][0] == "write" and site + "/bill" in asked[0][2] and "KB" in asked[0][2]
    if sys.platform == "win32":
        assert "ZoneId=3" in open(f"{home / 'Downloads' / 'June bill.pdf'}:Zone.Identifier").read()
    await get.ainvoke({"url": site + "/setup.exe", "save_as": "tool.exe"})
    assert "This is a program" in asked[-1][2] and (home / "tool.exe").stat().st_size == 502


@pytest.mark.asyncio
async def test_a_refused_download_or_a_way_into_this_computer_leaves_nothing(home, site):
    assert "declined" in await tools(False)["download_file"].ainvoke({"url": site + "/bill"})
    for name in ("download_file", "fetch_url"):
        assert "BLOCKED" in await tools()[name].ainvoke({"url": site + "/inside"})
    assert "404" in await tools()["download_file"].ainvoke({"url": site + "/gone"})
    assert not (home / "Downloads").exists()


@pytest.mark.asyncio
async def test_pages_and_pdfs_are_read_from_a_link(home, site):
    fetch = tools()["fetch_url"]
    assert "Get my bill" in (page := await fetch.ainvoke({"url": site + "/page"})) and "नमस्ते" in page
    assert "[PDF, 1 pages]" in await fetch.ainvoke({"url": site + "/bill"})
    assert "download_file" in await fetch.ainvoke({"url": site + "/setup.exe"})


@pytest.mark.parametrize("given, kept", [
    ("../../evil.exe", "evil.exe"), ("a\\b\\c.pdf", "c.pdf"), ("CON.txt", "download-CON.txt"), ("", "download"), ("...", "download"),
    ("a:b?.pdf", "a_b_.pdf"), ("bill%20june.pdf", "bill june.pdf"), ("photo\u202egpj.exe", "photo_gpj.exe")])
def test_a_website_cannot_choose_a_dangerous_name(given, kept):
    assert downloads.safe_name(given) == kept


@pytest.mark.asyncio
async def test_a_pdf_is_made_from_text_in_any_alphabet(home):
    pytest.importorskip("playwright")
    text = "# Leave request\n\nDear Sir,\nI need **two days** <b>off</b>.\n\n- 4 January\n- 5 January\n\n| Item | Cost |\n| --- | --- |\n| Tea | ₹20 |\n\nधन्यवाद"
    said = await tools()["write_file"].ainvoke({"path": "letter.pdf", "content": text})
    if "needs Edge or Chrome" in said:
        pytest.skip("no browser")
    read = read_document(home / "letter.pdf")
    assert "Leave request" in read and "two days <b>off</b>." in read and "**" not in read and "₹20" in read
    assert "धन्यवा" in read and [p.name for p in home.iterdir()] == ["letter.pdf"]


@pytest.mark.asyncio
async def test_pdf_pages_are_joined_and_taken_out(home):
    from pypdf import PdfReader, PdfWriter

    for name, widths in (("a.pdf", (101, 102)), ("b.pdf", (201, 202, 203))):
        w = PdfWriter()
        for width in widths:
            w.add_blank_page(width, 300)
        w.write(str(home / name))
    join = tools()["combine_pdfs"]
    assert "5 pages" in await join.ainvoke({"parts": ["a.pdf", "b.pdf"], "save_as": "all.pdf"})
    assert "3 pages" in await join.ainvoke({"parts": ["b.pdf:3,1", str(home / "a.pdf") + ":2"], "save_as": "some"})
    assert [int(p.mediabox.width) for p in PdfReader(str(home / "some.pdf")).pages] == [203, 201, 102]
    assert "has 2 pages" in await join.ainvoke({"parts": ["a.pdf:4"], "save_as": "x.pdf"})
    (home / "bad.pdf").write_bytes(b"nothing")
    assert "bad.pdf" in await join.ainvoke({"parts": ["bad.pdf"], "save_as": "x.pdf"}) and not (home / "x.pdf").exists()
    with pytest.raises(DocumentError):
        page_numbers("three", 5)
    assert page_numbers("2-", 4) == [1, 2, 3]


@pytest.mark.asyncio
async def test_a_file_downloaded_by_clicking_is_kept(home, site, monkeypatch):
    pytest.importorskip("playwright")
    monkeypatch.setenv("AGENTD_BROWSER_HEADLESS", "1")
    monkeypatch.setenv("AGENTD_BROWSER_PROFILE", str(home / "profile"))
    asked = []
    try:
        yes = {t.name: t for t in browser.build_browser_tools(gate_that(True, asked))}
        no = {t.name: t for t in browser.build_browser_tools(gate_that(False, []))}
        page = await yes["browser_open"].ainvoke({"url": site + "/page"})
        assert "Get my bill" in page, page
        link = {"ref": re.search(r"Get my bill.*?\[ref=(\w+)\]", page).group(1)}
        said = await yes["browser_click"].ainvoke(link) + await yes["browser_wait"].ainvoke({"seconds": 1})
        assert "Downloaded: " in said and [p.name for p in (home / "Downloads").iterdir()] == ["June bill.pdf"], said
        assert asked[0][0] == "write" and "127.0.0.1" in asked[0][2]
        said = await no["browser_open"].ainvoke({"url": site + "/setup.exe"}) + await no["browser_wait"].ainvoke({"seconds": 1})
        assert "is a file" in said and "did not want to keep" in said
        assert len(list((home / "Downloads").iterdir())) == 1
    finally:
        await browser.session().close()
