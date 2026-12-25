"""Phase P9 CV-builder tests. Run from the project root:
python -m unittest discover -s tests -t . -v
"""
import sqlite3
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.assessment import AssessmentService  # noqa: E402
from src.cv_builder import (CV_RULE, CVBuilder, build_cv_facts,  # noqa: E402
                            build_summary_prompt, render_cv,
                            render_summary_template)
from src.database import Database  # noqa: E402
from src.scoring import INSUFFICIENT  # noqa: E402
from src.seed import approve_all, seed  # noqa: E402

from tests.test_agent import BrokenLLM, FakeLLM  # noqa: E402
from tests.test_assessment import (N_QUESTIONS, correct_answer_for,  # noqa: E402
                                   wrong_answer_for)

STUDENT = {"name": "Sara Ali", "email": "sara@test.com",
           "major": "Computer Science"}


def _sub(key, level, score):
    return {"sub_skill_key": key, "level_label": level, "score": score,
            "confidence": 0.8, "evidence_coverage": 1.0}


def _profile(subs, overall=None):
    return {"skill": overall, "sub_skills": subs}


def _facts(**overrides):
    base = dict(student=STUDENT,
                profile=_profile([_sub("PY-01", "advanced", 0.95)],
                                 {"level_label": "advanced", "score": 0.9}),
                sub_skill_names={"PY-01": "Variables & assignment"},
                self_reported={"python": 5, "sql": 3},
                evidence={"sessions_completed": 1, "questions_answered": 31,
                          "questions_correct": 29, "max_difficulty": 4},
                target_job=None, target_occupation=None, language="en")
    base.update(overrides)
    return build_cv_facts(**base)


def setUpModule():
    # Trusted reference solutions only: opt in to the local runner explicitly.
    from unittest import mock
    from src.sandbox import run_code
    patcher = mock.patch("src.assessment.student_code_runner", return_value=run_code)
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


# ------------------------------------------------------------------ pure
class TestFacts(unittest.TestCase):

    def test_assessed_skill_not_repeated_as_claim(self):
        facts = _facts()
        self.assertEqual(len(facts["assessed_skills"]), 1)
        declared = [s["name"] for s in facts["declared_skills"]]
        self.assertNotIn("python", declared)          # evidence beats report
        self.assertEqual(declared, ["sql"])

    def test_insufficient_sub_skill_never_claimed(self):
        facts = _facts(profile=_profile(
            [_sub("PY-01", INSUFFICIENT, 1.0),
             _sub("PY-02", "beginner", 0.5)],
            {"level_label": INSUFFICIENT, "score": 1.0}))
        self.assertEqual([s["sub_skill_key"] for s in facts["assessed_skills"]],
                         ["PY-02"])                    # only real levels
        # PY-02 IS measured evidence -> the python claim is superseded
        self.assertNotIn("python",
                         [s["name"] for s in facts["declared_skills"]])

    def test_fully_insufficient_profile_keeps_the_declared_claim(self):
        facts = _facts(profile=_profile(
            [_sub("PY-01", INSUFFICIENT, 1.0)],
            {"level_label": INSUFFICIENT, "score": 1.0}))
        self.assertEqual(facts["assessed_skills"], [])  # nothing measured
        self.assertIn("python", [s["name"] for s in facts["declared_skills"]])

    def test_no_profile_is_honest_not_empty_string(self):
        facts = _facts(profile={"skill": None, "sub_skills": []},
                       self_reported={"sql": 2},
                       evidence={"sessions_completed": 0,
                                 "questions_answered": 0,
                                 "questions_correct": 0,
                                 "max_difficulty": None})
        self.assertIsNone(facts["overall"])
        self.assertEqual(facts["assessed_skills"], [])
        self.assertEqual(len(facts["declared_skills"]), 1)
        self.assertEqual(facts["evidence"]["sessions_completed"], 0)

    def test_basics_and_target_passthrough(self):
        occ = {"onet_soc_code": "15-1252.00", "onet_title": "Software Developers"}
        facts = _facts(target_job="Software Engineer", target_occupation=occ)
        self.assertEqual(facts["basics"], STUDENT)
        self.assertEqual(facts["target_occupation"], occ)
        self.assertEqual(facts["target_job"], "Software Engineer")
        self.assertEqual(facts["scoring_rule"], "rule_v1")

    def test_unknown_target_records_none(self):
        facts = _facts(target_job="Astronaut", target_occupation=None)
        self.assertEqual(facts["target_job"], "Astronaut")   # requested...
        self.assertIsNone(facts["target_occupation"])        # ...not invented

    def test_declared_sorted_for_stable_output(self):
        facts = _facts(profile=_profile([]),
                       self_reported={"sql": 3, "java": 2, "git": 4})
        self.assertEqual([s["name"] for s in facts["declared_skills"]],
                         ["git", "java", "sql"])


