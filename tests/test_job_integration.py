"""Phase P10 job-integration tests. Run from the project root:
python -m unittest discover -s tests -t . -v
"""
import csv
import sqlite3
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import ONET_DIR  # noqa: E402
from src.assessment import AssessmentService  # noqa: E402
from src.database import Database  # noqa: E402
from src.job_integration import (OccupationIntel, build_skill_gap,  # noqa: E402
                                 build_skill_index)
from src.seed import approve_all, seed  # noqa: E402
from src.services import CareerService, ServiceError  # noqa: E402

from tests.test_assessment import (N_QUESTIONS, correct_answer_for)  # noqa: E402
from tests.test_career import fake_bundle  # noqa: E402


def make_onet_fixture(root):
    """A tiny fake O*NET directory covering one occupation."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)

    with open(root / "task_statements.csv", "w", newline="",
              encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["O*NET-SOC Code", "Title", "Task ID", "Task", "Task Type"])
        w.writerow(["15-1252.00", "Test Occ", "t1",
                    "Analyze user needs.", ""])
        w.writerow(["15-1252.00", "Test Occ", "t2",
                    "Develop software systems.", ""])
        w.writerow(["15-1252.00", "Test Occ", "t3",
                    "Confer with engineers.", ""])
        w.writerow(["15-1252.00", "Test Occ", "t4",
                    "Document results.", ""])

    with open(root / "essential_skills.csv", "w", newline="",
              encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["O*NET-SOC Code", "Title", "Element ID", "Element Name",
                    "Scale ID", "Scale Name", "Data Value"])
        w.writerow(["15-1252.00", "Test Occ", "e1", "Critical Thinking",
                    "IM", "Importance", "4.50"])
        w.writerow(["15-1252.00", "Test Occ", "e1", "Critical Thinking",
                    "LV", "Level", "3.20"])
        w.writerow(["15-1252.00", "Test Occ", "e2", "Writing", "IM",
                    "Importance", "3.10"])
        w.writerow(["15-1252.00", "Test Occ", "e2", "Writing", "LV",
                    "Level", "2.00"])
        w.writerow(["15-1252.00", "Test Occ", "e3", "Broken", "IM",
                    "Importance", "not-a-number"])          # skipped

    with open(root / "software_skills.csv", "w", newline="",
              encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["O*NET-SOC Code", "Title", "Workplace Example",
                    "Element ID", "Element Name", "Hot Technology",
                    "In Demand"])
        w.writerow(["15-1252.00", "Test Occ", "Python", "s1",
                    "Development environment software", "Y", "N"])
        w.writerow(["15-1252.00", "Test Occ", "SQL", "s2",
                    "Database software", "N", "Y"])
        w.writerow(["15-1252.00", "Test Occ", "Docker", "s3",
                    "Configuration software", "Y", "Y"])
        w.writerow(["15-1252.00", "Test Occ", "Notepad", "s4",
                    "Text editor", "N", "N"])               # no demand flag
    return root


def setUpModule():
    # Trusted reference solutions only: opt in to the local runner explicitly.
    from unittest import mock
    from src.sandbox import run_code
    patcher = mock.patch("src.assessment.student_code_runner", return_value=run_code)
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


# ------------------------------------------------------------ pure rules
class TestSkillGap(unittest.TestCase):

    def test_exact_case_insensitive_match(self):
        index = build_skill_index({"python": 4}, {"SQL": 3})
        gap = build_skill_gap(index, ["Python", "SQL"])
        self.assertEqual([m["tool"] for m in gap["matched"]],
                         ["Python", "SQL"])
        self.assertEqual(gap["missing"], [])
        self.assertEqual(gap["matched_count"], 2)

    def test_no_fuzzy_matching_documented_limit(self):
        """'MySQL' must NOT silently satisfy 'SQL' — honest miss > fake hit."""
        index = build_skill_index({}, {"mysql": 4})
        gap = build_skill_gap(index, ["SQL"])
        self.assertEqual(gap["matched"], [])
        self.assertEqual(gap["missing"], ["SQL"])

    def test_assessed_beats_declared_in_index(self):
        index = build_skill_index({"python": 4}, {"python": 5, "sql": 3})
        self.assertEqual(index["python"],
                         {"name": "python", "source": "assessed", "level": 4})
        self.assertEqual(index["sql"],
                         {"name": "sql", "source": "declared", "level": 3})

    def test_gap_is_sorted_and_counts_are_exact(self):
        index = build_skill_index({"python": 4}, {})
        gap = build_skill_gap(index, ["Zeta", "Python", "Alpha", "Python"])
        self.assertEqual(gap["missing"], ["Alpha", "Zeta"])   # dedup + sorted
        self.assertEqual(gap["required_count"], 3)
        self.assertEqual(gap["matched_count"], 1)

    def test_empty_inputs_do_not_crash(self):
        gap = build_skill_gap({}, [])
        self.assertEqual(gap, {"matched": [], "missing": [],
                               "required_count": 0, "matched_count": 0})
        self.assertEqual(build_skill_gap({}, ["", "  "])["required_count"], 0)


# ---------------------------------------------------------- O*NET reader
class TestOccupationIntel(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.onet = make_onet_fixture(Path(self.tmp.name) / "onet")

    def tearDown(self):
        self.tmp.cleanup()

    def test_tasks_verbatim_with_limit(self):
        intel = OccupationIntel(self.onet)
        self.assertTrue(intel.available)
        tasks = intel.tasks("15-1252.00", limit=2)
        self.assertEqual(tasks, ["Analyze user needs.",
                                 "Develop software systems."])
        self.assertEqual(intel.tasks("99-9999.00"), [])      # unknown code

    def test_essential_skills_merge_scales_and_rank(self):
        intel = OccupationIntel(self.onet)
        skills = intel.essential_skills("15-1252.00")
        self.assertEqual([s["name"] for s in skills],
                         ["Critical Thinking", "Writing"])   # importance desc
        self.assertEqual(skills[0]["importance"], 4.5)
        self.assertEqual(skills[0]["level"], 3.2)             # paired LV
        # malformed Data Value row skipped without crashing
        self.assertTrue(all(s["name"] != "Broken" for s in skills))

    def test_technology_demand_filter(self):
        intel = OccupationIntel(self.onet)
        hot = intel.technology_names("15-1252.00")
        self.assertEqual(hot, ["Docker", "Python", "SQL"])   # Notepad excluded
        everything = intel.technology_names("15-1252.00",
                                            hot_only=False)
        self.assertIn("Notepad", everything)
        rows = intel.technology_skills("15-1252.00")
        docker = next(r for r in rows if r["tool"] == "Docker")
        self.assertTrue(docker["hot"] and docker["in_demand"])

    def test_missing_files_degrade_honestly(self):
        intel = OccupationIntel(Path(self.tmp.name) / "absent")
        self.assertFalse(intel.available)
        self.assertEqual(intel.tasks("15-1252.00"), [])
        self.assertEqual(intel.essential_skills("15-1252.00"), [])
        self.assertEqual(intel.technology_names("15-1252.00"), [])


# ------------------------------------------------------- service integration
class TestOccupationBrief(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "t.db"
        self.db = Database(self.path)
        seed(self.path)
        approve_all(self.path)
        self.svc = CareerService(db_path=self.path, bundle=fake_bundle())
        self.assess = AssessmentService(db_path=self.path)
        self.student_id = self.db.add_student("Sara", "sara.test@gmail.com")
        self.intel = OccupationIntel(
            make_onet_fixture(Path(self.tmp.name) / "onet"))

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

    def _snapshot(self):
        with self._sql() as c:
            return [tuple(r) for r in c.execute(
                "SELECT id, level_label, score FROM skill_proficiency"
                " ORDER BY id")]

    def _play_full_bank(self):
        sid = self.assess.start_session(self.student_id)["session_id"]
        for _ in range(N_QUESTIONS):
            q = self.assess.get_next_question(sid)
            self.assess.submit_answer(sid, q["question_id"],
                                      correct_answer_for(q))
        self.assess.complete_session(sid)

    def test_unknown_occupation_raises_service_error(self):
        with self.assertRaises(ServiceError):
            self.svc.occupation_brief(self.student_id, "Astronaut",
                                      intel=self.intel)

    def test_brief_returns_tasks_and_gap_for_assessed_student(self):
        self._play_full_bank()                            # python -> assessed
        self.db.set_student_skills(self.student_id, {"python": 5, "sql": 2})
        brief = self.svc.occupation_brief(self.student_id, "Software Engineer",
                                          intel=self.intel)

        self.assertEqual(brief["soc_code"], "15-1252.00")
        self.assertEqual(brief["tasks"],
                         self.intel.tasks("15-1252.00"))
        self.assertTrue(brief["onet_files_available"])
        gap = brief["technology_gap"]
        by_tool = {m["tool"]: m for m in gap["matched"]}
        # python is matched with the MEASURED level (evidence wins: 4, not 5)
        self.assertIn("Python", by_tool)
        self.assertEqual(by_tool["Python"]["source"], "assessed")
        self.assertEqual(by_tool["Python"]["level"], 4)
        # sql is matched as a declared claim only
        self.assertEqual(by_tool["SQL"]["source"], "declared")
        self.assertTrue(all(isinstance(m, str) for m in gap["missing"]))

    def test_declared_only_student_gets_declared_sources(self):
        self.db.set_student_skills(self.student_id, {"python": 5})
        brief = self.svc.occupation_brief(self.student_id, "Software Engineer",
                                          intel=self.intel)
        by_tool = {m["tool"]: m for m in brief["technology_gap"]["matched"]}
        self.assertEqual(by_tool["Python"]["source"], "declared")
        self.assertEqual(by_tool["Python"]["level"], 5)

    def test_brief_never_mutates_evidence(self):
        self._play_full_bank()
        before = self._snapshot()
        self.svc.occupation_brief(self.student_id, "Software Engineer",
                                  intel=self.intel)
        self.assertEqual(self._snapshot(), before,
                         "occupation_brief wrote to evidence!")

    def test_brief_requires_existing_student(self):
        with self.assertRaises(ServiceError):
            self.svc.occupation_brief(999999, "Software Engineer",
                                      intel=self.intel)

    # ------------------------------------------------------ real O*NET data
    @unittest.skipUnless((ONET_DIR / "software_skills.csv").exists(),
                         "downloaded O*NET files not present (gitignored)")
    def test_real_onet_demands_python_for_developers(self):
        intel = OccupationIntel()                          # real files
        names = intel.technology_names("15-1252.00")
        self.assertIn("Python", names)                     # O*NET says hot
        self.assertTrue(intel.tasks("15-1252.00"))
        self.assertTrue(intel.essential_skills("15-1252.00"))
        self.assertLess(len(names), 400)                   # demand filter cuts


if __name__ == "__main__":
    unittest.main()
