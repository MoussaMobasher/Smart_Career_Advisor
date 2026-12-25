"""Phase 1 regression tests: ownership, attempts, concurrency, login, setup."""
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src import assessment, sandbox  # noqa: E402
from src.assessment import CODE_TYPES, AssessmentService  # noqa: E402
from src.calibration import empirical_report, fit_thresholds  # noqa: E402
from src.login_guard import LOCK_SECONDS, MAX_ATTEMPTS, LoginGuard  # noqa: E402
from src.migrations import migrate  # noqa: E402
from src.security import hash_password  # noqa: E402
from src.seed import approve_all, seed  # noqa: E402
from src.services import CareerService, ServiceError  # noqa: E402


class _Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "t.db"
        self.svc = CareerService(db_path=self.path)
        seed(self.path)
        approve_all(self.path)
        self.engine = AssessmentService(db_path=self.path, code_runner=None)
        self.svc._assessment = self.engine
        self.a = self.svc.register_student("Ali Ahmed", "a@gmail.com", "secret1")["id"]
        self.b = self.svc.register_student("Bob Smith", "b@gmail.com", "secret1")["id"]

    def count(self, sql, *args):
        with self.svc.db.conn() as c:
            return c.execute(sql, args).fetchone()[0]


class TestOwnership(_Base):
    def test_other_student_cannot_read_or_change_a_session(self):
        sid = self.svc.start_test(self.a)["session_id"]
        q = self.svc.next_question(self.a, sid)
        for call in (lambda: self.svc.next_question(self.b, sid),
                     lambda: self.svc.answer_question(self.b, sid, q["question_id"], "a"),
                     lambda: self.svc.finish_test(self.b, sid),
                     lambda: self.svc.test_report(self.b, sid)):
            with self.assertRaisesRegex(ServiceError, "unknown session"):
                call()
        self.assertEqual(self.count("SELECT COUNT(*) FROM student_answers"), 0)


class TestAttempts(_Base):
    def test_pending_question_is_served_again(self):
        sid = self.svc.start_test(self.a)["session_id"]
        first = self.svc.next_question(self.a, sid)
        self.assertEqual(self.svc.next_question(self.a, sid), first)
        self.assertEqual(self.count("SELECT COUNT(*) FROM session_questions"), 1)

    def test_retake_after_reveal_does_not_raise_the_score(self):
        sid = self.svc.start_test(self.a)["session_id"]
        q = self.svc.next_question(self.a, sid)
        key = self.svc.answer_question(
            self.a, sid, q["question_id"], "wrong")["feedback"]["correct_answer"]
        self.svc.finish_test(self.a, sid)
        again = self.svc.start_test(self.a)["session_id"]
        q2 = self.svc.next_question(self.a, again)
        self.assertEqual(q2["question_id"], q["question_id"])
        self.svc.answer_question(self.a, again, q2["question_id"], str(key))
        self.assertEqual(self.svc.finish_test(self.a, again)["correct"], 1)
        view = self.svc.skill_profile(self.a)
        self.assertEqual(view["profile"]["skill"]["score"], 0.0)
        self.assertEqual(view["evidence"]["questions_answered"], 1)
        self.assertEqual(view["evidence"]["questions_correct"], 0)

    def test_concurrent_submits_store_one_answer(self):
        sid = self.svc.start_test(self.a)["session_id"]
        q = self.svc.next_question(self.a, sid)
        barrier, results = threading.Barrier(2), []
        original = assessment.grade_question

        def both_graded(*args):
            barrier.wait(timeout=10)      # both passed the early check
            return original(*args)

        def submit():
            try:
                self.svc.answer_question(self.a, sid, q["question_id"], "a")
                results.append("stored")
            except ServiceError:
                results.append("refused")

        with mock.patch.object(assessment, "grade_question", both_graded):
            threads = [threading.Thread(target=submit) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(sorted(results), ["refused", "stored"])
        for table in ("student_answers", "assessment_evidence"):
            self.assertEqual(self.count(f"SELECT COUNT(*) FROM {table}"), 1)


class TestLogin(_Base):
    def test_locked_after_max_attempts_even_with_right_password(self):
        for _ in range(MAX_ATTEMPTS):
            with self.assertRaisesRegex(ServiceError, "login_failed"):
                self.svc.login("a@gmail.com", "nope")
        with self.assertRaisesRegex(ServiceError, "login_locked"):
            self.svc.login("A@gmail.com ", "secret1")
        self.assertEqual(self.svc.login("b@gmail.com", "secret1")["id"], self.b)

    def test_success_resets_and_lock_expires(self):
        now = [1000.0]
        guard = LoginGuard(self.svc.db, clock=lambda: now[0])
        for _ in range(MAX_ATTEMPTS):
            self.assertTrue(guard.acquire("k"))
        self.assertFalse(guard.acquire("k"))
        now[0] += LOCK_SECONDS
        self.assertTrue(guard.acquire("k"))
        guard.reset("k")
        self.assertEqual(self.count("SELECT COUNT(*) FROM login_attempts"), 0)

    def test_admin_login_is_limited(self):
        stored = hash_password("admin-pass")
        for _ in range(MAX_ATTEMPTS):
            self.assertFalse(self.svc.admin_login("x", stored))
        with self.assertRaisesRegex(ServiceError, "login_locked"):
            self.svc.admin_login("admin-pass", stored)


class TestSetup(unittest.TestCase):
    def test_migrate_on_a_brand_new_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "new.db"
            self.assertIn(1, migrate(path))
            self.assertEqual(migrate(path), [])

    def test_migrations_command_on_a_brand_new_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "SCA_DB_PATH": str(Path(tmp) / "new.db")}
            done = subprocess.run([sys.executable, "-m", "src.migrations"],
                                  cwd=ROOT, env=env, capture_output=True)
            self.assertEqual(done.returncode, 0, done.stderr)

    def test_calibration_without_a_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "none.db"
            for report in (empirical_report(path), fit_thresholds(path)):
                self.assertEqual(report["status"], "insufficient_data")
            self.assertFalse(path.exists())


