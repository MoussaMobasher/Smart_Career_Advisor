"""Phase P4 assessment-engine tests. Run from the project root:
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

from src.assessment import (ADAPTIVE_MAX_ITEMS, AssessmentService,  # noqa: E402
                            grade_code_output, grade_mcq, grade_question,
                            normalize_whitespace)
from src.database import Database  # noqa: E402
from src.seed import DEFAULT_SEED, approve_all, seed  # noqa: E402

SEED_DATA = json.loads(DEFAULT_SEED.read_text(encoding="utf-8"))
SEED_QUESTIONS = {q["question_key"]: q
                  for ss in SEED_DATA["sub_skills"] for q in ss["questions"]}
N_QUESTIONS = len(SEED_QUESTIONS)
EXPECTED_PER_SUB_SKILL = {ss["sub_skill_key"]: len(ss["questions"])
                          for ss in SEED_DATA["sub_skills"]}


def correct_answer_for(q):
    """The known-correct answer for a delivered question (white-box via seed)."""
    p = SEED_QUESTIONS[q["question_key"]]["payload"]
    t = q["question_type"]
    if t == "mcq":
        return p["answer"]
    if t == "code_output":
        return p["expected_output"]
    return p["reference_solution"]   # coding / debug


def wrong_answer_for(q):
    """Invalid option id / mismatched output / syntax error -> never correct."""
    return "WRONG-ANSWER"


def setUpModule():
    # Trusted reference solutions only: opt in to the local runner explicitly.
    from unittest import mock
    from src.sandbox import run_code
    patcher = mock.patch("src.assessment.student_code_runner", return_value=run_code)
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


class TestPureGraders(unittest.TestCase):
    """Deterministic graders are pure functions - test them directly."""

    MCQ = {"options": [{"id": "a", "text": "1"}, {"id": "b", "text": "2"},
                       {"id": "c", "text": "3"}], "answer": "b"}

    def test_mcq_correct(self):
        g = grade_mcq(self.MCQ, "b")
        self.assertTrue(g["is_correct"])
        self.assertEqual(g["score"], 1.0)
        self.assertEqual(g["evidence"]["method"], "answer_key")

    def test_mcq_wrong_and_invalid(self):
        self.assertFalse(grade_mcq(self.MCQ, "a")["is_correct"])
        g = grade_mcq(self.MCQ, "zz")
        self.assertFalse(g["is_correct"])
        self.assertFalse(g["evidence"]["valid_option"])
        self.assertEqual(g["score"], 0.0)

    def test_mcq_is_case_and_space_tolerant_on_choice(self):
        self.assertTrue(grade_mcq(self.MCQ, "  B ")["is_correct"])

    def test_normalize_whitespace(self):
        self.assertEqual(normalize_whitespace("  10 \n\n"), "10")
        self.assertEqual(normalize_whitespace("1  0"), "1 0")
        self.assertEqual(normalize_whitespace("a \n b"), "a\nb")
        # case is preserved (meaningful in code output)
        self.assertNotEqual(normalize_whitespace("Abc"), normalize_whitespace("abc"))

    def test_code_output_whitespace_mode(self):
        payload = {"code": "print(10)", "expected_output": "10", "match": "whitespace"}
        self.assertTrue(grade_code_output(payload, " 10\n")["is_correct"])
        self.assertTrue(grade_code_output(payload, "10")["is_correct"])
        self.assertFalse(grade_code_output(payload, "11")["is_correct"])

    def test_code_output_collapsed_spaces_still_correct(self):
        payload = {"code": "print(i, j)", "expected_output": "1 0", "match": "whitespace"}
        self.assertTrue(grade_code_output(payload, "1   0")["is_correct"])

    def test_code_output_multiline(self):
        payload = {"code": "x", "expected_output": "caught\ndone", "match": "whitespace"}
        self.assertTrue(grade_code_output(payload, "caught \ndone\n")["is_correct"])
        self.assertFalse(grade_code_output(payload, "done\ncaught")["is_correct"])

    def test_code_output_exact_mode(self):
        payload = {"code": "x", "expected_output": "1 0", "match": "exact"}
        self.assertTrue(grade_code_output(payload, "1 0")["is_correct"])
        self.assertFalse(grade_code_output(payload, "1  0")["is_correct"])

    def test_unsupported_type_raises(self):
        with self.assertRaises(ValueError):
            grade_question("coding", {}, "x")
        with self.assertRaises(ValueError):
            grade_question("scenario", {}, "x")


class _AssessmentBase(unittest.TestCase):
    """Shared fixture: seeded + approved bank, one student, service handle.
    (No test_ methods here - subclasses provide those.)"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "t.db"
        self.db = Database(self.path)
        seed(self.path)
        approve_all(self.path)
        self.svc = AssessmentService(db_path=self.path)
        self.student_id = self.db.add_student("Sara", "sara.test@gmail.com")

    def tearDown(self):
        self.tmp.cleanup()

    @contextmanager
    def _sql(self):
        """Raw connection that ALWAYS closes (bare `with sqlite3.connect(...)`
        only manages the transaction and locks the file on Windows)."""
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        try:
            yield c
        finally:
            c.close()

    def _ask(self, sid):
        return self.svc.get_next_question(sid)

    def _ask_until(self, sid, qtype):
        """Ask questions (easiest-first) until one of the wanted type appears."""
        for _ in range(N_QUESTIONS):
            q = self.svc.get_next_question(sid)
            if q is None:
                break
            if q["question_type"] == qtype:
                return q
            # an unanswered question stays pending: answer it to move on
            self.svc.submit_answer(sid, q["question_id"], "skip")
        return None


