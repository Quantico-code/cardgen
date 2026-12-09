"""Tests for cardgen. Run: python3 -m unittest discover -s tests -v"""

import csv
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cardgen  # noqa: E402


class TestHeuristics(unittest.TestCase):
    def test_heading_tags(self):
        text = "# Biology\n\n## Cells\n\n- **Mitochondria** makes ATP\n"
        cards = cardgen.heuristic_cards(text)
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0].tags, ["Biology::Cells", "cloze"])

    def test_bold_term_definition(self):
        text = "**ATP** - the energy currency of the cell\n"
        cards = cardgen.heuristic_cards(text)
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0].front, "ATP")
        self.assertEqual(cards[0].back, "the energy currency of the cell")

    def test_is_definition(self):
        text = ("Photosynthesis is the process by which plants make sugar "
                "from light.\n")
        cards = cardgen.heuristic_cards(text)
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0].front, "Photosynthesis")
        self.assertIn("plants make sugar", cards[0].back)

    def test_bullet_cloze(self):
        text = "- **Mitochondria** makes ATP for the cell\n"
        cards = cardgen.heuristic_cards(text)
        self.assertEqual(len(cards), 1)
        self.assertTrue(cards[0].cloze)
        self.assertEqual(cards[0].front, "{{c1::Mitochondria}} makes ATP for the cell")

    def test_bullet_term_colon(self):
        text = "- Osmosis: water moves through a membrane to equalise concentration\n"
        cards = cardgen.heuristic_cards(text)
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0].front, "Osmosis")
        self.assertFalse(cards[0].cloze)

    def test_pronoun_subject_rejected(self):
        text = "It is a barrier that keeps the cell together.\n"
        self.assertEqual(cardgen.heuristic_cards(text), [])

    def test_max_cap(self):
        text = "\n\n".join(
            "Term%d is a thing that does something useful." % i
            for i in range(10)
        )
        cards = cardgen.heuristic_cards(text, max_cards=3)
        self.assertEqual(len(cards), 3)

    def test_empty_text(self):
        self.assertEqual(cardgen.heuristic_cards(""), [])


class TestOutput(unittest.TestCase):
    def test_tsv_escaping(self):
        cards = [cardgen.Card(front="A\tB", back="line one\nline two", tags=["x"])]
        out = cardgen.format_tsv(cards)
        row = out.strip().split("\n")[-1]
        fields = row.split("\t")
        self.assertEqual(len(fields), 3)
        self.assertEqual(fields[0], "A B")
        self.assertEqual(fields[1], "line one line two")
        self.assertTrue(out.startswith("#separator:tab"))

    def test_csv_quoting(self):
        cards = [cardgen.Card(front='He said "hi"', back="a, b", tags=["t"])]
        out = cardgen.format_csv(cards)
        rows = list(csv.reader(io.StringIO(out)))
        self.assertEqual(rows[0], ["front", "back", "tags"])
        self.assertEqual(rows[1][0], 'He said "hi"')
        self.assertEqual(rows[1][1], "a, b")

    def test_dedupe(self):
        cards = [
            cardgen.Card(front="ATP", back="one"),
            cardgen.Card(front="atp.", back="two"),
            cardgen.Card(front="DNA", back="three"),
        ]
        out = cardgen.dedupe(cards)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0].back, "one")

    def test_split_basic_and_cloze_files(self):
        cards = [
            cardgen.Card(front="A", back="B"),
            cardgen.Card(front="{{c1::C}}", back="D", cloze=True),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "deck.tsv")
            written = cardgen.write_outputs(cards, out, "tsv")
            self.assertEqual(len(written), 2)
            self.assertTrue(os.path.exists(out))
            self.assertTrue(os.path.exists(os.path.join(tmp, "deck-cloze.tsv")))
            with open(os.path.join(tmp, "deck-cloze.tsv"), encoding="utf-8") as f:
                self.assertIn("{{c1::C}}", f.read())

    def test_tagify(self):
        self.assertEqual(cardgen.tagify("Biology / Cells"), "Biology_Cells")
        self.assertEqual(cardgen.tagify("  spaced  out "), "spaced_out")


class TestModelParsing(unittest.TestCase):
    def test_json_with_fence(self):
        raw = '```json\n[{"front": "A", "back": "B", "tags": "t1,t2"}]\n```'
        cards = cardgen.cards_from_model(raw)
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0].tags, ["t1", "t2"])

    def test_json_with_junk_around(self):
        raw = 'Sure! Here you go: [{"front": "A", "back": "B"}] Hope that helps.'
        cards = cardgen.cards_from_model(raw)
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0].front, "A")

    def test_json_bad_items_dropped(self):
        raw = '[{"front": "A"}, {"front": "B", "back": "C"}, "nope"]'
        cards = cardgen.cards_from_model(raw)
        self.assertEqual(len(cards), 1)

    def test_json_garbage(self):
        self.assertEqual(cardgen.cards_from_model("no json here"), [])
        self.assertEqual(cardgen.cards_from_model(None), [])

    def test_chunk_text(self):
        text = "\n\n".join("Paragraph %d. " % i + "x" * 400 for i in range(10))
        chunks = cardgen.chunk_text(text, limit=1000)
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertLessEqual(len(chunk), 1000)


class TestCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.old = os.getcwd()
        os.chdir(self.tmp.name)
        self.addCleanup(os.chdir, self.old)

    def write(self, name, text):
        with open(name, "w", encoding="utf-8") as f:
            f.write(text)
        return name

    def test_dry_run_writes_nothing(self):
        self.write("notes.md", "**ATP** - the energy currency of the cell\n")
        code = cardgen.main(["notes.md", "--no-llm", "--dry-run"])
        self.assertEqual(code, 0)
        self.assertFalse(os.path.exists("deck.tsv"))

    def test_writes_tsv(self):
        self.write("notes.md", "**ATP** - the energy currency of the cell\n")
        code = cardgen.main(["notes.md", "--no-llm"])
        self.assertEqual(code, 0)
        self.assertTrue(os.path.exists("deck.tsv"))
        with open("deck.tsv", encoding="utf-8") as f:
            body = f.read()
        self.assertIn("ATP", body)
        self.assertIn("#tags column:3", body)

    def test_empty_input_exits_2(self):
        self.write("empty.md", "")
        self.assertEqual(cardgen.main(["empty.md", "--no-llm"]), 2)

    def test_missing_file_exits_2(self):
        self.assertEqual(cardgen.main(["nope.md", "--no-llm"]), 2)

    def test_missing_pdftotext_exits_2(self):
        self.write("scan.pdf", "%PDF-1.4 fake")
        with mock.patch.object(cardgen.shutil, "which", return_value=None):
            self.assertEqual(cardgen.main(["scan.pdf", "--no-llm"]), 2)

    def test_csv_input(self):
        self.write("cards.csv", "question,answer,tags\nWhat is ATP?,Energy,tag1\n")
        code = cardgen.main(["cards.csv", "--no-llm", "--out", "out.tsv"])
        self.assertEqual(code, 0)
        with open("out.tsv", encoding="utf-8") as f:
            self.assertIn("What is ATP?", f.read())

    def test_help_exits_zero(self):
        with self.assertRaises(SystemExit) as cm:
            cardgen.main(["--help"])
        self.assertEqual(cm.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
