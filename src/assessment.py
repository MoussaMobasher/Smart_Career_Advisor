"""Phase P4+P5: Assessment engine + deterministic answer evaluation.

Project rule: the AI never owns the proficiency decision. Grading here is 100%
deterministic and evidence-based:
  * mcq         -> exact match against the stored answer key
  * code_output -> whitespace-normalized comparison with expected_output
  * coding/debug-> hidden test cases executed in src/sandbox.py (fresh process
                   per case, timeout + output budget + best-effort restrictions)
  * practical/scenario -> rejected until their rubric graders land

Every graded answer writes an immutable trail:
  * session_questions  -> is_correct, score, evidence (grading explanation)
  * student_answers    -> exactly what the student typed (single attempt)
  * coding_submissions + test_case_results -> code execution record (P5)
  * assessment_evidence-> audit snapshot consumed by the P6 scoring engine

No answer key, expected output, hidden test or explanation ever leaves this
module inside a question view (see _public_question): the student cannot see
grading data before submitting.
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import DB_PATH  # noqa: E402
from src.database import Database  # noqa: E402
from src.question_i18n import served_translation  # noqa: E402
from src.sandbox import (SandboxUnavailable, run_code,  # noqa: E402
                         student_code_runner)
from src.scoring import update_proficiency  # noqa: E402

GRADABLE_TYPES = ("mcq", "code_output", "coding", "debug",
                  "scenario", "practical")   # P17: rubric graders landed
CODE_TYPES = ("coding", "debug", "practical")   # these execute student code
_FROM_ENV = object()


def _require_owner(sess, student_id):
    """Same message as a missing session, so ids cannot be probed."""
    if not sess or (student_id is not None and sess["student_id"] != student_id):
        raise ValueError("unknown session")

# --------------------------------------------- adaptive testing (P6)
# Rule-based adaptivity (NOT IRT - stated honestly in the report): the target
# difficulty walks +1 on a correct answer and -1 on a wrong one, clamped to the
# pool's difficulty range. The test stops when performance clearly converges at
# the ceiling or floor, or when the item cap is reached.
ADAPTIVE_START_DIFFICULTY = 2
ADAPTIVE_MIN_ITEMS = 6    # never stop before this many answers
ADAPTIVE_WINDOW = 4       # convergence is judged over the last N answers
ADAPTIVE_MAX_ITEMS = 12   # safety cap


def _clamp(value, lo, hi):
    return max(lo, min(hi, value))


def adaptive_target(correct_flags, min_d, max_d):
    """Replay the answer history -> current target difficulty (deterministic)."""
    target = _clamp(ADAPTIVE_START_DIFFICULTY, min_d, max_d)
    for ok in correct_flags:
        target = _clamp(target + (1 if ok else -1), min_d, max_d)
    return target


def _adaptive_should_stop(n_asked, correct_flags, min_d, max_d):
    if n_asked >= ADAPTIVE_MAX_ITEMS:
        return True
    if len(correct_flags) < ADAPTIVE_MIN_ITEMS:
        return False
    last = correct_flags[-ADAPTIVE_WINDOW:]
    if len(last) < ADAPTIVE_WINDOW:
        return False
    target = adaptive_target(correct_flags, min_d, max_d)
    if all(last) and target == max_d:      # converged at the ceiling
        return True
    if not any(last) and target == min_d:  # converged at the floor
        return True
    return False


# ------------------------------------------------------------- pure graders
def normalize_whitespace(text):
    """Whitespace-normalized comparison form: collapse runs of spaces per line,
    rstrip lines, drop leading/trailing blank lines. Case is preserved (it is
    meaningful in code output)."""
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in str(text).replace("\r\n", "\n").split("\n")]
    while lines and lines[0] == "":
        lines.pop(0)
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines)


def grade_mcq(payload, answer_text):
    """Answer-key grading. An unknown option id is simply a wrong answer.
    Choice ids are compared case/whitespace-insensitively ('A' == 'a')."""
    options = payload.get("options") or []
    ids = [o.get("id") for o in options]
    expected = payload.get("answer")
    given = "" if answer_text is None else str(answer_text).strip().lower()
    valid_option = given in ids
    is_correct = bool(valid_option and given == expected)
    return {
        "is_correct": is_correct,
        "score": 1.0 if is_correct else 0.0,
        "evidence": {
            "method": "answer_key",
            "expected": expected,
            "given": given,
            "valid_option": valid_option,
        },
    }


def grade_code_output(payload, answer_text):
    """Compare the student's predicted output with the stored expected output."""
    expected = str(payload.get("expected_output", ""))
    mode = payload.get("match", "whitespace")
    given = "" if answer_text is None else str(answer_text)
    if mode == "exact":
        norm_expected, norm_given = expected, given
        is_correct = given == expected
    else:  # 'whitespace'
        norm_expected, norm_given = normalize_whitespace(expected), normalize_whitespace(given)
        is_correct = norm_expected == norm_given
    return {
        "is_correct": is_correct,
        "score": 1.0 if is_correct else 0.0,
        "evidence": {
            "method": "output_match",
            "match": mode,
            "expected": expected,
            "given": given,
            "normalized_expected": norm_expected,
            "normalized_given": norm_given,
        },
    }


