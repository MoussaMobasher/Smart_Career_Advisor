"""Phase P11 UI-facade tests (the thin service layer the Streamlit page calls).
Run from the project root:
python -m unittest discover -s tests -t . -v
"""
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.assessment import AssessmentService  # noqa: E402
from src.career import CareerIntelligence  # noqa: E402
from src.database import Database  # noqa: E402
from src.scoring import INSUFFICIENT  # noqa: E402
from src.seed import approve_all, seed  # noqa: E402
from src.services import CareerService, ServiceError  # noqa: E402

from tests.test_assessment import (N_QUESTIONS, correct_answer_for,  # noqa: E402
                                   wrong_answer_for)
from tests.test_career import fake_bundle  # noqa: E402


def setUpModule():
    # Trusted reference solutions only: opt in to the local runner explicitly.
    from unittest import mock
    from src.sandbox import run_code
    patcher = mock.patch("src.assessment.student_code_runner", return_value=run_code)
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


class FacadeBase(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "t.db"
        self.db = Database(self.path)
        seed(self.path)
        approve_all(self.path)
        self.svc = CareerService(db_path=self.path, bundle=fake_bundle())
        self.assess = AssessmentService(db_path=self.path)
        self.student_id = self.db.add_student("Sara", "sara.test@gmail.com")

    def _conn(self):
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        return c

    def _play(self, answer_fn=correct_answer_for, n=N_QUESTIONS):
        session_id = self.svc.start_test(self.student_id)["session_id"]
        for _ in range(n):
            q = self.svc.next_question(self.student_id, session_id)
            if q is None:
                break
            self.svc.answer_question(self.student_id, session_id, q["question_id"],
                                     answer_fn(q))
        return session_id


class TestTestingFacade(FacadeBase):

    def test_full_flow_through_service(self):
        session_id = self.svc.start_test(self.student_id)
        self.assertFalse(session_id["resumed"])
        self.assertEqual(session_id["pool_size"], N_QUESTIONS)

        q = self.svc.next_question(self.student_id, session_id["session_id"])
        self.assertEqual(q["position"], 1)
        self.assertIn("options", q["payload"])       # sanitized public view

        res = self.svc.answer_question(self.student_id, session_id["session_id"],
                                       q["question_id"],
                                       correct_answer_for(q))
        self.assertTrue(res["is_correct"])

        done = self.svc.finish_test(self.student_id, session_id["session_id"])
        self.assertEqual(done["status"], "completed")
        self.assertEqual(done["answered"], 1)

        report = self.svc.test_report(self.student_id, session_id["session_id"])
        self.assertEqual(report["status"], "completed")
        sessions = self.svc.list_tests(self.student_id)
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0]["status"], "completed")

    def test_wrong_answer_counts_and_profile_updates(self):
        session_id = self.svc.start_test(self.student_id)["session_id"]
        for i in range(6):
            q = self.svc.next_question(self.student_id, session_id)
            fn = correct_answer_for if i % 2 == 0 else wrong_answer_for
            self.svc.answer_question(self.student_id, session_id, q["question_id"], fn(q))
        report = self.svc.finish_test(self.student_id, session_id)
        self.assertEqual(report["answered"], 6)
        self.assertEqual(report["correct"], 3)
        prof = self.svc.skill_profile(self.student_id)
        self.assertTrue(prof["profile"]["sub_skills"])   # recomputed

    def test_value_errors_become_service_errors(self):
        with self.assertRaises(ServiceError):            # unknown student
            self.svc.start_test(999999)
        session_id = self.svc.start_test(self.student_id)["session_id"]
        with self.assertRaises(ServiceError):            # answer before ask
            self.svc.answer_question(self.student_id, session_id, 424242, "x")
        with self.assertRaises(ServiceError):            # unknown session
            self.svc.next_question(self.student_id, 999999)

    def test_resume_returns_same_session(self):
        first = self.svc.start_test(self.student_id)["session_id"]
        q = self.svc.next_question(self.student_id, first)
        self.svc.answer_question(self.student_id, first, q["question_id"], correct_answer_for(q))
        again = self.svc.start_test(self.student_id)
        self.assertTrue(again["resumed"])
        self.assertEqual(again["session_id"], first)

    def test_list_tests_requires_student(self):
        with self.assertRaises(ServiceError):
            self.svc.list_tests(999999)


