"""Phase P7 AI-agent tests. Run from the project root:
python -m unittest discover -s tests -t . -v
"""
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.agent import (AGENT_RULE, SYSTEM_PROMPT, AdvisorAgent,  # noqa: E402
                       build_plan_facts, build_plan_prompt,
                       build_summary_facts, build_summary_prompt,
                       render_plan, render_summary, tier_for)
from src.assessment import AssessmentService  # noqa: E402
from src.database import Database  # noqa: E402
from src.scoring import INSUFFICIENT, RULE_VERSION  # noqa: E402
from src.seed import approve_all, seed  # noqa: E402

from tests.test_assessment import (N_QUESTIONS, correct_answer_for,  # noqa: E402
                                   wrong_answer_for)

ALL_SUB_KEYS = [f"PY-0{i}" for i in range(1, 10)]


def _sub(key, level, score, coverage=1.0, confidence=0.8):
    return {"sub_skill_key": key, "level_label": level, "score": score,
            "confidence": confidence, "evidence_coverage": coverage}


def _profile(subs, overall=None):
    return {"skill": overall, "sub_skills": subs}


def _overall(level="intermediate", score=0.75, confidence=0.6, coverage=0.5):
    return {"level_label": level, "score": score, "confidence": confidence,
            "evidence_coverage": coverage}


def setUpModule():
    # Trusted reference solutions only: opt in to the local runner explicitly.
    from unittest import mock
    from src.sandbox import run_code
    patcher = mock.patch("src.assessment.student_code_runner", return_value=run_code)
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


class TestPlanFacts(unittest.TestCase):
    """Pure deterministic plan rule — no DB."""

    def test_tier_mapping(self):
        self.assertEqual(tier_for("beginner"), "practice")
        self.assertEqual(tier_for("developing"), "practice")
        self.assertEqual(tier_for(INSUFFICIENT), "practice")
        self.assertEqual(tier_for("intermediate"), "advance")
        self.assertEqual(tier_for("advanced"), "maintain")

    def test_priorities_cover_every_sub_skill_gaps_first(self):
        profile = _profile([_sub("PY-01", "developing", 0.67),
                            _sub("PY-03", "advanced", 1.0)])
        facts = build_plan_facts(profile, ALL_SUB_KEYS, {}, "SK-PYTHON")
        keys = [p["sub_skill_key"] for p in facts["priorities"]]
        self.assertEqual(len(keys), 9)                       # nothing invented/dropped
        # gaps = all keys minus evidenced {PY-01, PY-03}, sorted, come first
        self.assertEqual(keys[:7],
                         [k for k in ALL_SUB_KEYS
                          if k not in ("PY-01", "PY-03")])
        self.assertTrue(all(p["tier"] == "assess"
                            for p in facts["priorities"][:7]))
        self.assertEqual(facts["priorities"][-2]["sub_skill_key"], "PY-01")
        self.assertEqual(facts["priorities"][-1]["sub_skill_key"], "PY-03")

    def test_weakest_score_ordered_within_tier(self):
        profile = _profile([_sub("PY-02", "beginner", 0.33),
                            _sub("PY-01", "beginner", 0.66),
                            _sub("PY-03", "advanced", 1.0)])
        facts = build_plan_facts(profile, ["PY-01", "PY-02", "PY-03"], {},
                                 "SK-PYTHON")
        practiced = [p for p in facts["priorities"] if p["tier"] == "practice"]
        self.assertEqual([p["sub_skill_key"] for p in practiced],
                         ["PY-02", "PY-01"])                  # lower score first

    def test_next_mode_fixed_while_gaps_exist(self):
        profile = _profile([_sub("PY-01", "advanced", 1.0)],
                           _overall("advanced", 0.9, 0.9, 0.11))
        facts = build_plan_facts(profile, ALL_SUB_KEYS, {}, "SK-PYTHON")
        self.assertEqual(facts["next_session_mode"], "fixed")

    def test_next_mode_adaptive_when_fully_covered(self):
        profile = _profile([_sub(k, "advanced", 1.0) for k in ALL_SUB_KEYS],
                           _overall("advanced", 1.0, 1.0, 1.0))
        facts = build_plan_facts(profile, ALL_SUB_KEYS, {}, "SK-PYTHON")
        self.assertEqual(facts["next_session_mode"], "adaptive")
        self.assertTrue(all(p["tier"] == "maintain"
                            for p in facts["priorities"]))

    def test_next_mode_fixed_when_overall_insufficient(self):
        profile = _profile([_sub(k, INSUFFICIENT, 1.0) for k in ALL_SUB_KEYS],
                           _overall(INSUFFICIENT, 1.0, 0.4, 1.0))
        facts = build_plan_facts(profile, ALL_SUB_KEYS, {}, "SK-PYTHON")
        self.assertEqual(facts["next_session_mode"], "fixed")

    def test_no_evidence_profile_yields_all_assess_tiers(self):
        facts = build_plan_facts(_profile([]), ALL_SUB_KEYS, {}, "SK-PYTHON")
        self.assertIsNone(facts["overall"])
        self.assertEqual(len(facts["priorities"]), 9)
        self.assertTrue(all(p["tier"] == "assess"
                            for p in facts["priorities"]))
        self.assertEqual(facts["next_session_mode"], "fixed")

    def test_wrong_question_keys_flow_into_facts(self):
        profile = _profile([_sub("PY-01", "beginner", 0.0)])
        facts = build_plan_facts(profile, ["PY-01"],
                                 {"PY-01": ["PY-01-q01", "PY-01-q02"]},
                                 "SK-PYTHON")
        self.assertEqual(facts["priorities"][0]["wrong_question_keys"],
                         ["PY-01-q01", "PY-01-q02"])