class TestRender(unittest.TestCase):

    def test_english_document_sections(self):
        text = render_cv(_facts(), "Sara assessed summary.")
        self.assertIn("Sara Ali", text)
        self.assertIn("sara@test.com | Computer Science", text)
        self.assertIn("ASSESSMENT-BASED SKILLS", text)
        self.assertIn("Variables & assignment (PY-01): advanced (95%)", text)
        self.assertIn("DECLARED SKILLS (SELF-REPORTED)", text)
        self.assertIn("- sql: 3/5", text)
        self.assertIn("ASSESSMENT EVIDENCE", text)
        self.assertIn("1 session(s) completed", text)
        self.assertIn("31 questions answered", text)
        self.assertIn("29 correct", text)
        self.assertIn("hardest attempted difficulty 4", text)
        # no python duplicate as a claim
        self.assertNotIn("- python:", text)

    def test_target_occupation_section_only_when_present(self):
        with_occ = _facts(target_occupation={
            "onet_soc_code": "15-1252.00", "onet_title": "Software Developers"})
        self.assertIn("TARGET OCCUPATION", render_cv(with_occ, "s"))
        self.assertIn("Software Developers (O*NET 15-1252.00)",
                      render_cv(with_occ, "s"))
        self.assertNotIn("TARGET OCCUPATION", render_cv(_facts(), "s"))

    def test_arabic_labels(self):
        text = render_cv(_facts(language="ar"), "ملخص")
        self.assertIn("مهارات مقيسة بالاختبار", text)
        self.assertIn("أدلة التقييم", text)
        self.assertIn("متقدم", text)                   # level translated
        self.assertIn("Variables & assignment", text)  # data value unchanged

    def test_summary_template_is_factual(self):
        self.assertIn("assessed advanced", render_summary_template(_facts()))
        pending = _facts(profile={"skill": None, "sub_skills": []},
                         self_reported={"sql": 2})
        self.assertIn("pending", render_summary_template(pending))
        self.assertNotIn("None", render_summary_template(pending))

    def test_prompt_carries_never_invent_rule(self):
        facts = _facts()
        system, user = build_summary_prompt(facts)
        self.assertIn("never invent", system)
        self.assertIn("FACTS", user)
        self.assertIn("Sara Ali", user)


