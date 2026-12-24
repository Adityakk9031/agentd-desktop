"""PDF, Word, Excel and PowerPoint files as text, and Word and Excel files made from text.

Works without Office and without any other program on the computer.
"""

import csv
import io
import re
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


def _pdf(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    if reader.is_encrypted and not reader.decrypt(""):
        raise DocumentError(f"'{path.name}' is protected with a password. Ask the user to open it themselves.")
    total, parts, size = len(reader.pages), [f"[PDF, {len(reader.pages)} pages]"], 0
    for number, page in enumerate(reader.pages, 1):
        text = (page.extract_text() or "").strip()
        size += len(text)
        parts.append(f"--- page {number} ---\n{text}")
        if size > MAX_TEXT:
            parts.append(f"[stopped after page {number} of {total}]")
            break
    if not size:
        return f"[PDF, {total} pages] It holds no text, so it is probably a scan. Open it on the screen and look at it with the desktop tools."
    return "\n".join(parts)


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


MAKERS: Dict[str, Callable[[Path, str], None]] = {".xlsx": _make_excel, ".docx": _make_word}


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
