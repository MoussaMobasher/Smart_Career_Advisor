"""Phase P14: calibration & validation harness for the scoring rule (rule_v1).

Why this exists (honest scope):
  * `src/scoring.py` thresholds were explicitly marked DRAFT "pending item
    analysis and expert review". This module IS that calibration step for
    what can be done deterministically, without inventing research data:
      1. INVARIANT HARNESS - exhaustively enumerate the evidence grid
         (n x correct x max_difficulty) through the real `level_for` /
         `compute_from_rows` code and assert the properties the project
         claims (monotonicity, difficulty cap, evidence minimums).
      2. BOUNDARY TABLE - compute, don't hardcode, the minimal evidence
         pattern that reaches each level (useful for the report and for
         spotting over-claiming).
      3. EMPIRICAL REPORT - read REAL completed sessions and report
         per-level score distributions; below `min_sessions` it honestly
         returns status='insufficient_data' and proposes NOTHING.
         There is no learner-response dataset in this project yet, so
         threshold fitting on data is explicitly refused rather than
         faked.

What calibration CHANGED (P14 finding, applied to scoring.py):
  * The grid showed `level_for(2, 2, 4) == 'advanced'` - a top-level claim
    from two correct answers. rule_v1 gained MIN_ADVANCED_EVIDENCE = 3
    (band 'advanced' with fewer items clamps down to 'intermediate').
    All other invariants already held. This was applied while rule_v1 was
    still draft AND before any skill_proficiency row existed (verified:
    0 rows), so no version bump was needed; a FUTURE threshold change must
    ship as rule_v2 (rows would then coexist by `method`).

CLI:  python -m src.calibration     (read-only, prints the three sections)
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import DB_PATH  # noqa: E402
from src.scoring import (BAND_ADVANCED, BAND_DEVELOPING, BAND_INTERMEDIATE,  # noqa: E402
                         INSUFFICIENT, LEVEL_ORDER, MIN_ADVANCED_EVIDENCE,
                         MIN_EVIDENCE, RULE_VERSION, SKILL_COVERAGE_FLOOR,
                         _cap_for_max_difficulty, band, confidence_for,
                         level_for)

# grid used by the invariant harness (exhaustive within these bounds)
N_RANGE = range(1, 9)
DIFFICULTIES = (1, 2, 3, 4)
DEFAULT_MIN_SESSIONS = 5     # empirical calibration refuses below this


def _index(level):
    """Level -> ordinal; INSUFFICIENT sorts before every real level."""
    if level == INSUFFICIENT:
        return -1
    return LEVEL_ORDER.index(level)


def invariant_report():
    """Run every claimed property over the full evidence grid.

    Returns a list of human-readable violations; EMPTY means the rule
    satisfies all invariants on the enumerated grid.
    """
    violations = []
    grid = {}                      # (n, correct, max_d) -> level

    for n in N_RANGE:
        for correct in range(0, n + 1):
            for max_d in DIFFICULTIES:
                lvl = level_for(n, correct, max_d)
                grid[(n, correct, max_d)] = lvl

                # 1. evidence minimum: below MIN_EVIDENCE -> never a label
                if n < MIN_EVIDENCE and lvl != INSUFFICIENT:
                    violations.append(
                        f"min-evidence: n={n} correct={correct} max_d={max_d} "
                        f"-> {lvl} (must be {INSUFFICIENT})")
                if n < MIN_EVIDENCE:
                    continue

                # 2. every real level is a known level
                if lvl not in LEVEL_ORDER:
                    violations.append(
                        f"unknown-level: n={n} correct={correct} max_d={max_d} "
                        f"-> {lvl!r}")
                    continue

                # 3. difficulty cap: the hardest item attempted bounds the claim
                cap = _cap_for_max_difficulty(max_d)
                if _index(lvl) > _index(cap):
                    violations.append(
                        f"difficulty-cap: n={n} correct={correct} max_d={max_d} "
                        f"-> {lvl} exceeds cap {cap}")

                # 4. P14: advanced needs at least MIN_ADVANCED_EVIDENCE items
                if lvl == "advanced" and n < MIN_ADVANCED_EVIDENCE:
                    violations.append(
                        f"advanced-without-evidence: only n={n} items "
                        f"(need {MIN_ADVANCED_EVIDENCE})")

                # 5. monotonicity in accuracy (same n, max_d)
                if correct > 0:
                    prev = grid[(n, correct - 1, max_d)]
                    if prev != INSUFFICIENT and \
                            _index(lvl) < _index(prev):
                        violations.append(
                            f"accuracy-not-monotone: n={n} max_d={max_d} "
                            f"{correct - 1} correct -> {prev} but "
                            f"{correct} correct -> {lvl}")

        # 6. monotonicity in difficulty (same n, correct) - checked per n
        for correct in range(0, n + 1):
            for prev_d, d in zip(DIFFICULTIES, DIFFICULTIES[1:]):
                a, b = grid[(n, correct, prev_d)], grid[(n, correct, d)]
                if a != INSUFFICIENT and _index(b) < _index(a):
                    violations.append(
                        f"difficulty-not-monotone: n={n} correct={correct} "
                        f"max_d {prev_d} -> {a} but {d} -> {b}")

    # 7. confidence is a probability for every grid point
    for n in N_RANGE:
        for correct in range(0, n + 1):
            for cov in (0.0, 0.34, 0.67, 1.0):
                c = confidence_for(n, correct, cov)
                if not (0.0 <= c <= 1.0):
                    violations.append(
                        f"confidence-out-of-range: n={n} correct={correct} "
                        f"coverage={cov} -> {c}")

    # 8. rollup spot-checks through the REAL aggregation path
    def _rows(spec):
        return [{"sub_skill_id": sid, "sub_skill_key": f"S{sid}",
                 "is_correct": 1 if ok else 0, "asked_difficulty": d}
                for sid, ok, d in spec]

    from src.scoring import compute_from_rows
    floor_case = compute_from_rows(
        _rows([(s, True, 3) for s in (1, 2, 3)]), 9)   # 3/9 sub-skills
    if floor_case["skill"]["level"] != INSUFFICIENT:
        violations.append(
            "coverage-floor: 3/9 evidenced sub-skills with perfect accuracy "
            f"-> {floor_case['skill']['level']} (must be {INSUFFICIENT})")
    broad = compute_from_rows(
        _rows([(s, True, 3) for s in range(1, 10)]), 9)  # all 9, 3 each
    if broad["skill"]["level"] != "advanced":
        violations.append(
            f"rollup-full-evidence: 27/27 correct on d3 -> "
            f"{broad['skill']['level']} (expected advanced)")

    return violations


def boundary_table():
    """Minimal evidence pattern that reaches each level (computed, not
    hardcoded): for every level the smallest n and correct count that
    achieve it at each difficulty cap."""
    rows = []
    for level in LEVEL_ORDER:
        for max_d in DIFFICULTIES:
            found = None
            for n in N_RANGE:
                for correct in range(n + 1):
                    if level_for(n, correct, max_d) == level:
                        found = {"level": level, "max_difficulty": max_d,
                                 "min_items": n, "min_correct": correct,
                                 "accuracy": round(correct / n, 3)}
                        break
                if found:
                    break
            rows.append(found or {"level": level, "max_difficulty": max_d,
                                  "min_items": None, "min_correct": None,
                                  "accuracy": None})
    return rows


def empirical_report(path=DB_PATH, min_sessions=DEFAULT_MIN_SESSIONS):
    """Read REAL completed sessions and summarise score-by-level.

    Below `min_sessions` completed sessions there is nothing to fit
    thresholds on, so the report says exactly that and proposes nothing
    (project rule: never fabricate data or research results).
    READ-ONLY: never writes to the DB.
    """
    import sqlite3
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        completed = conn.execute(
            "SELECT COUNT(*) AS c FROM test_sessions "
            "WHERE status='completed'").fetchone()["c"]
        answered = conn.execute(
            "SELECT COUNT(*) AS c FROM session_questions "
            "WHERE is_correct IS NOT NULL").fetchone()["c"]
        scored = conn.execute(
            "SELECT COUNT(*) AS c FROM skill_proficiency").fetchone()["c"]
        thresholds = {
            "method": RULE_VERSION,
            "min_evidence": MIN_EVIDENCE,
            "min_advanced_evidence": MIN_ADVANCED_EVIDENCE,
            "band_advanced": BAND_ADVANCED,
            "band_intermediate": BAND_INTERMEDIATE,
            "band_developing": BAND_DEVELOPING,
            "skill_coverage_floor": SKILL_COVERAGE_FLOOR,
        }
        base = {"completed_sessions": completed, "answered_items": answered,
                "scored_rows": scored, "thresholds": thresholds}
        if completed < min_sessions:
            base.update({
                "status": "insufficient_data",
                "min_sessions_required": min_sessions,
                "note": (f"only {completed} completed session(s) (< "
                         f"{min_sessions}); no thresholds are proposed - "
                         "fitting on fewer would be pseudo-precision"),
            })
            return base

        # enough real data: per-level score distribution of scored rows
        by_level = {}
        for r in conn.execute(
                "SELECT level_label, COUNT(*) AS n, MIN(score) AS lo, "
                "MAX(score) AS hi, AVG(score) AS mean "
                "FROM skill_proficiency WHERE sub_skill_id IS NOT NULL "
                "GROUP BY level_label"):
            by_level[r["level_label"]] = {
                "rows": r["n"], "min_score": round(r["lo"], 4),
                "max_score": round(r["hi"], 4),
                "mean_score": round(r["mean"], 4)}
        base.update({"status": "ok", "levels": by_level,
                     "note": "distribution only; changing bands requires an "
                             "explicit rule_v2 decision, never an automatic "
                             "rewrite"})
        return base
    finally:
        conn.close()


def main(argv=None):
    """Print the three calibration sections. Read-only."""
    print(f"=== calibration report: {RULE_VERSION} ===")
    violations = invariant_report()
    if violations:
        print(f"INVARIANTS: FAIL ({len(violations)} violation(s))")
        for v in violations:
            print(f"  !! {v}")
    else:
        print("INVARIANTS: PASS (all properties hold on the full grid "
              f"n={N_RANGE.start}..{N_RANGE.stop - 1}, difficulties "
              f"{list(DIFFICULTIES)})")
    print("\n--- minimal evidence per level (computed) ---")
    for row in boundary_table():
        if row["min_items"] is None:
            print(f"  {row['level']:<13} @max_d={row['max_difficulty']}: "
                  "unreachable on this grid")
        else:
            print(f"  {row['level']:<13} @max_d={row['max_difficulty']}: "
                  f">= {row['min_items']} items, >= {row['min_correct']} "
                  f"correct (acc {row['accuracy']})")
    print("\n--- empirical (real sessions) ---")
    emp = empirical_report()
    print(f"  status={emp['status']} completed={emp['completed_sessions']} "
          f"answered={emp['answered_items']} scored={emp['scored_rows']}")
    print(f"  {emp.get('note', '')}")
    return {"violations": violations, "empirical": emp}


if __name__ == "__main__":
    main()
