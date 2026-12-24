"""PDF, Word, Excel and PowerPoint files as text, and PDF, Word and Excel files made from text.

Works without Office and without any other program on the computer.
"""

import csv
import html
import io
import re
import threading
import zipfile
from pathlib import Path
from typing import Callable, Dict, List

MAX_TEXT = 200_000          # characters taken out of one document
MAX_UNPACKED = 200_000_000  # a small file can unpack to something enormous
MAX_ROWS = 5000

NOT_TEXT = {".pdf", ".pptx", ".ppt", ".doc", ".xls", ".xlsm", ".odt", ".ods", ".odp", ".rtf", ".png", ".jpg", ".jpeg", ".gif", ".webp",
            ".bmp", ".zip", ".7z", ".rar", ".exe", ".dll", ".mp3", ".mp4", ".wav"}  # writing plain text into these makes a broken file


class DocumentError(Exception):
    """The document cannot be read or made, in words for the user."""


def _checked_zip(path: Path) -> None:
    try:
        with zipfile.ZipFile(path) as archive:
            if sum(item.file_size for item in archive.infolist()) > MAX_UNPACKED:
                raise DocumentError(f"'{path.name}' is too large to open.")
    except zipfile.BadZipFile:
        raise DocumentError(f"'{path.name}' is damaged, protected with a password, or not really a {path.suffix} file.")


_PDF_ENGINE = threading.Lock()  # it can do only one thing at a time
_LOOSE_SIGN = re.compile("[ \u00a0]+(?=[\u0900-\u0903\u093a-\u094f\u0951-\u0957])")  # a Hindi vowel sign cut off its letter


def _pdf(path: Path) -> str:
    """With Chrome's PDF engine: others return Hindi and similar scripts as broken pieces."""
    import pypdfium2

    with _PDF_ENGINE:
        try:
            document = pypdfium2.PdfDocument(path.read_bytes())
        except pypdfium2.PdfiumError as exc:
            if "password" in str(exc).lower():
                raise DocumentError(f"'{path.name}' is protected with a password. Ask the user to open it themselves.")
            raise
        try:
            total = len(document)
            parts, size = [f"[PDF, {total} pages]"], 0
            for number in range(total):
                page = document[number]
                words = page.get_textpage()
                text = _LOOSE_SIGN.sub("", words.get_text_bounded().replace("\r\n", "\n")).strip()
                words.close()
                page.close()
                size += len(text)
                parts.append(f"--- page {number + 1} ---\n{text}")
                if size > MAX_TEXT:
                    parts.append(f"[stopped after page {number + 1} of {total}]")
                    break
        finally:
            document.close()
    if not size:
        return f"[PDF, {total} pages] It holds no text, so it is probably a scan. See its pages with look_at_file."
    return "\n".join(parts)


PICTURES = {".png", ".jpg", ".jpeg", ".jfif", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".ico"}
LONGEST_SIDE = 1568  # pixels; models shrink anything larger


def picture_of(path: Path, page: int = 1) -> tuple:
    """A photo, or one page of a PDF, as a JPEG a model can look at: (data, what it is)."""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        raise DocumentError("Looking at pictures needs one more package: pip install agentd-desktop[desktop]")

    if path.suffix.lower() == ".pdf":
        import pypdfium2

        with _PDF_ENGINE:
            try:
                document = pypdfium2.PdfDocument(path.read_bytes())
            except pypdfium2.PdfiumError as exc:
                raise DocumentError(f"'{path.name}' is protected with a password. Ask the user to open it themselves."
                                    if "password" in str(exc).lower() else f"'{path.name}' is damaged or not really a PDF file.")
            try:
                total = len(document)
                if not 1 <= page <= total:
                    raise DocumentError(f"There is no page {page}: '{path.name}' has {total} pages.")
                sheet = document[page - 1]
                picture = sheet.render(scale=min(4, LONGEST_SIDE / max(sheet.get_size()))).to_pil().convert("RGB")
                sheet.close()
            finally:
                document.close()
        about = f"{path.name}, page {page} of {total}"
    else:
        try:
            with Image.open(path) as opened:
                if opened.width * opened.height > 200_000_000:
                    raise DocumentError(f"'{path.name}' is too large to look at.")
                about = f"{path.name}, {opened.width} x {opened.height} pixels"
                opened.draft("RGB", (LONGEST_SIDE, LONGEST_SIDE))  # large photos open much faster this way
                picture = ImageOps.exif_transpose(opened)  # as a phone held it
                if picture.mode in ("RGBA", "LA", "P", "PA"):  # what is see-through shows white, not black
                    picture = picture.convert("RGBA")
                    picture = Image.alpha_composite(Image.new("RGBA", picture.size, "white"), picture)
                picture = picture.convert("RGB")
        except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
            raise DocumentError(f"'{path.name}' is not a picture that can be opened (HEIC photos have to be saved as JPG first).")
    picture.thumbnail((LONGEST_SIDE, LONGEST_SIDE))
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=88)
    return out.getvalue(), about


