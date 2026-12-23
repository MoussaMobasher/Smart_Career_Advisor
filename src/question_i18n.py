"""Arabic question translations (Phase P18).

Rules enforced here and nowhere else:

  * a translation is AI-generated CONTENT -> it is stored with
    status='draft' and is never served before an explicit human approval
    (the same rule as ai_artifacts); this module NEVER writes 'approved';
  * the English question stays the single grading source: an overlay may
    only carry display strings (mcq `options` with the SAME option ids +
    `explanation`), so translating a question can never change a grade, an
    answer key, a hidden test or a rubric;
  * loading is all-or-nothing: any structural problem refuses the WHOLE
    file and writes nothing (the same gate style as seed/bank_editor);
  * approval is two-step: verify_translations() must pass for every draft
    row before approve_translations() flips anything;
  * loading is idempotent: identical content keeps its stored status (an
    approved translation stays approved), changed content resets to draft.

CLI:  python -m src.question_i18n              # load the file (as draft)
      python -m src.review --review-translations    # read EN vs AR
      python -m src.review --approve-translations   # human gate
"""
import json
import re
import sqlite3
from pathlib import Path

from config import DB_PATH  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TRANSLATIONS = ROOT / "seeds" / "translations_ar_v1.json"

ARABIC_RE = re.compile(r"[\u0600-\u06FF]")
# A translation may only carry DISPLAY text. Any other overlay key (answer,
# tests, reference_solution, expected_output, code, starter, rubric, ...)
# is refused by construction, so a translation can never smuggle an answer
# key into the UI or alter what the graders read.
OVERLAY_KEYS = {"options", "explanation"}


def _has_arabic(text):
    return bool(ARABIC_RE.search(text or ""))


def _as_dict(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, (str, bytes)):
        try:
            out = json.loads(value)
            return out if isinstance(out, dict) else {}
        except (ValueError, TypeError):
            return {}
    return {}


def verify_entry(question, entry):
    """Structural issues for one translation entry vs its REAL English row.

    `question` is a dict with question_type / payload / explanation (the
    stored English question); `entry` is {stem: {ar: ...}, overlay: {...}}.

    Read-only and deterministic. It never judges translation QUALITY - that
    is the human reviewer's job - it only refuses content that would break
    serving or grading.
    """
    issues = []
    stem = entry.get("stem")
    if not isinstance(stem, dict):
        issues.append('stem must be an object {"ar": "..."}')
    else:
        unknown = set(stem) - {"ar"}
        if unknown:
            issues.append(f"stem has unknown key(s): {sorted(unknown)}")
        text = stem.get("ar")
        if not isinstance(text, str) or not text.strip():
            issues.append("stem.ar is missing or empty")
        elif not _has_arabic(text):
            issues.append("stem.ar contains no Arabic characters")

    overlay = entry.get("overlay")
    if overlay is None:
        overlay = {}
    if not isinstance(overlay, dict):
        issues.append("overlay must be an object or null")
        return issues
    unknown = set(overlay) - OVERLAY_KEYS
    if unknown:
        issues.append(f"overlay has forbidden key(s): {sorted(unknown)} "
                      "(only display text is translatable: options/"
                      "explanation)")

    payload = _as_dict(question.get("payload"))
    if question.get("question_type") == "mcq":
        en_ids = [o.get("id") for o in payload.get("options") or []]
        ar_opts = overlay.get("options")
        if not isinstance(ar_opts, list):
            issues.append("mcq overlay.options is required")
        else:
            ar_ids = [o.get("id") if isinstance(o, dict) else None
                      for o in ar_opts]
            if ar_ids != en_ids:
                issues.append(f"overlay option ids {ar_ids} do not match "
                              f"the English ids {en_ids}")
            for opt in ar_opts:
                if not isinstance(opt, dict) or \
                        not str(opt.get("text") or "").strip():
                    issues.append("every translated option needs a "
                                  "non-empty text")
                    break
    elif "options" in overlay:
        issues.append("overlay.options is only valid for mcq questions")

    if question.get("explanation") and \
            not str(overlay.get("explanation") or "").strip():
        issues.append("overlay.explanation is required (the English "
                      "question has one)")
    return issues


