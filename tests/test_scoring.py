"""Phase P6 proficiency-scoring tests. Run from the project root:
python -m unittest discover -s tests -t . -v
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.assessment import AssessmentService  # noqa: E402
from src.database import Database  # noqa: E402
from src.scoring import (BAND_ADVANCED, BAND_DEVELOPING, BAND_INTERMEDIATE,  # noqa: E402
                         INSUFFICIENT, RULE_VERSION, ProficiencyEngine,
                         band, compute_from_rows, confidence_for, level_for)
from src.seed import approve_all, seed  # noqa: E402

from tests.test_assessment import (EXPECTED_PER_SUB_SKILL, N_QUESTIONS,  # noqa: E402
                                   correct_answer_for, wrong_answer_for)


def _item(sub_id, correct, difficulty=1, key="X"):
    return {"sub_skill_id": sub_id, "sub_skill_key": key,
            "is_correct": 1 if correct else 0, "asked_difficulty": difficulty}


def setUpModule():
    # Trusted reference solutions only: opt in to the local runner explicitly.
    from unittest import mock
    from src.sandbox import run_code
    patcher = mock.patch("src.assessment.student_code_runner", return_value=run_code)
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


class TestRuleV1Pure(unittest.TestCase):
    """The rule must be pure and its boundaries explicit."""

    def test_band_boundaries(self):
        self.assertEqual(band(BAND_ADVANCED), "advanced")
        self.assertEqual(band(BAND_ADVANCED - 0.001), "intermediate")
        self.assertEqual(band(BAND_INTERMEDIATE), "intermediate")
        self.assertEqual(band(BAND_INTERMEDIATE - 0.001), "developing")
        self.assertEqual(band(BAND_DEVELOPING), "developing")
        self.assertEqual(band(BAND_DEVELOPING - 0.001), "beginner")

    def test_single_item_is_always_insufficient(self):
        self.assertEqual(level_for(1, 1, 4), INSUFFICIENT)
        self.assertEqual(level_for(1, 0, 1), INSUFFICIENT)

    def test_difficulty_caps_the_claim(self):
        # perfect score but only easy items -> cannot claim advanced
        self.assertEqual(level_for(6, 6, 1), "developing")
        self.assertEqual(level_for(6, 6, 2), "intermediate")
        self.assertEqual(level_for(6, 6, 3), "advanced")
        self.assertEqual(level_for(6, 6, 4), "advanced")

    def test_band_respects_cap_ordering(self):
        # mediocre score on hard items stays intermediate (cap is not a boost)
        self.assertEqual(level_for(6, 5, 4), "intermediate")   # acc 0.833
        self.assertEqual(level_for(6, 6, 4), "advanced")       # acc 1.0

    def test_advanced_needs_three_items(self):
        # P14 calibration: a top-level claim from two answers is over-claiming
        self.assertEqual(level_for(2, 2, 4), "intermediate")
        self.assertEqual(level_for(3, 3, 3), "advanced")

    def test_confidence_prefers_clear_signals_and_more_items(self):
        clear_many = confidence_for(9, 9, 1.0)
        ambiguous_few = confidence_for(3, 2, 1.0)
        self.assertGreater(clear_many, ambiguous_few)
        self.assertGreaterEqual(clear_many, 0.0)
        self.assertLessEqual(clear_many, 1.0)
        self.assertEqual(confidence_for(0, 0, 0.0), 0.0)

    def test_rollup_needs_coverage_floor(self):
        # 2 of 9 sub-skills, perfect accuracy -> still insufficient coverage
        rows = [_item(s, True, 3, f"S{s}") for s in (1, 2) for _ in range(3)]
        profile = compute_from_rows(rows, 9)
        self.assertEqual(profile["skill"]["level"], INSUFFICIENT)

    def test_rollup_with_broad_evidence(self):
        rows = [_item(s, True, 3, f"S{s}") for s in range(1, 6) for _ in range(3)]
        profile = compute_from_rows(rows, 9)
        self.assertEqual(profile["skill"]["level"], "advanced")
        self.assertEqual(len(profile["sub_skills"]), 5)
        self.assertTrue(all(p["level"] == "advanced" for p in profile["sub_skills"]))

    def test_thin_sub_skill_stays_insufficient_in_mixed_profile(self):
        rows = ([_item(s, True, 3, f"S{s}") for s in range(1, 6) for _ in range(3)]
                + [_item(99, True, 3, "S99")])     # only 1 item for S99
        profile = compute_from_rows(rows, 9)
        thin = next(p for p in profile["sub_skills"] if p["sub_skill_id"] == 99)
        self.assertEqual(thin["level"], INSUFFICIENT)


class TestProfileIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "t.db"
        self.db = Database(self.path)
        seed(self.path)
        approve_all(self.path)
        self.svc = AssessmentService(db_path=self.path)
        self.engine = ProficiencyEngine(db_path=self.path)
        self.student_id = self.db.add_student("Sara", "sara.test@gmail.com")

    def tearDown(self):
        self.tmp.cleanup()

    def _play(self, n, answer_fn, sid=None):
        """Answer n questions in the (oldest in_progress or new) session."""
        if sid is None:
            sid = self.svc.start_session(self.student_id)["session_id"]
        for _ in range(n):
            q = self.svc.get_next_question(sid)
            self.svc.submit_answer(sid, q["question_id"], answer_fn(q))
        return sid

    def test_no_evidence_means_no_profile(self):
        profile = self.engine.get_profile(self.student_id, "SK-PYTHON")
        self.assertIsNone(profile["skill"])
        self.assertEqual(profile["sub_skills"], [])

    def test_complete_session_writes_profile_automatically(self):
        # first 3 easiest questions all belong to PY-01 (fixed order)
        sid = self._play(3, correct_answer_for)
        self.svc.complete_session(sid)

        profile = self.engine.get_profile(self.student_id, "SK-PYTHON")
        subs = {p["sub_skill_key"]: p for p in profile["sub_skills"]}
        self.assertIn("PY-01", subs)
        py01 = subs["PY-01"]
        self.assertEqual(py01["level_label"], "developing")   # 3/3 but max diff 1
        self.assertEqual(py01["score"], 1.0)
        self.assertEqual(py01["method"], RULE_VERSION)
        self.assertEqual(py01["evidence_coverage"], 1.0)
        # rollup: only 1 of 9 sub-skills evidenced -> insufficient coverage
        self.assertEqual(profile["skill"]["level_label"], INSUFFICIENT)

    def test_weak_performance_lands_at_beginner(self):
        sid = self._play(3, wrong_answer_for)
        self.svc.complete_session(sid)
        profile = self.engine.get_profile(self.student_id, "SK-PYTHON")
        py01 = next(p for p in profile["sub_skills"]
                    if p["sub_skill_key"] == "PY-01")
        self.assertEqual(py01["level_label"], "beginner")
        self.assertEqual(py01["score"], 0.0)

    def test_single_answered_item_is_insufficient(self):
        sid = self._play(1, correct_answer_for)
        self.svc.complete_session(sid)
        profile = self.engine.get_profile(self.student_id, "SK-PYTHON")
        py01 = next(p for p in profile["sub_skills"]
                    if p["sub_skill_key"] == "PY-01")
        self.assertEqual(py01["level_label"], INSUFFICIENT)
        self.assertEqual(profile["skill"]["level_label"], INSUFFICIENT)

    def test_evidence_accumulates_across_sessions(self):
        # session 1: 3/3 correct -> score 1.0
        sid1 = self._play(3, correct_answer_for)
        self.svc.complete_session(sid1)
        before = self.engine.get_profile(self.student_id, "SK-PYTHON")
        py01_before = next(p for p in before["sub_skills"]
                           if p["sub_skill_key"] == "PY-01")
        self.assertEqual(py01_before["score"], 1.0)   # 3/3 in this session

        # session 2: re-ask the same easiest items, but get only 1 right
        sid2 = self.svc.start_session(self.student_id)["session_id"]
        asked = 0
        while asked < 3:
            q = self.svc.get_next_question(sid2)
            ans = correct_answer_for(q) if asked == 0 else wrong_answer_for(q)
            self.svc.submit_answer(sid2, q["question_id"], ans)
            asked += 1
        self.svc.complete_session(sid2)

        after = self.engine.get_profile(self.student_id, "SK-PYTHON")
        py01_after = next(p for p in after["sub_skills"]
                          if p["sub_skill_key"] == "PY-01")
        # the same items again: only the first answer to each one counts
        self.assertEqual(py01_after["score"], 1.0)
        self.assertEqual(py01_after["level_label"], py01_before["level_label"])

    def test_rescore_standalone_matches_completed_session(self):
        sid = self._play(3, correct_answer_for)
        self.svc.complete_session(sid)
        a = self.engine.get_profile(self.student_id, "SK-PYTHON")
        self.engine.rescore(self.student_id, "SK-PYTHON")   # explicit recompute
        b = self.engine.get_profile(self.student_id, "SK-PYTHON")
        self.assertEqual(a["skill"]["score"], b["skill"]["score"])
        self.assertEqual([p["level_label"] for p in a["sub_skills"]],
                         [p["level_label"] for p in b["sub_skills"]])

    def test_unknown_skill_raises(self):
        with self.assertRaises(ValueError):
            self.engine.get_profile(self.student_id, "SK-NOPE")

    def test_report_and_profile_cover_all_sub_skills_eventually(self):
        """Sanity: playing the whole fixed bank then completing yields a
        profile entry for every sub-skill (31 items -> 9 sub-skills)."""
        sid = self.svc.start_session(self.student_id)["session_id"]
        for _ in range(N_QUESTIONS):
            q = self.svc.get_next_question(sid)
            self.svc.submit_answer(sid, q["question_id"], correct_answer_for(q))
        self.svc.complete_session(sid)
        profile = self.engine.get_profile(self.student_id, "SK-PYTHON")
        self.assertEqual(len(profile["sub_skills"]), len(EXPECTED_PER_SUB_SKILL))
        self.assertEqual(profile["skill"]["evidence_coverage"], 1.0)
        self.assertNotEqual(profile["skill"]["level_label"], INSUFFICIENT)


if __name__ == "__main__":
    unittest.main()
