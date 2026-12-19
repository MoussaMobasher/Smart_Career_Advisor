"""Run from the project root:  python -m unittest discover -s tests -t . -v"""
import sys
import re
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402

from config import MODEL_FILE  # noqa: E402
from src.data_processing import clean, normalize_skill, normalize_title, parse_skills  # noqa: E402
from src.database import Database  # noqa: E402
from src.services import CareerService, ServiceError, validate_email, validate_name  # noqa: E402
from src.translations import TEXTS  # noqa: E402


class TestCleaning(unittest.TestCase):
    def test_skill_normalisation(self):
        self.assertEqual(normalize_skill("  Py "), "python")
        self.assertEqual(normalize_skill("MS Excel"), "excel")
        self.assertEqual(normalize_skill(None), "")
        self.assertEqual(normalize_skill("x"), "")
        self.assertEqual(normalize_skill(".NET"), ".net")           # leading dot is kept
        self.assertEqual(normalize_skill("Python."), "python")
        self.assertEqual(normalize_skill("US Citizenship"), "")     # not a skill
        self.assertEqual(normalize_skill("Data"), "")               # too generic

    def test_blocklist_removes_non_skills(self):
        for bad in ["401k", "401(k) plan", "401K Plan", "health insurance", "dental insurance",
                    "US Citizenship", "security clearance", "top secret clearance",
                    "bachelor's degree", "years of experience", "full time", "paid time off",
                    "we offer a very long sentence that is not a skill",
                    "Diversity and Inclusion", "inclusion", "Paid Parental Leave", "Parental Leave",
                    "Relocation to Madison WI", "Ability to meet deadlines", "ability to work independently",
                    "Bachelors in Computer Science", "IT experience", "Handson experience",
                    "Equal Employment Opportunity", "Flexible work hours", "Authorization", "IT",
                    "Policies and Procedures"]:
            self.assertEqual(normalize_skill(bad), "", msg=bad)

    def test_blocklist_keeps_real_skills(self):
        for good in ["python", "sql", "ci/cd", "3d modeling", "5g", "ux design", "c++", "c#",
                     ".net", "node.js", "customer experience", "power bi", "machine learning",
                     "project management", "equity research", "object-oriented programming",
                     "go", "s3", "f5", "ec2", "ai", "ux", "c/c++", "user experience",
                     "security policies", "group policy", "policy compliance",
                     "software development life cycle", "supervisory experience"]:
            self.assertEqual(normalize_skill(good), good, msg=good)
        self.assertEqual(normalize_skill("Verbal and Written Communication"), "communication")
        self.assertEqual(normalize_skill("Amazon Web Services AWS"), "aws")
        self.assertEqual(parse_skills("Python, 401k, 401(k) plan, SQL, Health Insurance"), ["python", "sql"])

    def test_parse_skills(self):
        self.assertEqual(parse_skills("SQL, python; Python | excel"), ["excel", "python", "sql"])
        self.assertEqual(parse_skills(float("nan")), [])

    def test_title(self):
        self.assertEqual(normalize_title("Senior Data Analyst (Remote) - NYC"), "Data Analyst")
        self.assertEqual(normalize_title("Front-End Developer"), "Frontend Developer")
        self.assertEqual(normalize_title("Software Developer"), "Software Engineer")
        self.assertEqual(normalize_title("Sr. Software Engineer"), "Software Engineer")
        self.assertEqual(normalize_title("Jr. Data Analyst"), "Data Analyst")
        self.assertEqual(normalize_title(".NET Developer"), ".Net Developer")      # keeps the dot

    def test_clean_removes_bad_rows(self):
        from itertools import combinations
        names = ["sql", "python", "excel", "power bi", "tableau", "statistics", "pandas"]
        rows = [{"title_raw": "Data Analyst", "skills_raw": ", ".join(c)}
                for c in combinations(names, 3)]            # 35 unique postings
        rows += [{"title_raw": None, "skills_raw": "sql"},
                 {"title_raw": "Data Analyst", "skills_raw": None}]
        import src.data_processing as dp
        old_min, dp.MIN_SKILL_COUNT = dp.MIN_SKILL_COUNT, 5   # small test data
        try:
            out, stats = clean(pd.DataFrame(rows))
        finally:
            dp.MIN_SKILL_COUNT = old_min
        self.assertEqual(out["job_title"].nunique(), 1)
        self.assertFalse(out["skills"].isna().any())
        self.assertGreater(stats["raw_rows"], stats["final_rows"])


