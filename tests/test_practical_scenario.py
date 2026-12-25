"""Phase P17 tests: deterministic rubric graders for scenario/practical.
Run from the project root:
python -m unittest discover -s tests -t . -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.assessment import (AssessmentService, GRADABLE_TYPES,  # noqa: E402
                            correct_answer_of, grade_practical,
                            grade_question, grade_scenario)
from src.bank_editor import create_question, list_questions  # noqa: E402
from src.database import Database  # noqa: E402
from src.review import approve_checked, format_question, verify_question  # noqa: E402
from src.seed import SeedError, approve_all, seed, validate_question  # noqa: E402
from src.translations import TEXTS  # noqa: E402

# --------------------------------------------------------------- fixtures
GOOD_SCENARIO = {
    "rubric": [
        {"id": "c1", "keywords": ["index", "access"], "weight": 2},
        {"id": "c2", "keywords": ["boundary", "check"], "weight": 1},
    ],
    "min_score": 0.6,
}
# runs in the sandbox: prints 42, contains the required def, no TODO
GOOD_PRACTICAL = {
    "tests": [{"name": "t1", "stdin": "", "expected": "42"}],
    "required": ["def solve"],
    "forbidden": ["TODO"],
    "reference_solution": "def solve():\n    return 42\nprint(solve())",
    "timeout_s": 3,
}
SCENARIO_KEY = "PY-01-q-9010"
PRACTICAL_KEY = "PY-01-q-9011"


def setUpModule():
    # Trusted reference solutions only: opt in to the local runner explicitly.
    from unittest import mock
    from src.sandbox import run_code
    patcher = mock.patch("src.assessment.student_code_runner", return_value=run_code)
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


# ------------------------------------------------------- scenario grader
class TestGradeScenario(unittest.TestCase):

    def test_full_keywords_score_full(self):
        result = grade_scenario(
            GOOD_SCENARIO, "Use an index to access and check the boundary")
        self.assertTrue(result["is_correct"])
        self.assertEqual(result["score"], 1.0)
        self.assertEqual(result["evidence"]["method"], "rubric")

    def test_weights_not_counts_decide_the_score(self):
        # only c2 (weight 1 of 3) -> 0.3333 < min_score 0.6
        result = grade_scenario(GOOD_SCENARIO, "check the boundary")
        self.assertEqual(result["score"], 0.3333)
        self.assertFalse(result["is_correct"])

    def test_partial_answer_can_still_meet_min_score(self):
        # c1 alone (weight 2 of 3) -> 0.6667 >= 0.6
        result = grade_scenario(GOOD_SCENARIO, "index the list to access it")
        self.assertEqual(result["score"], 0.6667)
        self.assertTrue(result["is_correct"])

    def test_matching_is_case_and_whitespace_insensitive(self):
        result = grade_scenario(GOOD_SCENARIO,
                                "INDEX   Access   Boundary   CHECK")
        self.assertEqual(result["score"], 1.0)

    def test_empty_answer_scores_zero(self):
        result = grade_scenario(GOOD_SCENARIO, "")
        self.assertEqual(result["score"], 0.0)
        self.assertFalse(result["is_correct"])

    def test_missing_rubric_raises(self):
        with self.assertRaises(ValueError):
            grade_scenario({}, "anything")
        with self.assertRaises(ValueError):
            grade_scenario({"rubric": []}, "anything")

    def test_evidence_lists_every_criterion(self):
        result = grade_scenario(GOOD_SCENARIO, "index the list")
        ev = result["evidence"]
        self.assertEqual(ev["matched_weight"], 2.0)
        self.assertEqual(ev["total_weight"], 3.0)
        self.assertEqual(len(ev["criteria"]), 2)
        self.assertEqual(ev["criteria"][0]["matched"], True)
        self.assertEqual(ev["criteria"][1]["matched"], False)


# ------------------------------------------------------ practical grader
class TestGradePractical(unittest.TestCase):

    def test_reference_solution_passes_everything(self):
        result = grade_practical(GOOD_PRACTICAL,
                                 GOOD_PRACTICAL["reference_solution"])
        self.assertTrue(result["is_correct"])
        self.assertEqual(result["score"], 1.0)
        self.assertEqual(result["evidence"]["method"], "tests_plus_patterns")

    def test_tests_pass_but_missing_required_is_partial_credit(self):
        # prints 42 (test ok) but has no `def solve` -> half the static checks
        result = grade_practical(GOOD_PRACTICAL, "print(42)")
        self.assertFalse(result["is_correct"])
        self.assertEqual(result["score"], 0.5)
        static = result["evidence"]["static"]
        self.assertEqual(static["required_missing"], ["def solve"])
        self.assertEqual(static["passed"], 1)
        self.assertEqual(static["total"], 2)

    def test_forbidden_pattern_fails_the_submission(self):
        code = GOOD_PRACTICAL["reference_solution"] + "\n# TODO later"
        result = grade_practical(GOOD_PRACTICAL, code)
        self.assertFalse(result["is_correct"])
        self.assertIn("TODO",
                      result["evidence"]["static"]["forbidden_hit"])

    def test_failing_tests_with_clean_patterns_scores_zero(self):
        code = "def solve():\n    return 41\nprint(solve())"
        result = grade_practical(GOOD_PRACTICAL, code)
        self.assertFalse(result["is_correct"])
        self.assertEqual(result["score"], 0.0)
        self.assertEqual(result["evidence"]["passed"], 0)

    def test_empty_submission_raises(self):
        with self.assertRaises(ValueError):
            grade_practical(GOOD_PRACTICAL, "   ")

    def test_broken_required_regex_counts_as_failed_not_crash(self):
        # an uncompilable check must never pass a submission
        payload = {**GOOD_PRACTICAL, "required": ["["]}
        result = grade_practical(payload,
                                 GOOD_PRACTICAL["reference_solution"])
        self.assertFalse(result["is_correct"])
        self.assertIn("[", result["evidence"]["static"]["required_missing"])

    def test_payload_without_static_patterns_is_tests_only(self):
        payload = {"tests": GOOD_PRACTICAL["tests"],
                   "reference_solution": GOOD_PRACTICAL["reference_solution"]}
        result = grade_practical(payload,
                                 GOOD_PRACTICAL["reference_solution"])
        self.assertTrue(result["is_correct"])
        self.assertEqual(result["score"], 1.0)


# -------------------------------------------------- dispatcher / answers
class TestDispatcher(unittest.TestCase):

    def test_gradable_types_are_all_six(self):
        self.assertEqual(set(GRADABLE_TYPES),
                         {"mcq", "code_output", "coding", "debug",
                          "scenario", "practical"})

    def test_grade_question_dispatches_both_new_types(self):
        r1 = grade_question("scenario", GOOD_SCENARIO, "index access")
        self.assertEqual(r1["evidence"]["method"], "rubric")
        r2 = grade_question("practical", GOOD_PRACTICAL,
                            GOOD_PRACTICAL["reference_solution"])
        self.assertEqual(r2["evidence"]["method"], "tests_plus_patterns")

    def test_unknown_type_still_refuses(self):
        with self.assertRaises(ValueError):
            grade_question("essay", {}, "text")

    def test_pool_sql_includes_the_new_types(self):
        sql = AssessmentService._pool_sql()
        self.assertIn("'scenario'", sql)
        self.assertIn("'practical'", sql)

    def test_correct_answer_of_never_leaks_the_rubric(self):
        self.assertIsNone(correct_answer_of("scenario", GOOD_SCENARIO))
        self.assertEqual(correct_answer_of("practical", GOOD_PRACTICAL),
                         GOOD_PRACTICAL["reference_solution"])


# ------------------------------------------------------- schema validation
class TestValidateQuestion(unittest.TestCase):

    @staticmethod
    def _q(key, qtype, payload):
        return {"question_key": key, "question_type": qtype, "difficulty": 1,
                "stem": {"en": "Explain it.", "ar": None},
                "validation_status": "draft", "payload": payload}

    def test_valid_scenario_passes(self):
        validate_question(self._q(SCENARIO_KEY, "scenario", GOOD_SCENARIO),
                          "PY-01")

    def test_scenario_without_rubric_refused(self):
        with self.assertRaises(SeedError):
            validate_question(self._q(SCENARIO_KEY, "scenario", {}),
                              "PY-01")

    def test_scenario_duplicate_criterion_ids_refused(self):
        payload = {"rubric": [
            {"id": "c1", "keywords": ["a"], "weight": 1},
            {"id": "c1", "keywords": ["b"], "weight": 1}]}
        with self.assertRaises(SeedError):
            validate_question(self._q(SCENARIO_KEY, "scenario", payload),
                              "PY-01")

    def test_scenario_bad_min_score_refused(self):
        for bad in (0, 1.5, "high"):
            payload = {**GOOD_SCENARIO, "min_score": bad}
            with self.assertRaises(SeedError):
                validate_question(
                    self._q(SCENARIO_KEY, "scenario", payload), "PY-01")

    def test_scenario_non_string_keyword_refused(self):
        payload = {"rubric": [{"id": "c1", "keywords": [1, "ok"],
                               "weight": 1}]}
        with self.assertRaises(SeedError):
            validate_question(self._q(SCENARIO_KEY, "scenario", payload),
                              "PY-01")

    def test_valid_practical_passes(self):
        validate_question(self._q(PRACTICAL_KEY, "practical", GOOD_PRACTICAL),
                          "PY-01")

    def test_practical_without_tests_refused(self):
        payload = {k: v for k, v in GOOD_PRACTICAL.items() if k != "tests"}
        with self.assertRaises(SeedError):
            validate_question(self._q(PRACTICAL_KEY, "practical", payload),
                              "PY-01")

    def test_practical_bad_required_regex_refused(self):
        payload = {**GOOD_PRACTICAL, "required": ["["]}
        with self.assertRaises(SeedError):
            validate_question(self._q(PRACTICAL_KEY, "practical", payload),
                              "PY-01")

    def test_practical_timeout_out_of_range_refused(self):
        payload = {**GOOD_PRACTICAL, "timeout_s": 30}
        with self.assertRaises(SeedError):
            validate_question(self._q(PRACTICAL_KEY, "practical", payload),
                              "PY-01")


# ---------------------------------------------------------- self-checking
class TestVerifyQuestion(unittest.TestCase):

    def test_good_scenario_passes(self):
        self.assertEqual(verify_question("scenario", GOOD_SCENARIO), [])

    def test_unreachable_min_score_flagged(self):
        # c2 has no keywords -> never matches -> full score impossible
        payload = {"rubric": [
            {"id": "c1", "keywords": ["x"], "weight": 1},
            {"id": "c2", "keywords": [], "weight": 1}],
            "min_score": 1.0}
        issues = verify_question("scenario", payload)
        self.assertTrue(any("does not reach min_score" in i for i in issues))

    def test_empty_answer_passing_flagged(self):
        payload = {**GOOD_SCENARIO, "min_score": 0.0}
        issues = verify_question("scenario", payload)
        self.assertTrue(any("empty answer passes" in i for i in issues))

    def test_good_practical_passes(self):
        self.assertEqual(verify_question("practical", GOOD_PRACTICAL), [])

    def test_practical_reference_failing_tests_flagged(self):
        payload = {**GOOD_PRACTICAL,
                   "reference_solution": "def solve():\n    return 7"}
        issues = verify_question("practical", payload)
        self.assertTrue(any("fails its own acceptance" in i for i in issues))

    def test_practical_reference_hitting_forbidden_flagged(self):
        payload = {**GOOD_PRACTICAL,
                   "reference_solution":
                       GOOD_PRACTICAL["reference_solution"] + "\n# TODO"}
        issues = verify_question("practical", payload)
        self.assertTrue(any("fails its own acceptance" in i for i in issues))

    def test_practical_without_reference_flagged(self):
        payload = {k: v for k, v in GOOD_PRACTICAL.items()
                   if k != "reference_solution"}
        issues = verify_question("practical", payload)
        self.assertTrue(any("no reference_solution" in i for i in issues))


# ------------------------------------------------------------- formatting
class TestFormatQuestion(unittest.TestCase):

    def test_scenario_block_prints_the_rubric(self):
        text = format_question({
            "question_key": SCENARIO_KEY, "question_type": "scenario",
            "difficulty": 2, "validation_status": "approved",
            "stem": {"en": "How would you...?", "ar": None},
            "payload": GOOD_SCENARIO, "source": "manual",
            "generated_by": None})
        self.assertIn("min_score: 0.6", text)
        self.assertIn("index, access", text)

    def test_practical_block_prints_tests_and_patterns(self):
        text = format_question({
            "question_key": PRACTICAL_KEY, "question_type": "practical",
            "difficulty": 2, "validation_status": "approved",
            "stem": {"en": "Write...", "ar": None},
            "payload": GOOD_PRACTICAL, "source": "manual",
            "generated_by": None})
        self.assertIn("tests: 1 hidden case(s)", text)
        self.assertIn("required: ['def solve']", text)
        self.assertIn("forbidden: ['TODO']", text)


# ------------------------------------------------------------ translations
class TestTranslations(unittest.TestCase):

    def test_new_keys_exist_in_both_languages(self):
        for key in ("qtype_scenario", "qtype_practical",
                    "assess_write_answer", "assess_rubric_note"):
            for lang in ("en", "ar"):
                self.assertIn(key, TEXTS[lang], f"{lang} missing {key}")
                self.assertTrue(str(TEXTS[lang][key]).strip())


# ------------------------------------------------- delivery + session E2E
class TestDeliveryAndSession(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "t.db"
        self.db = Database(self.path)
        seed(self.path)
        approve_all(self.path)              # the shipped 31 are approved
        # author the two new items through the real editor + review gate
        create_question(self.path, question_key=SCENARIO_KEY,
                        question_type="scenario", difficulty=1,
                        stem_en="Describe how you would validate input.",
                        payload=GOOD_SCENARIO)
        create_question(self.path, question_key=PRACTICAL_KEY,
                        question_type="practical", difficulty=1,
                        stem_en="Write a function that returns 42.",
                        payload=GOOD_PRACTICAL)
        outcome = approve_checked(self.path)
        self.assertEqual(outcome["approved"], 2)
        self.svc = AssessmentService(db_path=self.path)

    def _session(self, name, email):
        sid = self.db.add_student(name, email)
        session = self.svc.start_session(sid, mode="fixed")["session_id"]
        return session

    def _ask(self, session):
        return self.svc.get_next_question(session)

    def test_editor_refuses_invalid_practical_and_writes_nothing(self):
        before = len(list_questions(self.path))
        with self.assertRaises(ValueError):
            create_question(self.path, question_key="PY-01-q-9099",
                            question_type="practical", difficulty=1,
                            stem_en="Broken regex item",
                            payload={**GOOD_PRACTICAL, "required": ["["]})
        self.assertEqual(len(list_questions(self.path)), before)

    def test_new_items_are_served_first_and_sanitized(self):
        session = self._session("P17 San", "p17san@test.edu")

        q1 = self._ask(session)
        self.assertEqual(q1["question_key"], SCENARIO_KEY)
        self.assertEqual(q1["question_type"], "scenario")
        self.assertEqual(q1["payload"], {}, "rubric must never be served")

        fb1 = self.svc.submit_answer(
            session, q1["question_id"],
            "Use an index to access and check the boundary")
        self.assertTrue(fb1["is_correct"])
        self.assertEqual(fb1["evidence"]["method"], "rubric")
        self.assertIsNone(fb1["feedback"]["correct_answer"],
                          "the rubric is the answer key: never revealed")

        q2 = self._ask(session)
        self.assertEqual(q2["question_key"], PRACTICAL_KEY)
        self.assertEqual(q2["question_type"], "practical")
        for secret in ("tests", "required", "forbidden",
                       "reference_solution"):
            self.assertNotIn(secret, q2["payload"])

        fb2 = self.svc.submit_answer(
            session, q2["question_id"],
            GOOD_PRACTICAL["reference_solution"])
        self.assertTrue(fb2["is_correct"])
        self.assertEqual(fb2["evidence"]["method"], "tests_plus_patterns")
        self.assertEqual(fb2["feedback"]["correct_answer"],
                         GOOD_PRACTICAL["reference_solution"])

    def test_wrong_answers_are_graded_and_stored_as_evidence(self):
        session = self._session("P17 Wrong", "p17wrong@test.edu")

        q1 = self._ask(session)
        fb1 = self.svc.submit_answer(session, q1["question_id"],
                                     "I would print debug messages")
        self.assertFalse(fb1["is_correct"])
        self.assertEqual(fb1["score"], 0.0)

        q2 = self._ask(session)
        fb2 = self.svc.submit_answer(
            session, q2["question_id"],
            "def solve():\n    return 41\nprint(solve())")
        self.assertFalse(fb2["is_correct"])
        self.assertEqual(fb2["score"], 0.0)

        # stored evidence in session_questions carries the grader method
        import sqlite3
        conn = sqlite3.connect(self.path)
        try:
            rows = conn.execute(
                "SELECT evidence FROM session_questions WHERE session_id=? "
                "AND evidence IS NOT NULL ORDER BY position",
                (session,)).fetchall()
        finally:
            conn.close()
        methods = [json.loads(r[0])["method"] for r in rows]
        self.assertEqual(methods, ["rubric", "tests_plus_patterns"])

        report = self.svc.complete_session(session)
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["answered"], 2)

    def test_single_attempt_applies_to_the_new_types(self):
        session = self._session("P17 Once", "p17once@test.edu")
        q1 = self._ask(session)
        self.svc.submit_answer(session, q1["question_id"], "index access")
        with self.assertRaises(ValueError):
            self.svc.submit_answer(session, q1["question_id"], "index access")

    def test_review_gate_approves_only_when_self_check_passes(self):
        # simulate a row that became invalid AFTER creation (hand edit /
        # corruption): the editor would refuse it, so insert it directly
        import sqlite3
        broken = json.dumps({"rubric": [
            {"id": "c1", "keywords": ["ok"], "weight": 1}],
            "min_score": 0.0}, ensure_ascii=False)   # empty answer would pass
        conn = sqlite3.connect(self.path)
        try:
            conn.execute(
                "INSERT INTO questions(sub_skill_id, question_key, "
                "question_type, difficulty, stem, payload, source, "
                "validation_status, version) "
                "SELECT id, 'PY-01-q-9098', 'scenario', 2, ?, ?, "
                "'manual', 'draft', 1 FROM sub_skills "
                "WHERE sub_skill_key='PY-01'",
                (json.dumps({"en": "Broken rubric item.", "ar": None}),
                 broken))
            conn.commit()
        finally:
            conn.close()

        with self.assertRaises(ValueError) as ctx:
            approve_checked(self.path)
        self.assertIn("self-check", str(ctx.exception))
        # nothing flipped: the broken item stays draft
        conn = sqlite3.connect(self.path)
        try:
            status = conn.execute(
                "SELECT validation_status FROM questions "
                "WHERE question_key='PY-01-q-9098'").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(status, "draft")


if __name__ == "__main__":
    unittest.main()
