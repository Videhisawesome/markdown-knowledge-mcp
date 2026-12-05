"""Turn shared files into Markdown-shaped text, so one splitter can cite them all.

Headings become ``#`` lines: Word heading styles keep their level, and PDF pages,
slides and spreadsheet sheets each get a heading of their own, so a citation says
"page 4" or "sheet Prices" rather than a bare line number. Line numbers in a
citation count lines of this extracted text, not of the original file.
"""

from __future__ import annotations

from html.parser import HTMLParser
import io
import json
import re
import zipfile

MARKDOWN = frozenset({".md", ".markdown"})
PLAIN = frozenset({".txt", ".text", ".rst", ".org", ".adoc", ".asciidoc", ".tex",
                   ".csv", ".tsv", ".json", ".yaml", ".yml", ".toml", ".ini", ".log"})
HTML = frozenset({".html", ".htm"})
OFFICE = frozenset({".docx", ".xlsx", ".pptx"})
PDF = frozenset({".pdf"})
SUPPORTED = MARKDOWN | PLAIN | HTML | OFFICE | PDF

MAX_UNZIPPED_BYTES = 200 * 1024 * 1024  # refuse zip bombs before parsing
MAX_PDF_PAGES = 1_000
MAX_SHEET_ROWS = 5_000
MAX_TEXT_CHARS = 4 * 1024 * 1024


class Unreadable(ValueError):
    """The file could not be read as the format its name says."""


def _cap(text: str) -> str:
    return text[:MAX_TEXT_CHARS]


def _plain_line(text: str) -> str:
    # A line in a non-Markdown file must not be mistaken for a heading or a fence.
    return re.sub(r"^(\s{0,3})(#|```|~~~)", r"\1\\\2", text)


def _plain(data: bytes) -> str:
    text = data.decode("utf-8-sig")
    return "\n".join(_plain_line(line) for line in text.splitlines())


def _check_zip(data: bytes) -> zipfile.ZipFile:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise Unreadable("not an Office file") from None
    if sum(info.file_size for info in archive.infolist()) > MAX_UNZIPPED_BYTES:
        raise Unreadable("too large once unpacked")
    return archive


def _heading_level(style_name: str) -> int | None:
    match = re.fullmatch(r"(?:Heading|heading)\s*([1-6])", style_name or "")
    if match:
        return int(match.group(1))
    return 1 if style_name == "Title" else None


def _docx(data: bytes) -> str:
    import docx  # python-docx

    _check_zip(data)
    document = docx.Document(io.BytesIO(data))
    lines: list[str] = []
    body = document.element.body
    for child in body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            paragraph = docx.text.paragraph.Paragraph(child, document)
            text = paragraph.text.strip()
            level = _heading_level(paragraph.style.name if paragraph.style is not None else "")
            if level and text:
                lines += ["", f"{'#' * level} {text}", ""]
            else:
                lines.append(_plain_line(text))
        elif tag == "tbl":
            table = docx.table.Table(child, document)
            for row in table.rows:
                cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
                lines.append(_plain_line(" | ".join(cells)))
            lines.append("")
    return "\n".join(lines)


def _xlsx(data: bytes) -> str:
    import openpyxl

    _check_zip(data)
    book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    lines: list[str] = []
    try:
        for sheet in book.worksheets:
            lines += ["", f"## Sheet: {sheet.title}", ""]
            for count, row in enumerate(sheet.iter_rows(values_only=True)):
                if count >= MAX_SHEET_ROWS:
                    lines.append(f"(sheet cut at {MAX_SHEET_ROWS} rows)")
                    break
                cells = ["" if value is None else str(value) for value in row]
                if any(cells):
                    lines.append(_plain_line(" | ".join(cells).rstrip(" |")))
    finally:
        book.close()
    return "\n".join(lines)


def _pptx(data: bytes) -> str:
    import pptx  # python-pptx

    _check_zip(data)
    deck = pptx.Presentation(io.BytesIO(data))
    lines: list[str] = []
    for number, slide in enumerate(deck.slides, 1):
        title = slide.shapes.title.text.strip() if slide.shapes.title is not None else ""
        lines += ["", f"## Slide {number}" + (f": {title}" if title else ""), ""]
        for shape in slide.shapes:
            if shape == slide.shapes.title or not getattr(shape, "has_text_frame", False):
                continue
            for paragraph in shape.text_frame.paragraphs:
                text = "".join(run.text for run in paragraph.runs).strip()
                if text:
                    lines.append(_plain_line(text))
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                lines += ["", "Speaker notes:", *(_plain_line(n) for n in notes.splitlines())]
    return "\n".join(lines)


def _pdf(data: bytes) -> str:
    import logging
    import pypdf

    logging.getLogger("pypdf").setLevel(logging.ERROR)
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise Unreadable("the PDF is password protected")
        lines: list[str] = []
        for number, page in enumerate(reader.pages, 1):
            if number > MAX_PDF_PAGES:
                lines.append(f"(document cut at {MAX_PDF_PAGES} pages)")
                break
            lines += ["", f"## Page {number}", ""]
            lines += [_plain_line(line) for line in (page.extract_text() or "").splitlines()]
    except pypdf.errors.PyPdfError:
        raise Unreadable("not a readable PDF") from None
    return "\n".join(lines)


class _HTMLText(HTMLParser):
    SKIP = {"script", "style", "noscript", "template"}
    BLOCK = {"p", "div", "li", "tr", "br", "section", "article", "table", "ul", "ol", "pre"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lines: list[str] = []
        self.current: list[str] = []
        self.heading = 0
        self.skipping = 0

    def _flush(self) -> None:
        text = " ".join("".join(self.current).split())
        self.current = []
        if not text:
            return
        if self.heading:
            self.lines += ["", f"{'#' * self.heading} {text}", ""]
        else:
            self.lines.append(_plain_line(text))

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in self.SKIP:
            self.skipping += 1
        elif re.fullmatch(r"h[1-6]", tag):
            self._flush()
            self.heading = int(tag[1])
        elif tag in self.BLOCK:
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP:
            self.skipping = max(0, self.skipping - 1)
        elif re.fullmatch(r"h[1-6]", tag):
            self._flush()
            self.heading = 0
        elif tag in self.BLOCK:
            self._flush()

    def handle_data(self, data: str) -> None:
        if not self.skipping:
            self.current.append(data)


def _html(data: bytes) -> str:
    parser = _HTMLText()
    parser.feed(data.decode("utf-8-sig", errors="replace"))
    parser.close()
    parser._flush()
    return "\n".join(parser.lines)


def to_markdown(suffix: str, data: bytes) -> str:
    """Return Markdown-shaped text for a file, or raise Unreadable."""
    suffix = suffix.lower()
    try:
        if suffix in MARKDOWN:
            return _cap(data.decode("utf-8-sig"))
        if suffix in PLAIN:
            if suffix == ".json":
                json.loads(data.decode("utf-8-sig"))  # only index well-formed JSON
            return _cap(_plain(data))
        if suffix in HTML:
            return _cap(_html(data))
        if suffix == ".docx":
            return _cap(_docx(data))
        if suffix == ".xlsx":
            return _cap(_xlsx(data))
        if suffix == ".pptx":
            return _cap(_pptx(data))
        if suffix in PDF:
            return _cap(_pdf(data))
    except Unreadable:
        raise
    except Exception as error:  # one malformed file must never stop the whole index
        raise Unreadable(type(error).__name__) from None
    raise Unreadable("unsupported format")
