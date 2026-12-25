"""Phase P20 ESCO cross-reference tests. Run from the project root:
python -m unittest discover -s tests -t . -v

Contract under test:
  * read-only: ESCO never writes to the database and nothing loads until
    first use; missing files -> available=False, []/None everywhere, and
    the product renders EXACTLY as before P20 (no block, no error);
  * matching is NORMALISED LITERAL ONLY (lowercase, punctuation -> space)
    — never fuzzy: "data scien" must not match "data scientist", and an
    unmatched query produces nothing instead of a guess;
  * only ESCO's OWN labels match (preferred/alt/hidden), 'optional'
    relations are excluded from 'essential skills', attribution
    (version + CC BY 4.0) travels with every cross-reference;
  * the audited zip's SHA-256 matches the constant recorded in
    SOURCES.md (provenance);
  * the occupation brief gains an 'esco' field that is None on no-match
    (backward compatible with every P10/P11 consumer).
"""
import contextlib
import csv
import hashlib
import io
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import esco  # noqa: E402
from src.services import CareerService  # noqa: E402
from tests.test_career import fake_bundle  # noqa: E402

REAL_ZIP = esco.ESCO_ZIP
REAL_FILES = esco.ESCO_EXTRACTED / "occupations_en.csv"

OCC_HEADER = "conceptUri,preferredLabel,altLabels,hiddenLabels,iscoGroup"
SKILL_HEADER = "conceptUri,preferredLabel,altLabels,hiddenLabels,skillType,reuseLevel"
REL_HEADER = "occupationUri,relationType,skillUri"
ISCO_HEADER = "code,preferredLabel"

FIXTURE_OCC = [
    "http://x/occ/1,data scientist,python data scientist,,2511",
    "http://x/occ/2,security guard,,security supervisor,5414",
]
FIXTURE_SKILL = [
    "http://x/skill/1,problem solving,solving problems,,skill/competence,sector-specific",
    "http://x/skill/2,python programming,,",  # skillType/reuseLevel empty
]
FIXTURE_REL = [
    "http://x/occ/1,essential,http://x/skill/1",
    "http://x/occ/1,optional,http://x/skill/2",   # must NEVER be returned
    "http://x/occ/2,essential,http://x/skill/2",
]
FIXTURE_ISCO = ["2511,ICT professionals", "5414,Protective services workers"]


def make_fixture(root):
    """Tiny synthetic ESCO extract (2 occupations, 2 skills)."""
    d = Path(root) / "v1.2.1"
    d.mkdir(parents=True, exist_ok=True)
    (d / "occupations_en.csv").write_text(
        OCC_HEADER + "\n" + "\n".join(FIXTURE_OCC) + "\n", encoding="utf-8")
    (d / "skills_en.csv").write_text(
        SKILL_HEADER + "\n" + "\n".join(FIXTURE_SKILL) + "\n",
        encoding="utf-8")
    (d / "occupationSkillRelations_en.csv").write_text(
        REL_HEADER + "\n" + "\n".join(FIXTURE_REL) + "\n", encoding="utf-8")
    (d / "ISCOGroups_en.csv").write_text(
        ISCO_HEADER + "\n" + "\n".join(FIXTURE_ISCO) + "\n",
        encoding="utf-8")
    return d