class TestAssessmentService(_AssessmentBase):
    # ------------------------------------------------------------- start
    def test_start_session(self):
        res = self.svc.start_session(self.student_id, "SK-PYTHON")
        self.assertFalse(res["resumed"])
        self.assertEqual(res["pool_size"], N_QUESTIONS)
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        row = dict(conn.execute("SELECT * FROM test_sessions WHERE id=?",
                                (res["session_id"],)).fetchone())
        conn.close()
        self.assertEqual(row["status"], "in_progress")
        self.assertEqual(row["mode"], "fixed")
        self.assertIsNotNone(row["skill_id"])    # migration 002
        self.assertIsNone(row["final_report"])

    def test_start_session_resumes_in_progress(self):
        first = self.svc.start_session(self.student_id, "SK-PYTHON")
        second = self.svc.start_session(self.student_id, "SK-PYTHON")
        self.assertEqual(first["session_id"], second["session_id"])
        self.assertTrue(second["resumed"])

    def test_start_session_unknown_skill_or_student(self):
        with self.assertRaises(ValueError):
            self.svc.start_session(self.student_id, "SK-NOPE")
        with self.assertRaises(ValueError):
            self.svc.start_session(999999, "SK-PYTHON")

    def test_start_requires_approved_questions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fresh.db"
            Database(path)
            seed(path)                      # seeded but NOT approved
            svc = AssessmentService(db_path=path)
            sid = Database(path).add_student("Ali", "ali.test@gmail.com")
            with self.assertRaises(ValueError) as ctx:
                svc.start_session(sid, "SK-PYTHON")
            self.assertIn("approved", str(ctx.exception))

    def test_adaptive_mode_accepted(self):
        res = self.svc.start_session(self.student_id, "SK-PYTHON", mode="adaptive")
        self.assertFalse(res["resumed"])
        with self._sql() as c:
            row = c.execute("SELECT mode FROM test_sessions WHERE id=?",
                            (res["session_id"],)).fetchone()
        self.assertEqual(row["mode"], "adaptive")

    def test_unknown_mode_rejected(self):
        with self.assertRaises(ValueError):
            self.svc.start_session(self.student_id, "SK-PYTHON", mode="bogus")

    # --------------------------------------------------------------- ask
    def test_questions_delivered_in_order_without_answers(self):
        res = self.svc.start_session(self.student_id)
        sid = res["session_id"]
        seen_keys, last_difficulty = [], 0
        for _ in range(3):
            q = self.svc.get_next_question(sid)
            self.assertIsNotNone(q)
            self.assertGreaterEqual(q["difficulty"], last_difficulty)  # easiest first
            last_difficulty = q["difficulty"]
            seen_keys.append(q["question_key"])
            # no grading data may leak before submission
            self.assertNotIn("answer", q["payload"])
            self.assertNotIn("expected_output", q["payload"])
            self.assertNotIn("explanation", q)
            self.assertIn("en", q["stem"])
            self.svc.submit_answer(sid, q["question_id"], "skip")
        self.assertEqual(len(seen_keys), len(set(seen_keys)))

    def test_pool_exhaustion_returns_none(self):
        res = self.svc.start_session(self.student_id)
        sid = res["session_id"]
        for _ in range(N_QUESTIONS):
            q = self.svc.get_next_question(sid)
            self.assertIsNotNone(q)
            self.svc.submit_answer(sid, q["question_id"], "skip")
        self.assertIsNone(self.svc.get_next_question(sid))

    def test_asking_after_completion_raises(self):
        res = self.svc.start_session(self.student_id)
        self.svc.get_next_question(res["session_id"])
        self.svc.complete_session(res["session_id"])
        with self.assertRaises(ValueError):
            self.svc.get_next_question(res["session_id"])

    # ------------------------------------------------------------ grade
    def test_correct_and_wrong_mcq_stored_with_evidence(self):
        sid = self.svc.start_session(self.student_id)["session_id"]
        # find an mcq among the first asked questions
        q = next(q for _ in range(N_QUESTIONS)
                 if (q := self._ask(sid)) and q["question_type"] == "mcq")
        expected = SEED_QUESTIONS[q["question_key"]]["payload"]["answer"]

        good = self.svc.submit_answer(sid, q["question_id"], expected)
        self.assertTrue(good["is_correct"])
        self.assertEqual(good["score"], 1.0)
        self.assertIn("explanation", good["feedback"])

        q2 = self._ask(sid)
        bad = self.svc.submit_answer(sid, q2["question_id"], "not-an-option")
        self.assertFalse(bad["is_correct"])
        self.assertEqual(bad["score"], 0.0)

        with self._sql() as c:
            ev = c.execute(
                "SELECT COUNT(*) FROM session_questions WHERE session_id=? AND is_correct=1",
                (sid,)).fetchone()[0]
            answers = c.execute(
                "SELECT COUNT(*) FROM student_answers").fetchone()[0]
            audit = c.execute(
                "SELECT payload FROM assessment_evidence WHERE session_id=?", (sid,)
            ).fetchall()
        self.assertEqual(ev, 1)
        self.assertEqual(answers, 2)
        self.assertEqual(len(audit), 2)
        payload = json.loads(audit[0][0])
        self.assertIn("question_key", payload)
        self.assertIn("grading", payload)

    def test_code_output_answer_graded_whitespace(self):
        sid = self.svc.start_session(self.student_id)["session_id"]
        q = self._ask_until(sid, "code_output")
        expected = SEED_QUESTIONS[q["question_key"]]["payload"]["expected_output"]
        res = self.svc.submit_answer(sid, q["question_id"], f"  {expected}\n")
        self.assertTrue(res["is_correct"])
        self.assertEqual(res["feedback"]["correct_answer"], expected)

    def test_single_attempt_per_question(self):
        sid = self.svc.start_session(self.student_id)["session_id"]
        q = self._ask(sid)
        self.svc.submit_answer(sid, q["question_id"], "whatever")
        with self.assertRaises(ValueError) as ctx:
            self.svc.submit_answer(sid, q["question_id"], "again")
        self.assertIn("single attempt", str(ctx.exception))

    def test_unasked_question_cannot_be_answered(self):
        sid = self.svc.start_session(self.student_id)["session_id"]
        with self._sql() as c:
            other = c.execute("SELECT id FROM questions LIMIT 1").fetchone()[0]
        with self.assertRaises(ValueError):
            self.svc.submit_answer(sid, other, "x")

    def test_non_string_answer_rejected(self):
        sid = self.svc.start_session(self.student_id)["session_id"]
        q = self._ask(sid)
        with self.assertRaises(ValueError):
            self.svc.submit_answer(sid, q["question_id"], None)

    def test_submit_after_completion_raises(self):
        sid = self.svc.start_session(self.student_id)["session_id"]
        q = self._ask(sid)
        self.svc.complete_session(sid)
        with self.assertRaises(ValueError):
            self.svc.submit_answer(sid, q["question_id"], "x")

    # -------------------------------------------------------- complete
    def test_full_run_report(self):
        sid = self.svc.start_session(self.student_id)["session_id"]
        want_correct = 10
        for i in range(N_QUESTIONS):
            q = self.svc.get_next_question(sid)
            ans = (correct_answer_for(q) if i < want_correct
                   else wrong_answer_for(q))
            self.svc.submit_answer(sid, q["question_id"], ans)

        report = self.svc.complete_session(sid)
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["asked"], N_QUESTIONS)
        self.assertEqual(report["answered"], N_QUESTIONS)
        self.assertEqual(report["unanswered"], 0)
        self.assertEqual(report["correct"], want_correct)
        self.assertAlmostEqual(report["accuracy"], want_correct / N_QUESTIONS, places=4)
        self.assertEqual(len(report["by_sub_skill"]), len(EXPECTED_PER_SUB_SKILL))
        for b in report["by_sub_skill"]:
            expected = EXPECTED_PER_SUB_SKILL[b["sub_skill_key"]]
            self.assertEqual(b["asked"], expected)
            self.assertEqual(b["answered"], expected)

        # persisted + idempotent
        with self._sql() as c:
            stored = c.execute("SELECT status, final_report FROM test_sessions "
                               "WHERE id=?", (sid,)).fetchone()
        self.assertEqual(stored[0], "completed")
        self.assertEqual(json.loads(stored[1])["correct"], want_correct)
        self.assertEqual(self.svc.complete_session(sid)["correct"], want_correct)

        # get_report returns the stored final report
        self.assertEqual(self.svc.get_report(sid)["asked"], N_QUESTIONS)

    def test_partial_session_completion_counts_unanswered(self):
        sid = self.svc.start_session(self.student_id)["session_id"]
        q1 = self.svc.get_next_question(sid)
        self.svc.submit_answer(sid, q1["question_id"], correct_answer_for(q1))  # correct
        q2 = self.svc.get_next_question(sid)
        self.svc.submit_answer(sid, q2["question_id"], wrong_answer_for(q2))    # wrong
        self.svc.get_next_question(sid)                       # asked, never answered

        report = self.svc.complete_session(sid)
        self.assertEqual(report["asked"], 3)
        self.assertEqual(report["answered"], 2)
        self.assertEqual(report["unanswered"], 1)
        self.assertEqual(report["correct"], 1)
        self.assertAlmostEqual(report["accuracy"], 0.5, places=4)

    def test_live_report_while_in_progress(self):
        sid = self.svc.start_session(self.student_id)["session_id"]
        self.svc.get_next_question(sid)
        report = self.svc.get_report(sid)
        self.assertEqual(report["status"], "in_progress")
        self.assertEqual(report["asked"], 1)
        self.assertEqual(report["answered"], 0)
        self.assertIsNone(report["accuracy"])
        # live progress is NOT persisted as final_report
        with self._sql() as c:
            stored = c.execute("SELECT final_report FROM test_sessions WHERE id=?",
                               (sid,)).fetchone()[0]
        self.assertIsNone(stored)

    def test_new_session_after_completion(self):
        first = self.svc.start_session(self.student_id)
        self.svc.get_next_question(first["session_id"])
        self.svc.complete_session(first["session_id"])
        second = self.svc.start_session(self.student_id)
        self.assertNotEqual(first["session_id"], second["session_id"])
        self.assertFalse(second["resumed"])

    def test_list_sessions(self):
        sid = self.svc.start_session(self.student_id)["session_id"]
        rows = self.svc.list_sessions(self.student_id)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], sid)
        self.assertEqual(rows[0]["skill_key"], "SK-PYTHON")

    def test_evidence_joins_survive_student_lookup(self):
        """assessment_evidence rows carry skill/sub-skill for the P6 engine."""
        sid = self.svc.start_session(self.student_id)["session_id"]
        q = self.svc.get_next_question(sid)
        self.svc.submit_answer(sid, q["question_id"], "x")
        with self._sql() as c:
            row = c.execute(
                "SELECT e.evidence_type, e.ref_id, ss.sub_skill_key, fs.skill_key "
                "FROM assessment_evidence e "
                "JOIN sub_skills ss ON ss.id = e.sub_skill_id "
                "JOIN framework_skills fs ON fs.id = e.skill_id "
                "WHERE e.session_id=?", (sid,)).fetchone()
        self.assertEqual(row[0], "session_question")
        self.assertIsNotNone(row[1])
        self.assertEqual(row[3], "SK-PYTHON")