class TestSkillProfileFacade(FacadeBase):

    def test_no_evidence_is_honest(self):
        prof = self.svc.skill_profile(self.student_id)
        self.assertIsNone(prof["profile"]["skill"])
        # no evidence -> the engine honestly returns an EMPTY sub-skill list
        # (not nine 'insufficient' rows): the UI shows tr('no_evidence')
        self.assertEqual(prof["profile"]["sub_skills"], [])
        ev = prof["evidence"]
        self.assertEqual(ev["sessions_completed"], 0)
        self.assertEqual(ev["questions_answered"], 0)
        self.assertIsNone(ev["max_difficulty"])
        # names are present so the UI never shows raw keys only
        self.assertIn("PY-01", prof["sub_skill_names"])

    def test_evidence_counters_match_db_after_session(self):
        session_id = self._play(n=8)
        self.svc.finish_test(self.student_id, session_id)
        prof = self.svc.skill_profile(self.student_id)
        ev = prof["evidence"]
        self.assertEqual(ev["sessions_completed"], 1)
        self.assertEqual(ev["questions_answered"], 8)
        self.assertEqual(ev["max_difficulty"], 1)      # fixed mode: easiest first
        levels = {s["sub_skill_key"]: s["level_label"]
                  for s in prof["profile"]["sub_skills"]}
        self.assertTrue(any(v != INSUFFICIENT for v in levels.values()))

    def test_profile_is_read_only(self):
        self._play(n=4)
        c = self._conn()
        before = [tuple(r) for r in c.execute(
            "SELECT id, level_label, score FROM skill_proficiency ORDER BY id")]
        c.close()
        self.svc.skill_profile(self.student_id)
        self.svc.skill_profile(self.student_id)
        c = self._conn()
        after = [tuple(r) for r in c.execute(
            "SELECT id, level_label, score FROM skill_proficiency ORDER BY id")]
        c.close()
        self.assertEqual(before, after, "skill_profile wrote evidence!")

    def test_profile_requires_student(self):
        with self.assertRaises(ServiceError):
            self.svc.skill_profile(999999)


class TestCVFacade(FacadeBase):

    def test_build_list_get_roundtrip(self):
        cv = self.svc.build_cv(self.student_id, language="en")
        self.assertEqual(cv["validation_status"], "final")
        docs = self.svc.list_cvs(self.student_id)
        self.assertEqual(len(docs), 1)
        got = self.svc.get_cv(self.student_id, cv["cv_id"])
        self.assertEqual(got["content"]["document"],
                         cv["content"]["document"])
        with self.assertRaises(ServiceError):          # foreign document
            other = self.db.add_student("Omar", "omar.test@gmail.com")
            self.svc.get_cv(other, cv["cv_id"])

    def test_build_requires_student(self):
        with self.assertRaises(ServiceError):
            self.svc.build_cv(999999, language="en")
        with self.assertRaises(ServiceError):
            self.svc.list_cvs(999999)

    def test_unknown_target_job_is_not_invented(self):
        cv = self.svc.build_cv(self.student_id, target_job="Astronaut",
                               language="en")
        self.assertIsNone(cv["content"]["facts"]["target_occupation"])
        self.assertNotIn("TARGET OCCUPATION", cv["content"]["document"])


class TestMappingDisplayNames(unittest.TestCase):
    """The occupation-brief selectbox needs readable titles (our_title)."""

    def test_mapping_values_carry_our_title(self):
        mapping = CareerIntelligence().mapping
        self.assertTrue(mapping)
        for key, row in mapping.items():
            self.assertTrue(row.get("our_title"), f"{key} has no our_title")
            self.assertTrue(row.get("onet_soc_code"))


if __name__ == "__main__":
    unittest.main()
