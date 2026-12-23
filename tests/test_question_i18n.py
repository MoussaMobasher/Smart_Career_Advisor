"""Phase P18 Arabic-translation tests. Run from the project root:
python -m unittest discover -s tests -t . -v

Contract under test:
  * a translation is AI content -> stored 'draft', never served before a
    human approves it (draft and missing are indistinguishable to learners);
  * the English payload stays the single grading source: overlays carry
    display text only, mcq option ids are identical, grading is unchanged;
  * loading is all-or-nothing AND idempotent (identical content keeps its
    status, changed content resets that row to draft);
  * approval is two-step: structural self-check first, then the flip, and
    a bad row refuses the WHOLE approval (nothing written);
  * the CLI prints EN vs AR for a human and never approves by itself.
"""
import contextlib
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.assessment import AssessmentService  # noqa: E402
from src.database import Database  # noqa: E402
from src.question_i18n import (DEFAULT_TRANSLATIONS,  # noqa: E402
                               approve_translations, load_translations,
                               served_translation, verify_translations)
from src.review import main as review_main  # noqa: E402
from src.review import review_translations  # noqa: E402
from src.seed import approve_all, seed  # noqa: E402
from src.translations import TEXTS  # noqa: E402
from tests.test_assessment import (N_QUESTIONS, SEED_QUESTIONS,  # noqa: E402
                                   correct_answer_for)

FILE_DATA = json.loads(DEFAULT_TRANSLATIONS.read_text(encoding="utf-8"))
AR_BY_KEY = {t["question_key"]: t for t in FILE_DATA["translations"]}


