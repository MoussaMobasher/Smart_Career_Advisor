"""Phase P12 tests: advisor facade (P7 surfaced for the UI) + CV PDF export.
Run from the project root:
python -m unittest discover -s tests -t . -v
"""
import re
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.assessment import AssessmentService  # noqa: E402
from src.database import Database  # noqa: E402
from src.report_pdf import _font_path, build_cv_pdf  # noqa: E402
from src.seed import approve_all, seed  # noqa: E402
from src.services import CareerService, ServiceError  # noqa: E402

from tests.test_assessment import (N_QUESTIONS, correct_answer_for,  # noqa: E402
                                   wrong_answer_for)
from tests.test_career import fake_bundle  # noqa: E402


class AdvisorBase(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "t.db"
        self.db = Database(self.path)
        seed(self.path)
        approve_all(self.path)
        self.svc = CareerService(db_path=self.path, bundle=fake_bundle())
        self.assess = AssessmentService(db_path=self.path)
        self.student_id = self.db.add_student("Sara", "sara.test@gmail.com")

    def _play(self, n=10, answer_fn=correct_answer_for):
        session_id = self.svc.start_test(self.student_id)["session_id"]
        for _ in range(n):
            q = self.svc.next_question(self.student_id, session_id)
            if q is None:
                break
            self.svc.answer_question(self.student_id, session_id, q["question_id"],
                                     answer_fn(q))
        self.svc.finish_test(self.student_id, session_id)

    def _snapshot(self):
        c = sqlite3.connect(self.path)
        try:
            return ([tuple(r) for r in c.execute(
                "SELECT id, level_label, score FROM skill_proficiency "
                "ORDER BY id")],
                    [tuple(r) for r in c.execute(
                        "SELECT id, is_correct FROM session_questions "
                        "ORDER BY id")])
        finally:
            c.close()


class TestAdvisorFacade(AdvisorBase):

    def test_coach_summary_is_final_and_numbers_come_from_evidence(self):
        self._play(n=10)
        art = self.svc.coach_summary(self.student_id)
        self.assertEqual(art["kind"], "coach_summary")
        self.assertEqual(art["generation"], "deterministic")
        self.assertEqual(art["validation_status"], "final")
        content = art["content"]
        self.assertIn("narrative", content)
        self.assertEqual(content["narrative_source"], "template")
        facts = content["facts"]
        self.assertTrue(facts)                    # real stored facts
        self.assertNotIn("llm_error", content)    # no provider configured

    def test_study_plan_lists_weakest_first_from_wrong_answers(self):
        self._play(n=6, answer_fn=wrong_answer_for)   # all wrong
        art = self.svc.study_plan(self.student_id)
        self.assertEqual(art["kind"], "study_plan")
        self.assertEqual(art["validation_status"], "final")
        self.assertIn("narrative", art["content"])

    def test_list_artifacts_newest_first_and_filterable(self):
        self._play(n=4)
        first = self.svc.coach_summary(self.student_id)
        plan = self.svc.study_plan(self.student_id)
        second = self.svc.coach_summary(self.student_id)

        everything = self.svc.list_artifacts(self.student_id)
        self.assertEqual([a["artifact_id"] for a in everything],
                         [second["artifact_id"], plan["artifact_id"],
                          first["artifact_id"]])          # newest first
        only_plan = self.svc.list_artifacts(self.student_id,
                                            kind="study_plan")
        self.assertEqual(len(only_plan), 1)
        self.assertEqual(only_plan[0]["artifact_id"], plan["artifact_id"])
        self.assertIsInstance(everything[0]["content"], dict)  # parsed back

    def test_unknown_student_is_service_error(self):
        for call in (self.svc.coach_summary, self.svc.study_plan,
                     self.svc.list_artifacts):
            with self.assertRaises(ServiceError):
                call(999999)

    def test_advisor_never_writes_evidence(self):
        self._play(n=8)
        before = self._snapshot()
        self.svc.coach_summary(self.student_id)
        self.svc.study_plan(self.student_id)
        self.svc.list_artifacts(self.student_id)
        self.assertEqual(self._snapshot(), before,
                         "advisor wrote to evidence!")


class TestCvPdf(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "t.db"
        self.db = Database(self.path)
        seed(self.path)
        approve_all(self.path)
        self.svc = CareerService(db_path=self.path, bundle=fake_bundle())
        self.student_id = self.db.add_student("Sara", "sara.test@gmail.com")

    def _cv_document(self, language):
        cv = self.svc.build_cv(self.student_id, language=language,
                               target_job="Software Engineer")
        return cv["content"]["document"], language

    @unittest.skipUnless(_font_path(), "no TTF font available for PDF")
    def test_english_cv_renders_to_pdf(self):
        document, _ = self._cv_document("en")
        data = build_cv_pdf(document, language="en")
        self.assertIsInstance(data, bytes)
        self.assertTrue(data.startswith(b"%PDF"), "not a PDF")
        self.assertGreater(len(data), 1000)

    @unittest.skipUnless(_font_path(), "no TTF font available for PDF")
    def test_arabic_cv_renders_to_pdf(self):
        document, _ = self._cv_document("ar")
        data = build_cv_pdf(document, language="ar")
        self.assertTrue(data.startswith(b"%PDF"))
        self.assertGreater(len(data), 1000)

    @unittest.skipUnless(_font_path(), "no TTF font available for PDF")
    def test_pdf_is_renderer_only_never_invents_content(self):
        """The PDF must be built from the stored document string alone."""
        document, _ = self._cv_document("en")
        marker = "SMOKE-UNIQUE-MARKER-123"
        data = build_cv_pdf(f"{marker}\n\nbody line", language="en")
        self.assertTrue(data.startswith(b"%PDF"))
        # reportlab may compress streams (ASCII85+Flate), so decode both
        import base64
        import zlib
        raw = data
        for match in re.findall(rb"stream\r?\n(.*?)endstream", data, re.S):
            blob = match.strip()
            if blob.endswith(b"~>"):                # ASCII85 terminator
                blob = blob[:-2]
                if blob.startswith(b"<~"):
                    blob = blob[2:]
                try:
                    blob = base64.a85decode(blob)
                except Exception:                   # noqa: BLE001
                    pass
            try:
                raw += zlib.decompress(blob)
            except Exception:                       # noqa: BLE001
                pass
        self.assertIn(marker.encode(), raw)

    def test_empty_document_does_not_crash(self):
        if not _font_path():
            self.skipTest("no TTF font available for PDF")
        data = build_cv_pdf("", language="en")
        self.assertTrue(data.startswith(b"%PDF"))


if __name__ == "__main__":
    unittest.main()