def _trunc(text, limit=300):
    s = "" if text is None else str(text)
    return s if len(s) <= limit else s[:limit] + "...[truncated]"


def grade_coding(payload, code, runner=None):
    """Grade a coding/debug submission against its hidden test cases.

    Each case runs in a fresh sandbox process with its own stdin. After a
    TIMEOUT the remaining cases are skipped (another timeout would just burn
    the wall-clock budget); crashes are cheap and keep running because a
    runtime bug may only affect specific inputs.
    """
    tests = payload.get("tests")
    if not isinstance(tests, list) or not tests:
        raise ValueError("coding question has no test cases")
    if not isinstance(code, str) or not code.strip():
        raise ValueError("empty submission")
    timeout_s = float(payload.get("timeout_s", 3.0))
    max_out = int(payload.get("max_output_bytes", 65536))

    cases, passed_count, skip_rest = [], 0, False
    for idx, t in enumerate(tests, 1):
        name = t.get("name") or f"case{idx}"
        expected = t.get("expected", "")
        if skip_rest:
            cases.append({"name": name, "passed": False, "status": "skipped",
                          "runtime_ms": 0, "expected": _trunc(expected),
                          "got": "", "detail": "skipped after timeout"})
            continue

        res = (runner or run_code)(code, stdin_data=t.get("stdin", ""),
                       timeout_s=timeout_s, max_output_bytes=max_out)
        if res["status"] == "ok":
            ok = normalize_whitespace(res["stdout"]) == normalize_whitespace(expected)
            status, detail, got = ("passed" if ok else "failed"), "", res["stdout"]
        else:
            ok, status, got = False, res["status"], res["stdout"]
            if status == "timeout":
                detail = f"timed out after {timeout_s}s"
                skip_rest = True
            elif status == "output_too_large":
                detail = f"output exceeded {max_out} characters"
            else:  # crash (exception, non-zero exit)
                detail = _trunc(res["stderr"], 500) or \
                    f"process exited with code {res['returncode']}"
        passed_count += int(ok)
        cases.append({"name": name, "passed": ok, "status": status,
                      "runtime_ms": res["duration_ms"],
                      "expected": _trunc(expected), "got": _trunc(got),
                      "detail": _trunc(detail, 500)})

    total = len(tests)
    statuses = {c["status"] for c in cases}
    if passed_count == total:
        runtime_status = "passed"
    elif "timeout" in statuses:
        runtime_status = "timeout"
    elif "crash" in statuses or "output_too_large" in statuses:
        runtime_status = "error"
    else:
        runtime_status = "failed"
    return {
        "is_correct": passed_count == total,
        "score": round(passed_count / total, 4),
        "evidence": {"method": "hidden_tests", "passed": passed_count,
                     "total": total, "runtime_status": runtime_status,
                     "cases": cases},
    }


