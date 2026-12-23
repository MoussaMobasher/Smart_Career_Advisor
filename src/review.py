"""Question-bank review tool (P3 gate): read every stored question, run its
own deterministic grader against the stored reference answer, and report
issues BEFORE a human flips anything to 'approved'.

The approval gate is deliberately two-step (project rule):
  1. `python -m src.review`      -> read + automated self-check (no writes)
  2. `python -m src.seed --approve` (or `python -m src.review --approve`)
     -> only after a human read the items and found them sound

What the automated check can and cannot prove:
  * mcq        - answer id exists among the options, no duplicate ids, and
                 the key passes grade_mcq itself.
  * code_output- expected_output is accepted by grade_code_output (i.e. the
                 stored expectation is reachable).
  * coding     - the reference solution passes ALL of its own hidden tests.
  * debug      - same as coding (debug is graded through hidden tests).
  It CANNOT prove the question is pedagogically good, unambiguous, or that
  the Python behaviour claimed is current language behaviour - that is the
  human reviewer's job, which is why --approve is never automatic.

Run from the project root:
  python -m src.review [--status draft|approved|all] [--key SUB-KEY] [--approve]
  python -m src.review --review-translations     # read Arabic vs English (P18)
  python -m src.review --approve-translations     # only after reading it
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import DB_PATH  # noqa: E402
from src.assessment import (grade_coding, grade_code_output, grade_mcq,  # noqa: E402
                            grade_practical, grade_scenario)

STATUSES = ("draft", "approved", "all")


# ---------------------------------------------------------- self-checking
def _as_dict(value):
    """payload/stem columns are stored as JSON text; tolerate dicts too."""
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return value or {}


def verify_question(question_type, payload):
    """Run the question's stored reference answer through its own grader.

    Returns a list of human-readable issues (empty = the item is internally
    consistent). Never raises: a broken payload becomes an issue, not a crash.
    """
    payload = _as_dict(payload)
    issues = []
    try:
        if question_type == "mcq":
            options = payload.get("options") or []
            ids = [o.get("id") for o in options]
            if len(options) < 2:
                issues.append(f"only {len(options)} option(s) (need >= 2)")
            if len(set(ids)) != len(ids):
                issues.append("duplicate option ids")
            answer = payload.get("answer")
            if answer not in ids:
                issues.append(f"answer {answer!r} is not one of {ids}")
            elif not grade_mcq(payload, answer)["is_correct"]:
                issues.append("answer key fails grade_mcq")
        elif question_type == "code_output":
            expected = payload.get("expected_output")
            if not isinstance(expected, str) or not expected.strip():
                issues.append("empty expected_output")
            elif not grade_code_output(payload, expected)["is_correct"]:
                issues.append("expected_output is rejected by grade_code_output "
                              "(check the match mode)")
            else:
                # SEMANTIC check: actually run the code and compare reality
                # with the stored expectation (catches wrong answer keys).
                from src.sandbox import run_code
                res = run_code(str(payload.get("code", "")),
                               timeout_s=float(payload.get("timeout_s", 3.0)))
                if res["status"] != "ok":
                    issues.append(f"code does not run cleanly "
                                  f"({res['status']}): "
                                  f"{(res.get('stderr') or '')[:200]}")
                elif not grade_code_output(payload, res["stdout"])["is_correct"]:
                    issues.append(
                        f"expected_output {expected!r} != actual output "
                        f"{res['stdout']!r} (answer key is wrong)")
        elif question_type == "scenario":
            # P17: self-check the rubric - a synthetic answer containing
            # every keyword must reach full score (and thus min_score).
            rubric = payload.get("rubric")
            if not isinstance(rubric, list) or not rubric:
                issues.append("no rubric criteria")
            else:
                synthetic = " ".join(
                    str(k) for c in rubric if isinstance(c, dict)
                    for k in (c.get("keywords") or []))
                result = grade_scenario(payload, synthetic)
                if not result["is_correct"]:
                    issues.append("rubric does not reach min_score even with "
                                  "every keyword present (check weights / "
                                  "min_score)")
                if grade_scenario(payload, "")["is_correct"]:
                    issues.append("empty answer passes the rubric (min_score "
                                  "or keywords too permissive)")
        elif question_type == "practical":
            # P17: same acceptance contract as coding, plus the reference
            # solution must also satisfy the static patterns.
            tests = payload.get("tests")
            if not isinstance(tests, list) or not tests:
                issues.append("no hidden test cases")
            ref = payload.get("reference_solution")
            if not ref or not str(ref).strip():
                issues.append("no reference_solution")
            elif tests:
                result = grade_practical(payload, str(ref))
                ev = result["evidence"]
                static = ev.get("static") or {}
                if not result["is_correct"]:
                    issues.append(
                        f"reference solution fails its own acceptance "
                        f"(tests {ev['passed']}/{ev['total']}, static "
                        f"{static.get('passed')}/{static.get('total')}, "
                        f"missing={static.get('required_missing')}, "
                        f"forbidden={static.get('forbidden_hit')})")
        else:  # coding / debug
            tests = payload.get("tests")
            if not isinstance(tests, list) or not tests:
                issues.append("no hidden test cases")
            ref = payload.get("reference_solution")
            if not ref or not str(ref).strip():
                issues.append("no reference_solution")
            elif tests:
                result = grade_coding(payload, str(ref))
                ev = result["evidence"]
                if not result["is_correct"]:
                    issues.append(
                        f"reference solution fails its own hidden tests: "
                        f"{ev['passed']}/{ev['total']} "
                        f"(status={ev['runtime_status']})")
    except Exception as exc:                       # malformed payload
        issues.append(f"self-check crashed: {type(exc).__name__}: {exc}")
    return issues


# ------------------------------------------------------------- formatting
def format_question(row):
    """One printable block per stored question (answer key included: this is
    a REVIEW tool for humans, never served to test-takers)."""
    payload = _as_dict(row["payload"])
    lines = [f"[{row['question_key']}] {row['question_type']}  "
             f"difficulty={row['difficulty']}  status={row['validation_status']}"]
    stem = _as_dict(row["stem"]).get("en") or "(no stem)"
    lines.append(f"  Q: {stem}")
    if row["question_type"] == "mcq":
        for o in payload.get("options") or []:
            mark = " <- ANSWER" if o.get("id") == payload.get("answer") else ""
            lines.append(f"    {o.get('id')}) {o.get('text')}{mark}")
    elif row["question_type"] == "code_output":
        code = str(payload.get("code", "")).replace("\n", "\n      ")
        lines.append(f"      code: {code}")
        lines.append(f"      expected: {payload.get('expected_output')!r} "
                     f"(match={payload.get('match')})")
    elif row["question_type"] == "scenario":
        lines.append(f"      min_score: {payload.get('min_score', 0.6)}")
        for c in payload.get("rubric") or []:
            lines.append(f"        - {c.get('id')} (w={c.get('weight', 1)}): "
                         f"{', '.join(c.get('keywords') or [])}")
    elif row["question_type"] == "practical":
        tests = payload.get("tests") or []
        lines.append(f"      tests: {len(tests)} hidden case(s)")
        for t in tests[:3]:
            lines.append(f"        - {t.get('name')}: stdin={t.get('stdin')!r} "
                         f"-> {t.get('expected')!r}")
        if len(tests) > 3:
            lines.append(f"        ... {len(tests) - 3} more")
        lines.append(f"      required: {payload.get('required') or []}")
        lines.append(f"      forbidden: {payload.get('forbidden') or []}")
        ref = str(payload.get("reference_solution", "")).rstrip()
        lines.append("      reference solution:")
        for ln in ref.splitlines() or [""]:
            lines.append(f"        {ln}")
    else:                                          # coding / debug
        tests = payload.get("tests") or []
        lines.append(f"      tests: {len(tests)} hidden case(s)")
        for t in tests[:3]:
            lines.append(f"        - {t.get('name')}: stdin={t.get('stdin')!r} "
                         f"-> {t.get('expected')!r}")
        if len(tests) > 3:
            lines.append(f"        ... {len(tests) - 3} more")
        ref = str(payload.get("reference_solution", "")).rstrip()
        lines.append("      reference solution:")
        for ln in ref.splitlines() or [""]:
            lines.append(f"        {ln}")
    if row.get("source"):
        lines.append(f"  source: {row['source']} "
                     f"(generated_by={row.get('generated_by')})")
    return "\n".join(lines)


# ------------------------------------------------------------------- main
def _query(path, status="all", key=None):
    """Read every stored question (optionally filtered) as plain dicts."""
    import sqlite3
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        sql = ("SELECT question_key, question_type, difficulty, stem, payload, "
               "validation_status, source, generated_by FROM questions")
        args = []
        if status != "all":
            sql += " WHERE validation_status=?"
            args.append(status)
        if key:
            sql += (" AND" if "WHERE" in sql else " WHERE") + " question_key LIKE ?"
            args.append(f"%{key}%")
        sql += " ORDER BY question_key"
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def collect(path=DB_PATH, status="all", key=None):
    """Structured, READ-ONLY self-check for UIs (P13): no prints, no writes.

    Returns {'items', 'total', 'with_issues', 'approved', 'by_status'} where
    each item carries the stored fields plus 'issues' (list), 'ok' and a
    'printable' human-review block (answer keys included: this is a REVIEW
    view for admins, never served to test-takers).
    """
    items, by_status, with_issues = [], {}, 0
    for row in _query(path, status=status, key=key):
        payload = _as_dict(row["payload"])
        stem = _as_dict(row["stem"])
        issues = verify_question(row["question_type"], payload)
        item = {
            "question_key": row["question_key"],
            "question_type": row["question_type"],
            "difficulty": row["difficulty"],
            "validation_status": row["validation_status"],
            "source": row.get("source"),
            "generated_by": row.get("generated_by"),
            "stem": stem.get("en") or "",
            "issues": issues,
            "ok": not issues,
            "printable": format_question({**row, "payload": payload,
                                          "stem": stem}),
        }
        items.append(item)
        by_status[row["validation_status"]] = (
            by_status.get(row["validation_status"], 0) + 1)
        with_issues += bool(issues)
    return {"items": items, "total": len(items),
            "with_issues": with_issues,
            "approved": by_status.get("approved", 0),
            "by_status": by_status}


def approve_checked(path=DB_PATH, status="draft"):
    """Two-step approval gate for UIs (mirrors `review --approve`).

    1. self-check every question in `status` (default: the drafts that
       approve_all would flip);
    2. REFUSE with ValueError if ANY of them has an issue — nothing is
       written on refusal;
    3. only then flip draft -> approved.

    The human step (actually reading the items) stays the caller's job:
    this never approves on page load, only when explicitly invoked.
    """
    rows = _query(path, status=status)
    bad = []
    for row in rows:
        issues = verify_question(row["question_type"], _as_dict(row["payload"]))
        if issues:
            bad.append(f"{row['question_key']}: {issues[0]}")
    if bad:
        raise ValueError(
            f"REFUSED: {len(bad)} question(s) failed the self-check; fix "
            f"them before approving ({'; '.join(bad[:3])})")
    from src.seed import approve_all
    approved = approve_all(path)
    return {"approved": approved, "checked": len(rows), "with_issues": 0}


def review(path=DB_PATH, status="draft", key=None, approve=False):
    """Print the bank + self-check results; optionally approve afterwards.

    Returns {'total', 'with_issues', 'approved'} for CLI/tests.
    """
    rows = _query(path, status=status, key=key)

    total, with_issues = 0, 0
    for row in rows:
        item = dict(row)
        item["payload"] = _as_dict(row["payload"])
        item["stem"] = _as_dict(row["stem"])
        issues = verify_question(item["question_type"], item["payload"])
        total += 1
        with_issues += bool(issues)
        print(format_question(item))
        if issues:
            for msg in issues:
                print(f"  !! ISSUE: {msg}")
        else:
            print("  ok: self-check passed")
        print("-" * 72)

    approved = 0
    if approve:
        if with_issues:
            print(f"REFUSED: {with_issues} question(s) failed the "
                  f"self-check; fix them before approving.")
        else:
            approved = _approve(path)
            print(f"approved {approved} question(s) (human review recorded "
                  f"by running --approve)")
    print(f"reviewed {total} question(s), {with_issues} with issues")
    return {"total": total, "with_issues": with_issues,
            "approved": approved}


def _approve(path):
    from src.seed import approve_all
    return approve_all(path)


# ------------------------------------------------- translations gate (P18)
def review_translations(path=DB_PATH, status="all"):
    """Print every stored Arabic translation next to its English stem
    (READ-ONLY, no writes). This is the human step of the two-step gate:
    read it, then run --approve-translations.

    The automated part only proves the structure is sound (Arabic present,
    mcq option ids match the English ones, no answer key smuggled into the
    overlay) - it cannot judge whether the Arabic is good translation, so
    approval is never automatic.
    """
    from src.question_i18n import verify_translations
    items = verify_translations(path, status=status)
    with_issues = 0
    for item in items:
        print(f"[{item['status']}] {item['question_key']} "
              f"({item['question_type']}) · source={item['source']}")
        print(f"  EN: {item['stem_en']}")
        print(f"  AR: {item['stem_ar'] or '(none)'}")
        if item["overlay"]:
            print("  overlay: " + json.dumps(item["overlay"],
                                             ensure_ascii=False))
        if item["issues"]:
            with_issues += 1
            for msg in item["issues"]:
                print(f"  !! ISSUE: {msg}")
        else:
            print("  ok: structural self-check passed")
        print("-" * 72)
    print(f"reviewed {len(items)} translation(s), {with_issues} "
          f"with issues")
    return {"total": len(items), "with_issues": with_issues}


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(
        description="Review the question bank before approving it")
    parser.add_argument("--status", default="draft", choices=STATUSES,
                        help="which validation_status to review")
    parser.add_argument("--key", default=None,
                        help="only questions whose key contains this text")
    parser.add_argument("--approve", action="store_true",
                        help="flip draft -> approved (ONLY after human review)")
    parser.add_argument("--review-translations", action="store_true",
                        help="print stored Arabic translations next to the "
                             "English stems (read-only, P18)")
    parser.add_argument("--approve-translations", action="store_true",
                        help="flip draft -> approved for translations "
                             "(prints the review first; ONLY after a human "
                             "read it)")
    parser.add_argument("--db", default=str(DB_PATH))
    args = parser.parse_args(argv)
    if args.review_translations or args.approve_translations:
        review_translations(path=args.db)
        if args.approve_translations:
            from src.question_i18n import approve_translations
            try:
                res = approve_translations(args.db)
            except ValueError as e:
                print(str(e))
                return 1
            print(f"approved {res['approved']} Arabic translation(s) "
                  f"(human review recorded by running "
                  f"--approve-translations)")
        return 0
    review(path=args.db, status=args.status, key=args.key,
           approve=args.approve)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
