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

Phase P16 additions (still read-only, still no invented data):
  4. OPERATING CHARACTERISTICS - EXACT combinatorics (no Monte Carlo)
     over the REAL approved-bank difficulty mix: for a hypothesised true
     per-item accuracy p, the exact probability of each awarded level for
     a full-bank attempt, plus over/under-claim rates vs band(p).
     ASSUMPTIONS ARE EXPLICIT AND UNMEASURED: (A1) responses are
     independent Bernoulli trials; A2 'homogeneous' model assumes the same
     p on every item; A3 'difficulty_sensitive' model shifts p by item
     difficulty with a fixed slope (beta, ref) that is an ASSUMPTION, not
     an estimate. This is theory about the rule, NOT empirical findings
     about learners - it must never be reported as measured accuracy.
  5. FIT PIPELINE - `fit_thresholds()` reads REAL rollup score rows and
     proposes band boundaries ONLY when enough scored rows exist AND the
     observed level groups do not overlap; below that it returns
     insufficient_data and proposes nothing. It NEVER writes and NEVER
     changes thresholds: applying a proposal is a manual, explicit
     rule_v2 edit of src/scoring.py.

CLI:  python -m src.calibration     (read-only, prints the sections)
"""
import math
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


def _open_if_ready(path):
    """Connection to an existing assessment database, else None. A missing
    file is not created (sqlite3.connect would create an empty one)."""
    import sqlite3
    if not Path(path).exists():
        return None
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    present = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"test_sessions", "session_questions", "skill_proficiency"} <= present:
        conn.close()
        return None
    return conn


def empirical_report(path=DB_PATH, min_sessions=DEFAULT_MIN_SESSIONS):
    """Read REAL completed sessions and summarise score-by-level.

    Below `min_sessions` completed sessions there is nothing to fit
    thresholds on, so the report says exactly that and proposes nothing
    (project rule: never fabricate data or research results).
    READ-ONLY: never writes to the DB.
    """
    conn = _open_if_ready(path)
    if conn is None:
        return {"completed_sessions": 0, "answered_items": 0, "scored_rows": 0,
                "thresholds": {"method": RULE_VERSION},
                "status": "insufficient_data",
                "min_sessions_required": min_sessions,
                "note": "no assessment database yet; no thresholds are proposed"}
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


# ------------------------------------------- P16: operating characteristics
def difficulty_mix(path=DB_PATH, status="approved"):
    """Real item counts per difficulty for the SERVED pool (approved)."""
    import sqlite3
    if not Path(path).exists():      # no database yet: empty bank
        return {d: 0 for d in DIFFICULTIES}
    conn = sqlite3.connect(path)
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                            "AND name='questions'").fetchone():
            return {d: 0 for d in DIFFICULTIES}
        rows = conn.execute(
            "SELECT difficulty, COUNT(*) AS c FROM questions "
            "WHERE validation_status=? GROUP BY difficulty",
            (status,)).fetchall()
    finally:
        conn.close()
    mix = {d: 0 for d in DIFFICULTIES}
    for d, c in rows:
        mix[int(d)] = int(c)
    return mix


def _binom_pmf(n, p):
    if n <= 0:
        return [1.0]
    return [math.comb(n, k) * (p ** k) * ((1 - p) ** (n - k))
            for k in range(n + 1)]


def _convolve(a, b):
    out = [0.0] * (len(a) + len(b) - 1)
    for i, x in enumerate(a):
        if x:
            for j, y in enumerate(b):
                if y:
                    out[i + j] += x * y
    return out


def _logit(p):
    p = min(max(p, 1e-9), 1 - 1e-9)
    return math.log(p / (1 - p))


def _logistic(z):
    return 1.0 / (1.0 + math.exp(-z))


def _item_accuracies(p, mix, model="homogeneous", beta=0.8, ref=2.5):
    if model == "homogeneous":
        return {d: p for d in mix if mix[d]}
    if model == "difficulty_sensitive":
        # ASSUMPTION A3: logistic shift by difficulty; beta/ref are
        # declared constants of the model, NOT estimates from data
        z = _logit(p)
        return {d: _logistic(z + beta * (ref - d)) for d in mix if mix[d]}
    raise ValueError(f"unknown model {model!r}")


def rollup_oc(p_grid=None, mix=None, model="homogeneous", path=DB_PATH,
              **model_kw):
    """EXACT level probabilities for a full-bank attempt (rollup award).

    Theory about the rule under assumptions A1-A3 (independent Bernoulli
    responses; hypothesised true p) - NOT empirical findings about
    learners. A full-bank attempt covers every sub-skill (coverage 1.0),
    so the award is band(k/total) clamped by the hardest item's cap.
    """
    mix = mix if mix is not None else difficulty_mix(path)
    mix = {d: n for d, n in mix.items() if n}
    if not mix:
        raise ValueError("empty item mix - seed/review the bank first")
    total = sum(mix.values())
    cap = _cap_for_max_difficulty(max(mix))
    if p_grid is None:
        p_grid = [round(0.30 + 0.05 * i, 2) for i in range(14)]  # .30 .. .95
    out = []
    for p in p_grid:
        accs = _item_accuracies(p, mix, model=model, **model_kw)
        dist = [1.0]
        for d in sorted(mix):
            dist = _convolve(dist, _binom_pmf(mix[d], accs[d]))
        probs = {lvl: 0.0 for lvl in LEVEL_ORDER}
        for k, pk in enumerate(dist):
            if pk == 0.0:
                continue
            lvl = band(k / total)
            if lvl == "advanced" and total < MIN_ADVANCED_EVIDENCE:
                lvl = "intermediate"
            lvl = lvl if _index(lvl) <= _index(cap) else cap
            probs[lvl] += pk
        true_band = band(p)
        over = sum(pr for lvl, pr in probs.items()
                   if _index(lvl) > _index(true_band))
        under = sum(pr for lvl, pr in probs.items()
                    if _index(lvl) < _index(true_band))
        out.append({
            "p": p, "model": model, "total_items": total, "cap": cap,
            "true_band": true_band, "probs": probs,
            "p_at_least_intermediate": round(
                probs.get("intermediate", 0.0) +
                probs.get("advanced", 0.0), 6),
            "p_advanced": round(probs.get("advanced", 0.0), 6),
            "overclaim": round(over, 6), "underclaim": round(under, 6),
        })
    return out


def sub_skill_oc(n, p_grid=None, max_difficulty=3):
    """EXACT level probabilities for ONE sub-skill from n answered items.

    Shows the small-sample risk directly: e.g. n=3 and true p=0.7 still
    awards 'advanced' with probability P(3/3) = 0.343 (assumptions A1-A2).
    """
    if n < 1:
        raise ValueError("n must be >= 1")
    if p_grid is None:
        p_grid = [round(0.30 + 0.05 * i, 2) for i in range(14)]
    out = []
    for p in p_grid:
        probs = {INSUFFICIENT: 0.0, **{lvl: 0.0 for lvl in LEVEL_ORDER}}
        for k, pk in enumerate(_binom_pmf(n, p)):
            probs[level_for(n, k, max_difficulty)] += pk
        out.append({"p": p, "n": n, "max_difficulty": max_difficulty,
                    "probs": probs,
                    "p_advanced": round(probs["advanced"], 6)})
    return out


# ------------------------------------------------ P16: threshold fitting
FIT_MIN_ROWS = 5            # below this: no proposal at all
FIT_POWER_ROWS = 50         # below this: proposal is a demo, not a fit


def fit_thresholds(path=DB_PATH, min_rows=FIT_MIN_ROWS):
    """Propose band boundaries from REAL rollup score rows (read-only).

    Gates, in order (a refusal at any gate proposes NOTHING):
      1. at least `min_rows` scored rollup rows (skill_proficiency,
         sub_skill_id IS NULL, method=rule_v1, level != insufficient);
      2. at least two distinct levels present;
      3. adjacent level score groups must NOT overlap.
    Never writes; applying a proposal is a manual rule_v2 edit.
    """
    conn = _open_if_ready(path)
    if conn is None:
        return {"completed_sessions": 0, "rows": 0, "min_rows": min_rows,
                "thresholds": {"method": RULE_VERSION},
                "status": "insufficient_data",
                "note": "no assessment database yet; no boundaries proposed"}
    try:
        completed = conn.execute(
            "SELECT COUNT(*) AS c FROM test_sessions "
            "WHERE status='completed'").fetchone()["c"]
        rows = [dict(r) for r in conn.execute(
            "SELECT score, level_label FROM skill_proficiency "
            "WHERE sub_skill_id IS NULL AND level_label != ? AND method=? "
            "ORDER BY score", (INSUFFICIENT, RULE_VERSION))]
    finally:
        conn.close()
    base = {"completed_sessions": completed, "rows": len(rows),
            "min_rows": min_rows,
            "thresholds": {"method": RULE_VERSION,
                           "band_advanced": BAND_ADVANCED,
                           "band_intermediate": BAND_INTERMEDIATE,
                           "band_developing": BAND_DEVELOPING}}
    if len(rows) < min_rows:
        return {**base, "status": "insufficient_data",
                "note": (f"only {len(rows)} scored rollup row(s) "
                         f"(< {min_rows}); no boundaries proposed")}
    by_level = {}
    for r in rows:
        by_level.setdefault(r["level_label"], []).append(r["score"])
    level_summary = {lvl: {"rows": len(v), "min_score": round(min(v), 4),
                           "max_score": round(max(v), 4)}
                     for lvl, v in by_level.items()}
    present = [lvl for lvl in LEVEL_ORDER if lvl in by_level]
    if len(present) < 2:
        return {**base, "status": "insufficient_variation",
                "note": "scored rows only cover a single level; nothing "
                        "to separate", "levels": level_summary}
    boundaries, overlap = {}, []
    for lo, hi in zip(present, present[1:]):
        max_lo, min_hi = max(by_level[lo]), min(by_level[hi])
        if max_lo >= min_hi:
            overlap.append(f"{lo}/{hi} ({max_lo:.3f} >= {min_hi:.3f})")
        else:
            boundaries[f"{lo}->{hi}"] = round((max_lo + min_hi) / 2, 4)
    if overlap:
        return {**base, "status": "no_proposal_overlap",
                "note": "adjacent level score groups overlap: "
                        + "; ".join(overlap), "levels": level_summary}
    return {**base, "status": "proposal", "boundaries": boundaries,
            "levels": level_summary,
            "power_warning": (f"{len(rows)} < {FIT_POWER_ROWS} rows: a "
                              "pipeline demonstration, not a statistically "
                              "powered fit"),
            "note": "candidates only; applying requires a manual rule_v2 "
                    "edit of src/scoring.py - this function never writes"}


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
    print("\n--- operating characteristics (THEORY: assumptions A1-A3, "
          "not measured data) ---")
    oc = []
    try:
        oc = rollup_oc(p_grid=[0.50, 0.70, 0.85, 0.95])
        for row in oc:
            probs = row["probs"]
            cells = " · ".join(f"{lvl} {probs[lvl]:.2f}"
                               for lvl in LEVEL_ORDER)
            print(f"  p={row['p']:.2f} ({row['model']}): {cells} | "
                  f"overclaim {row['overclaim']:.2f}")
        small = sub_skill_oc(3, p_grid=[0.70, 0.90])
        for row in small:
            print(f"  sub-skill n=3 p={row['p']:.2f}: "
                  f"P(advanced)={row['p_advanced']:.3f} "
                  f"(small-sample risk, same assumptions)")
    except ValueError as e:
        print(f"  skipped: {e}")
    print("\n--- threshold fit (real rollup rows) ---")
    fit = fit_thresholds()
    print(f"  status={fit['status']} rows={fit['rows']}"
          f"/min {fit['min_rows']}")
    if fit.get("boundaries"):
        for pair, value in fit["boundaries"].items():
            print(f"  {pair}: {value}")
    print(f"  {fit.get('note', '')}")
    if fit.get("power_warning"):
        print(f"  {fit['power_warning']}")
    return {"violations": violations, "empirical": emp,
            "oc": oc,
            "fit": fit}


if __name__ == "__main__":
    main()
