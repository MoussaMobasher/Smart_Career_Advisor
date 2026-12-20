"""Phase 6: SQLite database layer (schema + CRUD)."""
import json
import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import DB_PATH  # noqa: E402
from src.migrations import migrate as run_migrations  # noqa: E402

SCHEMA = """
CREATE TABLE IF NOT EXISTS students (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    major TEXT,
    language TEXT DEFAULT 'ar',
    password_hash TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS skills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS interests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL UNIQUE,
    postings INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS student_skills (
    student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    skill_id INTEGER NOT NULL REFERENCES skills(id) ON DELETE CASCADE,
    level INTEGER NOT NULL CHECK(level BETWEEN 1 AND 5),
    PRIMARY KEY (student_id, skill_id)
);
CREATE TABLE IF NOT EXISTS student_interests (
    student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    interest_id INTEGER NOT NULL REFERENCES interests(id) ON DELETE CASCADE,
    PRIMARY KEY (student_id, interest_id)
);
CREATE TABLE IF NOT EXISTS job_skills (
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    skill_id INTEGER NOT NULL REFERENCES skills(id) ON DELETE CASCADE,
    importance REAL NOT NULL,
    PRIMARY KEY (job_id, skill_id)
);
CREATE TABLE IF NOT EXISTS assessments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    data_source TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS recommendations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    assessment_id INTEGER NOT NULL REFERENCES assessments(id) ON DELETE CASCADE,
    student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    rank INTEGER NOT NULL,
    score REAL NOT NULL,
    coverage REAL,
    model_prob REAL,
    details TEXT
);
CREATE TABLE IF NOT EXISTS learning_progress (
    student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    skill TEXT NOT NULL,
    done_at TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (student_id, skill)
);
"""

STUDENT_FIELDS = {"name", "email", "major", "language"}
STUDENT_COLS = "id, name, email, major, language, created_at"   # never expose password_hash


