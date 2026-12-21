"""Phase P15 tests: question-bank editing (src/bank_editor.py) behind the
admin UI - same validators as seeding + review, version snapshots, and
evidence-protected deletion. Run from the project root:
python -m unittest discover -s tests -t . -v
"""
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.bank_editor import (create_question, delete_question,  # noqa: E402
                             get_question, list_questions,
                             sub_skill_options, update_question)
from src.database import Database  # noqa: E402
from src.review import approve_checked, collect  # noqa: E402
from src.seed import approve_all, seed  # noqa: E402
from src.services import CareerService, ServiceError  # noqa: E402

from tests.test_assessment import N_QUESTIONS  # noqa: E402
from tests.test_career import fake_bundle  # noqa: E402

GOOD_MCQ = {
    "options": [
        {"id": "a", "text": "choice one"},
        {"id": "b", "text": "choice two"},
        {"id": "c", "text": "choice three"},
    ],
    "answer": "b",
}


class BankBase(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "t.db"
        self.db = Database(self.path)
        seed(self.path)
        approve_all(self.path)          # start from a fully approved bank

    def _status(self, key):
        return get_question(self.path, key=key)["validation_status"]

    def _versions(self, key):
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in c.execute(
                "SELECT v.version, v.changed_by, v.note FROM "
                "question_versions v JOIN questions q ON q.id=v.question_id "
                "WHERE q.question_key=? ORDER BY v.version", (key,))]
        finally:
            c.close()

    def _row_snapshot(self):
        c = sqlite3.connect(self.path)
        try:
            return {
                "questions": [tuple(r) for r in c.execute(
                    "SELECT id, question_key, difficulty, stem, payload, "
                    "validation_status, version FROM questions "
                    "ORDER BY id")],
                "versions": [tuple(r) for r in c.execute(
                    "SELECT * FROM question_versions ORDER BY id")],
            }
        finally:
            c.close()


class TestUpdate(BankBase):

    def test_edit_resets_approved_to_draft_and_bumps_version(self):
        key = "PY-01-q01"
        self.assertEqual(self._status(key), "approved")
        outcome = update_question(self.path, key=key,
                                  stem_en="A clearer stem.", difficulty=2)
        self.assertEqual(outcome["status_before"], "approved")
        self.assertEqual(outcome["status_after"], "draft")
        self.assertEqual(outcome["version"], 2)
        q = get_question(self.path, key=key)
        self.assertEqual(q["stem"]["en"], "A clearer stem.")
        self.assertEqual(q["difficulty"], 2)
        self.assertEqual(q["validation_status"], "draft")
        self.assertEqual(q["version"], 2)

    def test_edit_records_the_pre_edit_snapshot(self):
        key = "PY-01-q01"
        before_stem = get_question(self.path, key=key)["stem"]["en"]
        update_question(self.path, key=key, stem_en="New text.")
        versions = self._versions(key)
        self.assertEqual(len(versions), 1)
        self.assertEqual(versions[0]["version"], 1)   # content of v1
        self.assertEqual(versions[0]["changed_by"], "admin_ui")
        c = sqlite3.connect(self.path)
        try:
            snap = json.loads(c.execute(
                "SELECT v.snapshot FROM question_versions v JOIN questions "
                "q ON q.id=v.question_id WHERE q.question_key=?",
                (key,)).fetchone()[0])
        finally:
            c.close()
        self.assertEqual(snap["stem"]["en"], before_stem)  # PRE-edit text
        self.assertEqual(snap["validation_status"], "approved")

    def test_schema_violation_refused_and_nothing_written(self):
        before = self._row_snapshot()
        with self.assertRaises(ValueError):
            update_question(self.path, key="PY-01-q01", difficulty=9)
        self.assertEqual(self._row_snapshot(), before)

    def test_self_check_failure_refused_and_nothing_written(self):
        # a code_output item whose expected_output does NOT match reality:
        # passes the schema validator, but the self-check runs the code
        code_keys = [i["question_key"] for i in list_questions(self.path)
                     if i["question_type"] == "code_output"]
        key = code_keys[0]
        before = self._row_snapshot()
        bad = {"code": "print(1)", "expected_output": "2", "match": "exact"}
        with self.assertRaises(ValueError) as ctx:
            update_question(self.path, key=key, payload=bad)
        self.assertIn("self-check failed", str(ctx.exception))
        self.assertEqual(self._row_snapshot(), before)

    def test_unknown_key_refused(self):
        with self.assertRaises(ValueError):
            update_question(self.path, key="NO-SUCH-KEY", stem_en="x")

    def test_editing_a_draft_keeps_it_draft(self):
        # flip one item back to draft, then edit: no status change
        c = sqlite3.connect(self.path)
        c.execute("UPDATE questions SET validation_status='draft' "
                  "WHERE question_key='PY-01-q01'")
        c.commit()
        c.close()
        outcome = update_question(self.path, key="PY-01-q01",
                                  stem_en="draft edit")
        self.assertEqual(outcome["status_before"], "draft")
        self.assertEqual(outcome["status_after"], "draft")


