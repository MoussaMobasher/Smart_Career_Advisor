"""Phase P8 career-intelligence tests. Run from the project root:
python -m unittest discover -s tests -t . -v
"""
import csv
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import OCCUPATION_MAPPING, ONET_DIR  # noqa: E402
from src.assessment import AssessmentService  # noqa: E402
from src.career import (LEVEL_TO_SCALE, CareerIntelligence,  # noqa: E402
                        assessed_skill_levels, load_occupation_mapping,
                        merge_skill_sources, normalize_title)
from src.database import Database  # noqa: E402
from src.recommender import Recommender  # noqa: E402
from src.scoring import INSUFFICIENT, ProficiencyEngine  # noqa: E402
from src.seed import approve_all, seed  # noqa: E402
from src.services import CareerService, ServiceError  # noqa: E402

from tests.test_assessment import N_QUESTIONS, correct_answer_for  # noqa: E402


# --------------------------------------------------------------- fixtures
import numpy as np


def setUpModule():
    # Trusted reference solutions only: opt in to the local runner explicitly.
    from unittest import mock
    from src.sandbox import run_code
    patcher = mock.patch("src.assessment.student_code_runner", return_value=run_code)
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


class FakePipeline:
    """Deterministic stand-in for the trained model (no sklearn in tests)."""

    def __init__(self, classes):
        self.classes_ = list(classes)

    def predict_proba(self, texts):
        p = 1.0 / len(self.classes_)
        return np.array([[p] * len(self.classes_) for _ in texts])


def fake_bundle():
    profiles = {
        "Backend Developer": {"python": 0.7, "sql": 0.3},
        "Data Scientist": {"python": 0.5, "machine learning": 0.5},
    }
    return {
        "pipeline": FakePipeline(list(profiles)),
        "profiles": profiles,
        "all_skills": ["python", "sql", "machine learning"],
        "job_counts": {job: 100 for job in profiles},
        "metrics": [], "best_model": "fake", "data_source": "fake",
    }


def profile_with(level):
    return {"skill": {"level_label": level, "score": 0.9, "confidence": 0.7,
                      "evidence_coverage": 0.8},
            "sub_skills": []}


# ------------------------------------------------------------------- pure
class TestLevelMapping(unittest.TestCase):

    def test_documented_bands(self):
        self.assertEqual(LEVEL_TO_SCALE, {"beginner": 1, "developing": 2,
                                          "intermediate": 3, "advanced": 4})

    def test_each_level_maps(self):
        for level, expected in LEVEL_TO_SCALE.items():
            got = assessed_skill_levels(profile_with(level))
            self.assertEqual(got, {"python": expected})

    def test_insufficient_and_missing_contribute_nothing(self):
        self.assertEqual(assessed_skill_levels(profile_with(INSUFFICIENT)), {})
        self.assertEqual(assessed_skill_levels({"skill": None,
                                                "sub_skills": []}), {})
        self.assertEqual(assessed_skill_levels({}), {})
        self.assertEqual(assessed_skill_levels(None), {})

    def test_unknown_skill_key_and_model_gate(self):
        self.assertEqual(
            assessed_skill_levels(profile_with("advanced"),
                                  skill_key="SK-NOPE"), {})
        # model does not know python -> no contribution (no guessing)
        self.assertEqual(
            assessed_skill_levels(profile_with("advanced"),
                                  known_skills={"sql"}), {})
        self.assertEqual(
            assessed_skill_levels(profile_with("advanced"),
                                  known_skills={"python"}), {"python": 4})

    def test_merge_assessment_overrides_self_report(self):
        merged = merge_skill_sources({"python": 4}, {"python": 5, "sql": 2})
        self.assertEqual(merged, {"python": 4, "sql": 2})   # evidence wins

    def test_merge_empty_assessed_is_legacy_noop(self):
        legacy = {"python": 5, "sql": 2}
        self.assertEqual(merge_skill_sources({}, legacy), legacy)
        self.assertEqual(merge_skill_sources(None, None), {})

    def test_merge_does_not_mutate_inputs(self):
        assessed, reported = {"python": 4}, {"python": 5, "sql": 2}
        merge_skill_sources(assessed, reported)
        self.assertEqual(reported, {"python": 5, "sql": 2})