class TestValidation(unittest.TestCase):
    def test_names(self):
        self.assertEqual(validate_name("  Moussa 2 "), "Moussa 2")
        self.assertEqual(validate_name("موسى أحمد"), "موسى أحمد")
        for bad in ["12", "", "  ", "a", "1234567", "!!"]:
            with self.assertRaises(ServiceError, msg=bad):
                validate_name(bad)

    def test_emails_ok(self):
        for ok in ["mossapw0@gmail.com", "Ali.Hassan@Outlook.com", "x_y@hotmail.com",
                   "student@cs.cu.edu.eg", "me@yahoo.com", "ali+x@gmail.com",
                   "ab@gmail.com", "a@outlook.sa", "student@university.edu.sa"]:
            self.assertEqual(validate_email(ok), ok.lower())

    def test_emails_bad(self):
        for bad in ["abc", "a@b", "a@@gmail.com", ".ali123@gmail.com",
                    "ali..x@gmail.com", "ali@x.com", "ali.@gmail.com"]:
            with self.assertRaises(ServiceError, msg=bad):
                validate_email(bad)
        with self.assertRaises(ServiceError) as cm:
            validate_email("someone@randomsite.com")
        self.assertEqual(str(cm.exception), "email_domain")


class TestTranslations(unittest.TestCase):
    def test_static_ui_translation_keys_exist_in_both_languages(self):
        root = Path(__file__).resolve().parents[1]
        app_source = (root / "app.py").read_text(encoding="utf-8")
        analysis_source = (root / "src" / "analysis.py").read_text(encoding="utf-8")
        keys = set(re.findall(r"\btr\([\"']([^\"']+)[\"']\)", app_source))
        keys.update(re.findall(r"\bt\(lang,\s*[\"']([^\"']+)[\"']\)", app_source))
        keys.update(re.findall(r"\bt\(lang,\s*[\"']([^\"']+)[\"']\)", analysis_source))
        keys.update("p_" + key for key in ("home", "journey", "results", "roadmap", "admin",
                                             "register", "skills", "interests", "paths", "plan", "dashboard"))
        keys.update("skill_group_" + suffix for suffix in
                    ("programming", "data", "cloud", "web", "security", "design",
                     "testing", "soft_skills", "other"))
        for language in ("ar", "en"):
            missing = keys - set(TEXTS[language])
            self.assertFalse(missing, f"{language} is missing: {sorted(missing)}")


class TestDatabase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "t.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_student_crud(self):
        sid = self.db.add_student("Ali", "A@x.com", "CS", "en")
        self.assertEqual(self.db.get_student(sid)["email"], "a@x.com")
        with self.assertRaises(ValueError):
            self.db.add_student("Ali2", "a@x.com")
        self.db.update_student(sid, name="Ali B")
        self.assertEqual(self.db.get_student(sid)["name"], "Ali B")
        self.db.set_student_skills(sid, {"python": 4, "sql": 2})
        self.assertEqual(self.db.get_student_skills(sid), {"python": 4, "sql": 2})
        self.db.set_student_interests(sid, ["data"])
        self.assertEqual(self.db.get_student_interests(sid), ["data"])
        self.db.set_learning_progress(sid, "python", True)
        self.assertEqual(self.db.get_learning_progress(sid), {"python"})
        self.db.set_learning_progress(sid, "python", False)
        self.assertEqual(self.db.get_learning_progress(sid), set())
        self.assertTrue(self.db.delete_student(sid))
        self.assertIsNone(self.db.get_student(sid))
        self.assertEqual(self.db.get_student_skills(sid), {})

    def test_invalid_level_rejected(self):
        sid = self.db.add_student("Ali", "a@x.com")
        with self.assertRaises(Exception):
            self.db.set_student_skills(sid, {"python": 9})