class TestCreate(BankBase):

    def test_creates_a_draft_with_version_snapshot(self):
        outcome = create_question(
            self.path, question_key="PY-01-q-9001", question_type="mcq",
            difficulty=2, stem_en="Which is a keyword?", payload=GOOD_MCQ)
        self.assertEqual(outcome["validation_status"], "draft")
        self.assertEqual(outcome["sub_skill_key"], "PY-01")
        q = get_question(self.path, key="PY-01-q-9001")
        self.assertEqual(q["source"], "manual")
        self.assertEqual(q["version"], 1)
        self.assertEqual(q["times_asked"], 0)
        versions = self._versions("PY-01-q-9001")
        self.assertEqual(versions[0]["note"], "created via admin UI")

    def test_new_item_is_usable_and_gateable(self):
        create_question(
            self.path, question_key="PY-01-q-9002", question_type="mcq",
            difficulty=1, stem_en="New item", payload=GOOD_MCQ)
        result = collect(self.path, status="draft")
        keys = [i["question_key"] for i in result["items"]]
        self.assertIn("PY-01-q-9002", keys)
        # the two-step gate can approve it (self-check passes): only the
        # new item is draft, the seeded 31 are already approved
        outcome = approve_checked(self.path)
        self.assertEqual(outcome["approved"], 1)

    def test_refuses_bad_prefix_duplicate_and_bad_payload(self):
        with self.assertRaises(ValueError) as ctx:
            create_question(self.path, question_key="NOPE-q-1",
                            question_type="mcq", difficulty=1,
                            stem_en="x", payload=GOOD_MCQ)
        self.assertIn("must start with", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            create_question(self.path, question_key="PY-01-q01",
                            question_type="mcq", difficulty=1,
                            stem_en="x", payload=GOOD_MCQ)
        self.assertIn("already exists", str(ctx.exception))
        before = self._row_snapshot()
        with self.assertRaises(ValueError):
            create_question(self.path, question_key="PY-01-q-9003",
                            question_type="mcq", difficulty=1,
                            stem_en="x",
                            payload={"options": GOOD_MCQ["options"][:2],
                                     "answer": "a"})   # < 3 options
        self.assertEqual(self._row_snapshot(), before,
                         "failed create must write nothing")
        self.assertEqual(len(list_questions(self.path)), N_QUESTIONS)

    def test_sub_skill_options_expose_prefixes(self):
        options = sub_skill_options(self.path)
        self.assertIn(("PY-01", dict(options)["PY-01"]), options)
        self.assertEqual(len(options), 9)


class TestDelete(BankBase):

    def test_unserved_item_deletes_with_its_history(self):
        outcome = delete_question(self.path, key="PY-01-q01")
        self.assertEqual(outcome["deleted"], "PY-01-q01")
        self.assertEqual(len(list_questions(self.path)), N_QUESTIONS - 1)
        with self.assertRaises(ValueError):
            get_question(self.path, key="PY-01-q01")
        self.assertEqual(self._versions("PY-01-q01"), [])  # cascade

    def test_served_item_refused(self):
        from src.assessment import AssessmentService
        svc = AssessmentService(db_path=self.path)
        sid = svc.start_session(self.db.add_student(
            "Del", "del.test@gmail.com"))["session_id"]
        q = svc.get_next_question(sid)          # marks the item as served
        served_key = q["question_key"]
        with self.assertRaises(ValueError) as ctx:
            delete_question(self.path, key=served_key)
        self.assertIn("REFUSED", str(ctx.exception))
        self.assertIn("reproducibility", str(ctx.exception))
        self.assertEqual(len(list_questions(self.path)), N_QUESTIONS)


class TestFacade(BankBase):

    def setUp(self):
        super().setUp()
        self.svc = CareerService(db_path=self.path, bundle=fake_bundle())

    def test_roundtrip_through_service(self):
        listed = self.svc.bank_list()
        self.assertEqual(len(listed), N_QUESTIONS)
        q = self.svc.bank_get("PY-01-q01")
        self.assertEqual(q["validation_status"], "approved")
        outcome = self.svc.bank_update("PY-01-q01", stem_en="via facade")
        self.assertEqual(outcome["status_after"], "draft")
        created = self.svc.bank_create(
            question_key="PY-02-q-9100", question_type="mcq", difficulty=3,
            stem_en="Facade item", payload=GOOD_MCQ)
        self.assertEqual(created["sub_skill_key"], "PY-02")
        deleted = self.svc.bank_delete("PY-02-q-9100")
        self.assertEqual(deleted["deleted"], "PY-02-q-9100")

    def test_errors_become_service_error(self):
        with self.assertRaises(ServiceError):
            self.svc.bank_get("NOPE")
        with self.assertRaises(ServiceError):
            self.svc.bank_update("PY-01-q01", difficulty=99)
        with self.assertRaises(ServiceError):
            self.svc.bank_create(question_key="BAD-KEY",
                                 question_type="mcq", difficulty=1,
                                 stem_en="x", payload=GOOD_MCQ)


if __name__ == "__main__":
    unittest.main()