def _query(path, status="all"):
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        sql = ("SELECT qt.lang, qt.stem, qt.overlay, qt.status, qt.source, "
               "q.id AS question_id, q.question_key, q.question_type, "
               "q.payload, q.explanation, q.stem AS en_stem "
               "FROM question_translations qt "
               "JOIN questions q ON q.id = qt.question_id")
        params = []
        if status != "all":
            sql += " WHERE qt.status = ?"
            params.append(status)
        sql += " ORDER BY q.question_key"
        return [dict(r) for r in conn.execute(sql, params)]
    finally:
        conn.close()


def verify_translations(path=DB_PATH, status="all"):
    """READ-ONLY self-check for the CLI/UI: every stored translation checked
    against its real English question. Never writes anything.

    Returns [{'question_key', 'question_type', 'status', 'source',
              'stem_en', 'stem_ar', 'overlay', 'issues', 'ok'}].
    """
    items = []
    for row in _query(path, status=status):
        stem_ar = _as_dict(row["stem"]).get("ar") or ""
        overlay = _as_dict(row["overlay"]) if row["overlay"] else None
        issues = verify_entry(
            {"question_type": row["question_type"],
             "payload": row["payload"],
             "explanation": row["explanation"]},
            {"stem": {"ar": stem_ar} if stem_ar else {}, "overlay": overlay})
        items.append({
            "question_key": row["question_key"],
            "question_type": row["question_type"],
            "status": row["status"],
            "source": row["source"],
            "stem_en": _as_dict(row["en_stem"]).get("en") or "",
            "stem_ar": stem_ar,
            "overlay": overlay,
            "issues": issues,
            "ok": not issues,
        })
    return items


def load_translations(path=DB_PATH, file_path=DEFAULT_TRANSLATIONS):
    """All-or-nothing, idempotent load of an Arabic translation file.

    New rows always start 'draft' (this function can never approve).
    Re-loading identical content keeps the stored status; changed content
    resets that row to 'draft'. Raises ValueError listing every problem and
    writes NOTHING if any entry is structurally invalid.
    """
    data = json.loads(Path(file_path).read_text(encoding="utf-8"))
    entries = data.get("translations")
    if not isinstance(entries, list) or not entries:
        raise ValueError("translation file has no 'translations' list")
    if data.get("lang") != "ar":
        raise ValueError("translation file lang must be 'ar', got "
                         f"{data.get('lang')!r}")
    source = str(data.get("source") or "human")

    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        q_by_key = {r["question_key"]: dict(r) for r in conn.execute(
            "SELECT id, question_key, question_type, payload, explanation "
            "FROM questions")}
        problems, seen = [], set()
        for entry in entries:
            key = entry.get("question_key") if isinstance(entry, dict) \
                else None
            if not key:
                problems.append("entry without question_key")
                continue
            if key in seen:
                problems.append(f"{key}: duplicate entry in file")
                continue
            seen.add(key)
            q = q_by_key.get(key)
            if q is None:
                problems.append(f"{key}: no such question in the bank")
                continue
            for msg in verify_entry(q, entry):
                problems.append(f"{key}: {msg}")
        if problems:
            raise ValueError(
                f"REFUSED: {len(problems)} translation problem(s); nothing "
                f"written ({'; '.join(problems[:3])})")

        new = updated = kept = 0
        for entry in entries:
            q = q_by_key[entry["question_key"]]
            stem_json = json.dumps(entry["stem"], ensure_ascii=False)
            overlay = entry.get("overlay")
            overlay_json = json.dumps(overlay, ensure_ascii=False) \
                if overlay is not None else None
            cur = conn.execute(
                "SELECT stem, overlay FROM question_translations "
                "WHERE question_id=? AND lang='ar'",
                (q["id"],)).fetchone()
            if cur is None:
                new += 1
            elif cur["stem"] == stem_json and \
                    (cur["overlay"] or "") == (overlay_json or ""):
                kept += 1
            else:
                updated += 1
            conn.execute(
                "INSERT INTO question_translations"
                "(question_id, lang, stem, overlay, status, source) "
                "VALUES(?,?,?,?,'draft',?) "
                "ON CONFLICT(question_id, lang) DO UPDATE SET "
                "  stem=excluded.stem, overlay=excluded.overlay, "
                "  source=excluded.source, updated_at=datetime('now'), "
                "  status=CASE WHEN question_translations.stem=excluded.stem "
                "              AND IFNULL(question_translations.overlay,'') "
                "                = IFNULL(excluded.overlay,'') "
                "       THEN question_translations.status ELSE 'draft' END",
                (q["id"], "ar", stem_json, overlay_json, source))
        conn.commit()
        return {"loaded": len(entries), "new": new, "updated": updated,
                "kept": kept}
    finally:
        conn.close()