class TestSummaryAndPrompts(unittest.TestCase):

    def test_summary_facts_partition_sub_skills(self):
        subs = [_sub("PY-01", "advanced", 1.0), _sub("PY-02", "advanced", 0.9),
                _sub("PY-03", "intermediate", 0.7),
                _sub("PY-04", "beginner", 0.2)]
        facts = build_summary_facts(_profile(subs, _overall()), 3, ALL_SUB_KEYS,
                                    "SK-PYTHON")
        self.assertEqual(facts["coverage"], {"evidenced": 4, "total": 9})
        self.assertEqual(facts["gaps"], ALL_SUB_KEYS[4:])
        # strongest = advanced + intermediate, score desc
        self.assertEqual(facts["strongest"], ["PY-01", "PY-02", "PY-03"])
        self.assertEqual(facts["weakest"], ["PY-04"])

    def test_prompts_carry_facts_and_the_no_invention_rule(self):
        facts = build_summary_facts(
            _profile([_sub("PY-01", "developing", 0.5)],
                     _overall("developing", 0.5, 0.4, 0.11)), 1,
            ALL_SUB_KEYS, "SK-PYTHON")
        system, user = build_summary_prompt(facts)
        self.assertIn("never invent", system)
        self.assertIn("FACTS", user)
        self.assertIn("developing", user)          # level value present
        self.assertIn("PY-01", user)               # sub-skill key present
        self.assertIn(json.dumps(facts, ensure_ascii=False, indent=2,
                                 default=str), user)

    def test_plan_render_is_factual(self):
        facts = build_plan_facts(
            _profile([_sub("PY-01", "beginner", 0.33)]), ALL_SUB_KEYS,
            {"PY-01": ["PY-01-q01"]}, "SK-PYTHON")
        text = render_plan(facts)
        self.assertIn("No evidence yet", text)
        self.assertIn("PY-01-q01", text)          # evidence-backed
        self.assertIn("fixed", text)