def _word(path: Path) -> str:
    from docx import Document
    from docx.table import Table

    lines: List[str] = []
    for block in Document(str(path)).iter_inner_content():
        if isinstance(block, Table):
            lines += [" | ".join(cell.text.strip().replace("\n", " ") for cell in row.cells) for row in block.rows]
            continue
        style = (block.style.name or "") if block.style is not None else ""
        level = re.match(r"Heading (\d)", style)
        mark = "#" * int(level[1]) + " " if level else "# " if style == "Title" else "- " if style.startswith("List") else ""
        lines.append(mark + block.text)
    return "\n".join(lines).strip() or "(the document is empty)"


def _cell(value) -> str:
    return "" if value is None else str(value)


def _excel(path: Path) -> str:
    from openpyxl import load_workbook

    formulas, values = load_workbook(str(path), read_only=True), load_workbook(str(path), read_only=True, data_only=True)
    parts, size = [], 0
    try:
        for sheet, shown in zip(formulas.worksheets, values.worksheets):
            parts.append(f"--- sheet {sheet.title} ---")
            out = io.StringIO()
            writer = csv.writer(out, lineterminator="\n")
            for number, (row, results) in enumerate(zip(sheet.iter_rows(values_only=True), shown.iter_rows(values_only=True)), 1):
                if number > MAX_ROWS or size + out.tell() > MAX_TEXT:
                    out.write(f"[stopped after row {number - 1}]\n")
                    break
                # a formula together with the result Excel last saved for it
                writer.writerow([f"{a} → {b}" if isinstance(a, str) and a.startswith("=") and b is not None else _cell(a) for a, b in zip(row, results)])
            parts.append(out.getvalue().rstrip())
            size += out.tell()
    finally:
        formulas.close()
        values.close()
    return "\n".join(parts)


