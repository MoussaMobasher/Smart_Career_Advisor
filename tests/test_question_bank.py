"""Phase P3 question-bank tests. Run from the project root:
python -m unittest discover -s tests -t . -v
"""
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.database import Database  # noqa: E402
from src.seed import DEFAULT_SEED, SeedError, approve_all, seed, validate_question  # noqa: E402

SEED_DATA = json.loads(DEFAULT_SEED.read_text(encoding="utf-8"))
EXPECTED_SUB_SKILLS = len(SEED_DATA["sub_skills"])
EXPECTED_QUESTIONS = sum(len(ss.get("questions", [])) for ss in SEED_DATA["sub_skills"])


def db_questions(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(
            "SELECT q.*, ss.sub_skill_key FROM questions q "
            "JOIN sub_skills ss ON ss.id = q.sub_skill_id")]
    finally:
        conn.close()


class TestSeedValidation(unittest.TestCase):
    def test_seed_file_itself_is_valid(self):
        """The shipped seed must pass its own validator (regression guard)."""
        for ss in SEED_DATA["sub_skills"]:
            for q in ss["questions"]:
                validate_question(q, ss["sub_skill_key"])  # raises SeedError if broken

    def test_seed_file_covers_all_sub_skills(self):
        for ss in SEED_DATA["sub_skills"]:
            self.assertGreaterEqual(
                len(ss["questions"]), 1, f"{ss['sub_skill_key']} has no questions")

    def test_validator_rejects_bad_mcq(self):
        bad = {"question_key": "PY-01-q99", "question_type": "mcq", "difficulty": 1,
               "stem": {"en": "x", "ar": None},
               "payload": {"options": [{"id": "a", "text": "1"}], "answer": "a"}}
        with self.assertRaises(SeedError):
            validate_question(bad, "PY-01")

    def test_validator_rejects_answer_not_in_options(self):
        bad = {"question_key": "PY-01-q99", "question_type": "mcq", "difficulty": 1,
               "stem": {"en": "x", "ar": None},
               "payload": {"options": [{"id": "a", "text": "1"}, {"id": "b", "text": "2"},
                                       {"id": "c", "text": "3"}], "answer": "z"}}
        with self.assertRaises(SeedError):
            validate_question(bad, "PY-01")

    def test_validator_rejects_bad_code_output(self):
        bad = {"question_key": "PY-01-q99", "question_type": "code_output", "difficulty": 1,
               "stem": {"en": "x", "ar": None},
               "payload": {"code": "", "expected_output": ""}}
        with self.assertRaises(SeedError):
            validate_question(bad, "PY-01")

    def test_validator_rejects_empty_stem(self):
        bad = {"question_key": "PY-01-q99", "question_type": "code_output", "difficulty": 1,
               "stem": {"en": "  ", "ar": None},
               "payload": {"code": "print(1)", "expected_output": "1"}}
        with self.assertRaises(SeedError):
            validate_question(bad, "PY-01")

    def test_validator_rejects_coding_without_tests(self):
        bad = {"question_key": "PY-04-q99", "question_type": "coding", "difficulty": 2,
               "stem": {"en": "write code", "ar": None},
               "payload": {"starter": "", "reference_solution": "print(1)"}}
        with self.assertRaises(SeedError):
            validate_question(bad, "PY-04")

    def test_validator_rejects_bad_timeout(self):
        bad = {"question_key": "PY-04-q99", "question_type": "coding", "difficulty": 2,
               "stem": {"en": "write code", "ar": None},
               "payload": {"tests": [{"stdin": "", "expected": "1"}],
                           "timeout_s": 99}}
        with self.assertRaises(SeedError):
            validate_question(bad, "PY-04")

    def test_validator_rejects_debug_without_starter(self):
        bad = {"question_key": "PY-07-q99", "question_type": "debug", "difficulty": 3,
               "stem": {"en": "fix it", "ar": None},
               "payload": {"starter": " ", "tests": [{"stdin": "", "expected": "1"}]}}
        with self.assertRaises(SeedError):
            validate_question(bad, "PY-07")


