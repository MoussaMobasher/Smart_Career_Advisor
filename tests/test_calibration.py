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
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.calibration import (boundary_table, empirical_report,  # noqa: E402
                             fit_thresholds, invariant_report, main,
                             rollup_oc, sub_skill_oc)
from src.database import Database  # noqa: E402
from src.scoring import (INSUFFICIENT, LEVEL_ORDER,  # noqa: E402
                         MIN_ADVANCED_EVIDENCE, level_for)
from src.seed import approve_all, seed  # noqa: E402

from tests.test_assessment import (correct_answer_for,  # noqa: E402
                                   wrong_answer_for)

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


class TestOperatingCharacteristics(unittest.TestCase):
    """P16: exact combinatorics over the REAL bank mix - theory only."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "t.db"
        self.db = Database(self.path)
        seed(self.path)
        approve_all(self.path)

    def test_difficulty_mix_is_real_and_sums_to_the_bank(self):
        from src.calibration import difficulty_mix
        mix = difficulty_mix(self.path)
        self.assertEqual(sum(mix.values()), N_QUESTIONS)
        self.assertTrue(all(d in (1, 2, 3, 4) for d in mix))
        self.assertGreater(mix[3], 0)      # hard items exist -> cap advanced

    def test_distributions_are_probabilities_both_models(self):
        from src.calibration import rollup_oc
        for model in ("homogeneous", "difficulty_sensitive"):
            rows = rollup_oc(path=self.path, model=model)
            self.assertEqual(len(rows), 14)            # default p grid
            for row in rows:
                probs = row["probs"]
                self.assertEqual(set(probs), set(LEVEL_ORDER))
                self.assertAlmostEqual(sum(probs.values()), 1.0, places=9)
                self.assertTrue(all(v >= -1e-12 for v in probs.values()))

    def test_p_advanced_is_monotone_in_true_p(self):
        from src.calibration import rollup_oc
        rows = rollup_oc(path=self.path, model="homogeneous")
        values = [r["p_advanced"] for r in rows]
        self.assertEqual(values, sorted(values))

    def test_expectation_matches_the_construction(self):
        # E[correct] = sum_d n_d * p_d must hold for the exact convolution
        from src.calibration import (_binom_pmf, _convolve,  # noqa: E402
                                     _item_accuracies, difficulty_mix)
        mix = {d: n for d, n in difficulty_mix(self.path).items() if n}
        p = 0.7
        accs = _item_accuracies(p, mix, model="homogeneous")
        dist = [1.0]
        for d in sorted(mix):
            dist = _convolve(dist, _binom_pmf(mix[d], accs[d]))
        self.assertAlmostEqual(sum(dist), 1.0, places=9)
        expected = sum(mix[d] * accs[d] for d in mix)
        got = sum(k * pk for k, pk in enumerate(dist))
        self.assertAlmostEqual(got, expected, places=9)

    def test_extreme_p_values_are_deterministic(self):
        from src.calibration import rollup_oc
        perfect = rollup_oc(path=self.path, p_grid=[1.0])[0]
        self.assertEqual(perfect["probs"]["advanced"], 1.0)
        zero = rollup_oc(path=self.path, p_grid=[0.0])[0]
        self.assertEqual(zero["probs"]["beginner"], 1.0)

    def test_empty_mix_refuses(self):
        from src.calibration import rollup_oc
        with self.assertRaises(ValueError):
            rollup_oc(mix={}, p_grid=[0.5])

    def test_sub_skill_small_sample_risk_is_exact(self):
        # n=3, true p=0.7 -> advanced only on 3/3: 0.7^3 = 0.343
        from src.calibration import sub_skill_oc
        row = sub_skill_oc(3, p_grid=[0.70], max_difficulty=3)[0]
        self.assertAlmostEqual(row["p_advanced"], 0.7 ** 3, places=9)
        self.assertAlmostEqual(sum(row["probs"].values()), 1.0, places=9)

    def test_sub_skill_cap_still_applies(self):
        from src.calibration import sub_skill_oc
        row = sub_skill_oc(3, p_grid=[1.0], max_difficulty=1)[0]
        self.assertEqual(row["probs"]["developing"], 1.0)
        self.assertEqual(row["p_advanced"], 0.0)


class TestFitThresholds(unittest.TestCase):
    """P16: the fitting pipeline gates honestly and never writes."""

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
            return {"prof": [tuple(r) for r in c.execute(
                "SELECT student_id, level_label, score, method FROM "
                "skill_proficiency ORDER BY id")],
                    "sessions": [tuple(r) for r in c.execute(
                        "SELECT id, status FROM test_sessions ORDER BY id")]}
        finally:
            c.close()

    def _insert_rollup(self, i, score, level):
        """Direct fixture row (unit-test data, never a research claim)."""
        sid = self.db.add_student(f"Fit {i}", f"fit{i}@test.edu")
        c = sqlite3.connect(self.path)
        try:
            c.execute(
                "INSERT INTO skill_proficiency(student_id, skill_id, "
                "sub_skill_id, level_label, score, confidence, "
                "evidence_coverage, method) "
                "VALUES (?,1,NULL,?,?,0.5,1.0,'rule_v1')",
                (sid, level, score))
            c.commit()
        finally:
            c.close()
        return sid

    def test_fresh_db_refuses_and_writes_nothing(self):
        before = self._snapshot()
        report = fit_thresholds(self.path)
        self.assertEqual(report["status"], "insufficient_data")
        self.assertEqual(report["rows"], 0)
        self.assertIn("no boundaries proposed", report["note"])
        self.assertEqual(self._snapshot(), before)

    def test_single_level_refuses_as_uninformative(self):
        for i in range(5):
            self._insert_rollup(i, 0.1 + 0.05 * i, "beginner")
        report = fit_thresholds(self.path)
        self.assertEqual(report["status"], "insufficient_variation")
        self.assertNotIn("boundaries", report)

    def test_overlapping_groups_refuse_a_proposal(self):
        # developing max score (0.9) >= intermediate min (0.6): refuse
        self._insert_rollup(1, 0.9, "developing")
        self._insert_rollup(2, 0.6, "intermediate")
        for i in range(3, 6):
            self._insert_rollup(i, 0.1 * i, "beginner")
        report = fit_thresholds(self.path)
        self.assertEqual(report["status"], "no_proposal_overlap")
        self.assertIn("overlap", report["note"])
        self.assertNotIn("boundaries", report)

    def test_clean_groups_yield_a_gated_proposal(self):
        levels = [("beginner", 0.10), ("beginner", 0.30),
                  ("developing", 0.55), ("intermediate", 0.75),
                  ("advanced", 0.90), ("advanced", 1.00)]
        for i, (level, score) in enumerate(levels):
            self._insert_rollup(i, score, level)
        report = fit_thresholds(self.path)
        self.assertEqual(report["status"], "proposal")
        bounds = report["boundaries"]
        self.assertEqual(len(bounds), 3)          # beg->dev, dev->int, int->adv
        values = list(bounds.values())
        self.assertEqual(values, sorted(values))
        self.assertTrue(all(0.0 < v < 1.0 for v in values))
        self.assertIn("rule_v2", report["note"])
        self.assertIn("never writes", report["note"])
        self.assertIn("power_warning", report)     # 6 rows < 50

    def test_end_to_end_from_real_sessions(self):
        """Genuine sessions through the engine -> rollup rows -> proposal."""
        from src.assessment import AssessmentService
        svc = AssessmentService(db_path=self.path)
        # answer the first 18 items (8x d1 + 8x d2 + 2x d3 -> hardest
        # attempted is d3, so the rollup cap allows 'advanced'; 18 items
        # also clear the coverage floor) with k of them correct, one
        # student per pattern: scores 0, .278, .5, .722, .889, 1.0
        for i, k in enumerate((0, 5, 9, 13, 16, 18)):
            sid = self.db.add_student(f"E2E {i}", f"e2e{i}@test.edu")
            session = svc.start_session(sid, mode="fixed")["session_id"]
            position = 0
            while True:
                q = svc.get_next_question(session)
                if q is None or position >= 18:
                    break
                answer = (correct_answer_for(q) if position < k
                          else wrong_answer_for(q))
                svc.submit_answer(session, q["question_id"], answer)
                position += 1
            svc.complete_session(session)
        report = fit_thresholds(self.path)
        self.assertEqual(report["status"], "proposal")
        self.assertEqual(report["rows"], 6)
        # observed levels must be the ones the rule awards (sanity)
        self.assertEqual(set(report["levels"]),
                         {"beginner", "developing", "intermediate",
                          "advanced"})


class TestCLI(unittest.TestCase):

    def test_main_prints_and_returns(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            result = main()
        out = buf.getvalue()
        self.assertIn("INVARIANTS: PASS", out)
        self.assertIn("minimal evidence per level", out)
        self.assertIn("empirical", out)
        self.assertIn("operating characteristics", out)
        self.assertIn("threshold fit", out)
        self.assertEqual(result["violations"], [])
        self.assertIn(result["empirical"]["status"],
                      ("insufficient_data", "ok"))
        self.assertIn(result["fit"]["status"],
                      ("insufficient_data", "insufficient_variation",
                       "no_proposal_overlap", "proposal"))

    def test_main_reports_oc_rows_for_a_filled_bank(self):
        mix = {1: 2, 2: 2, 3: 2, 4: 2}
        with mock.patch("src.calibration.difficulty_mix", return_value=mix), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(len(main()["oc"]), 4)  # p grid .50/.70/.85/.95

    def test_main_survives_an_empty_bank(self):
        buf = io.StringIO()
        with mock.patch("src.calibration.difficulty_mix",
                        return_value={1: 0, 2: 0, 3: 0, 4: 0}), \
                contextlib.redirect_stdout(buf):
            self.assertEqual(main()["oc"], [])
        self.assertIn("skipped", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
