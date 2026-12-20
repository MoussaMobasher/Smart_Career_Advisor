"""Phase P2 migration tests. Run from the project root:
python -m unittest discover -s tests -t . -v
"""
import sqlite3
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.database import SCHEMA, Database  # noqa: E402
from src.migrations import available_migrations, migrate  # noqa: E402

NEW_TABLES = [
    "competency_frameworks", "framework_skills", "sub_skills", "questions",
    "question_versions", "test_sessions", "session_questions", "student_answers",
    "coding_submissions", "test_case_results", "skill_proficiency",
    "assessment_evidence", "ai_artifacts", "cv_documents",
]

LEGACY_TABLES = [
    "students", "skills", "interests", "jobs", "student_skills",
    "student_interests", "job_skills", "assessments", "recommendations",
    "learning_progress",
]


def tables_of(path):
    conn = sqlite3.connect(path)
    try:
        return {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()


class TestMigrationFiles(unittest.TestCase):
    def test_files_are_numbered_and_unique(self):
        versions = [v for v, _ in available_migrations()]
        self.assertEqual(versions, sorted(versions))
        self.assertEqual(len(versions), len(set(versions)))
        self.assertIn(1, versions)          # 001_assessment_schema.sql exists

    def test_fresh_database_gets_all_new_tables(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fresh.db"
            Database(path)                  # legacy schema + migrations
            names = tables_of(path)
            for table in NEW_TABLES:
                self.assertIn(table, names, f"missing new table: {table}")
            for table in LEGACY_TABLES:
                self.assertIn(table, names, f"legacy table dropped: {table}")

    def test_migrate_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.db"
            Database(path)
            self.assertEqual(migrate(path), [])     # second run applies nothing
            self.assertEqual(migrate(path), [])

    def test_legacy_only_database_upgrades(self):
        """A pre-P2 database (legacy SCHEMA, no schema_version) upgrades cleanly."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy.db"
            conn = sqlite3.connect(path)
            conn.executescript(SCHEMA)
            conn.commit()
            conn.close()
            self.assertNotIn("test_sessions", tables_of(path))   # not yet migrated

            applied = migrate(path)
            self.assertEqual(applied, sorted(applied))
            self.assertIn(1, applied)
            names = tables_of(path)
            for table in NEW_TABLES:
                self.assertIn(table, names)

    def test_schema_version_records_migration(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.db"
            Database(path)
            conn = sqlite3.connect(path)
            rows = conn.execute(
                "SELECT version, name FROM schema_version ORDER BY version").fetchall()
            conn.close()
            self.assertTrue(rows and rows[0][0] == 1)
            self.assertEqual(rows[0][1], "assessment_schema")


class TestAssessmentSchema(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "t.db"
        self.db = Database(self.path)
        self.student_id = self.db.add_student("Ali", "ali.test@gmail.com")

    def tearDown(self):
        self.tmp.cleanup()

    @contextmanager
    def _conn(self):
        """Connection with FK on that commits on success and ALWAYS closes
        (bare `with conn:` only manages the transaction and leaks the handle,
        which locks the file on Windows)."""
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _seed_framework(self, conn):
        cur = conn.execute(
            "INSERT INTO competency_frameworks(code,name,version) VALUES(?,?,?)",
            ("SCA-TECH-v0.1", "SCA Technical Skills", "0.1"))
        fid = cur.lastrowid
        cur = conn.execute(
            "INSERT INTO framework_skills(framework_id,skill_key,name,dataset_skill_name) "
            "VALUES(?,?,?,?)", (fid, "SK-PYTHON", "Python", "python"))
        sid = cur.lastrowid
        cur = conn.execute(
            "INSERT INTO sub_skills(skill_id,sub_skill_key,name,difficulty,learning_objectives) "
            "VALUES(?,?,?,?,?)", (sid, "PY-01", "Variables & assignment", 1, '["objective a"]'))
        return fid, sid, cur.lastrowid

    def test_foreign_keys_enforced_on_new_tables(self):
        with self._conn() as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO test_sessions(student_id) VALUES(?)", (999999,))

    def test_check_constraints_enforced(self):
        with self._conn() as conn:
            fid, skill_id, sub_id = self._seed_framework(conn)
            with self.assertRaises(sqlite3.IntegrityError):        # bad difficulty
                conn.execute(
                    "INSERT INTO sub_skills(skill_id,sub_skill_key,name,difficulty,"
                    "learning_objectives) VALUES(?,?,?,?,?)",
                    (skill_id, "PY-99", "Bad", 9, "[]"))
            with self.assertRaises(sqlite3.IntegrityError):        # bad enum
                conn.execute(
                    "INSERT INTO questions(sub_skill_id,question_type,difficulty,stem,payload) "
                    "VALUES(?,?,?,?,?)", (sub_id, "essay", 1, "{}", "{}"))
            with self.assertRaises(sqlite3.IntegrityError):        # bad proficiency label
                conn.execute(
                    "INSERT INTO skill_proficiency(student_id,skill_id,level_label) "
                    "VALUES(?,?,?)", (self.student_id, skill_id, "expert"))

    def test_delete_student_cascades_new_tables(self):
        with self._conn() as conn:
            fid, skill_id, sub_id = self._seed_framework(conn)
            cur = conn.execute(
                "INSERT INTO test_sessions(student_id,framework_id) VALUES(?,?)",
                (self.student_id, fid))
            session_id = cur.lastrowid
            conn.execute(
                "INSERT INTO skill_proficiency(student_id,skill_id,sub_skill_id,level_label) "
                "VALUES(?,?,?,?)", (self.student_id, skill_id, sub_id, "beginner"))
            conn.execute(
                "INSERT INTO ai_artifacts(student_id,skill_id,kind,content,"
                "generation,provider,validation_status) VALUES(?,?,?,?,?,?,?)",
                (self.student_id, skill_id, "coach_summary", "{}",
                 "deterministic", "agent_rule_v1", "final"))
            conn.execute(
                "INSERT INTO cv_documents(student_id,content,generation,"
                "provider,validation_status) VALUES(?,?,?,?,?)",
                (self.student_id, "{}", "deterministic", "cv_rule_v1", "final"))
        self.db.delete_student(self.student_id)
        with self._conn() as conn:
            self.assertIsNone(conn.execute(
                "SELECT 1 FROM test_sessions WHERE id=?", (session_id,)).fetchone())
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM skill_proficiency").fetchone()[0], 0)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM ai_artifacts").fetchone()[0], 0)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM cv_documents").fetchone()[0], 0)

    def test_proficiency_rollup_unique_per_student_skill(self):
        with self._conn() as conn:
            fid, skill_id, sub_id = self._seed_framework(conn)
            conn.execute(
                "INSERT INTO skill_proficiency(student_id,skill_id,level_label) "
                "VALUES(?,?,?)", (self.student_id, skill_id, "developing"))
            with self.assertRaises(sqlite3.IntegrityError):        # second rollup rejected
                conn.execute(
                    "INSERT INTO skill_proficiency(student_id,skill_id,level_label) "
                    "VALUES(?,?,?)", (self.student_id, skill_id, "intermediate"))
            # sub-skill rows are independent
            conn.execute(
                "INSERT INTO skill_proficiency(student_id,skill_id,sub_skill_id,level_label) "
                "VALUES(?,?,?,?)", (self.student_id, skill_id, sub_id, "beginner"))

    def test_session_question_score_bounds(self):
        with self._conn() as conn:
            fid, skill_id, sub_id = self._seed_framework(conn)
            cur = conn.execute(
                "INSERT INTO questions(sub_skill_id,question_type,difficulty,stem,payload) "
                "VALUES(?,?,?,?,?)",
                (sub_id, "mcq", 1, '{"en":"q"}', '{"options":[],"answer":"a"}'))
            qid = cur.lastrowid
            cur = conn.execute(
                "INSERT INTO test_sessions(student_id) VALUES(?)", (self.student_id,))
            sid = cur.lastrowid
            cur = conn.execute(
                "INSERT INTO session_questions(session_id,question_id,position) VALUES(?,?,?)",
                (sid, qid, 1))
            with self.assertRaises(sqlite3.IntegrityError):        # score > 1 rejected
                conn.execute(
                    "UPDATE session_questions SET score=1.5 WHERE id=?",
                    (cur.lastrowid,))

    def test_legacy_indexes_created(self):
        with self._conn() as conn:
            indexes = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'")}
            for name in ("idx_recommendations_assessment", "idx_student_skills_skill",
                         "idx_job_skills_skill", "idx_assessments_student"):
                self.assertIn(name, indexes)

    def test_legacy_tables_untouched(self):
        """Backward compatibility: original columns and CHECK stay intact."""
        with self._conn() as conn:
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(student_skills)")}
            self.assertEqual(cols, {"student_id", "skill_id", "level"})
            with self.assertRaises(sqlite3.IntegrityError):        # legacy CHECK 1..5
                conn.execute(
                    "INSERT INTO student_skills VALUES(?,?,7)",
                    (self.student_id, self.db._get_or_create(conn, "skills", "python")))


if __name__ == "__main__":
    unittest.main()