def _normalize_answer(text):
    """Lowercase + collapse whitespace (used by the scenario rubric)."""
    return re.sub(r"\s+", " ", str(text if text is not None else "").strip().lower())


def grade_scenario(payload, answer_text):
    """Rubric grading of a free-text answer (deterministic, P17).

    Payload: {"rubric": [{"id", "keywords": [...], "weight"}...],
              "min_score": float in (0, 1]} (default 0.6).
    A criterion matches when ANY of its keywords occurs in the normalised
    answer (case-insensitive substring - stated in the item rules; keyword
    authoring must avoid ambiguous fragments). score = matched weight /
    total weight; is_correct = score >= min_score. Never invents feedback:
    evidence lists every criterion and whether it matched.
    """
    rubric = payload.get("rubric")
    if not isinstance(rubric, list) or not rubric:
        raise ValueError("scenario question has no rubric")
    try:
        min_score = float(payload.get("min_score", 0.6))
    except (TypeError, ValueError):
        raise ValueError("min_score must be a number in (0, 1]")
    text = _normalize_answer(answer_text)
    matched, detail = [], []
    total = got = 0.0
    for criterion in rubric:
        if not isinstance(criterion, dict):
            raise ValueError("rubric criteria must be objects")
        weight = float(criterion.get("weight", 1))
        keywords = [k for k in (criterion.get("keywords") or [])
                    if isinstance(k, str) and _normalize_answer(k)]
        hit = bool(text) and any(_normalize_answer(k) in text
                                 for k in keywords)
        total += weight
        if hit:
            got += weight
            matched.append(criterion.get("id"))
        detail.append({"id": criterion.get("id"), "matched": hit})
    score = round(got / total, 4) if total > 0 else 0.0
    return {
        "is_correct": score >= min_score,
        "score": score,
        "evidence": {"method": "rubric", "score": score,
                     "min_score": min_score, "matched": matched,
                     "matched_weight": got, "total_weight": total,
                     "criteria": detail},
    }


def grade_practical(payload, code, runner=None):
    """Hidden tests + static acceptance patterns against the source (P17).

    Payload: {"tests": [...], "required": [regex...],
              "forbidden": [regex...], "timeout_s": float}.
    is_correct = every hidden test passes AND every `required` pattern
    matches the source AND no `forbidden` pattern matches. score =
    tests_score * static_fraction (partial credit stays honest).
    Deterministic only: no environment/IO simulation is claimed - the
    patterns are a transparent proxy for acceptance criteria.
    An uncompilable pattern counts as FAILED (validation refuses it at
    authoring time; at grading time a broken check must never pass).
    """
    if not isinstance(code, str) or not code.strip():
        raise ValueError("empty submission")
    base = grade_coding(payload, code, runner)  # raises without tests
    checks, required_missing, forbidden_hit = [], [], []
    for kind, patterns in (("required", payload.get("required") or []),
                           ("forbidden", payload.get("forbidden") or [])):
        for pattern in patterns:
            if not isinstance(pattern, str) or not pattern.strip():
                continue
            try:
                found = re.search(pattern, code, re.MULTILINE) is not None
            except re.error:
                found = False                   # broken check cannot pass
            ok = found if kind == "required" else not found
            checks.append({"kind": kind, "pattern": pattern, "passed": ok})
            if kind == "required" and not ok:
                required_missing.append(pattern)
            if kind == "forbidden" and found:
                forbidden_hit.append(pattern)
    static_total = len(checks)
    static_passed = sum(1 for c in checks if c["passed"])
    static_fraction = (static_passed / static_total) if static_total else 1.0
    score = round(base["score"] * static_fraction, 4)
    is_correct = bool(base["is_correct"] and static_fraction == 1.0)
    ev = base["evidence"]
    return {
        "is_correct": is_correct,
        "score": score,
        "evidence": {"method": "tests_plus_patterns",
                     "passed": ev["passed"], "total": ev["total"],
                     "runtime_status": ev["runtime_status"],
                     "cases": ev["cases"],
                     "static": {"required_missing": required_missing,
                                "forbidden_hit": forbidden_hit,
                                "checks": checks, "passed": static_passed,
                                "total": static_total}},
    }