# ------------------------------------------------------------------- DB
class TestCVBuilderDB(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "t.db"
        self.db = Database(self.path)
        seed(self.path)
        approve_all(self.path)
        self.assess = AssessmentService(db_path=self.path)
        self.builder = CVBuilder(db_path=self.path)
        self.student_id = self.db.add_student("Sara Ali", "sara.test.com")
        # students default to language='ar'; tests ask for 'en' explicitly

    def tearDown(self):
        self.tmp.cleanup()

    @contextmanager
    def _sql(self):
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        try:
            yield c
        finally:
            c.close()

    def _play_full_bank(self, answer_fn=correct_answer_for):
        sid = self.assess.start_session(self.student_id)["session_id"]
        for _ in range(N_QUESTIONS):
            q = self.assess.get_next_question(sid)
            self.assess.submit_answer(sid, q["question_id"], answer_fn(q))
        self.assess.complete_session(sid)
        return sid

    def _snapshot(self):
        with self._sql() as c:
            prof = [tuple(r) for r in c.execute(
                "SELECT id, level_label, score, confidence FROM skill_proficiency"
                " ORDER BY id")]
            qs = [tuple(r) for r in c.execute(
                "SELECT id, is_correct, score FROM session_questions ORDER BY id")]
            return prof, qs

    # ---------------------------------------------------------- basics
    def test_deterministic_cv_is_final_and_factual(self):
        self._play_full_bank()
        self.db.set_student_skills(self.student_id, {"python": 5, "sql": 3})
        cv = self.builder.build(self.student_id, language="en")

        self.assertEqual(cv["generation"], "deterministic")
        self.assertEqual(cv["validation_status"], "final")
        self.assertEqual(cv["provider"], CV_RULE)
        facts = cv["content"]["facts"]
        self.assertEqual(len(facts["assessed_skills"]), 9)   # PY-01..PY-09
        self.assertEqual(facts["evidence"],
                         {"sessions_completed": 1,
                          "questions_answered": N_QUESTIONS,
                          "questions_correct": N_QUESTIONS,
                          "max_difficulty": 4})
        doc = cv["content"]["document"]
        self.assertIn("Sara Ali", doc)
        self.assertIn("sql: 3/5", doc)
        self.assertNotIn("- python:", doc)      # measured, not claimed

    def test_incorrect_answers_reflected_in_evidence_count(self):
        sid = self.assess.start_session(self.student_id)["session_id"]
        for i in range(5):
            q = self.assess.get_next_question(sid)
            fn = correct_answer_for if i % 2 == 0 else wrong_answer_for
            self.assess.submit_answer(sid, q["question_id"], fn(q))
        self.assess.complete_session(sid)
        cv = self.builder.build(self.student_id, language="en")
        ev = cv["content"]["facts"]["evidence"]
        self.assertEqual(ev["questions_answered"], 5)
        self.assertEqual(ev["questions_correct"], 3)

    def test_no_profile_student_gets_honest_pending_cv(self):
        self.db.set_student_skills(self.student_id, {"sql": 3})
        cv = self.builder.build(self.student_id, language="en")
        facts = cv["content"]["facts"]
        self.assertIsNone(facts["overall"])
        self.assertEqual(facts["assessed_skills"], [])
        self.assertIn("pending", cv["content"]["summary"]["text"])
        self.assertIn("sql: 3/5", cv["content"]["document"])
        self.assertIn("0 session(s) completed", cv["content"]["document"])

    def test_default_language_follows_student(self):     # students default ar
        cv = self.builder.build(self.student_id)
        self.assertEqual(cv["language"], "ar")
        self.assertIn("أدلة التقييم", cv["content"]["document"])

    def test_invalid_language_falls_back_to_en(self):
        cv = self.builder.build(self.student_id, language="fr")
        self.assertEqual(cv["language"], "en")

    # ------------------------------------------------------ target job
    @unittest.skipUnless((Path(__file__).resolve().parents[1] /
                          "docs" / "research" /
                          "occupation_mapping.csv").exists(),
                         "occupation_mapping.csv not present")
    def test_known_target_gets_onet_occupation(self):
        cv = self.builder.build(self.student_id, target_job="Software Engineer",
                                language="en")
        occ = cv["content"]["facts"]["target_occupation"]
        self.assertEqual(occ["onet_soc_code"], "15-1252.00")
        self.assertIn("TARGET OCCUPATION", cv["content"]["document"])
        self.assertIn("Software Developers", cv["content"]["document"])

    def test_unknown_target_invents_nothing(self):
        cv = self.builder.build(self.student_id, target_job="Astronaut",
                                language="en")
        self.assertIsNone(cv["content"]["facts"]["target_occupation"])
        self.assertNotIn("TARGET OCCUPATION", cv["content"]["document"])
        self.assertEqual(cv["content"]["facts"]["target_job"], "Astronaut")

    # ---------------------------------------------------------- storage
    def test_documents_listed_newest_first_with_ownership(self):
        other = self.db.add_student("Omar", "omar@test.com")
        self.builder.build(self.student_id, language="en")
        cv2 = self.builder.build(self.student_id, language="en")
        self.builder.build(other, language="en")

        mine = self.builder.list_documents(self.student_id)
        self.assertEqual(len(mine), 2)
        self.assertEqual(mine[0]["cv_id"], cv2["cv_id"])     # newest first
        self.assertIsInstance(mine[0]["content"], dict)

        with self.assertRaises(ValueError):                  # foreign document
            self.builder.get_document(other, cv2["cv_id"])
        with self.assertRaises(ValueError):                  # unknown student
            self.builder.list_documents(999999)
        with self.assertRaises(ValueError):                  # unknown cv
            self.builder.get_document(self.student_id, 424242)

    def test_build_rejects_unknown_student(self):
        with self.assertRaises(ValueError):
            self.builder.build(999999)

    def test_builder_never_mutates_evidence(self):
        self._play_full_bank()
        before = self._snapshot()
        self.builder.build(self.student_id, target_job="Software Engineer",
                           language="en")
        self.builder.list_documents(self.student_id)
        self.assertEqual(self._snapshot(), before, "CV builder wrote evidence!")

    # ------------------------------------------------------------ LLM
    def test_llm_summary_marks_document_draft(self):
        fake = FakeLLM()
        cv = CVBuilder(db_path=self.path, llm=fake).build(
            self.student_id, language="en")
        self.assertEqual(cv["generation"], "llm")
        self.assertEqual(cv["validation_status"], "draft")
        self.assertEqual(cv["provider"], "fake-llm")
        self.assertEqual(cv["content"]["summary"]["text"],
                         "NARRATIVE FROM LLM")
        self.assertIn("NARRATIVE FROM LLM", cv["content"]["document"])
        # facts identical to the template path (structure is deterministic)
        template = CVBuilder(db_path=self.path).build(self.student_id,
                                                      language="en")
        self.assertEqual(cv["content"]["facts"], template["content"]["facts"])
        # prompt was facts-only with the never-invent rule
        system, user = fake.calls[0]
        self.assertIn("never invent", system)
        self.assertIn("Sara Ali", user)

    def test_broken_provider_falls_back_to_template_summary(self):
        cv = CVBuilder(db_path=self.path, llm=BrokenLLM()).build(
            self.student_id, language="en")
        self.assertEqual(cv["generation"], "deterministic")
        self.assertEqual(cv["validation_status"], "final")
        self.assertEqual(cv["content"]["summary"]["source"], "template")
        self.assertIn("api down", cv["content"]["summary"]["llm_error"])


if __name__ == "__main__":
    unittest.main()
