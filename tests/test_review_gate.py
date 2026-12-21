"""Phase P13 tests: the structured review gate behind the admin UI
(src/review.collect / approve_checked + CareerService facade).
Run from the project root:
python -m unittest discover -s tests -t . -v
"""
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.database import Database  # noqa: E402
from src.review import approve_checked, collect, review  # noqa: E402
from src.seed import approve_all, seed  # noqa: E402
from src.services import CareerService, ServiceError  # noqa: E402

from tests.test_assessment import N_QUESTIONS  # noqa: E402
from tests.test_career import fake_bundle  # noqa: E402


class ReviewGateBase(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "t.db"
        self.db = Database(self.path)
        seed(self.path)

    def _statuses(self):
        c = sqlite3.connect(self.path)
        try:
            return dict(c.execute(
                "SELECT validation_status, COUNT(*) FROM questions "
                "GROUP BY 1").fetchall())
        finally:
            c.close()

    def _snapshot(self):
        c = sqlite3.connect(self.path)
        try:
            return [tuple(r) for r in c.execute(
                "SELECT id, validation_status, payload FROM questions "
                "ORDER BY id")]
        finally:
            c.close()

    def _corrupt_first_draft(self):
        """Break one answer key so the self-check must refuse."""
        c = sqlite3.connect(self.path)
        row = c.execute(
            "SELECT id, payload FROM questions "
            "WHERE question_type='mcq' AND validation_status='draft' "
            "LIMIT 1").fetchone()
        import json
        payload = json.loads(row[1])
        payload["answer"] = "no-such-option-id"
        c.execute("UPDATE questions SET payload=? WHERE id=?",
                  (json.dumps(payload), row[0]))
        c.commit()
        c.close()


class TestCollect(ReviewGateBase):

    def test_collect_returns_every_draft_with_zero_issues(self):
        result = collect(self.path)
        self.assertEqual(result["total"], N_QUESTIONS)
        self.assertEqual(result["with_issues"], 0)
        self.assertEqual(result["by_status"], {"draft": N_QUESTIONS})
        self.assertEqual(result["approved"], 0)
        for item in result["items"]:
            self.assertTrue(item["ok"], item["issues"])
            self.assertEqual(item["validation_status"], "draft")
            self.assertIn(item["question_key"], item["printable"])
            self.assertTrue(item["stem"])          # readable for the reviewer

    def test_printable_includes_the_answer_key_for_humans(self):
        result = collect(self.path)
        mcq = next(i for i in result["items"]
                   if i["question_type"] == "mcq")
        self.assertIn("ANSWER", mcq["printable"])

    def test_collect_is_read_only(self):
        before = self._snapshot()
        collect(self.path)
        collect(self.path, status="draft")
        collect(self.path, key="PY-01")
        self.assertEqual(self._snapshot(), before, "collect wrote to DB!")

    def test_status_and_key_filters(self):
        self.assertEqual(collect(self.path, status="approved")["total"], 0)
        only_py01 = collect(self.path, key="PY-01")
        self.assertTrue(only_py01["total"] > 0)
        for item in only_py01["items"]:
            self.assertIn("PY-01", item["question_key"])

    def test_cli_review_still_works_and_agrees_with_collect(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            summary = review(path=self.path, status="all")
        self.assertEqual(summary["total"], collect(self.path)["total"])
        self.assertIn("reviewed", buf.getvalue())


class TestApproveChecked(ReviewGateBase):

    def test_approves_clean_drafts(self):
        outcome = approve_checked(self.path)
        self.assertEqual(outcome["approved"], N_QUESTIONS)
        self.assertEqual(outcome["with_issues"], 0)
        self.assertEqual(self._statuses(), {"approved": N_QUESTIONS})

    def test_second_call_is_a_noop(self):
        approve_checked(self.path)
        again = approve_checked(self.path)
        self.assertEqual(again["checked"], 0)
        self.assertEqual(again["approved"], 0)

    def test_refuses_on_bad_item_and_changes_nothing(self):
        self._corrupt_first_draft()
        before = self._snapshot()
        with self.assertRaises(ValueError) as ctx:
            approve_checked(self.path)
        self.assertIn("REFUSED", str(ctx.exception))
        self.assertEqual(self._snapshot(), before,
                         "refusal must not write anything")
        self.assertEqual(self._statuses(), {"draft": N_QUESTIONS})

    def test_never_approves_without_being_called(self):
        collect(self.path)                      # reading must not flip
        self.assertEqual(self._statuses(), {"draft": N_QUESTIONS})


class TestFacadeGate(ReviewGateBase):

    def setUp(self):
        super().setUp()
        self.svc = CareerService(db_path=self.path, bundle=fake_bundle())

    def test_review_bank_and_approve_bank_roundtrip(self):
        result = self.svc.review_bank(status="all")
        self.assertEqual(result["total"], N_QUESTIONS)
        self.assertEqual(result["with_issues"], 0)
        outcome = self.svc.approve_bank()
        self.assertEqual(outcome["approved"], N_QUESTIONS)
        self.assertEqual(self.svc.review_bank(status="draft")["total"], 0)

    def test_refusal_becomes_service_error(self):
        self._corrupt_first_draft()
        with self.assertRaises(ServiceError) as ctx:
            self.svc.approve_bank()
        self.assertIn("REFUSED", str(ctx.exception))
        self.assertEqual(self._statuses(), {"draft": N_QUESTIONS})


if __name__ == "__main__":
    unittest.main()