class TestCodingIntegration(_AssessmentBase):
    """P5: coding/debug questions through the full service path."""

    def test_coding_question_hides_tests_and_solution(self):
        sid = self.svc.start_session(self.student_id)["session_id"]
        q = self._ask_until(sid, "coding")
        self.assertIsNotNone(q, "seed must contain an approved coding question")
        self.assertIn("starter", q["payload"])
        for hidden in ("tests", "reference_solution", "expected"):
            self.assertNotIn(hidden, q["payload"])
        self.assertNotIn("tests", q)
        self.assertNotIn("explanation", q)

    def test_submit_correct_coding_stores_submission_and_cases(self):
        sid = self.svc.start_session(self.student_id)["session_id"]
        q = self._ask_until(sid, "coding")
        ref = SEED_QUESTIONS[q["question_key"]]["payload"]["reference_solution"]
        n_tests = len(SEED_QUESTIONS[q["question_key"]]["payload"]["tests"])

        res = self.svc.submit_answer(sid, q["question_id"], ref)
        self.assertTrue(res["is_correct"])
        self.assertEqual(res["score"], 1.0)
        self.assertEqual(res["evidence"]["method"], "hidden_tests")
        self.assertEqual(res["feedback"]["correct_answer"], ref)

        with self._sql() as c:
            sub = c.execute("SELECT * FROM coding_submissions WHERE session_question_id=?",
                            (q["question_id"],)).fetchone()
            self.assertEqual(sub["runtime_status"], "passed")
            self.assertEqual(sub["language"], "python")
            cases = c.execute(
                "SELECT * FROM test_case_results WHERE submission_id=?",
                (sub["id"],)).fetchall()
        self.assertEqual(len(cases), n_tests)
        self.assertTrue(all(case["passed"] == 1 for case in cases))
        self.assertTrue(all(case["visibility"] == "hidden" for case in cases))

    def test_submit_broken_coding_fails_with_error_status(self):
        sid = self.svc.start_session(self.student_id)["session_id"]
        q = self._ask_until(sid, "coding")
        res = self.svc.submit_answer(sid, q["question_id"], "def broken(:")
        self.assertFalse(res["is_correct"])
        self.assertEqual(res["score"], 0.0)
        self.assertEqual(res["evidence"]["runtime_status"], "error")

        with self._sql() as c:
            sub = c.execute("SELECT runtime_status FROM coding_submissions "
                            "WHERE session_question_id=?", (q["question_id"],)).fetchone()
        self.assertEqual(sub["runtime_status"], "error")

    def test_debug_question_delivers_buggy_starter_and_grades_fix(self):
        sid = self.svc.start_session(self.student_id)["session_id"]
        q = self._ask_until(sid, "debug")
        self.assertIsNotNone(q, "seed must contain an approved debug question")
        # the buggy starter IS shown (that is the question), tests are not
        self.assertIn("except TypeError", q["payload"]["starter"])
        self.assertNotIn("tests", q["payload"])
        self.assertNotIn("reference_solution", q["payload"])

        ref = SEED_QUESTIONS[q["question_key"]]["payload"]["reference_solution"]
        res = self.svc.submit_answer(sid, q["question_id"], ref)
        self.assertTrue(res["is_correct"], f"reference fix must pass: {res['evidence']}")
        self.assertIn("except ValueError", res["feedback"]["correct_answer"])

    def test_buggy_debug_starter_fails_its_own_tests(self):
        """The shipped buggy starter must NOT pass its own test cases."""
        debug_q = next(q for q in SEED_QUESTIONS.values()
                       if q["question_type"] == "debug")
        from src.assessment import grade_coding
        g = grade_coding(debug_q["payload"], debug_q["payload"]["starter"])
        self.assertFalse(g["is_correct"],
                         "debug item is broken: its starter already passes")