def grade_question(question_type, payload, answer_text, runner=None):
    """Deterministic grading dispatcher (all six types, P17)."""
    if question_type == "mcq":
        return grade_mcq(payload, answer_text)
    if question_type == "code_output":
        return grade_code_output(payload, answer_text)
    if question_type in ("coding", "debug"):
        return grade_coding(payload, answer_text, runner)
    if question_type == "scenario":
        return grade_scenario(payload, answer_text)
    if question_type == "practical":
        return grade_practical(payload, answer_text, runner)
    raise ValueError(
        f"question type {question_type!r} cannot be graded "
        f"(gradable now: {', '.join(GRADABLE_TYPES)})")


def correct_answer_of(question_type, payload):
    """The stored reference answer, revealed ONLY after grading (submit_answer
    feedback) or when reviewing an already-answered question (P7 agent).
    Never call this to build a question view - see _public_question."""
    if question_type == "mcq":
        return payload.get("answer")
    if question_type == "code_output":
        return payload.get("expected_output")
    if question_type in ("coding", "debug"):
        return payload.get("reference_solution")
    if question_type == "practical":
        return payload.get("reference_solution")
    # scenario: the rubric IS the answer key - never revealed (P17)
    return None


# ------------------------------------------------------------- helpers
def _public_question(row, translation=None):
    """Sanitize a question for delivery: never leak answer/expected_output/
    explanation before the student has submitted.

    `translation` (P18) is the APPROVED Arabic display text, or None. It is
    display-only: `stem_ar` is the Arabic stem, `payload_ar` carries the
    translated mcq options with the SAME option ids (so grading is
    untouched). Explanations are never shipped here - they belong to the
    post-submit feedback, exactly like the English explanation.
    """
    qtype = row["question_type"]
    raw = json.loads(row["payload"])
    if qtype == "mcq":
        public_payload = {"options": raw.get("options", [])}
    elif qtype == "code_output":
        public_payload = {"code": raw.get("code", "")}
    elif qtype in ("coding", "debug"):
        # starter only: hidden tests / expected outputs / reference solution
        # must never be visible before submission
        public_payload = {"starter": raw.get("starter", "")}
    elif qtype == "practical":
        # same contract as coding: starter only, tests/patterns stay hidden
        public_payload = {"starter": raw.get("starter", "")}
    elif qtype == "scenario":
        # the rubric (keywords/weights/min_score) is the answer key: never
        # expose any of it before submission (P17)
        public_payload = {}
    else:
        public_payload = {}
    stem = json.loads(row["stem"])
    stem_ar = None
    payload_ar = None
    if translation:
        stem_ar = translation.get("stem_ar")
        overlay = translation.get("overlay") or {}
        if qtype == "mcq" and overlay.get("options"):
            payload_ar = {"options": overlay["options"]}
    return {
        "session_id": row["session_id"],
        "question_id": row["question_id"],
        "question_key": row["question_key"],
        "question_type": qtype,
        "difficulty": row["asked_difficulty"],
        "position": row["position"],
        "sub_skill_key": row["sub_skill_key"],
        "stem": stem,
        "stem_ar": stem_ar,
        "payload": public_payload,
        "payload_ar": payload_ar,
    }


def _accuracy(correct, answered):
    return round(correct / answered, 4) if answered else None


