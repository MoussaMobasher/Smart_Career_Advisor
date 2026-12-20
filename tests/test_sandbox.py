"""Phase P5 sandbox + coding-grader tests. Run from the project root:
python -m unittest discover -s tests -t . -v
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.assessment import grade_coding, grade_question  # noqa: E402
from src.sandbox import run_code  # noqa: E402

# keep the suite fast: short timeouts for the deliberate-hang cases
FAST_TIMEOUT = 0.5


class TestSandbox(unittest.TestCase):
    def test_ok_stdin_stdout(self):
        res = run_code('print(int(input()) * 2)', stdin_data="21")
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["stdout"].strip(), "42")
        self.assertEqual(res["returncode"], 0)

    def test_output_preserved_under_cap(self):
        res = run_code('print("hello")')
        self.assertEqual(res["status"], "ok")
        self.assertIn("hello", res["stdout"])

    def test_crash_reports_stderr(self):
        res = run_code('raise ValueError("boom")')
        self.assertEqual(res["status"], "crash")
        self.assertNotEqual(res["returncode"], 0)
        self.assertIn("ValueError", res["stderr"])

    def test_syntax_error_is_crash(self):
        res = run_code("def broken(:")
        self.assertEqual(res["status"], "crash")
        self.assertIn("SyntaxError", res["stderr"])

    def test_infinite_loop_hits_timeout_and_is_killed(self):
        res = run_code("while True: pass", timeout_s=FAST_TIMEOUT)
        self.assertEqual(res["status"], "timeout")
        self.assertIsNone(res["returncode"])
        self.assertLess(res["duration_ms"], 3000)

    def test_infinite_print_hits_output_budget_fast(self):
        # must die via the in-process output cap, NOT by burning the timeout
        res = run_code('while True: print("x" * 500)',
                       timeout_s=5, max_output_bytes=5000)
        self.assertEqual(res["status"], "output_too_large")
        self.assertLess(res["duration_ms"], 3000)

    def test_network_is_blocked(self):
        res = run_code(
            "import socket\n"
            'socket.create_connection(("example.com", 80))\n')
        self.assertEqual(res["status"], "crash")
        self.assertIn("blocked in the assessment sandbox", res["stderr"])

    def test_process_spawning_is_blocked(self):
        res = run_code("import subprocess\nsubprocess.run(['echo', 'hi'])")
        self.assertEqual(res["status"], "crash")
        self.assertIn("blocked in the assessment sandbox", res["stderr"])

    def test_sandbox_survives_timeout(self):
        run_code("while True: pass", timeout_s=FAST_TIMEOUT)
        res = run_code('print("still alive")')
        self.assertEqual(res["status"], "ok")
        self.assertIn("still alive", res["stdout"])

    def test_empty_code_rejected(self):
        with self.assertRaises(ValueError):
            run_code("   ")


class TestGradeCoding(unittest.TestCase):
    PAYLOAD = {
        "tests": [
            {"name": "echo", "stdin": "hi", "expected": "hi"},
            {"name": "echo2", "stdin": "yo", "expected": "yo"},
        ],
        "timeout_s": 2,
    }

    def test_all_tests_pass(self):
        g = grade_coding(self.PAYLOAD, "print(input())")
        self.assertTrue(g["is_correct"])
        self.assertEqual(g["score"], 1.0)
        ev = g["evidence"]
        self.assertEqual(ev["method"], "hidden_tests")
        self.assertEqual(ev["passed"], 2)
        self.assertEqual(ev["total"], 2)
        self.assertEqual(ev["runtime_status"], "passed")
        self.assertEqual(len(ev["cases"]), 2)
        self.assertTrue(all(c["passed"] for c in ev["cases"]))

    def test_partial_credit(self):
        payload = {"tests": [{"name": "a", "stdin": "a", "expected": "A"},
                             {"name": "b", "stdin": "b", "expected": "c"}],
                   "timeout_s": 2}
        g = grade_coding(payload, "print(input().upper())")
        self.assertFalse(g["is_correct"])
        self.assertEqual(g["score"], 0.5)
        self.assertEqual(g["evidence"]["runtime_status"], "failed")

    def test_syntax_error_marks_error_not_passed(self):
        g = grade_coding(self.PAYLOAD, "def broken(:")
        self.assertFalse(g["is_correct"])
        self.assertEqual(g["score"], 0.0)
        ev = g["evidence"]
        self.assertEqual(ev["runtime_status"], "error")
        self.assertEqual(ev["cases"][0]["status"], "crash")
        self.assertIn("SyntaxError", ev["cases"][0]["detail"])

    def test_timeout_short_circuits_remaining_cases(self):
        payload = {"tests": [{"name": "one", "stdin": "", "expected": "x"},
                             {"name": "two", "stdin": "", "expected": "y"}],
                   "timeout_s": 1}
        g = grade_coding(payload, "while True: pass")
        self.assertFalse(g["is_correct"])
        ev = g["evidence"]
        self.assertEqual(ev["runtime_status"], "timeout")
        self.assertEqual(ev["cases"][0]["status"], "timeout")
        self.assertEqual(ev["cases"][1]["status"], "skipped")

    def test_whitespace_normalized_output_match(self):
        payload = {"tests": [{"name": "m", "stdin": "", "expected": "1 0"}],
                   "timeout_s": 2}
        g = grade_coding(payload, 'print("1   0")')
        self.assertTrue(g["is_correct"])

    def test_empty_tests_rejected(self):
        with self.assertRaises(ValueError):
            grade_coding({}, "print(1)")
        with self.assertRaises(ValueError):
            grade_coding(self.PAYLOAD, "  ")

    def test_dispatch_via_grade_question(self):
        g = grade_question("coding", self.PAYLOAD, "print(input())")
        self.assertTrue(g["is_correct"])


if __name__ == "__main__":
    unittest.main()