class _FixtureBase(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = make_fixture(self.tmp.name)
        esco.reset_cache(self.dir)
        self.addCleanup(esco.reset_cache, self.dir)


class TestUnavailable(_FixtureBase):

    def test_missing_files_report_unavailable_and_return_nothing(self):
        empty = Path(self.tmp.name) / "does-not-exist"
        st = esco.status(empty)
        self.assertFalse(st["available"])
        self.assertEqual(st["occupations"], 0)
        self.assertEqual(st["skills"], 0)
        self.assertEqual(esco.match_occupations(["data scientist"], empty), [])
        self.assertEqual(esco.match_skills(["problem solving"], empty), [])
        self.assertEqual(
            esco.essential_skills("http://x/occ/1", empty), [])
        self.assertIsNone(esco.cross_reference("data scientist", empty))

    def test_half_downloaded_never_crashes(self):
        partial = Path(self.tmp.name) / "partial"
        partial.mkdir()
        (partial / "occupations_en.csv").write_text(
            OCC_HEADER + "\n", encoding="utf-8")     # skills file missing
        st = esco.status(partial)
        self.assertFalse(st["available"])
        self.assertEqual(esco.match_occupations(["data scientist"], partial),
                         [])


class TestNormalize(_FixtureBase):

    def test_lowercase_punctuation_and_whitespace(self):
        self.assertEqual(esco.normalize(".Net Developer"), "net developer")
        self.assertEqual(esco.normalize("  Data   Scientist "), "data scientist")
        self.assertEqual(esco.normalize("C++ / C#"), "c c")
        self.assertEqual(esco.normalize(None), "")


class TestMatching(_FixtureBase):

    def test_preferred_label_match(self):
        hits = esco.match_occupations(["Data Scientist"], self.dir)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["uri"], "http://x/occ/1")
        self.assertEqual(hits[0]["preferredLabel"], "data scientist")
        self.assertEqual(hits[0]["isco_group"], "2511")
        self.assertEqual(hits[0]["isco_label"], "ICT professionals")
        self.assertEqual(hits[0]["query"], "Data Scientist")   # audit trail

    def test_alt_label_and_punctuation_insensitive(self):
        hits = esco.match_occupations(["python data scientist"], self.dir)
        self.assertEqual(hits[0]["uri"], "http://x/occ/1")
        hits = esco.match_occupations(["SECURITY SUPERVISOR"], self.dir)
        self.assertEqual(hits[0]["uri"], "http://x/occ/2")     # hidden label

    def test_never_fuzzy(self):
        # substring, prefix, extra words: all must MISS (literal only)
        for q in ("data scien", "scient", "data scientist pro",
                  "scientist", "DataScientist!"):
            self.assertEqual(esco.match_occupations([q], self.dir), [], q)

    def test_unmatched_queries_are_silent_not_guessed(self):
        out = esco.match_occupations(["Astronaut", "Data Scientist"],
                                     self.dir)
        self.assertEqual(len(out), 1)          # only the real hit
        self.assertEqual(out[0]["query"], "Data Scientist")

    def test_skill_matching_carries_type_and_reuse_level(self):
        hits = esco.match_skills(["Problem Solving"], self.dir)
        self.assertEqual(hits[0]["uri"], "http://x/skill/1")
        self.assertEqual(hits[0]["skillType"], "skill/competence")
        self.assertEqual(hits[0]["reuseLevel"], "sector-specific")
        self.assertEqual(esco.match_skills(["quantum knitting"], self.dir),
                         [])


class TestEssentialSkills(_FixtureBase):

    def test_only_essential_relations_are_returned(self):
        out = esco.essential_skills("http://x/occ/1", self.dir)
        self.assertEqual([s["label"] for s in out], ["problem solving"])
        self.assertNotIn("python programming",        # optional -> excluded
                         [s["label"] for s in out])

    def test_labels_are_resolved_and_unknown_uri_is_empty(self):
        out = esco.essential_skills("http://x/occ/2", self.dir)
        self.assertEqual(out[0]["label"], "python programming")
        self.assertEqual(esco.essential_skills("http://x/occ/999",
                                               self.dir), [])
        self.assertEqual(esco.essential_skills("", self.dir), [])


class TestCrossReference(_FixtureBase):

    def test_none_on_no_match_and_on_unavailable(self):
        self.assertIsNone(esco.cross_reference("Astronaut", self.dir))
        self.assertIsNone(
            esco.cross_reference("data scientist",
                                 Path(self.tmp.name) / "gone"))

    def test_block_carries_attribution_and_essential_skills(self):
        ref = esco.cross_reference("Data Scientist", self.dir)
        self.assertEqual(ref["preferredLabel"], "data scientist")
        self.assertEqual(ref["source"], "ESCO v1.2.1")
        self.assertEqual(ref["license"], "CC BY 4.0")
        self.assertEqual(ref["match"], "exact-name")
        self.assertEqual(ref["essential_count"], 1)
        self.assertEqual(ref["essential_skills"], ["problem solving"])
        self.assertIn("esco.ec.europa.eu", ref["source_url"])


class TestStatusAndCache(_FixtureBase):

    def test_status_counts_concepts(self):
        st = esco.status(self.dir)
        self.assertTrue(st["available"])
        self.assertEqual(st["occupations"], 2)
        self.assertEqual(st["skills"], 2)
        self.assertEqual(st["essential_relations"], 2)
        self.assertFalse(st["zip_present"])          # fixture has no zip
        self.assertEqual(st["zip_sha256"], esco.ESCO_ZIP_SHA256)

    def test_cache_reset_reproduces_identical_results(self):
        first = esco.match_occupations(["data scientist"], self.dir)
        esco.reset_cache(self.dir)
        second = esco.match_occupations(["data scientist"], self.dir)
        self.assertEqual(first, second)


@unittest.skipUnless(REAL_FILES.exists(),
                     "real ESCO extract not downloaded (manual step §3)")
