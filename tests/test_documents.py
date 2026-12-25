"""PDF, Word, Excel and PowerPoint without Office, searching inside files, and forgetting for good."""

import json
import zipfile

import pytest

from agentd.computer.documents import DocumentError, edit_document, make_document, read_document
from agentd.computer.safety import Blocked, check_command
from agentd.computer.tools import build_computer_tools
from agentd.runtime import recall
from agentd.safety.gate import ActionGate


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTD_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("AGENTD_MEMORY_FILE", str(tmp_path / "data" / "memory.md"))
    monkeypatch.setenv("AGENTD_CONVERSATIONS_FILE", str(tmp_path / "data" / "conversations.jsonl"))
    return tmp_path


@pytest.fixture
def tools(home):
    return {t.name: t for t in build_computer_tools(ActionGate(mode="auto", interactive=False))}


def a_pdf(path, text):
    """The smallest real PDF with one line of text."""
    stream = f"BT /F1 24 Tf 72 700 Td ({text}) Tj ET".encode()
    objects = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
               b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
               b"<</Length %d>>stream\n%s\nendstream" % (len(stream), stream), b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, places = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        places.append(len(out))
        out += b"%d 0 obj%s\nendobj\n" % (number, body)
    start = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % p for p in places)
    path.write_bytes(out + b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % start)


@pytest.mark.asyncio
async def test_a_pdf_is_read(home, tools):
    a_pdf(home / "bill.pdf", "Electricity bill 1840 rupees")
    assert "Electricity bill 1840 rupees" in await tools["read_file"].ainvoke({"path": "bill.pdf"})
    (home / "bad.pdf").write_bytes(b"not a pdf\x00at all")
    assert (await tools["read_file"].ainvoke({"path": "bad.pdf"})).startswith("ERROR: 'bad.pdf' could not be read")
    assert "bill.pdf" in await tools["search_files"].ainvoke({"name_pattern": "*.pdf", "containing": "electricity"})


@pytest.mark.asyncio
async def test_excel_with_formulas_numbers_and_hindi(home, tools):
    said = await tools["write_file"].ainvoke({"path": "budget.xlsx", "content": "Item,Planned,Phone\nकिराया,12000,09876543210\nFood,6500.5,\nTotal,=SUM(B2:B3),\n"})
    assert said.startswith("Saved")
    from openpyxl import load_workbook

    sheet = load_workbook(home / "budget.xlsx").active
    assert [c.value for c in sheet[2]] == ["किराया", 12000, "09876543210"]  # a phone number keeps its zero
    assert sheet["B3"].value == 6500.5 and sheet["B4"].value == "=SUM(B2:B3)" and sheet["A1"].font.bold
    text = await tools["read_file"].ainvoke({"path": "budget.xlsx"})
    assert "किराया,12000" in text and "=SUM(B2:B3)" in text
    assert (await tools["edit_file"].ainvoke({"path": "budget.xlsx", "find": "12000", "replace_with": "13000"})).startswith("Edited")
    sheet = load_workbook(home / "budget.xlsx").active
    assert sheet["B2"].value == 13000 and sheet["A1"].font.bold  # still a number, and the look stays


@pytest.mark.asyncio
async def test_word_is_made_read_and_changed(home, tools):
    content = "# Leave application\n\nDear **Mr Rao**,\n\n- Monday\n- Tuesday\n\n| Day | Reason |\n| --- | --- |\n| Monday | बुखार |\n"
    assert (await tools["write_file"].ainvoke({"path": "leave.docx", "content": content})).startswith("Saved")
    text = await tools["read_file"].ainvoke({"path": "leave.docx"})
    for part in ("# Leave application", "Dear Mr Rao,", "- Monday", "Day | Reason", "Monday | बुखार"):
        assert part in text
    assert "appears 0 times" in await tools["edit_file"].ainvoke({"path": "leave.docx", "find": "Mr Shah", "replace_with": "x"})
    assert (await tools["edit_file"].ainvoke({"path": "leave.docx", "find": "Dear Mr Rao", "replace_with": "Dear Ms Iyer"})).startswith("Edited")
    assert "Dear Ms Iyer," in read_document(home / "leave.docx")
    assert not list(home.glob("~agentd-*"))


def test_slides_are_read(home):
    ns = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
    with zipfile.ZipFile(home / "talk.pptx", "w") as z:
        for n, words in ((10, "last"), (2, "Second slide")):
            z.writestr(f"ppt/slides/slide{n}.xml", f"<s {ns}><a:p><a:r><a:t>{words}</a:t></a:r></a:p></s>")
    text = read_document(home / "talk.pptx")
    assert text.index("Second slide") < text.index("last")


@pytest.mark.asyncio
async def test_text_never_becomes_a_broken_file(home, tools):
    for name in ("report.pptx", "photo.png", "old.xls"):
        assert "would not open" in await tools["write_file"].ainvoke({"path": name, "content": "hello"})
        assert not (home / name).exists()
    (home / "fake.docx").write_text("hello", encoding="utf-8")
    with pytest.raises(DocumentError):
        read_document(home / "fake.docx")