class Database:
    def __init__(self, path=DB_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.conn() as c:
            c.executescript(SCHEMA)
            cols = [r["name"] for r in c.execute("PRAGMA table_info(students)")]
            if "password_hash" not in cols:          # upgrade an older database file
                c.execute("ALTER TABLE students ADD COLUMN password_hash TEXT")
        run_migrations(self.path)                    # Phase P2: new tables, idempotent

    @contextmanager
    def conn(self):
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys = ON")
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

    # ------------------------------------------------------- students
    def add_student(self, name, email, major="", language="ar", password_hash=None):
        try:
            with self.conn() as c:
                cur = c.execute(
                    "INSERT INTO students(name,email,major,language,password_hash) VALUES(?,?,?,?,?)",
                    (name, email.lower(), major, language, password_hash))
                return cur.lastrowid
        except sqlite3.IntegrityError:
            raise ValueError("A student with this email already exists.")

    def get_student(self, student_id):
        with self.conn() as c:
            r = c.execute(f"SELECT {STUDENT_COLS} FROM students WHERE id=?", (student_id,)).fetchone()
            return dict(r) if r else None

    def get_student_by_email(self, email):
        with self.conn() as c:
            r = c.execute(f"SELECT {STUDENT_COLS} FROM students WHERE email=?", (email.lower(),)).fetchone()
            return dict(r) if r else None

    def get_password_hash(self, email):
        with self.conn() as c:
            r = c.execute("SELECT password_hash FROM students WHERE email=?", (email.lower(),)).fetchone()
            return r["password_hash"] if r else None

    def update_student(self, student_id, **fields):
        fields = {k: v for k, v in fields.items() if k in STUDENT_FIELDS}
        if not fields:
            return False
        if "email" in fields:
            fields["email"] = fields["email"].lower()
        sets = ", ".join(f"{k}=?" for k in fields)
        try:
            with self.conn() as c:
                cur = c.execute(f"UPDATE students SET {sets} WHERE id=?",
                                (*fields.values(), student_id))
                return cur.rowcount > 0
        except sqlite3.IntegrityError:
            raise ValueError("A student with this email already exists.")

    def delete_student(self, student_id):
        with self.conn() as c:
            return c.execute("DELETE FROM students WHERE id=?", (student_id,)).rowcount > 0

    def list_students(self):
        with self.conn() as c:
            return [dict(r) for r in c.execute(f"SELECT {STUDENT_COLS} FROM students ORDER BY id")]

    # --------------------------------------------------------- skills
    @staticmethod
    def _get_or_create(c, table, name):
        c.execute(f"INSERT OR IGNORE INTO {table}(name) VALUES(?)", (name,))
        return c.execute(f"SELECT id FROM {table} WHERE name=?", (name,)).fetchone()["id"]

    def set_student_skills(self, student_id, skills):
        """Replace all skills of a student. skills: {name: level}."""
        with self.conn() as c:
            c.execute("DELETE FROM student_skills WHERE student_id=?", (student_id,))
            for name, level in skills.items():
                sid = self._get_or_create(c, "skills", name)
                c.execute("INSERT INTO student_skills VALUES(?,?,?)", (student_id, sid, int(level)))

    def get_student_skills(self, student_id):
        with self.conn() as c:
            rows = c.execute(
                "SELECT s.name, ss.level FROM student_skills ss JOIN skills s ON s.id=ss.skill_id "
                "WHERE ss.student_id=? ORDER BY s.name", (student_id,))
            return {r["name"]: r["level"] for r in rows}

    def set_student_interests(self, student_id, interests):
        with self.conn() as c:
            c.execute("DELETE FROM student_interests WHERE student_id=?", (student_id,))
            for name in interests:
                iid = self._get_or_create(c, "interests", name)
                c.execute("INSERT INTO student_interests VALUES(?,?)", (student_id, iid))

    def get_student_interests(self, student_id):
        with self.conn() as c:
            rows = c.execute(
                "SELECT i.name FROM student_interests si JOIN interests i ON i.id=si.interest_id "
                "WHERE si.student_id=? ORDER BY i.name", (student_id,))
            return [r["name"] for r in rows]

    # ----------------------------------------------------------- jobs
    def sync_jobs(self, profiles, job_counts):
        """Store jobs and their required skills (from the trained model bundle)."""
        with self.conn() as c:
            for title, profile in profiles.items():
                c.execute("INSERT OR IGNORE INTO jobs(title) VALUES(?)", (title,))
                c.execute("UPDATE jobs SET postings=? WHERE title=?", (job_counts.get(title, 0), title))
                job_id = c.execute("SELECT id FROM jobs WHERE title=?", (title,)).fetchone()["id"]
                c.execute("DELETE FROM job_skills WHERE job_id=?", (job_id,))
                for skill, share in profile.items():
                    sid = self._get_or_create(c, "skills", skill)
                    c.execute("INSERT INTO job_skills VALUES(?,?,?)", (job_id, sid, float(share)))

    def get_job_id(self, title):
        with self.conn() as c:
            r = c.execute("SELECT id FROM jobs WHERE title=?", (title,)).fetchone()
            return r["id"] if r else None

    def list_jobs(self):
        with self.conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM jobs ORDER BY title")]

    # ------------------------------------------- assessments / results
    def save_assessment(self, student_id, recommendations, data_source="unknown"):
        with self.conn() as c:
            aid = c.execute("INSERT INTO assessments(student_id,data_source) VALUES(?,?)",
                            (student_id, data_source)).lastrowid
            for rank, rec in enumerate(recommendations, 1):
                row = c.execute("SELECT id FROM jobs WHERE title=?", (rec["job_title"],)).fetchone()
                if row is None:
                    c.execute("INSERT INTO jobs(title) VALUES(?)", (rec["job_title"],))
                    job_id = c.execute("SELECT id FROM jobs WHERE title=?", (rec["job_title"],)).fetchone()["id"]
                else:
                    job_id = row["id"]
                c.execute(
                    "INSERT INTO recommendations(assessment_id,student_id,job_id,rank,score,coverage,model_prob,details) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (aid, student_id, job_id, rank, rec["score"], rec["coverage"],
                     rec["model_prob"], json.dumps(rec)))
            return aid

    def list_assessments(self, student_id):
        with self.conn() as c:
            rows = c.execute(
                "SELECT a.id, a.created_at, a.data_source, j.title AS best_job, r.score AS best_score "
                "FROM assessments a LEFT JOIN recommendations r ON r.assessment_id=a.id AND r.rank=1 "
                "LEFT JOIN jobs j ON j.id=r.job_id WHERE a.student_id=? ORDER BY a.id", (student_id,))
            return [dict(r) for r in rows]

    def get_recommendations(self, assessment_id):
        with self.conn() as c:
            rows = c.execute("SELECT details FROM recommendations WHERE assessment_id=? ORDER BY rank",
                             (assessment_id,))
            return [json.loads(r["details"]) for r in rows]

    def latest_assessment_id(self, student_id):
        with self.conn() as c:
            r = c.execute("SELECT id FROM assessments WHERE student_id=? ORDER BY id DESC LIMIT 1",
                          (student_id,)).fetchone()
            return r["id"] if r else None

    def get_learning_progress(self, student_id):
        with self.conn() as c:
            return {r["skill"] for r in c.execute(
                "SELECT skill FROM learning_progress WHERE student_id=?", (student_id,))}

    def set_learning_progress(self, student_id, skill, done=True):
        with self.conn() as c:
            if done:
                c.execute("INSERT OR IGNORE INTO learning_progress(student_id,skill) VALUES(?,?)",
                          (student_id, skill))
            else:
                c.execute("DELETE FROM learning_progress WHERE student_id=? AND skill=?",
                          (student_id, skill))

    def stats(self):
        with self.conn() as c:
            one = lambda q: c.execute(q).fetchone()[0]  # noqa: E731
            popular = [dict(r) for r in c.execute(
                "SELECT j.title AS job, COUNT(*) AS times FROM recommendations r "
                "JOIN jobs j ON j.id=r.job_id WHERE r.rank=1 GROUP BY j.title ORDER BY times DESC LIMIT 10")]
            return {
                "students": one("SELECT COUNT(*) FROM students"),
                "assessments": one("SELECT COUNT(*) FROM assessments"),
                "jobs": one("SELECT COUNT(*) FROM jobs"),
                "popular_jobs": popular,
            }