class _I18nBase(unittest.TestCase):
    """Seeded + approved bank, one student, no translations yet."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "t.db"
        self.db = Database(self.path)
        seed(self.path)
        approve_all(self.path)
        self.svc = AssessmentService(db_path=self.path)
        self.student_id = self.db.add_student("Nour", "nour.test@gmail.com")

    def tearDown(self):
        self.tmp.cleanup()

    @contextmanager
    def _sql(self):
        """Raw connection that ALWAYS closes (bare `with sqlite3.connect(...)`
        only manages the transaction and locks the file on Windows)."""
        c = sqlite3.connect(str(self.path))
        c.row_factory = sqlite3.Row
        try:
            yield c
        finally:
            c.close()

    def _load(self, mutate=None):
        """Load the real translation file, or a mutated copy of it."""
        if mutate is None:
            return load_translations(self.path)
        data = json.loads(DEFAULT_TRANSLATIONS.read_text(encoding="utf-8"))
        mutate(data)
        out = Path(self.tmp.name) / "mutated.json"
        out.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return load_translations(self.path, out)

    def _rows(self, status=None):
        with self._sql() as c:
            if status is None:
                rows = c.execute(
                    "SELECT * FROM question_translations").fetchall()
            else:
                rows = c.execute(
                    "SELECT * FROM question_translations WHERE status=?",
                    (status,)).fetchall()
            return [dict(r) for r in rows]

    def _corrupt_first_row(self, stem_ar):
        """Hand-corrupt one stored draft directly via SQL (bypasses the
        loader - exactly like a bad row appearing some other way)."""
        with self._sql() as c:
            c.execute(
                "UPDATE question_translations SET stem=? WHERE id = ("
                "SELECT id FROM question_translations LIMIT 1)",
                (json.dumps({"ar": stem_ar}),))
            c.commit()

    def _start(self):
        return self.svc.start_session(self.student_id,
                                      "SK-PYTHON")["session_id"]

    def _ask_until(self, sid, qtype):
        for _ in range(N_QUESTIONS):
            q = self.svc.get_next_question(sid)
            if q is None:
                break
            if q["question_type"] == qtype:
                return q
        return None


class TestLoadGate(_I18nBase):

    def test_migration_created_the_table_idempotently(self):
        Database(self.path)                      # migrations run again
        with self._sql() as c:
            cols = [r["name"] for r in c.execute(
                "PRAGMA table_info(question_translations)")]
        for col in ("id", "question_id", "lang", "stem", "overlay",
                    "status", "source", "created_at", "updated_at"):
            self.assertIn(col, cols)

    def test_real_file_loads_every_bank_question_as_draft(self):
        res = self._load()
        self.assertEqual(res["loaded"], N_QUESTIONS)
        self.assertEqual(res["new"], N_QUESTIONS)
        rows = self._rows()
        self.assertEqual(len(rows), N_QUESTIONS)
        self.assertTrue(all(r["status"] == "draft" for r in rows))
        self.assertTrue(all(r["source"] == FILE_DATA["source"] for r in rows))
        self.assertTrue(all(r["lang"] == "ar" for r in rows))
        # the file covers EXACTLY the approved bank
        self.assertEqual(set(AR_BY_KEY), set(SEED_QUESTIONS))
        # and every stored row is structurally valid vs its English question
        for item in verify_translations(self.path):
            self.assertTrue(item["ok"],
                            f"{item['question_key']}: {item['issues']}")

    def test_load_is_idempotent_and_keeps_approved_status(self):
        self._load()
        approve_translations(self.path)
        res = self._load()                       # identical content again
        self.assertEqual(res["kept"], N_QUESTIONS)
        self.assertEqual(res["updated"], 0)
        self.assertEqual(len(self._rows("approved")), N_QUESTIONS)

    def test_changed_content_resets_that_row_to_draft(self):
        self._load()
        approve_translations(self.path)

        def mutate(data):
            data["translations"][0]["stem"]["ar"] = "نص بديل بعد المراجعة"
        self._load(mutate)
        key = FILE_DATA["translations"][0]["question_key"]
        with self._sql() as c:
            row = dict(c.execute(
                "SELECT qt.status FROM question_translations qt "
                "JOIN questions q ON q.id = qt.question_id "
                "WHERE q.question_key=?", (key,)).fetchone())
        self.assertEqual(row["status"], "draft")
        self.assertEqual(len(self._rows("approved")), N_QUESTIONS - 1)

    def test_load_refuses_stem_without_arabic_and_writes_nothing(self):
        def mutate(data):
            data["translations"][0]["stem"]["ar"] = "This is English only"
        with self.assertRaises(ValueError) as ctx:
            self._load(mutate)
        self.assertIn("no Arabic", str(ctx.exception))
        self.assertEqual(self._rows(), [])        # all-or-nothing

    def test_load_refuses_mcq_option_id_mismatch(self):
        def mutate(data):
            data["translations"][0]["overlay"]["options"][0]["id"] = "z"
        with self.assertRaises(ValueError) as ctx:
            self._load(mutate)
        self.assertIn("do not match", str(ctx.exception))
        self.assertEqual(self._rows(), [])

    def test_load_refuses_answer_key_in_overlay(self):
        def mutate(data):
            data["translations"][0]["overlay"]["answer"] = "b"
        with self.assertRaises(ValueError) as ctx:
            self._load(mutate)
        self.assertIn("forbidden", str(ctx.exception))
        self.assertEqual(self._rows(), [])

    def test_load_refuses_unknown_question_key(self):
        def mutate(data):
            data["translations"][0]["question_key"] = "NOPE-q01"
        with self.assertRaises(ValueError) as ctx:
            self._load(mutate)
        self.assertIn("no such question", str(ctx.exception))
        self.assertEqual(self._rows(), [])

    def test_load_refuses_missing_explanation(self):
        def mutate(data):
            del data["translations"][1]["overlay"]["explanation"]
        with self.assertRaises(ValueError) as ctx:
            self._load(mutate)
        self.assertIn("explanation is required", str(ctx.exception))
        self.assertEqual(self._rows(), [])

    def test_load_requires_lang_ar(self):
        def mutate(data):
            data["lang"] = "en"
        with self.assertRaises(ValueError) as ctx:
            self._load(mutate)
        self.assertIn("lang must be 'ar'", str(ctx.exception))
        self.assertEqual(self._rows(), [])


class TestServingAndGrading(_I18nBase):

    def test_served_translation_unknown_question_is_none(self):
        with self._sql() as c:
            self.assertIsNone(served_translation(c, 999999))

    def test_draft_translation_is_never_served(self):
        self._load()
        q = self.svc.get_next_question(self._start())
        self.assertIsNone(q["stem_ar"])          # draft == not served
        self.assertIsNone(q["payload_ar"])
        self.assertTrue(q["stem"].get("en"))

    def test_approved_translation_is_served_with_identical_option_ids(self):
        self._load()
        approve_translations(self.path)
        q = self.svc.get_next_question(self._start())
        self.assertEqual(q["stem_ar"],
                         AR_BY_KEY[q["question_key"]]["stem"]["ar"])
        if q["question_type"] == "mcq":
            self.assertIsNotNone(q["payload_ar"])
            en_ids = [o["id"] for o in q["payload"]["options"]]
            ar_ids = [o["id"] for o in q["payload_ar"]["options"]]
            self.assertEqual(en_ids, ar_ids)
            # the English payload (grading source) is byte-identical
            self.assertEqual(
                q["payload"]["options"],
                SEED_QUESTIONS[q["question_key"]]["payload"]["options"])
        # no explanation / answer key leaks before submission, in either
        # language (same sanitization contract as English)
        self.assertNotIn("explanation", q["payload"])
        self.assertNotIn("explanation", q["payload_ar"] or {})
        self.assertNotIn("answer", q["payload"])
        self.assertNotIn("answer", q["payload_ar"] or {})

    def test_grading_is_identical_with_arabic_options(self):
        self._load()
        approve_translations(self.path)
        sid = self._start()
        q = self._ask_until(sid, "mcq")
        self.assertIsNotNone(q)
        self.assertIsNotNone(q["payload_ar"])
        # the student reads ARABIC labels; the option id is what grades
        ar_ids = [o["id"] for o in q["payload_ar"]["options"]]
        correct = correct_answer_for(q)          # from the English seed
        self.assertIn(correct, ar_ids)
        fb = self.svc.submit_answer(sid, q["question_id"], correct)
        self.assertTrue(fb["is_correct"])
        self.assertEqual(fb["score"], 1.0)
        self.assertEqual(fb["evidence"]["method"], "answer_key")

    def test_feedback_has_no_arabic_before_approval(self):
        self._load()                             # loaded but still draft
        sid = self._start()
        q = self._ask_until(sid, "mcq")
        fb = self.svc.submit_answer(sid, q["question_id"],
                                    correct_answer_for(q))
        self.assertNotIn("explanation_ar", fb["feedback"])
        self.assertNotIn("correct_answer_ar", fb["feedback"])
        self.assertTrue(fb["feedback"]["explanation"])   # English still there

    def test_feedback_carries_arabic_after_approval(self):
        self._load()
        approve_translations(self.path)
        sid = self._start()
        q = self._ask_until(sid, "mcq")
        entry = AR_BY_KEY[q["question_key"]]
        correct_id = correct_answer_for(q)
        fb = self.svc.submit_answer(sid, q["question_id"], correct_id)
        self.assertEqual(fb["feedback"]["explanation_ar"],
                         entry["overlay"]["explanation"])
        opt = next(o for o in entry["overlay"]["options"]
                   if o["id"] == correct_id)
        self.assertEqual(fb["feedback"]["correct_answer_ar"], opt["text"])
        self.assertTrue(fb["is_correct"])        # grading still English-based

    def test_question_without_translation_falls_back_to_english(self):
        self._load()
        approve_translations(self.path)
        target = FILE_DATA["translations"][0]["question_key"]
        with self._sql() as c:
            c.execute(
                "DELETE FROM question_translations WHERE question_id = ("
                "SELECT id FROM questions WHERE question_key=?)", (target,))
            c.commit()
        sid = self._start()
        found = None
        while True:
            q = self.svc.get_next_question(sid)
            if q is None:
                break
            if q["question_key"] == target:
                found = q
                break
        self.assertIsNotNone(found)
        self.assertIsNone(found["stem_ar"])      # missing == not served
        self.assertTrue(found["stem"].get("en"))


class TestApprovalGate(_I18nBase):

    def test_approve_flips_every_draft(self):
        self._load()
        res = approve_translations(self.path)
        self.assertEqual(res["approved"], N_QUESTIONS)
        self.assertEqual(len(self._rows("approved")), N_QUESTIONS)
        self.assertEqual(self._rows("draft"), [])

    def test_approve_refuses_corrupted_draft_and_flips_nothing(self):
        self._load()
        self._corrupt_first_row("No Arabic characters here")
        with self.assertRaises(ValueError) as ctx:
            approve_translations(self.path)
        self.assertIn("self-check", str(ctx.exception))
        self.assertEqual(len(self._rows("approved")), 0)   # nothing flipped
        self.assertEqual(len(self._rows("draft")), N_QUESTIONS)

    def test_verify_is_read_only(self):
        self._load()
        before = self._rows()
        verify_translations(self.path)
        verify_translations(self.path, status="draft")
        self.assertEqual(before, self._rows())


class TestReviewCli(_I18nBase):

    def _run_main(self, argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = review_main(argv)
        return code, buf.getvalue()

    def test_review_translations_prints_en_and_ar(self):
        self._load()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            res = review_translations(self.path)
        out = buf.getvalue()
        self.assertEqual(res["total"], N_QUESTIONS)
        self.assertEqual(res["with_issues"], 0)
        self.assertIn("EN:", out)
        self.assertIn("AR:", out)
        self.assertIn(FILE_DATA["translations"][0]["stem"]["ar"], out)

    def test_cli_approve_translations_reviews_then_flips(self):
        self._load()
        code, out = self._run_main(["--approve-translations",
                                    "--db", str(self.path)])
        self.assertEqual(code, 0)
        self.assertIn("EN:", out)                # two-step: review printed
        self.assertIn("approved", out)
        self.assertEqual(len(self._rows("approved")), N_QUESTIONS)

    def test_cli_approve_translations_refuses_bad_row(self):
        self._load()
        self._corrupt_first_row("still english")
        code, out = self._run_main(["--approve-translations",
                                    "--db", str(self.path)])
        self.assertEqual(code, 1)
        self.assertIn("REFUSED", out)
        self.assertEqual(len(self._rows("approved")), 0)

    def test_default_question_review_path_is_untouched(self):
        code, out = self._run_main(["--db", str(self.path)])
        self.assertEqual(code, 0)
        self.assertIn("reviewed", out)


class TestUiStrings(unittest.TestCase):

    def test_no_translation_caption_exists_in_both_languages(self):
        for lang in ("en", "ar"):
            text = TEXTS[lang].get("assess_no_translation")
            self.assertTrue(text and text.strip(), f"missing for {lang}")


class TestConfigDbOverride(unittest.TestCase):
    """SCA_DB_PATH (P18): env override so interactive UI smokes run against
    a throwaway database instead of production. app.py's _reload_backend
    re-imports config on boot, so only an ENVIRONMENT VARIABLE survives the
    reload - a patched attribute does not (that is how this was found)."""

    def test_env_override_round_trip(self):
        import importlib
        import os
        import config as config_module
        original = config_module.DB_PATH
        fake = Path(tempfile.gettempdir()) / "sca_smoke.db"
        os.environ["SCA_DB_PATH"] = str(fake)
        try:
            importlib.reload(config_module)
            self.assertEqual(config_module.DB_PATH, fake)
        finally:
            os.environ.pop("SCA_DB_PATH", None)
            importlib.reload(config_module)
        self.assertEqual(config_module.DB_PATH, original)


if __name__ == "__main__":
    unittest.main()