def approve_translations(path=DB_PATH):
    """Two-step approval gate (mirrors `review --approve` for questions).

    1. self-check EVERY draft translation against its English question;
    2. REFUSE with ValueError if any fails - nothing is written on refusal;
    3. only then flip draft -> approved.

    The human step (actually reading the Arabic next to the English) stays
    the caller's job: run `python -m src.review --review-translations`
    first. This function never approves anything except draft rows.
    """
    rows = verify_translations(path, status="draft")
    bad = [r for r in rows if not r["ok"]]
    if bad:
        detail = "; ".join(f"{r['question_key']}: {r['issues'][0]}"
                           for r in bad[:3])
        raise ValueError(
            f"REFUSED: {len(bad)} draft translation(s) failed the "
            f"self-check; fix them before approving ({detail})")
    conn = sqlite3.connect(str(path))
    try:
        cur = conn.execute(
            "UPDATE question_translations SET status='approved', "
            "updated_at=datetime('now') WHERE status='draft'")
        conn.commit()
        return {"approved": cur.rowcount, "checked": len(rows)}
    finally:
        conn.close()


def served_translation(conn, question_id):
    """APPROVED Arabic display text for delivery, or None.

    A draft translation and no translation are indistinguishable here on
    purpose: unreviewed content must never reach a test-taker. The overlay
    is display-only (options/explanation); grading never reads it.
    """
    row = conn.execute(
        "SELECT stem, overlay FROM question_translations "
        "WHERE question_id=? AND lang='ar' AND status='approved'",
        (question_id,)).fetchone()
    if row is None:
        return None
    stem_ar = _as_dict(row["stem"]).get("ar")
    if not stem_ar:
        return None
    return {"stem_ar": stem_ar,
            "overlay": _as_dict(row["overlay"]) if row["overlay"] else None}


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(
        description="Load Arabic question translations (always as draft; "
                    "approval lives in src.review --approve-translations)")
    parser.add_argument("--db", default=str(DB_PATH))
    parser.add_argument("--file", default=str(DEFAULT_TRANSLATIONS),
                        help="translation JSON file")
    parser.add_argument("--status", action="store_true",
                        help="also print a per-status summary")
    args = parser.parse_args(argv)
    res = load_translations(args.db, args.file)
    print(f"loaded {res['loaded']} translation(s): {res['new']} new, "
          f"{res['updated']} updated (reset to draft), "
          f"{res['kept']} unchanged")
    if args.status:
        items = verify_translations(args.db)
        by_status, with_issues = {}, 0
        for item in items:
            by_status[item["status"]] = by_status.get(item["status"], 0) + 1
            with_issues += not item["ok"]
        print(f"stored: {by_status or '{}'} · {with_issues} with issues")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