def test_a_failed_save_leaves_the_old_file(home, monkeypatch):
    make_document(home / "a.xlsx", "Item\nold\n")
    before = (home / "a.xlsx").read_bytes()
    with pytest.raises(Exception):
        make_document(home / "a.xlsx", "")
    assert (home / "a.xlsx").read_bytes() == before
    assert edit_document(home / "a.xlsx", "old", "new") == 1
    assert (home / "a.xlsx").read_bytes() == before  # counting changes nothing


def test_a_sheet_with_a_chart_is_not_spoiled(home):
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, Reference

    book = Workbook()
    for row in (["Item", "Rs"], ["Rent", 12000]):
        book.active.append(row)
    chart = BarChart()
    chart.add_data(Reference(book.active, min_col=2, min_row=1, max_row=2), titles_from_data=True)
    book.active.add_chart(chart, "D2")
    book.save(home / "chart.xlsx")
    before = (home / "chart.xlsx").read_bytes()
    with pytest.raises(DocumentError, match="charts or pictures"):
        edit_document(home / "chart.xlsx", "Rent", "Hall", save=True)
    assert (home / "chart.xlsx").read_bytes() == before and "Rent,12000" in read_document(home / "chart.xlsx")


@pytest.mark.asyncio
async def test_long_files_are_read_in_parts_and_searched_by_line(home, tools):
    lines = [f"INFO request {i} ok" for i in range(150_000)]
    lines[140_000] = "ERROR payment timeout, order 88213"
    (home / "server.log").write_text("\n".join(lines), encoding="utf-8", newline="\n")
    assert "line 140001: ERROR payment timeout" in await tools["search_files"].ainvoke({"name_pattern": "*.log", "containing": "error"})
    first = await tools["read_file"].ainvoke({"path": "server.log"})
    start = int(first.rsplit("start=", 1)[1].split(",")[0])
    assert (await tools["read_file"].ainvoke({"path": "server.log", "start": start}))[:200] == "\n".join(lines)[start:start + 200]


@pytest.mark.asyncio
async def test_a_search_says_nothing_about_protected_files(home, tools):
    (home / ".env").write_text("SHOP_KEY=abc", encoding="utf-8")
    (home / "notes.txt").write_text("SHOP_KEY is in the safe", encoding="utf-8")
    found = await tools["search_files"].ainvoke({"containing": "SHOP_KEY"})
    assert "notes.txt" in found and ".env" not in found


@pytest.mark.parametrize("command", [
    "Select-String -Path server.log -Pattern 'error|shutdown|restart-computer'", 'findstr /i "shutdown" server.log',
    "$l | Where-Object { $_ -match 'reboot|halt' }", "Get-Content a.log | Select-String 'poweroff'"])
def test_looking_for_the_word_shutdown_is_allowed(command):
    check_command(command.replace("/i ", ""))


@pytest.mark.parametrize("command", [
    "Select-String 'x' a.log; shutdown /s", "cmd /c 'shutdown /s'", "Get-Content a | Select-String 'x' | % { Restart-Computer }",
    "Select-String -Pattern \"$(shutdown /s)\" a.log", "Select-String -Pattern 'KEY' -Path '.env'"])
def test_really_doing_it_is_not(command):
    with pytest.raises(Blocked):
        check_command(command)


@pytest.mark.asyncio
async def test_forgetting_also_covers_earlier_conversations(home, tools):
    await tools["remember"].ainvoke({"note": "The user's sister is Meera."})
    recall.save_conversation("What is my sister's name?", "Your sister's name is Meera.")
    recall.save_conversation("Plan a dinner for Saturday", "Booked Green Leaf for 8pm.")
    assert await tools["forget"].ainvoke({"text": "Meera"}) == "Forgot 1 note(s) and 1 earlier conversation(s)."
    left = recall.conversations_file().read_text(encoding="utf-8")
    assert "Meera" not in left and "Green Leaf" in left and len(left.splitlines()) == 1 and json.loads(left)
    assert (await tools["forget"].ainvoke({"text": "Meera"})).startswith("Nothing you saved")


@pytest.mark.asyncio
async def test_forgetting_several_things_at_once(home, tools):
    import asyncio

    names = ["Meera", "Pune", "Rohan", "Delhi", "Asha", "Mumbai"]
    for name in names:
        await tools["remember"].ainvoke({"note": f"The user knows {name}."})
        recall.save_conversation(f"Tell me about {name} please", f"{name} is known to you.")
    recall.save_conversation("Plan a dinner for Saturday", "Booked Green Leaf for 8pm.")
    said = await asyncio.gather(*(tools["forget"].ainvoke({"text": name}) for name in names))
    assert said == ["Forgot 1 note(s) and 1 earlier conversation(s)."] * len(names)
    assert len(recall.conversations_file().read_text(encoding="utf-8").splitlines()) == 1