class TestAdaptive(_AssessmentBase):
    """P6: adaptive difficulty selection + convergence stop rules."""

    def _run(self, answer_fn):
        """Ask/answer until the engine stops. Returns (session_id, difficulties)."""
        sid = self.svc.start_session(self.student_id, mode="adaptive")["session_id"]
        diffs = []
        while True:
            q = self.svc.get_next_question(sid)
            if q is None:
                break
            diffs.append(q["difficulty"])
            self.svc.submit_answer(sid, q["question_id"], answer_fn(q))
            self.assertLess(len(diffs), 50, "adaptive session must terminate")
        return sid, diffs

    def test_fixed_mode_still_starts_easiest(self):
        sid = self.svc.start_session(self.student_id, mode="fixed")["session_id"]
        self.assertEqual(self.svc.get_next_question(sid)["difficulty"], 1)

    def test_adaptive_starts_mid_and_moves_with_performance(self):
        sid = self.svc.start_session(self.student_id, mode="adaptive")["session_id"]
        q1 = self.svc.get_next_question(sid)
        self.assertEqual(q1["difficulty"], 2)                    # start = mid
        self.svc.submit_answer(sid, q1["question_id"],
                               correct_answer_for(q1))          # correct -> up
        q2 = self.svc.get_next_question(sid)
        self.assertEqual(q2["difficulty"], 3)
        self.svc.submit_answer(sid, q2["question_id"],
                               wrong_answer_for(q2))            # wrong -> down
        q3 = self.svc.get_next_question(sid)
        self.assertEqual(q3["difficulty"], 2)

    def test_strong_student_converges_at_ceiling(self):
        sid, diffs = self._run(correct_answer_for)
        self.assertEqual(diffs, [2, 3, 4, 4, 4, 4])
        report = self.svc.complete_session(sid)
        self.assertEqual(report["mode"], "adaptive")
        self.assertEqual(report["asked"], 6)
        self.assertEqual(report["correct"], 6)

    def test_weak_student_converges_at_floor(self):
        sid, diffs = self._run(wrong_answer_for)
        self.assertEqual(diffs, [2, 1, 1, 1, 1, 1])
        report = self.svc.complete_session(sid)
        self.assertEqual(report["asked"], 6)
        self.assertEqual(report["correct"], 0)

    def test_oscillating_performance_hits_safety_cap(self):
        state = {"i": 0}

        def alternate(q):
            state["i"] += 1
            return correct_answer_for(q) if state["i"] % 2 else wrong_answer_for(q)

        sid, diffs = self._run(alternate)
        self.assertEqual(len(diffs), ADAPTIVE_MAX_ITEMS)
        report = self.svc.complete_session(sid)
        self.assertEqual(report["asked"], ADAPTIVE_MAX_ITEMS)

    def test_adaptive_never_repeats_a_question(self):
        sid, diffs = self._run(correct_answer_for)
        with self._sql() as c:
            n = c.execute("SELECT COUNT(DISTINCT question_id) FROM session_questions "
                          "WHERE session_id=?", (sid,)).fetchone()[0]
        self.assertEqual(n, len(diffs))


if __name__ == "__main__":
    unittest.main()