class FakeLLM:
    name = "fake-llm"

    def __init__(self):
        self.calls = []

    def complete(self, system, user):
        self.calls.append((system, user))
        return "NARRATIVE FROM LLM"


class BrokenLLM:
    name = "broken-llm"

    def complete(self, system, user):
        raise RuntimeError("api down")


class TestAgentDB(unittest.TestCase):
    """Full-stack: seeded bank, answered session, agent over the real schema."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "t.db"
        self.db = Database(self.path)
        seed(self.path)
        approve_all(self.path)
        self.svc = AssessmentService(db_path=self.path)
        self.agent = AdvisorAgent(db_path=self.path)
        self.student_id = self.db.add_student("Sara", "sara.test@gmail.com")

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

    def _play(self, n, answer_fn):
        """Answer n questions (fixed order) and complete the session."""
        sid = self.svc.start_session(self.student_id)["session_id"]
        first = None
        for _ in range(n):
            q = self.svc.get_next_question(sid)
            if first is None:
                first = q
            self.svc.submit_answer(sid, q["question_id"], answer_fn(q))
        self.svc.complete_session(sid)
        return sid, first

    def _sq_id(self, session_id, question_id):
        """session_questions.id for a delivered question (evidence ref used
        by explain_answer - NOT the same as questions.id)."""
        with self._sql() as c:
            return c.execute(
                "SELECT id FROM session_questions "
                "WHERE session_id=? AND question_id=?",
                (session_id, question_id)).fetchone()["id"]

    def _snapshot(self):
        with self._sql() as c:
            prof = [tuple(r) for r in c.execute(
                "SELECT id, level_label, score, confidence, evidence_coverage,"
                "       method FROM skill_proficiency ORDER BY id")]
            qs = [tuple(r) for r in c.execute(
                "SELECT id, is_correct, score, answered_at, evidence "
                "FROM session_questions ORDER BY id")]
            return prof, qs

    # ------------------------------------------------------------ explain
    def test_explain_returns_stored_explanation_and_reveals_answer(self):
        sid, q = self._play(3, correct_answer_for)
        sq_id = self._sq_id(sid, q["question_id"])
        art = self.agent.explain_answer(self.student_id, sq_id)
        facts = art["content"]["facts"]
        self.assertTrue(facts["is_correct"])
        self.assertTrue(facts["explanation"])                 # stored, not invented
        self.assertEqual(facts["question_key"], q["question_key"])
        with self._sql() as c:
            seed_q = c.execute(
                "SELECT payload FROM questions WHERE question_key=?",
                (q["question_key"],)).fetchone()
        self.assertEqual(facts["correct_answer"],
                         json.loads(seed_q["payload"])["answer"])
        self.assertEqual(art["kind"], "explain")
        self.assertEqual(art["generation"], "deterministic")
        self.assertEqual(art["provider"], AGENT_RULE)
        self.assertEqual(art["validation_status"], "final")
        self.assertIn("Correct", art["content"]["narrative"])

    def test_explain_rejects_foreign_unanswered_and_unknown(self):
        sid, q = self._play(1, correct_answer_for)
        sq_id = self._sq_id(sid, q["question_id"])
        other = self.db.add_student("Omar", "omar.test@gmail.com")
        with self.assertRaises(ValueError):                     # ownership
            self.agent.explain_answer(other, sq_id)
        with self.assertRaises(ValueError):                     # unknown id
            self.agent.explain_answer(self.student_id, 999999)
        # asked but never answered
        sid2 = self.svc.start_session(self.student_id)["session_id"]
        asked = self.svc.get_next_question(sid2)
        asked_sq = self._sq_id(sid2, asked["question_id"])
        with self.assertRaises(ValueError):
            self.agent.explain_answer(self.student_id, asked_sq)

    # ------------------------------------------------------------ plan
    def test_plan_covers_all_sub_skills_gaps_first(self):
        self._play(3, correct_answer_for)      # only PY-01 evidenced
        art = self.agent.study_plan(self.student_id)
        facts = art["content"]["facts"]
        keys = [p["sub_skill_key"] for p in facts["priorities"]]
        self.assertEqual(len(keys), 9)
        self.assertEqual(keys[:8], [f"PY-0{i}" for i in range(2, 10)])  # gaps
        self.assertEqual(keys[8], "PY-01")
        self.assertEqual(facts["priorities"][0]["tier"], "assess")
        self.assertEqual(facts["next_session_mode"], "fixed")
        self.assertEqual(art["kind"], "study_plan")

    def test_plan_lists_the_questions_the_student_missed(self):
        sid = self.svc.start_session(self.student_id)["session_id"]
        q1 = self.svc.get_next_question(sid)                  # PY-01 q01
        self.svc.submit_answer(sid, q1["question_id"], correct_answer_for(q1))
        missed = []
        for _ in range(2):
            q = self.svc.get_next_question(sid)
            missed.append(q["question_key"])
            self.svc.submit_answer(sid, q["question_id"], wrong_answer_for(q))
        self.svc.complete_session(sid)

        facts = self.agent.study_plan(self.student_id)["content"]["facts"]
        py01 = next(p for p in facts["priorities"]
                    if p["sub_skill_key"] == "PY-01")
        self.assertEqual(sorted(py01["wrong_question_keys"]), sorted(missed))

    def test_plan_recommends_adaptive_when_fully_covered(self):
        self._play(N_QUESTIONS, correct_answer_for)   # all 31, all sub-skills
        facts = self.agent.study_plan(self.student_id)["content"]["facts"]
        self.assertEqual(facts["next_session_mode"], "adaptive")
        self.assertEqual(facts["overall"]["level"], "advanced")
        self.assertEqual(len(facts["priorities"]), 9)

    # ---------------------------------------------------------- summary
    def test_summary_numbers_match_stored_profile_exactly(self):
        self._play(3, correct_answer_for)
        art = self.agent.coach_summary(self.student_id)
        facts = art["content"]["facts"]
        with self._sql() as c:
            roll = c.execute(
                "SELECT level_label, score, confidence, evidence_coverage "
                "FROM skill_proficiency WHERE student_id=? AND sub_skill_id IS NULL",
                (self.student_id,)).fetchone()
            n_subs = c.execute(
                "SELECT COUNT(*) FROM skill_proficiency WHERE student_id=? "
                "AND sub_skill_id IS NOT NULL", (self.student_id,)).fetchone()[0]
        self.assertEqual(facts["overall"],
                         {"level": roll["level_label"], "score": roll["score"],
                          "confidence": roll["confidence"],
                          "evidence_coverage": roll["evidence_coverage"]})
        self.assertEqual(facts["coverage"], {"evidenced": n_subs, "total": 9})
        self.assertEqual(facts["sessions_completed"], 1)
        self.assertEqual(art["validation_status"], "final")

    def test_no_evidence_student_gets_an_honest_empty_summary(self):
        facts = self.agent.coach_summary(self.student_id)["content"]["facts"]
        self.assertIsNone(facts["overall"])
        self.assertEqual(facts["coverage"], {"evidenced": 0, "total": 9})
        text = self.agent.coach_summary(self.student_id)["content"]["narrative"]
        self.assertIn("No evidence yet", text)
        self.assertIn("0 of 9", text)          # truthful zero, no invented level

    # -------------------------------------------------------- guardrails
    def test_agent_never_mutates_proficiency_or_evidence(self):
        self._play(3, correct_answer_for)
        sid, q = self._play(1, correct_answer_for)
        sq_id = self._sq_id(sid, q["question_id"])
        before = self._snapshot()          # AFTER all playing: only agent may write
        self.agent.explain_answer(self.student_id, sq_id)
        self.agent.study_plan(self.student_id)
        self.agent.coach_summary(self.student_id)
        self.agent.list_artifacts(self.student_id)
        self.assertEqual(self._snapshot(), before, "agent wrote to evidence!")

    def test_list_artifacts_filters_and_orders_newest_first(self):
        self._play(3, correct_answer_for)
        self.agent.study_plan(self.student_id)
        self.agent.coach_summary(self.student_id)
        self.agent.study_plan(self.student_id)
        everything = self.agent.list_artifacts(self.student_id)
        self.assertEqual(len(everything), 3)
        self.assertEqual([a["artifact_id"] for a in everything],
                         sorted([a["artifact_id"] for a in everything],
                                reverse=True))
        plans = self.agent.list_artifacts(self.student_id, kind="study_plan")
        self.assertEqual(len(plans), 2)
        self.assertTrue(all(a["kind"] == "study_plan" for a in plans))
        self.assertIsInstance(plans[0]["content"], dict)   # parsed back

    def test_unknown_student_raises(self):
        with self.assertRaises(ValueError):
            self.agent.study_plan(999999)


class TestLLMPath(unittest.TestCase):
    """Optional provider: rephrase-only, draft status, honest fallback."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "t.db"
        self.db = Database(self.path)
        seed(self.path)
        approve_all(self.path)
        self.svc = AssessmentService(db_path=self.path)
        self.student_id = self.db.add_student("Sara", "sara.test@gmail.com")
        sid = self.svc.start_session(self.student_id)["session_id"]
        for _ in range(3):
            q = self.svc.get_next_question(sid)
            self.svc.submit_answer(sid, q["question_id"], correct_answer_for(q))
        self.svc.complete_session(sid)

    def tearDown(self):
        self.tmp.cleanup()

    def test_llm_artifact_is_draft_and_keeps_deterministic_facts(self):
        fake = FakeLLM()
        agent = AdvisorAgent(db_path=self.path, llm=fake)
        art = agent.coach_summary(self.student_id)
        self.assertEqual(art["generation"], "llm")
        self.assertEqual(art["validation_status"], "draft")   # project rule
        self.assertEqual(art["provider"], "fake-llm")
        self.assertEqual(art["content"]["narrative"], "NARRATIVE FROM LLM")
        self.assertEqual(art["content"]["narrative_source"], "llm")
        # structure/facts identical to what the template path produces
        template = AdvisorAgent(db_path=self.path).coach_summary(self.student_id)
        self.assertEqual(art["content"]["facts"], template["content"]["facts"])

    def test_prompt_is_facts_only_with_system_rules(self):
        fake = FakeLLM()
        AdvisorAgent(db_path=self.path, llm=fake).study_plan(self.student_id)
        system, user = fake.calls[0]
        self.assertEqual(system, SYSTEM_PROMPT)
        self.assertIn("never invent", system)
        self.assertIn('"source": "agent_rule_v1"', user)
        self.assertIn("PY-01", user)

    def test_broken_provider_falls_back_to_template(self):
        agent = AdvisorAgent(db_path=self.path, llm=BrokenLLM())
        art = agent.coach_summary(self.student_id)
        self.assertEqual(art["generation"], "deterministic")  # template narrative
        self.assertEqual(art["validation_status"], "final")
        self.assertIn("api down", art["content"]["llm_error"])
        template = AdvisorAgent(db_path=self.path).coach_summary(self.student_id)
        self.assertEqual(art["content"]["narrative"],
                         template["content"]["narrative"])

    def test_provider_cannot_change_plan_structure(self):
        """The LLM output replaces only the narrative - priorities are facts."""
        art = AdvisorAgent(db_path=self.path, llm=FakeLLM()).study_plan(
            self.student_id)
        self.assertEqual(art["content"]["facts"]["source"], AGENT_RULE)
        template = AdvisorAgent(db_path=self.path).study_plan(self.student_id)
        self.assertEqual(art["content"]["facts"]["priorities"],
                         template["content"]["facts"]["priorities"])


if __name__ == "__main__":
    unittest.main()
