"""Phase P6: deterministic proficiency scoring (rule_v1) + profile reads.

The scoring engine is the AUTHORITATIVE proficiency decision-maker (project
rule: the AI never owns proficiency). It converts stored evidence only:
  * input  -> answered session_questions (is_correct, score, difficulty)
  * output -> skill_proficiency rows (level_label, score, confidence,
              evidence_coverage, method='rule_v1')

Honest classification (docs/research/SOURCES.md -> experimental): the numeric
thresholds were DRAFT assumptions until Phase P14, which calibrated them with
the deterministic invariant harness in `src/calibration.py` (exhaustive grid
over n x correct x max_difficulty + boundary table + honest empirical path).
The calibration found and fixed one over-claim: 'advanced' was reachable from
2 correct answers -> MIN_ADVANCED_EVIDENCE now requires >= 3 items. Applied
while rule_v1 was still draft and BEFORE any skill_proficiency row existed
(verified 0 rows), so the version string stays rule_v1; any FUTURE threshold
change must ship as rule_v2 (rows coexist by `method`). They are versioned
through `method` so a future rule_v2 can coexist with rows produced by
rule_v1.

Invariants:
  * no evidence -> no row (a level is never invented)
  * fewer than MIN_EVIDENCE answered items for a sub-skill
    -> 'insufficient_evidence', never a guessed label
  * higher levels require actually attempting harder items
    (difficulty cap: never claim 'advanced' from difficulty-1 evidence only)
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import DB_PATH  # noqa: E402
from src.database import Database  # noqa: E402

RULE_VERSION = "rule_v1"
LEVEL_ORDER = ["beginner", "developing", "intermediate", "advanced"]
INSUFFICIENT = "insufficient_evidence"

# ---- calibrated thresholds (P14: validated by src/calibration.py) ----
MIN_EVIDENCE = 2             # answered items needed for any level label
MIN_ADVANCED_EVIDENCE = 3    # P14: 'advanced' needs >= 3 items (calibration
                             # found 2 correct answers could claim it)
FULL_SUB_SKILL_COVERAGE = 3  # items == full coverage of one sub-skill
SKILL_COVERAGE_FLOOR = 0.34  # rollup needs >= ~1/3 of sub-skills evidenced
BAND_ADVANCED = 0.85
BAND_INTERMEDIATE = 0.70
BAND_DEVELOPING = 0.45


def band(acc):
    """Accuracy -> nominal level band (before the difficulty cap)."""
    if acc >= BAND_ADVANCED:
        return "advanced"
    if acc >= BAND_INTERMEDIATE:
        return "intermediate"
    if acc >= BAND_DEVELOPING:
        return "developing"
    return "beginner"


def _cap_for_max_difficulty(max_difficulty):
    """The hardest item actually attempted limits how high a claim can go."""
    if max_difficulty is None or max_difficulty <= 1:
        return "developing"
    if max_difficulty == 2:
        return "intermediate"
    return "advanced"


def level_for(n, correct, max_difficulty):
    """Rule for one sub-skill (or the rollup): n answered items, `correct`
    of them correct, `max_difficulty` = hardest item attempted."""
    if n < MIN_EVIDENCE:
        return INSUFFICIENT
    lvl = band(correct / n)
    if lvl == "advanced" and n < MIN_ADVANCED_EVIDENCE:
        lvl = "intermediate"          # P14 calibration: thin evidence
    cap = _cap_for_max_difficulty(max_difficulty)
    return lvl if LEVEL_ORDER.index(lvl) <= LEVEL_ORDER.index(cap) else cap


def confidence_for(n, correct, coverage):
    """Coverage-scaled certainty in [0, 1]: clear signals (accuracy near 0 or
    1) and more items raise confidence; an ambiguous ~0.5 with few items
    lowers it. Draft heuristic, experimental."""
    if n == 0:
        return 0.0
    acc = correct / n
    return round(coverage * (0.5 + 0.5 * abs(2 * acc - 1)), 4)


def compute_from_rows(rows, total_sub_skills):
    """Pure aggregation (no DB access) -> profile dict.

    rows: answered items with sub_skill_id, sub_skill_key, is_correct,
    asked_difficulty.
    """
    by_sub = {}
    for r in rows:
        by_sub.setdefault(r["sub_skill_id"], []).append(r)

    sub_profiles = []
    for sub_id in sorted(by_sub, key=lambda k: (k is None, k)):
        items = by_sub[sub_id]
        n = len(items)
        correct = sum(1 for i in items if i["is_correct"] == 1)
        max_d = max(i["asked_difficulty"] or 1 for i in items)
        coverage = min(1.0, n / FULL_SUB_SKILL_COVERAGE)
        sub_profiles.append({
            "sub_skill_id": sub_id,
            "sub_skill_key": items[0].get("sub_skill_key"),
            "level": level_for(n, correct, max_d),
            "score": round(correct / n, 4),
            "confidence": confidence_for(n, correct, coverage),
            "evidence_coverage": round(coverage, 4),
        })

    total_n = len(rows)
    total_correct = sum(1 for r in rows if r["is_correct"] == 1)
    max_d = max((r["asked_difficulty"] or 1) for r in rows)
    coverage = (len(by_sub) / total_sub_skills) if total_sub_skills else 0.0
    acc = total_correct / total_n if total_n else 0.0

    if total_n < MIN_EVIDENCE or coverage < SKILL_COVERAGE_FLOOR:
        skill_level = INSUFFICIENT
    else:
        lvl = band(acc)
        if lvl == "advanced" and total_n < MIN_ADVANCED_EVIDENCE:
            lvl = "intermediate"      # P14 calibration: same rule as rollup
        cap = _cap_for_max_difficulty(max_d)
        skill_level = lvl if LEVEL_ORDER.index(lvl) <= LEVEL_ORDER.index(cap) else cap

    skill_profile = {
        "level": skill_level,
        "score": round(acc, 4),
        "confidence": confidence_for(total_n, total_correct, coverage),
        "evidence_coverage": round(min(1.0, coverage), 4),
    }
    return {"skill": skill_profile, "sub_skills": sub_profiles}


# ------------------------------------------------------------------ DB I/O
# Only a student's FIRST answer to a question is proficiency evidence: the
# answer is revealed after grading, so later attempts would inflate the score.
# Expects the aliases `sq` (session_questions) and `ts` (test_sessions).
# Later attempts stay stored for audit and in their own session report.
FIRST_ATTEMPT_SQL = (
    "NOT EXISTS (SELECT 1 FROM session_questions p "
    "JOIN test_sessions pt ON pt.id = p.session_id "
    "WHERE pt.student_id = ts.student_id AND p.question_id = sq.question_id "
    "AND p.answered_at IS NOT NULL "
    "AND (p.answered_at < sq.answered_at "
    "OR (p.answered_at = sq.answered_at AND p.id < sq.id)))")

def _upsert(conn, student_id, skill_id, sub_skill_id, sp):
    existing = conn.execute(
        "SELECT id FROM skill_proficiency WHERE student_id=? AND skill_id=? "
        "AND sub_skill_id IS ?", (student_id, skill_id, sub_skill_id)).fetchone()
    if existing:
        conn.execute(
            "UPDATE skill_proficiency SET level_label=?, score=?, confidence=?, "
            "evidence_coverage=?, method=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (sp["level"], sp["score"], sp["confidence"], sp["evidence_coverage"],
             RULE_VERSION, existing["id"]))
    else:
        conn.execute(
            "INSERT INTO skill_proficiency(student_id, skill_id, sub_skill_id, "
            "level_label, score, confidence, evidence_coverage, method) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (student_id, skill_id, sub_skill_id, sp["level"], sp["score"],
             sp["confidence"], sp["evidence_coverage"], RULE_VERSION))


def update_proficiency(conn, student_id, skill_id):
    """Recompute and persist skill_proficiency for (student, skill) from ALL
    stored evidence (sessions accumulate). Returns the profile, or None when
    there is no evidence yet (nothing is written then)."""
    rows = [dict(r) for r in conn.execute(
        "SELECT sq.is_correct, sq.asked_difficulty, "
        "       ss.id AS sub_skill_id, ss.sub_skill_key "
        "FROM session_questions sq "
        "JOIN test_sessions ts ON ts.id = sq.session_id "
        "JOIN questions q ON q.id = sq.question_id "
        "JOIN sub_skills ss ON ss.id = q.sub_skill_id "
        "WHERE ts.student_id = ? AND ts.skill_id = ? "
        "  AND sq.answered_at IS NOT NULL "
        f"  AND {FIRST_ATTEMPT_SQL} "
        "ORDER BY sq.position", (student_id, skill_id))]
    total_sub = conn.execute(
        "SELECT COUNT(*) FROM sub_skills WHERE skill_id=?",
        (skill_id,)).fetchone()[0]
    if not rows or not total_sub:
        return None
    profile = compute_from_rows(rows, total_sub)
    for sp in profile["sub_skills"]:
        _upsert(conn, student_id, skill_id, sp["sub_skill_id"], sp)
    _upsert(conn, student_id, skill_id, None, profile["skill"])
    return profile


def get_profile(conn, student_id, skill_key):
    """Read the stored profile: {'skill': rollup row|None, 'sub_skills': [...]}"""
    skill = conn.execute(
        "SELECT id FROM framework_skills WHERE skill_key=? ORDER BY id DESC LIMIT 1",
        (skill_key,)).fetchone()
    if not skill:
        raise ValueError(f"unknown skill {skill_key!r}")
    rows = [dict(r) for r in conn.execute(
        "SELECT sp.*, ss.sub_skill_key FROM skill_proficiency sp "
        "LEFT JOIN sub_skills ss ON ss.id = sp.sub_skill_id "
        "WHERE sp.student_id=? AND sp.skill_id=? "
        "ORDER BY ss.sub_skill_key", (student_id, skill["id"]))]
    rollup = next((r for r in rows if r["sub_skill_id"] is None), None)
    subs = [r for r in rows if r["sub_skill_id"] is not None]
    return {"skill": rollup, "sub_skills": subs}


class ProficiencyEngine:
    """DB-facing wrapper (mirrors AssessmentService style)."""

    def __init__(self, db_path=DB_PATH, db=None):
        self.db = db or Database(db_path)

    def rescore(self, student_id, skill_key="SK-PYTHON"):
        with self.db.conn() as c:
            skill = c.execute(
                "SELECT id FROM framework_skills WHERE skill_key=? "
                "ORDER BY id DESC LIMIT 1", (skill_key,)).fetchone()
            if not skill:
                raise ValueError(f"unknown skill {skill_key!r}")
            return update_proficiency(c, student_id, skill["id"])

    def get_profile(self, student_id, skill_key="SK-PYTHON"):
        with self.db.conn() as c:
            return get_profile(c, student_id, skill_key)
