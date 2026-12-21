"""Phase P15: question-bank editing (create / update / delete) for the admin
UI, gated by the SAME validators as seeding and the review gate.

Rules enforced here (never in the UI alone):
  * every write must pass `seed.validate_question` (schema) AND
    `review.verify_question` (the automated self-check that runs stored
    answers through their own graders). A refusal raises ValueError and
    writes NOTHING.
  * editing content of an approved/reviewed item RESETS it to 'draft':
    human approval covered the old text, not the new one. The item must
    pass the two-step review gate again before it can be served.
  * every update records the pre-edit row in `question_versions` (the
    audit table shipped unused since migration 001), with changed_by and
    an optional note; `version` on the questions row is bumped.
  * delete is REFUSED while the item has been served in any session
    (session_questions rows exist) - answered evidence must stay
    reproducible.
  * create always starts at validation_status='draft', source='manual'.

All functions are plain + take an explicit path; CareerService wraps them
(ValueError -> ServiceError). CLI-free by design: the UI is the caller.
"""
import json
import sqlite3
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import DB_PATH  # noqa: E402
from src.review import verify_question  # noqa: E402
from src.seed import validate_question  # noqa: E402

CONTENT_STATUSES = ("approved", "reviewed")   # any edit -> back to draft


def _connect(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _as_dict(value, default=None):
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value) if value else None
    except (TypeError, ValueError):
        parsed = None
    return parsed if isinstance(parsed, dict) else (default or {})


def _opt(row, key):
    """Optional column for sqlite3.Row AND dict (Row has no .get)."""
    return row[key] if key in row.keys() else None


def _row_out(row, times_asked=0):
    return {
        "id": row["id"],
        "question_key": row["question_key"],
        "question_type": row["question_type"],
        "difficulty": row["difficulty"],
        "stem": _as_dict(row["stem"]),
        "payload": _as_dict(row["payload"]),
        "validation_status": row["validation_status"],
        "source": _opt(row, "source"),
        "generated_by": _opt(row, "generated_by"),
        "version": row["version"],
        "sub_skill_key": row["sub_skill_key"] if "sub_skill_key" in row.keys()
        else None,
        "times_asked": times_asked,
    }


def _fetch(conn, key):
    row = conn.execute(
        "SELECT q.*, ss.sub_skill_key FROM questions q "
        "JOIN sub_skills ss ON ss.id = q.sub_skill_id "
        "WHERE q.question_key=?", (key,)).fetchone()
    if row is None:
        raise ValueError(f"unknown question_key {key!r}")
    return row


def _times_asked(conn, question_id):
    return conn.execute(
        "SELECT COUNT(*) AS c FROM session_questions "
        "WHERE question_id=?", (question_id,)).fetchone()["c"]


def _check(conn, merged, sub_skill_key):
    """Both gates; raises ValueError (writes nothing)."""
    validate_question(merged, sub_skill_key)          # schema (SeedError)
    issues = verify_question(merged["question_type"], merged["payload"])
    if issues:
        raise ValueError("self-check failed: " + "; ".join(issues))


def _snapshot(conn, row, changed_by, note, version):
    # OR IGNORE: the creation snapshot already holds version 1's content
    conn.execute(
        "INSERT OR IGNORE INTO question_versions(question_id, version, "
        "snapshot, changed_by, note) VALUES (?,?,?,?,?)",
        (row["id"], version, json.dumps({
            "question_key": row["question_key"],
            "question_type": row["question_type"],
            "difficulty": row["difficulty"],
            "stem": _as_dict(row["stem"]),
            "payload": _as_dict(row["payload"]),
            "validation_status": row["validation_status"],
            "source": _opt(row, "source"),
            "generated_by": _opt(row, "generated_by"),
            "version": row["version"],
        }, ensure_ascii=False), changed_by, note))


# ------------------------------------------------------------------ reads
def list_questions(path=DB_PATH):
    """Lightweight index for pickers (NO grader execution)."""
    conn = _connect(path)
    try:
        rows = conn.execute(
            "SELECT q.id, q.question_key, q.question_type, q.difficulty, "
            "q.validation_status, q.version, ss.sub_skill_key, "
            "(SELECT COUNT(*) FROM session_questions sq "
            " WHERE sq.question_id = q.id) AS times_asked "
            "FROM questions q JOIN sub_skills ss ON ss.id = q.sub_skill_id "
            "ORDER BY q.question_key").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_question(path=DB_PATH, key=None):
    conn = _connect(path)
    try:
        row = _fetch(conn, key)
        return _row_out(row, _times_asked(conn, row["id"]))
    finally:
        conn.close()


def sub_skill_options(path=DB_PATH):
    """(key, name) pairs for the create form (question_key must start with
    one of them - same rule the seeder enforces)."""
    conn = _connect(path)
    try:
        return [(r["sub_skill_key"], r["name"]) for r in conn.execute(
            "SELECT sub_skill_key, name FROM sub_skills "
            "ORDER BY sub_skill_key")]
    finally:
        conn.close()


