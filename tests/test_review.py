"""Phase P1 (question review gate) tests. Run from the project root:
python -m unittest discover -s tests -t . -v
"""
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.database import Database  # noqa: E402
from src.review import format_question, review, verify_question  # noqa: E402
from src.seed import approve_all, seed  # noqa: E402

GOOD_MCQ = {"options": [{"id": "a", "text": "1"}, {"id": "b", "text": "2"}],
            "answer": "a"}
GOOD_CODE_OUTPUT = {"code": "print(1 + 1)", "expected_output": "2",
                    "match": "whitespace"}
GOOD_CODING = {"tests": [{"name": "t1", "stdin": "", "expected": "ok"}],
               "reference_solution": "print('ok')", "timeout_s": 3.0}


class TestVerifyQuestion(unittest.TestCase):

    # ------------------------------------------------------------- mcq
    def test_good_mcq_passes(self):
        self.assertEqual(verify_question("mcq", GOOD_MCQ), [])

    def test_mcq_answer_not_in_options_is_flagged(self):
        issues = verify_question("mcq", {**GOOD_MCQ, "answer": "z"})
        self.assertTrue(any("not one of" in i for i in issues))

    def test_mcq_duplicate_option_ids_flagged(self):
        payload = {"options": [{"id": "a", "text": "1"}, {"id": "a", "text": "2"}],
                   "answer": "a"}
        self.assertTrue(any("duplicate" in i for i in
                            verify_question("mcq", payload)))

    def test_mcq_too_few_options_flagged(self):
        payload = {"options": [{"id": "a", "text": "1"}], "answer": "a"}
        self.assertTrue(any("option" in i for i in
                            verify_question("mcq", payload)))

    # ------------------------------------------------------ code_output
    def test_good_code_output_passes(self):
        self.assertEqual(verify_question("code_output", GOOD_CODE_OUTPUT), [])

    def test_code_output_semantic_check_catches_wrong_key(self):
        """The stored expectation must match what Python ACTUALLY prints."""
        payload = {"code": "print(1 + 1)", "expected_output": "3",
                   "match": "whitespace"}
        issues = verify_question("code_output", payload)
        self.assertTrue(any("answer key is wrong" in i for i in issues))

    def test_code_output_crashing_code_flagged(self):
        payload = {"code": "raise ValueError('boom')",
                   "expected_output": "x", "match": "whitespace"}
        issues = verify_question("code_output", payload)
        self.assertTrue(any("does not run cleanly" in i for i in issues))

    def test_code_output_empty_expected_flagged(self):
        issues = verify_question("code_output",
                                 {**GOOD_CODE_OUTPUT, "expected_output": ""})
        self.assertTrue(any("empty expected_output" in i for i in issues))

    # ----------------------------------------------------------- coding
    def test_good_coding_passes(self):
        self.assertEqual(verify_question("coding", GOOD_CODING), [])

    def test_coding_reference_failing_its_tests_flagged(self):
        payload = {**GOOD_CODING, "reference_solution": "print('nope')"}
        issues = verify_question("coding", payload)
        self.assertTrue(any("fails its own hidden tests" in i for i in issues))

    def test_coding_without_tests_flagged(self):
        issues = verify_question("coding",
                                 {"reference_solution": "print(1)"})
        self.assertTrue(any("no hidden test cases" in i for i in issues))

    def test_malformed_payload_becomes_issue_not_crash(self):
        self.assertTrue(verify_question("mcq", "not a dict"))
        self.assertTrue(verify_question("coding", None))

    def test_seed_bank_is_internally_consistent(self):
        """Every seeded question must pass its own grader (the P1 gate)."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "t.db"
        Database(path)                              # runs migrations
        seed(path)
        import sqlite3
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                "SELECT question_key, question_type, payload FROM questions"
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual(len(rows), 31)
        bad = [(r["question_key"], verify_question(r["question_type"],
                                                   r["payload"]))
               for r in rows]
        self.assertEqual([b for b in bad if b[1]], [])


class TestFormatQuestion(unittest.TestCase):

    def _row(self, **over):
        base = {"question_key": "PY-01-q01", "question_type": "mcq",
                "difficulty": 1, "validation_status": "draft",
                "stem": {"en": "What is 1+1?"},
                "payload": GOOD_MCQ, "source": "seed", "generated_by": "t"}
        base.update(over)
        return base

    def test_mcq_block_marks_the_answer(self):
        text = format_question(self._row())
        self.assertIn("[PY-01-q01] mcq", text)
        self.assertIn("What is 1+1?", text)
        self.assertIn("a) 1 <- ANSWER", text)
        self.assertIn("source: seed", text)

    def test_coding_block_shows_tests_and_reference(self):
        text = format_question(self._row(
            question_type="coding", payload=GOOD_CODING,
            stem={"en": "Write code."}))
        self.assertIn("1 hidden case(s)", text)
        self.assertIn("print('ok')", text)


class TestReviewCommand(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "t.db"
        Database(self.path)                         # runs migrations
        seed(self.path)

    def _run(self, **kwargs):
        buf = io.StringIO()
        with redirect_stdout(buf):
            stats = review(path=self.path, **kwargs)
        return stats, buf.getvalue()

    def test_review_reports_counts_without_writing(self):
        stats, out = self._run(status="draft")
        self.assertEqual(stats, {"total": 31, "with_issues": 0,
                                 "approved": 0})
        self.assertIn("reviewed 31 question(s)", out)
        self.assertIn("ok: self-check passed", out)
        # still draft: review alone never approves
        import sqlite3
        conn = sqlite3.connect(self.path)
        try:
            n = conn.execute(
                "SELECT COUNT(*) FROM questions "
                "WHERE validation_status='draft'").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(n, 31)

    def test_approve_flips_all_drafts(self):
        stats, out = self._run(status="draft", approve=True)
        self.assertEqual(stats["approved"], 31)
        self.assertIn("approved 31 question(s)", out)
        import sqlite3
        conn = sqlite3.connect(self.path)
        try:
            n = conn.execute(
                "SELECT COUNT(*) FROM questions "
                "WHERE validation_status='approved'").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(n, 31)

    def test_review_refuses_to_approve_a_broken_bank(self):
        import sqlite3
        conn = sqlite3.connect(self.path)
        row = conn.execute(
            "SELECT id, payload FROM questions WHERE question_type='mcq'"
        ).fetchone()
        import json
        bad = json.loads(row[1])
        bad["answer"] = "zzz"                    # break the answer key
        conn.execute("UPDATE questions SET payload=? WHERE id=?",
                     (json.dumps(bad), row[0]))
        conn.commit()
        conn.close()

        stats, out = self._run(status="draft", approve=True)
        self.assertEqual(stats["with_issues"], 1)
        self.assertEqual(stats["approved"], 0)
        self.assertIn("REFUSED", out)
        approve_all(self.path)                   # direct path still works


if __name__ == "__main__":
    unittest.main()
