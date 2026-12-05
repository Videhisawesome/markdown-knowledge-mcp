from pathlib import Path
import io
import tempfile
import unittest
import zipfile

from markdown_knowledge_mcp.extract import SUPPORTED, Unreadable, to_markdown
from markdown_knowledge_mcp.index import KnowledgeIndex


def tiny_pdf(pages: list[str]) -> bytes:
    """A minimal valid PDF with one line of text per page."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", None,
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for text in pages:
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream.decode()}\nendstream")
        content = len(objects)
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                       f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content} 0 R >>")
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n{body}\nendobj\n".encode())
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def office(kind: str) -> bytes:
    buffer = io.BytesIO()
    if kind == "docx":
        import docx
        document = docx.Document()
        document.add_heading("Field kit", level=1)
        document.add_paragraph("Loan period: 14 days.")
        document.add_heading("Returns", level=2)
        document.add_paragraph("Return the kit to the front desk.")
        table = document.add_table(rows=1, cols=2)
        table.rows[0].cells[0].text = "Deposit"
        table.rows[0].cells[1].text = "40 dollars"
        document.save(buffer)
    elif kind == "xlsx":
        import openpyxl
        book = openpyxl.Workbook()
        book.active.title = "Prices"
        book.active.append(["Item", "Price"])
        book.active.append(["Tripod", 25])
        book.save(buffer)
    elif kind == "pptx":
        import pptx
        deck = pptx.Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = "Onboarding"
        slide.placeholders[1].text = "Badge pickup is on the second floor."
        slide.notes_slide.notes_text_frame.text = "Mention parking."
        deck.save(buffer)
    return buffer.getvalue()


class FormatTests(unittest.TestCase):
    def test_word_headings_become_sections_with_tables(self):
        text = to_markdown(".docx", office("docx"))
        self.assertIn("# Field kit", text)
        self.assertIn("## Returns", text)
        self.assertIn("Deposit | 40 dollars", text)

    def test_spreadsheet_sheets_and_slides_get_headings(self):
        sheet = to_markdown(".xlsx", office("xlsx"))
        self.assertIn("## Sheet: Prices", sheet)
        self.assertIn("Tripod | 25", sheet)
        slides = to_markdown(".pptx", office("pptx"))
        self.assertIn("## Slide 1: Onboarding", slides)
        self.assertIn("second floor", slides)
        self.assertIn("Mention parking.", slides)

    def test_pdf_pages_are_cited_by_page(self):
        text = to_markdown(".pdf", tiny_pdf(["Opening hours are nine to five.", "Closed on holidays."]))
        self.assertIn("## Page 2", text)
        self.assertIn("Closed on holidays.", text)

    def test_html_drops_scripts_and_keeps_headings(self):
        text = to_markdown(".html", b"<h2>Parking</h2><p>Lot B &amp; Lot C</p><script>steal()</script>")
        self.assertIn("## Parking", text)
        self.assertIn("Lot B & Lot C", text)
        self.assertNotIn("steal", text)

    def test_plain_text_never_invents_headings(self):
        text = to_markdown(".txt", b"# not a heading\n```\nnot a fence")
        self.assertNotIn("\n# ", "\n" + text)
        self.assertIn("not a heading", text)

    def test_broken_files_are_skipped_not_fatal(self):
        for suffix in (".docx", ".xlsx", ".pptx", ".pdf"):
            with self.assertRaises(Unreadable):
                to_markdown(suffix, b"this is not that kind of file")
        bomb = io.BytesIO()
        with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("word/document.xml", b"\0" * (210 * 1024 * 1024))
        with self.assertRaises(Unreadable):
            to_markdown(".docx", bomb.getvalue())

    def test_mixed_folder_is_searchable_and_cited(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            (root / "policy.docx").write_bytes(office("docx"))
            (root / "hours.pdf").write_bytes(tiny_pdf(["Opening hours are nine to five."]))
            (root / "notes.txt").write_text("The tripod lives in cupboard 3.")
            (root / "broken.pdf").write_bytes(b"%PDF-1.4 garbage")
            with KnowledgeIndex(root) as index:
                self.assertEqual(index.stats["documents"], 3)
                hit = index.search("loan period")["matches"][0]
                self.assertEqual((hit["path"], hit["heading"]), ("policy.docx", "Field kit"))
                hit = index.search("opening hours")["matches"][0]
                self.assertEqual((hit["path"], hit["heading"]), ("hours.pdf", "Page 1"))
                self.assertEqual(index.search("cupboard")["matches"][0]["path"], "notes.txt")

    def test_supported_list(self):
        for suffix in (".md", ".txt", ".docx", ".pdf", ".xlsx", ".pptx", ".html", ".csv"):
            self.assertIn(suffix, SUPPORTED)


class SeveralFoldersTests(unittest.TestCase):
    def test_each_folder_is_named_in_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            for name, text in (("handbook", "Loan: 14 days."), ("faq", "Loan: 7 days.")):
                (base / name).mkdir()
                (base / name / "loans.md").write_text(f"# Loans\n\n{text}\n")
            with KnowledgeIndex([base / "handbook", base / "faq"]) as index:
                paths = {m["path"] for m in index.search("loan")["matches"]}
                self.assertEqual(paths, {"handbook/loans.md", "faq/loans.md"})


if __name__ == "__main__":
    unittest.main()