class TestRealDataset(unittest.TestCase):
    """Against the audited v1.2.1 files actually on disk."""

    def test_status_matches_the_audited_dataset(self):
        st = esco.status()
        self.assertTrue(st["available"])
        self.assertEqual(st["version"], "v1.2.1")
        self.assertEqual(st["license"], "CC BY 4.0")
        self.assertTrue(3000 <= st["occupations"] <= 4000)
        self.assertTrue(13000 <= st["skills"] <= 15000)
        self.assertTrue(st["essential_relations"] >= 60000)

    @unittest.skipUnless(REAL_ZIP.exists(), "zip not present")
    def test_zip_hash_matches_the_recorded_provenance(self):
        h = hashlib.sha256(REAL_ZIP.read_bytes()).hexdigest()
        self.assertEqual(h, esco.ESCO_ZIP_SHA256)

    def test_literal_hits_and_misses_on_real_labels(self):
        hits = esco.match_occupations(["Data Scientist", "QA Engineer",
                                       "completely fake job xyz"])
        self.assertEqual(len(hits), 2)             # fake title must MISS
        labels = {h["preferredLabel"] for h in hits}
        self.assertIn("data scientist", labels)
        # no fuzzy on the real set either
        self.assertEqual(esco.match_occupations(["data scien"]), [])

    def test_real_cross_reference_has_essential_skills(self):
        ref = esco.cross_reference("Data Scientist")
        self.assertIsNotNone(ref)
        self.assertGreater(ref["essential_count"], 0)
        self.assertTrue(all(isinstance(s, str) and s
                            for s in ref["essential_skills"]))
        self.assertIsNone(esco.cross_reference("astronaut flynn"))


class TestOccupationBriefIntegration(unittest.TestCase):
    """P20 wiring: the P10 brief gains 'esco' (dict on match, None else)
    and the service still never writes evidence."""

    def setUp(self):
        from src.database import Database
        from src.seed import approve_all, seed
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "t.db"
        self.db = Database(self.path)
        seed(self.path)
        approve_all(self.path)
        self.svc = CareerService(db_path=self.path, bundle=fake_bundle())
        self.student_id = self.db.add_student("Nour", "nour.test@gmail.com")

    def _counts(self):
        c = sqlite3.connect(self.path)
        try:
            return {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                    for t in ("skill_proficiency", "assessment_evidence",
                              "ai_artifacts")}
        finally:
            c.close()

    @unittest.skipUnless(REAL_FILES.exists(),
                         "real ESCO extract not downloaded (manual step §3)")
    def test_brief_includes_esco_on_match_and_none_otherwise(self):
        before = self._counts()
        matched = self.svc.occupation_brief(self.student_id, "Data Scientist")
        self.assertIn("esco", matched)
        self.assertIsNotNone(matched["esco"])
        self.assertEqual(matched["esco"]["source"], "ESCO v1.2.1")
        self.assertEqual(matched["esco"]["license"], "CC BY 4.0")
        # O*NET side unchanged alongside the new block
        self.assertIn("technology_gap", matched)
        self.assertIn("tasks", matched)

        unmatched = self.svc.occupation_brief(self.student_id,
                                              ".Net Developer")
        self.assertIsNone(unmatched["esco"])        # no block, no guess
        self.assertEqual(self._counts(), before)    # read-only, no writes

    @unittest.skipUnless(REAL_FILES.exists(),
                         "real ESCO extract not downloaded (manual step §3)")
    def test_brief_works_when_esco_is_unavailable(self):
        # simulate a machine without the download: product must be intact
        with mock.patch.object(esco, "ESCO_EXTRACTED",
                               Path(self.tmp.name) / "missing"):
            brief = self.svc.occupation_brief(self.student_id,
                                              "Data Scientist")
        self.assertIn("esco", brief)
        self.assertIsNone(brief["esco"])
        self.assertIn("tasks", brief)              # every other field intact


class TestCli(unittest.TestCase):

    def test_report_returns_zero_and_prints_provenance(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = esco.main(["--report"])
        out = buf.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("ESCO v1.2.1", out)
        self.assertIn("CC BY 4.0", out)

    def test_report_without_data_files_says_so(self):
        buf = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(esco, "ESCO_EXTRACTED", Path(tmp) / "missing"), \
                contextlib.redirect_stdout(buf):
            code = esco.main(["--report"])
        self.assertEqual(code, 0)
        self.assertIn("extracted files not found", buf.getvalue())
        self.assertNotIn("job titles matched:", buf.getvalue())

    @unittest.skipUnless(esco.status()["available"], "ESCO files not downloaded")
    def test_report_with_data_files_counts_matches(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(esco.main(["--report"]), 0)
        self.assertIn("job titles matched:", buf.getvalue())

    def test_unknown_flag_is_usage_error(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = esco.main(["--bogus"])
        self.assertEqual(code, 2)
        self.assertIn("usage", buf.getvalue())


class TestUiStrings(unittest.TestCase):

    def test_esco_keys_exist_in_both_languages(self):
        from src.translations import TEXTS
        for lang in ("en", "ar"):
            for key in ("occ_esco_title", "occ_esco_skills",
                        "occ_esco_source"):
                text = TEXTS[lang].get(key)
                self.assertTrue(text and text.strip(), f"{lang}/{key}")


if __name__ == "__main__":
    unittest.main()