class TestSeeding(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "t.db"
        Database(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_seed_fresh_database(self):
        stats = seed(self.path)
        self.assertEqual(stats["framework"], 1)
        self.assertEqual(stats["skill"], 1)
        self.assertEqual(stats["sub_skills"], EXPECTED_SUB_SKILLS)
        self.assertEqual(stats["questions_created"], EXPECTED_QUESTIONS)
        self.assertEqual(stats["questions_skipped"], 0)

    def test_seed_is_idempotent(self):
        seed(self.path)
        stats = seed(self.path)
        self.assertEqual(stats["questions_created"], 0)
        self.assertEqual(stats["questions_skipped"], EXPECTED_QUESTIONS)
        self.assertEqual(len(db_questions(self.path)), EXPECTED_QUESTIONS)

    def test_seed_never_overwrites_existing_rows(self):
        seed(self.path)
        conn = sqlite3.connect(self.path)
        conn.execute("UPDATE questions SET explanation = 'HUMAN EDIT' "
                     "WHERE question_key = 'PY-01-q01'")
        conn.commit()
        conn.close()

        seed(self.path)
        row = [q for q in db_questions(self.path)
               if q["question_key"] == "PY-01-q01"][0]
        self.assertEqual(row["explanation"], "HUMAN EDIT")

    def test_all_sub_skills_have_questions_in_db(self):
        seed(self.path)
        conn = sqlite3.connect(self.path)
        rows = conn.execute(
            "SELECT ss.sub_skill_key, COUNT(q.id) FROM sub_skills ss "
            "LEFT JOIN questions q ON q.sub_skill_id = ss.id "
            "GROUP BY ss.sub_skill_key").fetchall()
        conn.close()
        counts = dict(rows)
        self.assertEqual(len(counts), EXPECTED_SUB_SKILLS)
        for key, n in counts.items():
            self.assertGreaterEqual(n, 1, f"{key} has no questions in the DB")

    def test_questions_are_properly_tagged(self):
        """AI-authored items must be tagged and start as draft (framework rule)."""
        seed(self.path)
        for q in db_questions(self.path):
            self.assertTrue(q["generated_by"] and q["generated_by"].startswith("llm:"),
                            f"{q['question_key']} missing generated_by")
            self.assertEqual(q["validation_status"], "draft",
                             f"{q['question_key']} must start as draft")

    def test_question_keys_and_difficulties(self):
        seed(self.path)
        seen = set()
        for q in db_questions(self.path):
            self.assertNotIn(q["question_key"], seen, "duplicate question_key")
            seen.add(q["question_key"])
            self.assertGreaterEqual(q["difficulty"], 1)
            self.assertLessEqual(q["difficulty"], 4)
            self.assertTrue(q["question_key"].startswith(q["sub_skill_key"]))

    def test_mcq_payloads_sound_in_db(self):
        seed(self.path)
        for q in db_questions(self.path):
            if q["question_type"] != "mcq":
                continue
            payload = json.loads(q["payload"])
            ids = [o["id"] for o in payload["options"]]
            self.assertGreaterEqual(len(ids), 3)
            self.assertIn(payload["answer"], ids)
            self.assertEqual(len(ids), len(set(ids)))

    def test_code_output_payloads_sound_in_db(self):
        seed(self.path)
        for q in db_questions(self.path):
            if q["question_type"] != "code_output":
                continue
            payload = json.loads(q["payload"])
            self.assertTrue(payload["code"].strip())
            self.assertIsInstance(payload["expected_output"], str)
            self.assertIn(payload.get("match", "whitespace"), ("exact", "whitespace"))

    def test_stems_parse_and_have_english(self):
        seed(self.path)
        for q in db_questions(self.path):
            stem = json.loads(q["stem"])
            self.assertTrue(str(stem.get("en", "")).strip())

    def test_approve_flow(self):
        seed(self.path)
        n1 = approve_all(self.path)
        self.assertEqual(n1, EXPECTED_QUESTIONS)
        n2 = approve_all(self.path)
        self.assertEqual(n2, 0, "second approve must be a no-op")
        conn = sqlite3.connect(self.path)
        drafts = conn.execute(
            "SELECT COUNT(*) FROM questions WHERE validation_status='draft'").fetchone()[0]
        conn.close()
        self.assertEqual(drafts, 0)


class TestReferenceSolutions(unittest.TestCase):
    """Behavioral guard: shipped items must be solvable and debug items must
    actually be broken (otherwise the question is invalid)."""

    def test_all_reference_solutions_pass_their_own_tests(self):
        from src.assessment import grade_coding
        checked = 0
        for ss in SEED_DATA["sub_skills"]:
            for q in ss["questions"]:
                if q["question_type"] not in ("coding", "debug"):
                    continue
                checked += 1
                g = grade_coding(q["payload"], q["payload"]["reference_solution"])
                self.assertTrue(
                    g["is_correct"],
                    f"{q['question_key']} reference solution fails its own tests: "
                    f"{g['evidence']}")
        self.assertGreaterEqual(checked, 4, "seed must ship coding/debug items")

    def test_debug_starters_do_not_pass_their_own_tests(self):
        from src.assessment import grade_coding
        found = 0
        for ss in SEED_DATA["sub_skills"]:
            for q in ss["questions"]:
                if q["question_type"] != "debug":
                    continue
                found += 1
                g = grade_coding(q["payload"], q["payload"]["starter"])
                self.assertFalse(
                    g["is_correct"],
                    f"{q['question_key']} starter already passes - item is broken")
        self.assertGreaterEqual(found, 1)


if __name__ == "__main__":
    unittest.main()