def _slides(path: Path) -> str:
    from xml.etree import ElementTree

    a = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    parts = []
    with zipfile.ZipFile(path) as archive:
        names = [n for n in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
        for number, name in enumerate(sorted(names, key=lambda n: int(re.search(r"\d+", n)[0])), 1):
            root = ElementTree.fromstring(archive.read(name))
            lines = ["".join(t.text or "" for t in p.iter(a + "t")).strip() for p in root.iter(a + "p")]
            parts.append(f"--- slide {number} ---\n" + "\n".join(line for line in lines if line))
    return "\n".join(parts) or "(no slides)"


READERS: Dict[str, Callable[[Path], str]] = {".pdf": _pdf, ".docx": _word, ".xlsx": _excel, ".xlsm": _excel, ".pptx": _slides}


def read_document(path: Path) -> str:
    kind = path.suffix.lower()
    if kind != ".pdf":
        _checked_zip(path)
    try:
        return READERS[kind](path)
    except DocumentError:
        raise
    except Exception as exc:
        raise DocumentError(f"'{path.name}' could not be read: it may be damaged ({type(exc).__name__}).")


# ------------------------------------------------------------------- making them


def _number(text: str):
    """12000 and -3.5 become numbers. 007, a phone number or a long card-like number stays as written."""
    plain = text.strip()
    if re.fullmatch(r"-?(0|[1-9]\d{0,14})", plain):
        return int(plain)
    if re.fullmatch(r"-?(0|[1-9]\d{0,14})\.\d+", plain):
        return float(plain)
    return text


def _make_excel(path: Path, content: str) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    rows = list(csv.reader(io.StringIO(content.strip("\n"))))
    if not rows:
        raise DocumentError("Give the rows of the sheet as CSV.")
    book = Workbook()
    sheet = book.active
    for row in rows:
        sheet.append([_number(value) if value != "" else None for value in row])
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    sheet.freeze_panes = "A2"
    for index in range(1, max(map(len, rows)) + 1):
        longest = max((len(row[index - 1]) for row in rows if len(row) >= index and not row[index - 1].startswith("=")), default=8)
        sheet.column_dimensions[get_column_letter(index)].width = min(max(longest + 2, 9), 60)
    book.save(str(path))


def _runs(paragraph, text: str) -> None:
    for part in re.split(r"(\*\*[^*]+\*\*)", text):
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            paragraph.add_run(part[2:-2]).bold = True
        elif part:
            paragraph.add_run(part)


def _make_word(path: Path, content: str) -> None:
    from docx import Document

    document, lines, index = Document(), content.replace("\r\n", "\n").strip("\n").split("\n"), 0
    while index < len(lines):
        line = lines[index].rstrip()
        if line.lstrip().startswith("|") and line.rstrip().endswith("|"):
            rows = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                cells = [c.strip() for c in lines[index].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-+:?", c) for c in cells):
                    rows.append(cells)
                index += 1
            if rows:
                table = document.add_table(rows=len(rows), cols=max(map(len, rows)), style="Table Grid")
                for r, cells in enumerate(rows):
                    for c, text in enumerate(cells):
                        _runs(table.cell(r, c).paragraphs[0], f"**{text}**" if r == 0 and text and "*" not in text else text)
            continue
        index += 1
        heading, bullet, number = re.match(r"(#{1,4}) (.+)", line), re.match(r"\s*[-*•] (.+)", line), re.match(r"\s*\d+[.)] (.+)", line)
        if heading:
            document.add_heading(heading[2].replace("**", ""), len(heading[1]))
        elif bullet:
            _runs(document.add_paragraph(style="List Bullet"), bullet[1])
        elif number:
            _runs(document.add_paragraph(style="List Number"), number[1])
        elif line.strip():
            _runs(document.add_paragraph(), line)
    document.save(str(path))


_PDF_STYLE = """@page { size: A4; margin: 20mm 18mm; }
body { font: 11pt/1.5 "Segoe UI", "Nirmala UI", "Noto Sans", "Helvetica Neue", Arial, sans-serif; color: #111; }
h1 { font-size: 20pt; margin: 0 0 8pt; } h2 { font-size: 15pt; } h3, h4 { font-size: 12pt; } h1, h2, h3, h4 { break-after: avoid; }
p { margin: 0 0 8pt; } table { border-collapse: collapse; margin: 0 0 10pt; } td, th { border: 1px solid #888; padding: 4pt 8pt; text-align: left; }
tr { break-inside: avoid; }"""


def _html(content: str) -> str:
    """The same Markdown as for Word, as a page."""
    text = lambda t: re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", html.escape(t))  # noqa: E731
    lines, out, index = content.replace("\r\n", "\n").strip("\n").split("\n"), [], 0
    while index < len(lines):
        line = lines[index].rstrip()
        if line.lstrip().startswith("|") and line.endswith("|"):
            rows = []
            while index < len(lines) and lines[index].strip().startswith("|"):
                cells = [c.strip() for c in lines[index].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-+:?", c) for c in cells):
                    tag = "td" if rows else "th"
                    rows.append("<tr>" + "".join(f"<{tag}>{text(c)}</{tag}>" for c in cells) + "</tr>")
                index += 1
            out.append("<table>" + "".join(rows) + "</table>")
            continue
        heading, item = re.match(r"(#{1,4}) (.+)", line), re.match(r"\s*(?:[-*•]|(\d+)[.)]) (.+)", line)
        if item:
            tag = "ol" if item[1] else "ul"
            start = f' start="{item[1]}"' if item[1] else ""
            items = []
            while index < len(lines) and (m := re.match(r"\s*(?:[-*•]|(\d+)[.)]) (.+)", lines[index].rstrip())) and bool(m[1]) == bool(item[1]):
                items.append(f"<li>{text(m[2])}</li>")
                index += 1
            out.append(f"<{tag}{start}>{''.join(items)}</{tag}>")
            continue
        index += 1
        if heading:
            out.append(f"<h{len(heading[1])}>{text(heading[2])}</h{len(heading[1])}>")
        elif line.strip():
            paragraph = [text(line)]
            while index < len(lines) and lines[index].strip() and not re.match(r"#{1,4} |\s*(?:[-*•]|\d+[.)]) |\s*\|", lines[index]):
                paragraph.append(text(lines[index].rstrip()))  # an address or a signature keeps its lines
                index += 1
            out.append(f"<p>{'<br>'.join(paragraph)}</p>")
    return f'<!doctype html><meta charset="utf-8"><style>{_PDF_STYLE}</style>' + "\n".join(out)


def _make_pdf(path: Path, content: str) -> None:
    """Printed by a browser that is on this computer, unseen: it knows every alphabet. Runs in a thread of its own."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise DocumentError("Making a PDF needs one more package: pip install agentd-desktop[browser]")

    with sync_playwright() as playwright:
        browser = None
        for channel in ("msedge", "chrome", None):
            try:
                browser = playwright.chromium.launch(headless=True, **({"channel": channel} if channel else {}))
                break
            except Exception:
                continue
        if browser is None:
            raise DocumentError("Making a PDF needs Edge or Chrome on this computer.")
        try:
            page = browser.new_context(java_script_enabled=False, offline=True).new_page()
            page.set_content(_html(content))
            path.write_bytes(page.pdf(prefer_css_page_size=True, print_background=True))
        finally:
            browser.close()


def page_numbers(wanted: str, total: int) -> List[int]:
    """'1-3, 5' as page positions, counted from 0; all of them when empty."""
    if not wanted.strip():
        return list(range(total))
    out: List[int] = []
    for part in wanted.split(","):
        found = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d*)\s*)?", part)
        if not found:
            raise DocumentError(f"'{part.strip()}' is not a page range. Use something like 1-3, 5.")
        first = int(found[1])
        last = (int(found[2]) if found[2] else total) if "-" in part else first
        if not 1 <= first <= last <= total:
            raise DocumentError(f"There is no page range '{part.strip()}': it has {total} pages.")
        out += range(first - 1, last)
    return out


def combine_pdf(parts: List[tuple], target: Path) -> int:
    """Join pages of PDF files, each given as (path, pages like '1-3, 5' or ''), into one. Returns how many pages it has."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.errors import PyPdfError

    writer = PdfWriter()
    for path, wanted in parts:
        try:
            reader = PdfReader(str(path))
            if reader.is_encrypted and not reader.decrypt(""):
                raise DocumentError(f"'{path.name}' is protected with a password. Ask the user to open it themselves.")
            for number in page_numbers(wanted, len(reader.pages)):
                writer.add_page(reader.pages[number])
        except PyPdfError:
            raise DocumentError(f"'{path.name}' is damaged or not really a PDF file.")
    draft = target.with_name(f"~agentd-{target.name}")
    try:
        writer.write(str(draft))
        draft.replace(target)
    except PermissionError:
        raise DocumentError(f"'{target.name}' could not be saved. It is probably open in another program; close it there first.")
    finally:
        draft.unlink(missing_ok=True)
    return len(writer.pages)


MAKERS: Dict[str, Callable[[Path, str], None]] = {".xlsx": _make_excel, ".docx": _make_word, ".pdf": _make_pdf}


def make_document(path: Path, content: str) -> None:
    """Written beside the old file first, so a failure never leaves a half-written one."""
    draft = path.with_name(f"~agentd-{path.name}")
    try:
        MAKERS[path.suffix.lower()](draft, content)
        draft.replace(path)
    except PermissionError:
        raise DocumentError(f"'{path.name}' could not be saved. It is probably open in another program; close it there first.")
    finally:
        draft.unlink(missing_ok=True)


def edit_document(path: Path, find: str, replace_with: str, save: bool = False) -> int:
    """How often `find` is in a Word or Excel file; with save=True, changes it and keeps everything else as it is."""
    _checked_zip(path)
    count = 0
    if path.suffix.lower() == ".docx":
        from docx import Document

        book = Document(str(path))

        def paragraphs(holder):
            yield from holder.paragraphs
            for table in holder.tables:
                for row in table.rows:
                    for cell in row.cells:
                        yield from paragraphs(cell)

        seen = set()
        for paragraph in paragraphs(book):
            if paragraph._p in seen or find not in paragraph.text:  # a merged cell comes up more than once
                continue
            seen.add(paragraph._p)
            count += paragraph.text.count(find)
            inside = next((run for run in paragraph.runs if find in run.text), None)
            if inside is not None:
                inside.text = inside.text.replace(find, replace_with)
            elif paragraph.runs:  # the words are spread over differently formatted pieces
                whole = paragraph.text.replace(find, replace_with)
                for run in paragraph.runs[1:]:
                    run.text = ""
                paragraph.runs[0].text = whole
    else:
        from openpyxl import load_workbook

        with zipfile.ZipFile(path) as archive:
            if any(name.startswith(("xl/charts/", "xl/media/", "xl/diagrams/")) for name in archive.namelist()):
                raise DocumentError(f"'{path.name}' has charts or pictures, which would be lost. Change it in Excel with the desktop tools, "
                                    "or save the change as a new file.")
        book = load_workbook(str(path), keep_vba=path.suffix.lower() == ".xlsm")
        for sheet in book.worksheets:
            for row in sheet.iter_rows():
                for cell in row:
                    text = _cell(cell.value)
                    if find in text:
                        count += text.count(find)
                        cell.value = _number(text.replace(find, replace_with))
    if save:
        draft = path.with_name(f"~agentd-{path.name}")
        try:
            book.save(str(draft))
            draft.replace(path)
        except PermissionError:
            raise DocumentError(f"'{path.name}' could not be saved. It is probably open in another program; close it there first.")
        finally:
            draft.unlink(missing_ok=True)
    return count