def test_the_request_to_forget_is_not_kept(home):
    from agentd.services.workflow_service import _keep

    done = {"model": "x", "final_answer": "Done.", "journal": "Forgetting notes about Meera", "actions": [{"tool": "forget", "ok": True}]}
    _keep("Forget that my sister is Meera", done)
    assert not recall.conversations_file().exists()
    _keep("What is the capital of Kerala?", {**done, "journal": "", "actions": []})
    assert "Kerala" in recall.conversations_file().read_text(encoding="utf-8")


def test_hindi_is_found_again(home):
    recall.save_conversation("मेरी ट्रेन कब है?", "आपकी पुणे वाली ट्रेन शुक्रवार को सुबह 6 बजे है।")
    recall.save_conversation("Fix the printer", "Reinstalled the driver.")
    found = recall.search("पुणे की ट्रेन का समय बताओ")["conversations"]
    assert len(found) == 1 and "शुक्रवार" in found[0]["answer"]
    assert recall.search("मौसम कैसा है")["conversations"] == []


@pytest.mark.asyncio
async def test_pictures_and_scans_are_seen_without_opening_a_window(home, tools):
    import base64
    import io

    Image = pytest.importorskip("PIL.Image")
    photo = Image.new("RGB", (3000, 2000), "red")
    exif = Image.Exif()
    exif[0x0112] = 6  # the phone was held upright
    photo.save(home / "photo.jpg", exif=exif)
    photo.save(home / "scan.pdf")
    Image.new("RGBA", (50, 50), (0, 0, 0, 0)).save(home / "logo.png")

    async def seen(**what):
        text, picture = await tools["look_at_file"].ainvoke(what)
        return text["text"], Image.open(io.BytesIO(base64.b64decode(picture["data"])))

    text, picture = await seen(path="photo.jpg")
    assert "3000 x 2000" in text and max(picture.size) <= 1568 and picture.height > picture.width
    text, picture = await seen(path="scan.pdf")
    assert "page 1 of 1" in text and picture.getpixel((picture.width // 2, picture.height // 2))[0] > 200
    assert (await seen(path="logo.png"))[1].getpixel((5, 5)) == (255, 255, 255)  # see-through is white, not black

    assert "look_at_file" in await tools["read_file"].ainvoke({"path": "scan.pdf"})
    assert "look_at_file" in await tools["read_file"].ainvoke({"path": "photo.jpg"})
    assert "no page 4" in await tools["look_at_file"].ainvoke({"path": "scan.pdf", "page": 4})
    (home / "fake.png").write_bytes(b"not a picture")
    assert "not a picture" in await tools["look_at_file"].ainvoke({"path": "fake.png"})
    (home / ".env").write_text("KEY=1", encoding="utf-8")
    assert "BLOCKED" in await tools["look_at_file"].ainvoke({"path": ".env"})


@pytest.mark.asyncio
async def test_a_file_no_app_opens_is_not_opened(home, tools, monkeypatch):
    """Windows would ask "Pick an app", and everything stood still until somebody answered."""
    import os
    import time

    from agentd.computer import apps

    opened = []
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    (home / "marks.xlsx").write_bytes(b"x")
    monkeypatch.setattr(apps, "opens_with", lambda ending: None)
    said = await tools["open_on_computer"].ainvoke({"target": "marks.xlsx"})
    assert "No app on this computer opens .xlsx" in said and not opened
    monkeypatch.setattr(apps, "opens_with", lambda ending: "Excel")
    if os.name == "nt":
        assert "Opened" in await tools["open_on_computer"].ainvoke({"target": "marks.xlsx"}) and len(opened) == 1

        import asyncio

        monkeypatch.setattr(os, "startfile", lambda target: time.sleep(1.5))
        begun, beats = time.monotonic(), 0
        work = asyncio.ensure_future(tools["open_on_computer"].ainvoke({"target": "marks.xlsx"}))
        while not work.done():
            await asyncio.sleep(0.05)
            beats += 1
        assert beats > 10 and time.monotonic() - begun > 1  # the rest of agentd went on meanwhile


def test_which_files_have_an_app():
    import sys

    from agentd.computer import apps

    if sys.platform != "win32":
        pytest.skip("Windows only")
    assert apps.opens_with(".txt") and apps.opens_with(".html") and apps.opens_with(".agentd-nothing") is None


@pytest.mark.asyncio
@pytest.mark.skipif(__import__("os").name != "nt", reason="Windows only")
async def test_the_persons_own_folders_open_by_name_but_other_shell_places_do_not(home, tools, monkeypatch):
    import os

    opened = []
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    assert "Opened" in await tools["open_on_computer"].ainvoke({"target": "shell:My Pictures"}) and opened == ["shell:My Pictures"]
    for other in ("shell:startup", "shell:::{645FF040-5081-101B-9F08-00AA002F954E}", "shell:Downloads\\x.exe"):
        await tools["open_on_computer"].ainvoke({"target": other})
    assert len(opened) == 1