@unittest.skipUnless(MODEL_FILE.exists(), "model not trained yet (run python run_pipeline.py)")
class TestSystem(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.svc = CareerService(db_path=Path(self.tmp.name) / "t.db")
        self.student = self.svc.register_student("Sara", "sara.test@gmail.com", "secret123", "Computer Science", "en")

    def tearDown(self):
        self.tmp.cleanup()

    def test_validation(self):
        with self.assertRaises(ServiceError):
            self.svc.register_student("", "a@gmail.com", "secret123")
        with self.assertRaises(ServiceError):
            self.svc.register_student("Ali", "not-an-email", "secret123")
        with self.assertRaises(ServiceError):
            self.svc.register_student("Ali", "ali.hassan@gmail.com", "123")  # short
        with self.assertRaises(ServiceError):
            self.svc.save_skills(self.student["id"], {})
        with self.assertRaises(ServiceError):
            self.svc.save_skills(self.student["id"], {"  ": 3})
        with self.assertRaises(ServiceError):
            self.svc.run_assessment(self.student["id"])      # no skills yet
        with self.assertRaises(ServiceError):
            self.svc.run_assessment(99999)                   # unknown student

    def test_duplicate_email_is_rejected_not_logged_in(self):
        with self.assertRaises(ServiceError) as cm:
            self.svc.register_student("Someone Else", "SARA.TEST@gmail.com", "other-pass")
        self.assertEqual(str(cm.exception), "email_exists")
        self.assertEqual(len(self.svc.db.list_students()), 1)

    def test_password_confirmation(self):
        with self.assertRaises(ServiceError) as cm:
            self.svc.register_student("Omar Ali", "omar.ali@gmail.com", "secret123", password_confirm="secret124")
        self.assertEqual(str(cm.exception), "password_mismatch")
        self.assertEqual(len(self.svc.db.list_students()), 1)          # nothing was saved
        ok = self.svc.register_student("Omar Ali", "omar.ali@gmail.com", "secret123", password_confirm="secret123")
        self.assertEqual(ok["name"], "Omar Ali")

    def test_login(self):
        ok = self.svc.login("SARA.TEST@gmail.com", "secret123")
        self.assertEqual(ok["id"], self.student["id"])
        for email, pw in [("sara.test@gmail.com", "wrong-pass"), ("nobody.here@gmail.com", "secret123"),
                          ("sara.test@gmail.com", "")]:
            with self.assertRaises(ServiceError) as cm:
                self.svc.login(email, pw)
            self.assertEqual(str(cm.exception), "login_failed")

    def test_password_is_hashed_and_hidden(self):
        self.assertNotIn("password_hash", self.student)
        self.assertNotIn("password_hash", self.svc.db.list_students()[0])
        stored = self.svc.db.get_password_hash("sara.test@gmail.com")
        self.assertNotIn("secret123", stored)
        self.assertTrue(stored.startswith("pbkdf2$"))

    def test_full_cycle(self):
        sid = self.student["id"]
        skill = self.svc.bundle["all_skills"][0]
        with self.assertRaises(ServiceError) as cm:                 # free text is rejected
            self.svc.save_skills(sid, {skill: 4, "totally unknown skill": 3})
        self.assertEqual(str(cm.exception), "unknown_skill")
        self.svc.save_skills(sid, {skill: 4})
        self.svc.save_interests(sid, ["data"])
        res = self.svc.run_assessment(sid)
        recs = res["recommendations"]
        self.assertEqual(len(recs), 3)
        scores = [r["score"] for r in recs]
        self.assertEqual(scores, sorted(scores, reverse=True))
        for r in recs:
            self.assertTrue(0 <= r["score"] <= 100)
            self.assertTrue(0 <= r["coverage"] <= 100)
            self.assertTrue(0 <= r["model_prob"] <= 100)
            self.assertTrue(0 <= r["model_rank"] <= 100)
            self.assertLess(r["model_prob"], 100)   # raw probabilities are not normalized for display
        saved = self.svc.latest_results(sid)
        self.assertEqual([r["job_title"] for r in saved["recommendations"]],
                         [r["job_title"] for r in recs])
        self.assertEqual(len(self.svc.db.list_assessments(sid)), 1)

    def test_more_skills_means_higher_coverage(self):
        rec = self.svc.recommender
        job = next(iter(rec.profiles))
        top = list(rec.profiles[job])
        few = rec.recommend({top[0]: 5}, top_n=len(rec.profiles))
        many = rec.recommend({s: 5 for s in top[:10]}, top_n=len(rec.profiles))
        get = lambda lst: next(r for r in lst if r["job_title"] == job)["coverage"]  # noqa: E731
        self.assertGreater(get(many), get(few))

    def test_overview_is_live(self):
        ov = self.svc.overview()
        self.assertEqual(ov["skills"], len(self.svc.bundle["all_skills"]))
        self.assertEqual(ov["jobs"], len(self.svc.bundle["profiles"]))
        self.assertEqual(ov["students"], 1)                       # the student created in setUp
        self.assertEqual(ov["best_model"], self.svc.bundle["best_model"])
        self.assertTrue(0 <= ov["best_accuracy"] <= 1)
        self.svc.register_student("Omar Ali", "omar.ali@gmail.com", "secret123")
        self.assertEqual(self.svc.overview()["students"], 2)       # follows the database

    def test_empty_recommend(self):
        with self.assertRaises(ValueError):
            self.svc.recommender.recommend({})


if __name__ == "__main__":
    unittest.main()
