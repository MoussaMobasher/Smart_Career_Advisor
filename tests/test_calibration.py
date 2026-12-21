"""Phase P14 calibration tests (invariant harness + boundary table +
honest empirical report). Run from the project root:
python -m unittest discover -s tests -t . -v
"""
import contextlib
import io
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.calibration import (boundary_table, empirical_report,  # noqa: E402
                             invariant_report, main)
from src.database import Database  # noqa: E402
from src.scoring import (INSUFFICIENT, LEVEL_ORDER,  # noqa: E402
                         MIN_ADVANCED_EVIDENCE, level_for)
from src.seed import approve_all, seed  # noqa: E402

from tests.test_assessment import correct_answer_for  # noqa: E402

N_QUESTIONS = 31


class TestInvariants(unittest.TestCase):
    """The properties the project claims must hold on the full grid."""

    def test_no_violations_on_full_grid(self):
        self.assertEqual(invariant_report(), [],
                         "calibration invariants violated")

    def test_regression_advanced_needs_three_items(self):
        # P14 finding: 2/2 on a hard item used to claim 'advanced'
        self.assertEqual(level_for(2, 2, 4), "intermediate")
        self.assertNotEqual(level_for(2, 2, 4), "advanced")
        # ...but the claim stays reachable with the required evidence
        self.assertEqual(level_for(3, 3, 3), "advanced")
        self.assertEqual(level_for(MIN_ADVANCED_EVIDENCE,
                                   MIN_ADVANCED_EVIDENCE, 4), "advanced")

    def test_single_item_and_zero_correct_still_behave(self):
        self.assertEqual(level_for(1, 1, 4), INSUFFICIENT)
        self.assertEqual(level_for(2, 0, 4), "beginner")


class TestBoundaryTable(unittest.TestCase):
    """Minimal evidence per level is computed from the real rule."""

    def test_every_reachable_pattern_really_produces_its_level(self):
        for row in boundary_table():
            if row["min_items"] is None:
                continue
            got = level_for(row["min_items"], row["min_correct"],
                            row["max_difficulty"])
            self.assertEqual(got, row["level"], row)

    def test_minimality_no_smaller_item_count_reaches_the_level(self):
        for row in boundary_table():
            if row["min_items"] is None or row["min_items"] <= 1:
                continue
            for n in range(1, row["min_items"]):
                for correct in range(0, n + 1):
                    got = level_for(n, correct, row["max_difficulty"])
                    self.assertNotEqual(got, row["level"],
                                        f"{row} not minimal (n={n})")

    def test_difficulty_cap_shown_in_table(self):
        # perfect accuracy on difficulty-1 items can never reach advanced
        rows = {r["max_difficulty"]: r for r in boundary_table()
                if r["level"] == "advanced"}
        self.assertIsNone(rows[1]["min_items"])
        self.assertIsNone(rows[2]["min_items"])
        self.assertIsNotNone(rows[3]["min_items"])


class TestEmpiricalReport(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "t.db"
        self.db = Database(self.path)
        seed(self.path)
        approve_all(self.path)

    def _snapshot(self):
        c = sqlite3.connect(self.path)
        try:
            return {
                "sessions": [tuple(r) for r in c.execute(
                    "SELECT * FROM test_sessions ORDER BY id")],
                "proficiency": [tuple(r) for r in c.execute(
                    "SELECT * FROM skill_proficiency ORDER BY id")],
                "questions": [tuple(r) for r in c.execute(
                    "SELECT id, validation_status FROM questions "
                    "ORDER BY id")],
            }
        finally:
            c.close()

    def _one_completed_session(self):
        from src.assessment import AssessmentService
        svc = AssessmentService(db_path=self.path)
        sid = svc.start_session(self.db.add_student(
            "Cal", "cal.test@gmail.com"))["session_id"]
        for _ in range(3):
            q = svc.get_next_question(sid)
            svc.submit_answer(sid, q["question_id"], correct_answer_for(q))
        svc.complete_session(sid)
        return sid

    def test_fresh_db_reports_insufficient_data_and_proposes_nothing(self):
        report = empirical_report(self.path, min_sessions=5)
        self.assertEqual(report["status"], "insufficient_data")
        self.assertEqual(report["completed_sessions"], 0)
        self.assertEqual(report["min_sessions_required"], 5)
        self.assertIn("no thresholds are proposed", report["note"])
        # the CURRENT thresholds are reported as facts, not as proposals
        self.assertEqual(report["thresholds"]["method"], "rule_v1")
        self.assertEqual(report["thresholds"]["min_advanced_evidence"],
                         MIN_ADVANCED_EVIDENCE)

    def test_is_read_only(self):
        before = self._snapshot()
        empirical_report(self.path, min_sessions=0)
        empirical_report(self.path, min_sessions=5)
        self.assertEqual(self._snapshot(), before, "empirical wrote to DB!")

    def test_real_sessions_gate_the_status(self):
        self._one_completed_session()
        # 1 completed session: enough for min_sessions=1, not for 5
        low = empirical_report(self.path, min_sessions=1)
        self.assertEqual(low["status"], "ok")
        self.assertEqual(low["completed_sessions"], 1)
        self.assertGreater(low["scored_rows"], 0)   # complete_session scored
        self.assertIn("developing", low["levels"])  # 3/3 but difficulty 1
        self.assertIn("rule_v2 decision", low["note"])
        high = empirical_report(self.path, min_sessions=5)
        self.assertEqual(high["status"], "insufficient_data")


class TestCLI(unittest.TestCase):

    def test_main_prints_and_returns(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            result = main()
        out = buf.getvalue()
        self.assertIn("INVARIANTS: PASS", out)
        self.assertIn("minimal evidence per level", out)
        self.assertIn("empirical", out)
        self.assertEqual(result["violations"], [])
        self.assertIn(result["empirical"]["status"],
                      ("insufficient_data", "ok"))


if __name__ == "__main__":
    unittest.main()