def _build_report(session_row, rows, status):
    """rows: session question rows (joined with sub_skill_key)."""
    asked = len(rows)
    answered = sum(1 for r in rows if r["answered_at"])
    correct = sum(1 for r in rows if r["is_correct"] == 1)
    by_skill = {}
    for r in rows:
        b = by_skill.setdefault(r["sub_skill_key"],
                                {"sub_skill_key": r["sub_skill_key"], "asked": 0,
                                 "answered": 0, "correct": 0, "accuracy": None})
        b["asked"] += 1
        if r["answered_at"]:
            b["answered"] += 1
        if r["is_correct"] == 1:
            b["correct"] += 1
    for b in by_skill.values():
        b["accuracy"] = _accuracy(b["correct"], b["answered"])
    return {
        "session_id": session_row["id"],
        "skill_key": session_row["skill_key"],
        "mode": session_row["mode"],
        "status": status,
        "asked": asked,
        "answered": answered,
        "unanswered": asked - answered,
        "correct": correct,
        "accuracy": _accuracy(correct, answered),
        "by_sub_skill": [by_skill[k] for k in sorted(by_skill)],
        "started_at": session_row["started_at"],
        "completed_at": session_row["completed_at"],
    }


# ------------------------------------------------------------- service
class AssessmentService:
    """Session lifecycle: start -> ask (sequential) -> grade -> complete."""

    def __init__(self, db_path=DB_PATH, db=None, code_runner=_FROM_ENV):
        """code_runner executes STUDENT code. Default: the Docker runner when
        explicitly enabled and available, otherwise None, and code questions
        are neither served nor graded. There is no local-process fallback."""
        self.db = db or Database(db_path)
        self.code_runner = (student_code_runner() if code_runner is _FROM_ENV
                            else code_runner)

    # ---------------------------------------------------------- start
    def start_session(self, student_id, skill_key="SK-PYTHON", mode="fixed"):
        """Open (or resume) an in_progress session for this student+skill.

        fixed     -> approved pool served easiest-first (difficulty ASC)
        adaptive  -> target-difficulty selection with a convergence stop rule
                     (see ADAPTIVE_* constants; P6)
        Returns {"session_id", "resumed", "pool_size"}.
        """
        if mode not in ("fixed", "adaptive"):
            raise ValueError("mode must be 'fixed' or 'adaptive'")
        if not self.db.get_student(student_id):
            raise ValueError("unknown student")

        with self.db.conn() as c:
            c.execute("BEGIN IMMEDIATE")     # no duplicate in_progress sessions
            skill = c.execute(
                "SELECT fs.id FROM framework_skills fs WHERE fs.skill_key=? "
                "ORDER BY fs.id DESC LIMIT 1", (skill_key,)).fetchone()
            if not skill:
                raise ValueError(f"unknown skill {skill_key!r}")
            pool = c.execute(self._pool_sql(bool(self.code_runner)), (skill["id"],)).fetchall()
            if not pool:
                raise ValueError(
                    f"no approved questions for skill {skill_key!r} "
                    "(run the seed, review, then `python -m src.seed --approve`)")

            existing = c.execute(
                "SELECT id FROM test_sessions WHERE student_id=? AND skill_id=? "
                "AND status='in_progress' ORDER BY id DESC LIMIT 1",
                (student_id, skill["id"])).fetchone()
            if existing:
                return {"session_id": existing["id"], "resumed": True,
                        "pool_size": len(pool)}

            sid = c.execute(
                "INSERT INTO test_sessions(student_id, framework_id, skill_id, mode) "
                "VALUES(?,?,?,?)",
                (student_id, self._framework_id(c, skill["id"]), skill["id"], mode)
            ).lastrowid
            return {"session_id": sid, "resumed": False, "pool_size": len(pool)}

    @staticmethod
    def _framework_id(c, skill_id):
        row = c.execute("SELECT framework_id FROM framework_skills WHERE id=?",
                        (skill_id,)).fetchone()
        return row["framework_id"] if row else None

    @staticmethod
    def _pool_sql(with_code=True):
        # P5 widened from ('mcq','code_output') to include the sandbox-graded
        # types; P17 added practical/scenario now that their rubric graders
        # exist. The type list comes from GRADABLE_TYPES (single source).
        types = ", ".join(f"'{t}'" for t in GRADABLE_TYPES
                          if with_code or t not in CODE_TYPES)
        return (
            "SELECT q.id AS question_id, q.question_key, q.question_type, q.difficulty, "
            "       q.stem, q.payload, ss.sub_skill_key "
            "FROM questions q "
            "JOIN sub_skills ss ON ss.id = q.sub_skill_id "
            "WHERE ss.skill_id = ? "
            "  AND q.validation_status = 'approved' "
            f"  AND q.question_type IN ({types}) "
            "ORDER BY q.difficulty, q.question_key")

    # ------------------------------------------------------------ ask
    def get_next_question(self, session_id, student_id=None):
        """Deliver the pending (asked, unanswered) question first, else the
        next un-asked one (sanitized), or None if the pool is exhausted."""
        with self.db.conn() as c:
            c.execute("BEGIN IMMEDIATE")     # two tabs must not both insert
            sess = c.execute("SELECT * FROM test_sessions WHERE id=?",
                             (session_id,)).fetchone()
            _require_owner(sess, student_id)
            if sess["status"] != "in_progress":
                raise ValueError(f"session is {sess['status']}, not in_progress")

            asked_rows = [dict(r) for r in c.execute(
                "SELECT question_id, is_correct, answered_at, position, "
                "       asked_difficulty "
                "FROM session_questions WHERE session_id=? ORDER BY position",
                (session_id,))]
            asked_ids = {r["question_id"] for r in asked_rows}
            pool = c.execute(self._pool_sql(bool(self.code_runner)), (sess["skill_id"],)).fetchall()
            by_id = {q["question_id"]: q for q in pool}
            for r in asked_rows:
                if not r["answered_at"] and r["question_id"] in by_id:
                    return self._deliver(c, by_id[r["question_id"]], session_id,
                                         r["position"], r["asked_difficulty"])
            unasked = [q for q in pool if q["question_id"] not in asked_ids]
            if not unasked:
                return None

            if sess["mode"] == "adaptive":
                min_d = min(q["difficulty"] for q in pool)
                max_d = max(q["difficulty"] for q in pool)
                flags = [bool(r["is_correct"]) for r in asked_rows
                         if r["answered_at"]]
                if _adaptive_should_stop(len(asked_rows), flags, min_d, max_d):
                    return None
                target = adaptive_target(flags, min_d, max_d)
                nxt = min(unasked, key=lambda q: (abs(q["difficulty"] - target),
                                                  q["difficulty"],
                                                  q["question_key"]))
            else:
                nxt = unasked[0]   # pool pre-sorted easiest-first

            position = len(asked_rows) + 1
            c.execute(
                "INSERT INTO session_questions(session_id,question_id,position,"
                "asked_difficulty) VALUES(?,?,?,?)",
                (session_id, nxt["question_id"], position, nxt["difficulty"]))
            return self._deliver(c, nxt, session_id, position,
                                 nxt["difficulty"])

    @staticmethod
    def _deliver(c, question, session_id, position, asked_difficulty):
        out = dict(question)
        out.update(session_id=session_id, position=position,
                   asked_difficulty=asked_difficulty)
        # P18: approved Arabic display text only (draft = not served)
        translation = served_translation(c, out["question_id"])
        return _public_question(out, translation=translation)

    # ----------------------------------------------------------- grade
    def submit_answer(self, session_id, question_id, answer_text,
                      student_id=None):
        """Grade one asked question deterministically and store the evidence.

        Single attempt per question: re-submitting raises ValueError so the
        stored evidence stays immutable.
        """
        if not isinstance(answer_text, str):
            raise ValueError("answer_text must be a string")

        with self.db.conn() as c:
            sess = c.execute("SELECT * FROM test_sessions WHERE id=?",
                             (session_id,)).fetchone()
            _require_owner(sess, student_id)
            if sess["status"] != "in_progress":
                raise ValueError(f"session is {sess['status']}, not in_progress")

            row = c.execute(
                "SELECT sq.*, q.question_key, q.question_type, q.payload, q.explanation, "
                "       ss.id AS sub_skill_id, ss.sub_skill_key "
                "FROM session_questions sq "
                "JOIN questions q ON q.id = sq.question_id "
                "JOIN sub_skills ss ON ss.id = q.sub_skill_id "
                "WHERE sq.session_id=? AND sq.question_id=?",
                (session_id, question_id)).fetchone()
            if not row:
                raise ValueError("question was not asked in this session")
            if row["answered_at"]:
                raise ValueError("question already answered (single attempt)")

            payload = json.loads(row["payload"])
            # runs the sandbox BEFORE any write statement (sqlite3 starts its
            # implicit transaction on DML only, so no lock is held while the
            # subprocess runs)
            if row["question_type"] in CODE_TYPES and not self.code_runner:
                raise SandboxUnavailable("code execution is disabled")
            grade = grade_question(row["question_type"], payload, answer_text,
                                   self.code_runner)

            # Atomic claim BEFORE any other write: of two concurrent submits
            # only one updates the row; the other stores nothing.
            claimed = c.execute(
                "UPDATE session_questions SET answered_at=CURRENT_TIMESTAMP, "
                "is_correct=?, score=?, evidence=? "
                "WHERE id=? AND answered_at IS NULL AND EXISTS ("
                "SELECT 1 FROM test_sessions WHERE id=? AND status='in_progress')",
                (1 if grade["is_correct"] else 0, grade["score"],
                 json.dumps(grade["evidence"], ensure_ascii=False),
                 row["id"], session_id)).rowcount
            if claimed != 1:
                raise ValueError("question already answered (single attempt)")

            if row["question_type"] in ("coding", "debug", "practical"):
                ev = grade["evidence"]
                submission_id = c.execute(
                    "INSERT INTO coding_submissions(session_question_id,code,"
                    "language,runtime_status) VALUES(?,?,?,?)",
                    (row["id"], answer_text, "python",
                     ev["runtime_status"])).lastrowid
                for case in ev["cases"]:
                    c.execute(
                        "INSERT INTO test_case_results(submission_id,case_name,"
                        "visibility,passed,runtime_ms,detail) VALUES(?,?,?,?,?,?)",
                        (submission_id, case["name"], "hidden",
                         1 if case["passed"] else 0,
                         case["runtime_ms"], case["detail"]))

            c.execute(
                "INSERT INTO student_answers(session_question_id, answer_text) VALUES(?,?)",
                (row["id"], answer_text))
            c.execute(
                "INSERT INTO assessment_evidence(student_id,session_id,skill_id,"
                "sub_skill_id,evidence_type,ref_id,payload) VALUES(?,?,?,?,?,?,?)",
                (sess["student_id"], session_id, sess["skill_id"],
                 row["sub_skill_id"], "session_question", row["id"],
                 json.dumps({
                     "question_key": row["question_key"],
                     "question_type": row["question_type"],
                     "difficulty": row["asked_difficulty"],
                     "sub_skill_key": row["sub_skill_key"],
                     "answer_text": answer_text,
                     "is_correct": grade["is_correct"],
                     "score": grade["score"],
                     "grading": grade["evidence"],
                 }, ensure_ascii=False)))

            if row["question_type"] in ("mcq", "code_output", "coding",
                                        "debug", "practical"):
                correct_answer = correct_answer_of(row["question_type"], payload)
            else:
                # scenario: rubric never revealed (P17)
                correct_answer = None
            feedback = {"explanation": row["explanation"],
                        "correct_answer": correct_answer}
            # P18: Arabic feedback comes ONLY from an approved translation;
            # the English values above remain the fallback, and grading
            # itself never reads the translation (single source: payload).
            translation = served_translation(c, question_id)
            if translation:
                overlay = translation.get("overlay") or {}
                if overlay.get("explanation"):
                    feedback["explanation_ar"] = overlay["explanation"]
                if row["question_type"] == "mcq" and \
                        isinstance(correct_answer, str):
                    for opt in overlay.get("options") or []:
                        if isinstance(opt, dict) and \
                                opt.get("id") == correct_answer:
                            feedback["correct_answer_ar"] = opt.get("text")
                            break
            return {
                "session_id": session_id,
                "question_id": question_id,
                "question_key": row["question_key"],
                "is_correct": grade["is_correct"],
                "score": grade["score"],
                "evidence": grade["evidence"],
                "feedback": feedback,
            }

    # -------------------------------------------------------- complete
    def complete_session(self, session_id, student_id=None):
        """Finish the session and persist the final report. Idempotent:
        completing an already-completed session returns the stored report."""
        with self.db.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            sess = c.execute(
                "SELECT ts.*, fs.skill_key FROM test_sessions ts "
                "LEFT JOIN framework_skills fs ON fs.id = ts.skill_id "
                "WHERE ts.id=?", (session_id,)).fetchone()
            _require_owner(sess, student_id)
            if sess["status"] == "completed":
                return json.loads(sess["final_report"])
            if sess["status"] != "in_progress":
                raise ValueError(f"session is {sess['status']}, cannot complete")

            rows = c.execute(
                "SELECT sq.*, ss.sub_skill_key FROM session_questions sq "
                "JOIN questions q ON q.id = sq.question_id "
                "JOIN sub_skills ss ON ss.id = q.sub_skill_id "
                "WHERE sq.session_id=? ORDER BY sq.position", (session_id,)).fetchall()
            report = _build_report(sess, rows, status="completed")
            c.execute(
                "UPDATE test_sessions SET status='completed', "
                "completed_at=CURRENT_TIMESTAMP, final_report=? WHERE id=?",
                (json.dumps(report, ensure_ascii=False), session_id))
            # P6: recompute the student's proficiency profile from ALL stored
            # evidence (deterministic rule_v1; sessions accumulate)
            if sess["skill_id"]:
                update_proficiency(c, sess["student_id"], sess["skill_id"])
            return report

    def get_report(self, session_id, student_id=None):
        """Final report if completed, otherwise live progress (status=in_progress)."""
        with self.db.conn() as c:
            sess = c.execute(
                "SELECT ts.*, fs.skill_key FROM test_sessions ts "
                "LEFT JOIN framework_skills fs ON fs.id = ts.skill_id "
                "WHERE ts.id=?", (session_id,)).fetchone()
            _require_owner(sess, student_id)
            if sess["status"] == "completed":
                return json.loads(sess["final_report"])
            rows = c.execute(
                "SELECT sq.*, ss.sub_skill_key FROM session_questions sq "
                "JOIN questions q ON q.id = sq.question_id "
                "JOIN sub_skills ss ON ss.id = q.sub_skill_id "
                "WHERE sq.session_id=? ORDER BY sq.position", (session_id,)).fetchall()
            return _build_report(sess, rows, status=sess["status"])

    def list_sessions(self, student_id):
        with self.db.conn() as c:
            return [dict(r) for r in c.execute(
                "SELECT ts.id, ts.status, ts.mode, fs.skill_key, ts.started_at, "
                "ts.completed_at FROM test_sessions ts "
                "LEFT JOIN framework_skills fs ON fs.id = ts.skill_id "
                "WHERE ts.student_id=? ORDER BY ts.id", (student_id,))]