def _match_sub_skill(qkey, options):
    matches = [k for k, _ in options if qkey.startswith(k)]
    if not matches:
        raise ValueError(
            f"question_key {qkey!r} must start with one of the sub-skill "
            f"keys ({', '.join(k for k, _ in options)})")
    return max(matches, key=len)          # longest prefix wins (PY-01 vs PY-01x)


# ----------------------------------------------------------------- writes
def update_question(path=DB_PATH, key=None, stem_en=None, difficulty=None,
                    payload=None, changed_by="admin_ui", note=None):
    """Apply a content edit. Refuses (ValueError, no write) unless both the
    schema and the self-check pass. Content edits reset approved/reviewed
    items to 'draft' and append a question_versions snapshot."""
    conn = _connect(path)
    try:
        row = _fetch(conn, key)
        before = dict(row)
        new_stem = _as_dict(row["stem"])
        if stem_en is not None:
            new_stem = {**new_stem, "en": str(stem_en)}
        new_payload = payload if isinstance(payload, dict) \
            else _as_dict(row["payload"])
        new_difficulty = int(difficulty) if difficulty is not None \
            else row["difficulty"]

        merged = {
            "question_key": row["question_key"],
            "question_type": row["question_type"],
            "difficulty": new_difficulty,
            "validation_status": row["validation_status"],
            "stem": new_stem,
            "payload": new_payload,
        }
        _check(conn, merged, row["sub_skill_key"])

        status_after = ("draft"
                        if row["validation_status"] in CONTENT_STATUSES
                        else row["validation_status"])
        with conn:
            # snapshot BEFORE the edit (content of the current version)
            _snapshot(conn, row, changed_by,
                      note or "edited via admin UI", row["version"])
            conn.execute(
                "UPDATE questions SET stem=?, payload=?, difficulty=?, "
                "validation_status=?, version=version+1 "
                "WHERE id=?",
                (json.dumps(new_stem, ensure_ascii=False),
                 json.dumps(new_payload, ensure_ascii=False),
                 new_difficulty, status_after, row["id"]))
        return {"question_key": key,
                "status_before": before["validation_status"],
                "status_after": status_after,
                "version": before["version"] + 1,
                "times_asked": _times_asked(conn, row["id"])}
    finally:
        conn.close()


def create_question(path=DB_PATH, question_key=None, question_type=None,
                    difficulty=None, stem_en=None, payload=None,
                    changed_by="admin_ui"):
    """Insert a NEW draft item. Always starts 'draft' + source='manual';
    the review gate is what can ever make it 'approved'."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")
    options = sub_skill_options(path)
    sub_key = _match_sub_skill(str(question_key or ""), options)
    merged = {
        "question_key": str(question_key),
        "question_type": question_type,
        "difficulty": int(difficulty) if difficulty is not None else None,
        "validation_status": "draft",
        "stem": {"en": str(stem_en or ""), "ar": None},
        "payload": payload,
    }
    conn = _connect(path)
    try:
        _check(conn, merged, sub_key)     # schema + self-check BEFORE insert
        row_id = conn.execute(
            "SELECT id FROM questions WHERE question_key=?",
            (merged["question_key"],)).fetchone()
        if row_id:
            raise ValueError(
                f"question_key {merged['question_key']!r} already exists")
        sub_skill_id = conn.execute(
            "SELECT id FROM sub_skills WHERE sub_skill_key=?",
            (sub_key,)).fetchone()["id"]
        with conn:
            cur = conn.execute(
                "INSERT INTO questions(sub_skill_id, question_key, "
                "question_type, difficulty, stem, payload, source, "
                "validation_status, version) VALUES (?,?,?,?,?,?,?,'draft',1)",
                (sub_skill_id, merged["question_key"],
                 merged["question_type"], merged["difficulty"],
                 json.dumps(merged["stem"], ensure_ascii=False),
                 json.dumps(payload, ensure_ascii=False), "manual"))
            _snapshot(conn, {"id": cur.lastrowid, **merged,
                             "source": "manual", "version": 1},
                      changed_by, "created via admin UI", 1)
        return {"question_key": merged["question_key"],
                "question_type": merged["question_type"],
                "sub_skill_key": sub_key,
                "validation_status": "draft", "version": 1}
    finally:
        conn.close()


def delete_question(path=DB_PATH, key=None, changed_by="admin_ui"):
    """Refuse while the item was ever served (evidence must stay
    reproducible); otherwise delete it (question_versions cascade)."""
    conn = _connect(path)
    try:
        row = _fetch(conn, key)
        asked = _times_asked(conn, row["id"])
        if asked:
            raise ValueError(
                f"REFUSED: {key!r} was served {asked} time(s); deleting it "
                "would break reproducibility of answered evidence")
        with conn:
            conn.execute("DELETE FROM questions WHERE id=?", (row["id"],))
        return {"deleted": key, "times_asked": 0, "changed_by": changed_by}
    finally:
        conn.close()
