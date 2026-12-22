"""Phase P3: seed the competency framework and question bank (idempotent).

Design:
  * Seed data lives in seeds/*.json (versioned alongside the code).
  * Natural keys are used for idempotency: framework.code, framework_skills.skill_key,
    sub_skills.sub_skill_key, questions.question_key. Existing rows are NEVER
    overwritten (human edits and version bumps win over re-seeding).
  * Every question is validated against the payload schema for its question_type
    BEFORE insert (bad data never reaches the bank).
  * Seeding never auto-approves: all items keep validation_status from the file
    (draft) until a human reviews them and runs `python -m src.seed --approve`.

Run manually:  python -m src.seed [--approve] [--file seeds/xxx.json]
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import DB_PATH  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SEED = ROOT / "seeds" / "python_framework_v1.json"

VALID_QUESTION_TYPES = {"mcq", "code_output", "debug", "coding", "practical", "scenario"}
VALID_STATUS = {"draft", "reviewed", "approved"}
VALID_CONTENT_CLASSES = {"official", "research_based", "ai_generated", "experimental"}


class SeedError(ValueError):
    """Seed data failed validation."""


def _require(cond, message):
    if not cond:
        raise SeedError(message)


def validate_question(q, sub_skill_key):
    """Validate one question against its type-specific payload schema."""
    key = q.get("question_key", "<missing key>")
    ctx = f"question {key}"

    _require(q.get("question_type") in VALID_QUESTION_TYPES,
             f"{ctx}: unknown question_type {q.get('question_type')!r}")
    _require(isinstance(q.get("difficulty"), int) and 1 <= q["difficulty"] <= 4,
             f"{ctx}: difficulty must be an integer in 1..4")
    _require(q.get("validation_status") in VALID_STATUS,
             f"{ctx}: bad validation_status {q.get('validation_status')!r}")

    stem = q.get("stem")
    _require(isinstance(stem, dict) and str(stem.get("en", "")).strip(),
             f"{ctx}: stem.en must be a non-empty string")
    _require(key.startswith(sub_skill_key),
             f"{ctx}: question_key must start with its sub-skill key {sub_skill_key}")

    payload = q.get("payload")
    _require(isinstance(payload, dict), f"{ctx}: payload must be an object")
    qtype = q["question_type"]

    if qtype == "mcq":
        options = payload.get("options")
        _require(isinstance(options, list) and len(options) >= 3,
                 f"{ctx}: mcq needs >= 3 options")
        ids = [o.get("id") for o in options]
        _require(all(isinstance(i, str) and i for i in ids) and len(ids) == len(set(ids)),
                 f"{ctx}: option ids must be non-empty and unique")
        _require(all(str(o.get("text", "")).strip() for o in options),
                 f"{ctx}: option texts must be non-empty")
        _require(payload.get("answer") in ids,
                 f"{ctx}: answer {payload.get('answer')!r} is not one of {ids}")
        _require(not any("of the above" in str(o.get("text", "")).lower()
                         for o in options),
                 f"{ctx}: '... of the above' options are forbidden by the item rules")
    elif qtype == "code_output":
        _require(str(payload.get("code", "")).strip(),
                 f"{ctx}: code_output needs a code snippet")
        _require("expected_output" in payload and isinstance(payload["expected_output"], str),
                 f"{ctx}: code_output needs a string expected_output")
        _require(payload.get("match", "whitespace") in ("exact", "whitespace"),
                 f"{ctx}: match must be 'exact' or 'whitespace'")
    elif qtype in ("coding", "debug"):
        tests = payload.get("tests")
        _require(isinstance(tests, list) and len(tests) >= 1,
                 f"{ctx}: needs >= 1 hidden test case")
        for i, t in enumerate(tests, 1):
            _require(isinstance(t, dict) and isinstance(t.get("stdin"), str)
                     and isinstance(t.get("expected"), str),
                     f"{ctx}: test {i} needs string stdin and expected")
        if qtype == "debug":
            _require(str(payload.get("starter", "")).strip(),
                     f"{ctx}: debug needs the buggy starter code")
        ref = payload.get("reference_solution")
        _require(ref is None or (isinstance(ref, str) and ref.strip()),
                 f"{ctx}: reference_solution must be a non-empty string when given")
        timeout = payload.get("timeout_s", 3)
        _require(isinstance(timeout, (int, float)) and 1 <= timeout <= 10,
                 f"{ctx}: timeout_s must be between 1 and 10 seconds")
    elif qtype == "scenario":
        # P17: free-text answer graded against a keyword rubric
        rubric = payload.get("rubric")
        _require(isinstance(rubric, list) and len(rubric) >= 1,
                 f"{ctx}: scenario needs >= 1 rubric criterion")
        seen_ids = set()
        for i, criterion in enumerate(rubric, 1):
            _require(isinstance(criterion, dict),
                     f"{ctx}: rubric criterion {i} must be an object")
            cid = criterion.get("id")
            _require(isinstance(cid, str) and cid and cid not in seen_ids,
                     f"{ctx}: rubric criterion {i} needs a unique non-empty id")
            seen_ids.add(cid)
            keywords = criterion.get("keywords")
            _require(isinstance(keywords, list) and len(keywords) >= 1
                     and all(isinstance(k, str) and k.strip()
                             for k in keywords),
                     f"{ctx}: rubric criterion {i} needs >= 1 non-empty keyword")
            weight = criterion.get("weight", 1)
            _require(isinstance(weight, (int, float))
                     and not isinstance(weight, bool) and weight > 0,
                     f"{ctx}: rubric criterion {i} weight must be > 0")
        min_score = payload.get("min_score", 0.6)
        _require(isinstance(min_score, (int, float))
                 and not isinstance(min_score, bool) and 0 < min_score <= 1,
                 f"{ctx}: min_score must be in (0, 1]")
    elif qtype == "practical":
        # P17: hidden tests + static acceptance patterns (same test
        # contract as coding/debug, plus required/forbidden regexes)
        tests = payload.get("tests")
        _require(isinstance(tests, list) and len(tests) >= 1,
                 f"{ctx}: practical needs >= 1 hidden test case")
        for i, t in enumerate(tests, 1):
            _require(isinstance(t, dict) and isinstance(t.get("stdin"), str)
                     and isinstance(t.get("expected"), str),
                     f"{ctx}: test {i} needs string stdin and expected")
        ref = payload.get("reference_solution")
        _require(ref is None or (isinstance(ref, str) and ref.strip()),
                 f"{ctx}: reference_solution must be a non-empty string when given")
        timeout = payload.get("timeout_s", 3)
        _require(isinstance(timeout, (int, float)) and 1 <= timeout <= 10,
                 f"{ctx}: timeout_s must be between 1 and 10 seconds")
        for field in ("required", "forbidden"):
            patterns = payload.get(field, [])
            _require(isinstance(patterns, list)
                     and all(isinstance(p, str) and p.strip()
                             for p in patterns),
                     f"{ctx}: {field} must be a list of non-empty regex strings")
            for pattern in patterns:
                try:
                    re.compile(pattern)
                except re.error as exc:
                    _require(False, f"{ctx}: bad {field} regex "
                                    f"{pattern!r}: {exc}")
    else:
        # unreachable while VALID_QUESTION_TYPES is fully covered above;
        # kept as a guard against a future type without a schema
        _require(isinstance(payload, dict), f"{ctx}: payload must be an object")

    return True


def _get_or_create(conn, sql_select, select_params, sql_insert, insert_params):
    """SELECT by natural key; INSERT only when missing.

    select_params and insert_params differ (the SELECT uses the key alone,
    the INSERT needs the full column list), so they are passed separately.
    """
    row = conn.execute(sql_select, select_params).fetchone()
    if row:
        return row[0], False
    cur = conn.execute(sql_insert, insert_params)
    return cur.lastrowid, True


def seed(path=DB_PATH, seed_file=DEFAULT_SEED):
    """Insert framework/skill/sub-skills/questions that do not exist yet.

    Returns a stats dict. Existing rows are left untouched.
    """
    data = json.loads(Path(seed_file).read_text(encoding="utf-8"))

    # --- validate everything BEFORE touching the DB ---
    fw = data["framework"]
    skill = data["skill"]
    _require(fw.get("code") and fw.get("version"), "framework needs code and version")
    _require(fw.get("status") in VALID_STATUS, "framework: bad status")
    _require(skill.get("skill_key") and skill.get("name"), "skill needs skill_key and name")
    _require(skill.get("content_class") in VALID_CONTENT_CLASSES, "skill: bad content_class")
    _require(skill.get("status") in VALID_STATUS, "skill: bad status")

    sub_skills = data.get("sub_skills", [])
    _require(len(sub_skills) >= 1, "seed must contain at least one sub-skill")
    seen_sub = set()
    for ss in sub_skills:
        key = ss.get("sub_skill_key")
        _require(key and key not in seen_sub, f"duplicate/missing sub_skill_key: {key!r}")
        seen_sub.add(key)
        _require(isinstance(ss.get("difficulty"), int) and 1 <= ss["difficulty"] <= 4,
                 f"{key}: difficulty must be 1..4")
        _require(ss.get("status") in VALID_STATUS, f"{key}: bad status")
        _require(isinstance(ss.get("learning_objectives"), list)
                 and ss["learning_objectives"], f"{key}: learning_objectives must be non-empty")
        for q in ss.get("questions", []):
            validate_question(q, key)

    # --- insert (idempotent by natural key) ---
    stats = {"framework": 0, "skill": 0, "sub_skills": 0,
             "questions_created": 0, "questions_skipped": 0}

    import sqlite3
    conn = sqlite3.connect(path)
    try:
        fw_id, created = _get_or_create(
            conn,
            "SELECT id FROM competency_frameworks WHERE code = ?",
            (fw["code"],),
            "INSERT INTO competency_frameworks(code,name,version,status,source) "
            "VALUES(?,?,?,?,?)",
            (fw["code"], fw["name"], fw["version"], fw["status"], fw.get("source")))
        stats["framework"] += int(created)

        skill_id, created = _get_or_create(
            conn,
            "SELECT id FROM framework_skills WHERE framework_id = ? AND skill_key = ?",
            (fw_id, skill["skill_key"]),
            "INSERT INTO framework_skills(framework_id,skill_key,name,category,"
            "dataset_skill_name,content_class,status) VALUES(?,?,?,?,?,?,?)",
            (fw_id, skill["skill_key"], skill["name"], skill.get("category"),
             skill.get("dataset_skill_name"), skill["content_class"], skill["status"]))
        stats["skill"] += int(created)

        for ss in sub_skills:
            sub_id, created = _get_or_create(
                conn,
                "SELECT id FROM sub_skills WHERE skill_id = ? AND sub_skill_key = ?",
                (skill_id, ss["sub_skill_key"]),
                "INSERT INTO sub_skills(skill_id,sub_skill_key,name,difficulty,"
                "learning_objectives,evaluation_method,success_standard,"
                "content_class,status,version) VALUES(?,?,?,?,?,?,?,?,?,1)",
                (skill_id, ss["sub_skill_key"], ss["name"], ss["difficulty"],
                 json.dumps(ss["learning_objectives"], ensure_ascii=False),
                 ss.get("evaluation_method"), ss.get("success_standard"),
                 ss.get("content_class", "research_based"), ss["status"]))
            stats["sub_skills"] += int(created)

            for q in ss.get("questions", []):
                exists = conn.execute(
                    "SELECT 1 FROM questions WHERE question_key = ?",
                    (q["question_key"],)).fetchone()
                if exists:
                    stats["questions_skipped"] += 1
                    continue
                conn.execute(
                    "INSERT INTO questions(sub_skill_id,question_key,question_type,"
                    "difficulty,stem,payload,explanation,learning_objective,source,"
                    "generated_by,validation_status,version) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (sub_id, q["question_key"], q["question_type"], q["difficulty"],
                     json.dumps(q["stem"], ensure_ascii=False),
                     json.dumps(q["payload"], ensure_ascii=False),
                     q.get("explanation"), q.get("learning_objective"),
                     q.get("source"), q.get("generated_by"),
                     q["validation_status"], q.get("version", 1)))
                stats["questions_created"] += 1
        conn.commit()
    finally:
        conn.close()
    return stats


def approve_all(path=DB_PATH):
    """Flip draft questions to approved. Call ONLY after human review.

    Returns the number of questions approved (0 if nothing was pending).
    """
    import sqlite3
    conn = sqlite3.connect(path)
    try:
        cur = conn.execute(
            "UPDATE questions SET validation_status = 'approved' "
            "WHERE validation_status = 'draft'")
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description="Seed the competency framework / question bank")
    parser.add_argument("--file", default=str(DEFAULT_SEED), help="seed JSON file")
    parser.add_argument("--approve", action="store_true",
                        help="mark all draft questions as approved (run after human review)")
    args = parser.parse_args(argv)

    if args.approve:
        n = approve_all()
        print(f"Approved {n} question(s) (0 = nothing was pending).")
        return

    stats = seed(seed_file=args.file)
    print("Seed complete:")
    for k, v in stats.items():
        print(f"  {k}: {v}")
    if stats["questions_skipped"]:
        print("  (skipped = already in the bank; existing rows are never overwritten)")


if __name__ == "__main__":
    main()