# ----------------------------------------------------------- mapping/enrich
class TestMappingAndEnrichment(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.mapping_path = self.root / "occupation_mapping.csv"
        with open(self.mapping_path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["our_title", "onet_soc_code", "onet_title",
                        "confidence", "note", "source", "retrieved"])
            w.writerow(["Backend Developer", "15-1252.00", "Software Developers",
                        "high", "", "O*NET", "2026-12-20"])
            w.writerow(["Security Officer", "33-9032.00", "Security Guards",
                        "low", "DATA QUALITY: likely physical security guard",
                        "O*NET", "2026-12-20"])
            w.writerow(["Broken Row", "", "", "", "", "", ""])   # no code: skip

    def tearDown(self):
        self.tmp.cleanup()

    def _onet_dir(self, with_file=True):
        d = self.root / "onet"
        d.mkdir(exist_ok=True)
        if with_file:
            with open(d / "occupation_data.csv", "w", newline="",
                      encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["O*NET-SOC Code", "Title", "Description"])
                w.writerow(["15-1252.00", "Software Developers",
                            "Research, design, and develop software."])
        return d

    def test_normalize_title(self):
        self.assertEqual(normalize_title("  Backend   Developer "),
                         "backend developer")
        self.assertEqual(normalize_title(None), "")

    def test_load_mapping_skips_broken_rows(self):
        mapping = load_occupation_mapping(self.mapping_path)
        self.assertEqual(len(mapping), 2)                    # broken row skipped
        self.assertEqual(mapping["backend developer"]["onet_soc_code"],
                         "15-1252.00")
        self.assertEqual(mapping["backend developer"]["confidence"], "high")

    def test_missing_mapping_file_yields_empty_not_crash(self):
        self.assertEqual(load_occupation_mapping(self.root / "nope.csv"), {})

    def test_enrich_attaches_onet_with_description(self):
        intel = CareerIntelligence(self.mapping_path, self._onet_dir())
        recs = [{"job_title": "Backend Developer", "score": 80.0}]
        intel.enrich(recs)
        onet = recs[0]["onet"]
        self.assertEqual(onet["onet_soc_code"], "15-1252.00")
        self.assertEqual(onet["onet_title"], "Software Developers")
        self.assertIn("develop software", onet["description"])

    def test_enrich_keeps_data_quality_notes_verbatim(self):
        intel = CareerIntelligence(self.mapping_path, self._onet_dir())
        recs = [{"job_title": "Security Officer", "score": 50.0}]
        intel.enrich(recs)
        self.assertEqual(recs[0]["onet"]["confidence"], "low")
        self.assertIn("DATA QUALITY", recs[0]["onet"]["note"])

    def test_unknown_job_gets_none_not_fiction(self):
        intel = CareerIntelligence(self.mapping_path, self._onet_dir())
        recs = [{"job_title": "Space Cowboy", "score": 10.0}]
        intel.enrich(recs)
        self.assertIsNone(recs[0]["onet"])

    def test_missing_onet_dir_degrades_to_description_none(self):
        intel = CareerIntelligence(self.mapping_path, self.root / "absent")
        recs = [{"job_title": "Backend Developer", "score": 80.0}]
        intel.enrich(recs)                                     # must not crash
        self.assertEqual(recs[0]["onet"]["onet_soc_code"], "15-1252.00")
        self.assertIsNone(recs[0]["onet"]["description"])

    def test_enrich_never_touches_scores(self):
        intel = CareerIntelligence(self.mapping_path, self._onet_dir())
        recs = [{"job_title": "Backend Developer", "score": 80.0,
                 "coverage": 71.5}]
        intel.enrich(recs)
        self.assertEqual(recs[0]["score"], 80.0)
        self.assertEqual(recs[0]["coverage"], 71.5)

    # --------------------------------------------------- real committed data
    @unittest.skipUnless(OCCUPATION_MAPPING.exists(),
                         "occupation_mapping.csv not present")
    def test_real_mapping_covers_dataset_jobs(self):
        mapping = load_occupation_mapping()
        self.assertGreaterEqual(len(mapping), 30)
        self.assertIn("backend developer", mapping)
        self.assertIn("software engineer", mapping)

    @unittest.skipUnless((ONET_DIR / "occupation_data.csv").exists(),
                         "downloaded O*NET files not present (gitignored)")
    def test_real_onet_description_lookup(self):
        intel = CareerIntelligence()
        rec = intel.enrich_one({"job_title": "Software Engineer"})
        self.assertEqual(rec["onet"]["onet_soc_code"], "15-1252.00")
        self.assertTrue(rec["onet"]["description"])


# ----------------------------------------------------------- service glue
class TestCareerServiceIntegration(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "t.db"
        self.db = Database(self.path)
        seed(self.path)
        approve_all(self.path)
        self.svc = CareerService(db_path=self.path, bundle=fake_bundle())
        self.assess = AssessmentService(db_path=self.path)
        self.engine = ProficiencyEngine(db_path=self.path)
        self.student_id = self.db.add_student("Sara", "sara.test@gmail.com")

    def tearDown(self):
        self.tmp.cleanup()

    def _play_full_bank_correct(self):
        sid = self.assess.start_session(self.student_id)["session_id"]
        for _ in range(N_QUESTIONS):
            q = self.assess.get_next_question(sid)
            self.assess.submit_answer(sid, q["question_id"],
                                      correct_answer_for(q))
        self.assess.complete_session(sid)

    def _direct_recommender(self):
        return Recommender(fake_bundle())

    # ------------------------------------------------------------ legacy path
    def test_student_without_profile_keeps_legacy_input(self):
        self.svc.save_skills(self.student_id, {"python": 5, "sql": 2})
        self.assertEqual(self.svc.assessed_skills(self.student_id), {})

        result = self.svc.run_assessment(self.student_id)
        expected = self._direct_recommender().recommend(
            {"python": 5, "sql": 2}, [], "", 3)
        got = [(r["job_title"], r["score"]) for r in result["recommendations"]]
        want = [(r["job_title"], r["score"]) for r in expected]
        self.assertEqual(got, want)          # legacy scores unchanged
        for rec in result["recommendations"]:
            self.assertIn("onet", rec)       # additive key only

    def test_no_skills_and_no_profile_still_raises(self):
        with self.assertRaises(ServiceError):
            self.svc.run_assessment(self.student_id)

    # ---------------------------------------------------------- evidence path
    def test_profile_level_overrides_self_report(self):
        self._play_full_bank_correct()               # rollup -> advanced
        self.svc.save_skills(self.student_id, {"python": 5, "sql": 2})

        self.assertEqual(self.svc.assessed_skills(self.student_id),
                         {"python": 4})              # conservative: <= 4
        result = self.svc.run_assessment(self.student_id)

        expected_evidence = self._direct_recommender().recommend(
            {"python": 4, "sql": 2}, [], "", 3)
        got = [(r["job_title"], r["score"]) for r in result["recommendations"]]
        want = [(r["job_title"], r["score"]) for r in expected_evidence]
        self.assertEqual(got, want)                  # merged input was python=4

        expected_self = self._direct_recommender().recommend(
            {"python": 5, "sql": 2}, [], "", 3)
        self.assertNotEqual(got, [(r["job_title"], r["score"])
                                  for r in expected_self],
                            "self-report must NOT win over evidence")

    def test_insufficient_profile_contributes_nothing(self):
        sid = self.assess.start_session(self.student_id)["session_id"]
        q = self.assess.get_next_question(sid)
        self.assess.submit_answer(sid, q["question_id"], correct_answer_for(q))
        self.assess.complete_session(sid)
        profile = self.engine.get_profile(self.student_id, "SK-PYTHON")
        self.assertEqual(profile["skill"]["level_label"], INSUFFICIENT)

        self.assertEqual(self.svc.assessed_skills(self.student_id), {})
        self.svc.save_skills(self.student_id, {"python": 5})
        result = self.svc.run_assessment(self.student_id)   # legacy input
        expected = self._direct_recommender().recommend({"python": 5}, [], "", 3)
        self.assertEqual(
            [(r["job_title"], r["score"]) for r in result["recommendations"]],
            [(r["job_title"], r["score"]) for r in expected])

    def test_enriched_recommendation_round_trips_through_db(self):
        self.svc.save_skills(self.student_id, {"python": 5, "sql": 2})
        result = self.svc.run_assessment(self.student_id)
        rows = self.svc.latest_results(self.student_id)
        self.assertEqual(rows["assessment_id"], result["assessment_id"])
        for rec in rows["recommendations"]:
            self.assertIn("onet", rec)               # survives JSON storage
        # real committed mapping knows this dataset job
        enriched = [r for r in rows["recommendations"] if r["onet"]]
        self.assertTrue(enriched, "expected at least one mapped occupation")
        self.assertTrue(all("onet_soc_code" in r["onet"]
                            for r in enriched))

    def test_assessed_skills_requires_existing_student(self):
        with self.assertRaises(ServiceError):
            self.svc.assessed_skills(999999)


if __name__ == "__main__":
    unittest.main()
