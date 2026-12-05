from pathlib import Path
import os
import tempfile
import unittest

from markdown_knowledge_mcp.index import KnowledgeIndex, split_markdown


class KnowledgeIndexTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.root = self.base / "corpus"
        self.root.mkdir()

    def test_search_returns_both_sources_and_real_citations(self):
        (self.root / "handbook.md").write_text("# Field kit\n\nLoan: 14 days.\n")
        (self.root / "workshop.markdown").write_text("# Field kit\n\nLoan: 7 days.\n")
        with KnowledgeIndex(self.root) as index:
            result = index.search("field kit")
            self.assertEqual({m["path"] for m in result["matches"]}, {"handbook.md", "workshop.markdown"})
            item = next(m for m in result["matches"] if m["path"] == "handbook.md")
            self.assertEqual((item["start_line"], item["end_line"]), (1, 3))
            self.assertIn("14 days", index.read(item["section_id"])["text"])
            self.assertEqual(index.search("a term absent in both files"), {"status": "no_matches", "matches": []})

    def test_hostile_text_is_a_literal_query_not_fts_syntax(self):
        (self.root / "a.md").write_text("# Remote kit\nSafe text.")
        with KnowledgeIndex(self.root) as index:
            self.assertEqual(index.search('field"* NEAR(x y)')["status"], "no_matches")
            self.assertEqual(index.search("*")["status"], "no_matches")
            with self.assertRaises(ValueError):
                index.search("x" * 513)
            with self.assertRaises(ValueError):
                index.read("../../etc/passwd")

    def test_does_not_follow_links_or_index_hidden_or_unsupported_files(self):
        outside = self.base / "outside.md"
        outside.write_text("canaryoutside")
        (self.root / "file-link.md").symlink_to(outside)
        (self.root / "directory-link").symlink_to(self.base, target_is_directory=True)
        os.link(outside, self.root / "hardlink.md")
        (self.root / ".hidden").mkdir()
        (self.root / ".hidden" / "hidden.md").write_text("canaryhidden")
        (self.root / "program.exe").write_text("canarytext")
        (self.root / "ok.md").write_text("canaryinside")
        with KnowledgeIndex(self.root) as index:
            self.assertEqual(index.stats["documents"], 1)
            self.assertEqual(index.search("canaryinside")["status"], "matches")
            for keyword in ("canaryoutside", "canaryhidden", "canarytext"):
                self.assertEqual(index.search(keyword)["status"], "no_matches")

    def test_rejects_configured_root_or_ancestor_symlink(self):
        link = self.base / "linked"
        link.symlink_to(self.root, target_is_directory=True)
        (self.root / "inner").mkdir()
        for bad in (link, link / "inner", Path("/")):
            with self.assertRaises((OSError, ValueError)):
                KnowledgeIndex(bad)

    def test_refresh_replaces_old_snapshot_and_paginates(self):
        filename = self.root / "one.md"
        filename.write_text("# Before\noldheading")
        with KnowledgeIndex(self.root) as index:
            old = index.search("oldheading")["matches"][0]["section_id"]
            filename.write_text("# After\nnewheading")
            index.refresh()
            self.assertEqual(index.read(old), {"status": "not_found"})
            new = index.search("newheading")["matches"][0]["section_id"]
            first = index.read(new, max_chars=3)
            self.assertEqual(index.read(new, offset=first["next_offset"])["text"], "fter\nnewheading")

    def test_explicit_documented_gap_is_distinguished_from_no_matches(self):
        (self.root / "one.md").write_text(
            "# Parent\n## Return extension\n\n<!-- knowledge-gap -->\n"
        )
        with KnowledgeIndex(self.root) as index:
            gap = index.search("return extension")
            self.assertEqual(gap["status"], "documented_gap")
            match = gap["matches"][0]
            self.assertEqual(match["kind"], "documented_gap")
            self.assertEqual(match["excerpt"], "")
            self.assertEqual(index.read(match["section_id"])["kind"], "documented_gap")
            # "Parent" has no text of its own, so only its gap subsection matches.
            self.assertEqual(index.search("parent")["status"], "documented_gap")
            self.assertEqual(index.search("unsupported question")["status"], "no_matches")

    def test_heading_marked_unwritten_is_a_gap(self):
        (self.root / "fees.md").write_text(
            "# Fees\n\n## Fee schedule (TBD)\n\n## Late payment [WIP]\nDraft notes.\n"
            "\n## Refunds\nRefunds take 10 days.\n"
        )
        with KnowledgeIndex(self.root) as index:
            for query in ("fee schedule", "late payment"):
                result = index.search(query)
                self.assertEqual(result["status"], "documented_gap", query)
                self.assertEqual(result["matches"][0]["excerpt"], "")
            self.assertEqual(index.search("refunds")["status"], "matches")

    def test_bare_heading_is_an_empty_section_not_an_answer(self):
        (self.root / "guide.md").write_text(
            "# Onboarding\n## Qualifying a client\n## Site visits\nBook a slot first.\n"
        )
        with KnowledgeIndex(self.root) as index:
            result = index.search("qualifying client")
            self.assertEqual(result["status"], "documented_gap")
            self.assertEqual(result["matches"][0]["kind"], "empty_section")
            self.assertEqual(result["matches"][0]["excerpt"], "")
            # A heading whose subsections hold the text is not indexed by itself.
            headings = [m["heading"] for m in index.search("onboarding", limit=20)["matches"]]
            self.assertNotIn("Onboarding", headings)
            self.assertEqual(index.search("site visits")["status"], "matches")

    def test_heading_line_numbers_and_fenced_code(self):
        sections = list(split_markdown("guide.md", "intro\n# Parent\n```md\n## fake\n```\n## Child\nbody"))
        self.assertEqual([(s.heading, s.start_line, s.end_line) for s in sections], [
            ("(preamble)", 1, 1),
            ("Parent", 2, 5),
            ("Parent / Child", 6, 7),
        ])