class TestCodeExecutionGate(_Base):
    """Checks the policy only. They do NOT prove that Docker isolates."""

    def test_disabled_by_default_even_if_docker_exists(self):
        with mock.patch.dict(os.environ, clear=True), \
                mock.patch.object(sandbox.shutil, "which", return_value="docker"):
            self.assertIsNone(sandbox.student_code_runner())

    def test_code_questions_are_not_served_without_a_runner(self):
        sid = self.svc.start_test(self.a)["session_id"]
        seen = set()
        while (q := self.svc.next_question(self.a, sid)) is not None:
            seen.add(q["question_type"])
            self.svc.answer_question(self.a, sid, q["question_id"], "x")
        self.assertTrue(seen)
        self.assertFalse(seen & set(CODE_TYPES))

    def test_pending_code_question_cannot_run_without_a_runner(self):
        sid = self.svc.start_test(self.a)["session_id"]
        with self.svc.db.conn() as c:
            qid = c.execute("SELECT id FROM questions WHERE question_type='coding'").fetchone()[0]
            c.execute("INSERT INTO session_questions(session_id,question_id,position,"
                      "asked_difficulty) VALUES(?,?,1,2)", (sid, qid))
        with mock.patch.object(assessment, "run_code") as local:
            with self.assertRaisesRegex(ServiceError, "disabled"):
                self.svc.answer_question(self.a, sid, qid, "print(1)")
        local.assert_not_called()
        self.assertEqual(self.count("SELECT COUNT(*) FROM student_answers"), 0)

    def test_docker_policy_flags(self):
        cmd = sandbox.docker_command("/x", "n", 3.0)
        text = " ".join(cmd)
        for flag in ("--network none", "--read-only", "--cap-drop ALL",
                     "no-new-privileges", "--user 65534:65534", "--pids-limit",
                     "--memory", "--pull never", "target=/work,readonly"):
            self.assertIn(flag, text)
        self.assertEqual(cmd.count("--mount"), 1)
        self.assertNotIn("-e", cmd)

    def test_container_that_never_started_records_nothing(self):
        with mock.patch.object(sandbox, "_bounded_communicate",
                               return_value=(125, b"", b"docker: error", False)), \
                mock.patch.object(sandbox.subprocess, "run"):
            with self.assertRaises(sandbox.SandboxUnavailable):
                sandbox.run_code_docker("print(1)")

    def test_docker_runner_result_handling(self):
        """Real processes, but a local python stands in for docker."""
        def local(workdir, name, timeout_s, image=None):
            return [sys.executable, "-I", str(Path(workdir) / "harness.py")]

        with mock.patch.object(sandbox, "docker_command", local), \
                mock.patch.object(sandbox.subprocess, "run"):
            ok = sandbox.run_code_docker("print(input())", stdin_data="hi\n")
            crash = sandbox.run_code_docker("raise KeyError('k')")
            flood = sandbox.run_code_docker(
                "import sys\nwhile True: sys.__stdout__.write('x'*4096)",
                max_output_bytes=1000)
        self.assertEqual((ok["status"], ok["stdout"].strip(), ok["stderr"]),
                         ("ok", "hi", ""))
        self.assertEqual(crash["status"], "crash")
        self.assertNotIn("sca-started", crash["stderr"])
        self.assertEqual(flood["status"], "output_too_large")
        self.assertLessEqual(len(flood["stdout"]), 4100)

    def test_local_runner_does_not_pass_secrets(self):
        with mock.patch.dict(os.environ, {"SCA_LLM_API_KEY": "fake-secret"}):
            res = sandbox.run_code("import os;print(os.environ.get('SCA_LLM_API_KEY'))")
        self.assertEqual(res["stdout"].strip(), "None")


if __name__ == "__main__":
    unittest.main()
