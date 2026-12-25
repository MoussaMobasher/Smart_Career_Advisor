"""Phase P7: AI Advisor Agent — evidence-grounded guidance, pluggable LLM.

Project rules enforced by this module:
  * The agent NEVER owns the proficiency decision: it only READS the outputs
    of the deterministic engines (src/scoring.py levels, src/assessment.py
    grades) and never writes to skill_proficiency / session_questions.
  * Facts + structure are deterministic (agent_rule_v1): which sub-skill is
    prioritised, what tier it gets, every number in every payload. An optional
    LLM provider may only render the narrative wording over those facts — it
    can never invent levels, scores, question keys or plan order.
  * LLM-generated artifacts are persisted with validation_status='draft' until
    human review (project rule); deterministic template artifacts are 'final'.
  * LLM access is OPTIONAL (P19 resolved A5): the default provider is
    src.llm_provider.OpenAICompatProvider — one OpenAI-compatible HTTP
    client (stdlib urllib, no SDK) configured via SCA_LLM_* env vars; with
    no key the agent is fully functional using deterministic templates.
    A provider only needs `.complete(system, user) -> str` and a `.name`
    attribute — plain Python, no LangChain/CrewAI.

Honest scope (stated, not oversold): the deterministic layer is a simple
explainable rules engine, not a research-grade recommender; the LLM layer is
a rephraser with a facts-only contract, not a reasoner. Both are covered by
tests in tests/test_agent.py.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import DB_PATH  # noqa: E402
from src.assessment import correct_answer_of  # noqa: E402
from src.database import Database  # noqa: E402
from src.scoring import FIRST_ATTEMPT_SQL, INSUFFICIENT, get_profile  # noqa: E402

AGENT_RULE = "agent_rule_v1"

# plan tiers, weakest first. 'assess' = no evidence at all (coverage gap).
TIER_ORDER = {"assess": 0, "practice": 1, "advance": 2, "maintain": 3}
TIER_ACTION = {"assess": "take_questions", "practice": "practice",
               "advance": "advance_difficulty", "maintain": "maintain"}

SYSTEM_PROMPT = (
    "You are a career-advisor assistant inside an assessment platform. "
    "Hard rules: use ONLY the FACTS block provided; never invent numbers, "
    "levels, question keys or recommendations that are not implied by the "
    "facts; if a fact is missing, say the information is unavailable; keep "
    "the message short and friendly."
)


# ---------------------------------------------------------------- LLM port
class LLMProvider:
    """Duck-typed base class: implement name + complete()."""
    name = "llm"

    def complete(self, system, user):
        raise NotImplementedError


def _facts_block(facts):
    return json.dumps(facts, ensure_ascii=False, indent=2, default=str)


def build_explain_prompt(facts):
    user = ("Rewrite the answer feedback below as a short coach message. "
            "Keep every value exactly as given.\n\nFACTS:\n" + _facts_block(facts))
    return SYSTEM_PROMPT, user


def build_plan_prompt(facts):
    user = ("Rewrite the study plan below as a short coach message. Keep "
            "every number and question key exactly as given; do not add "
            "advice the facts do not imply.\n\nFACTS:\n" + _facts_block(facts))
    return SYSTEM_PROMPT, user


def build_summary_prompt(facts):
    user = ("Rewrite the proficiency summary below as a short coach message. "
            "Keep every number exactly as given.\n\nFACTS:\n" + _facts_block(facts))
    return SYSTEM_PROMPT, user


# ------------------------------------------------------- deterministic facts
def tier_for(level):
    """Proficiency level -> plan tier (weakest first)."""
    if level in (INSUFFICIENT, "beginner", "developing"):
        return "practice"
    if level == "intermediate":
        return "advance"
    if level == "advanced":
        return "maintain"
    return "practice"


def build_plan_facts(profile, all_sub_keys, wrong_by_sub, skill_key):
    """Pure: profile (scoring.get_profile shape) + evidence -> plan facts.

    Priority rule (deterministic): coverage gaps (never attempted) first, then
    tier, then lowest score first, then sub_skill_key — so the plan is stable
    and auditable. The next session mode: 'fixed' while coverage is incomplete
    (P6 adaptive needs evidence across difficulties), else 'adaptive'.
    """
    subs = profile["sub_skills"]
    evidenced = {s["sub_skill_key"]: s for s in subs}
    priorities = []

    for key in sorted(set(all_sub_keys) - set(evidenced)):
        priorities.append({
            "sub_skill_key": key, "tier": "assess",
            "action": TIER_ACTION["assess"], "level": None, "score": None,
            "wrong_question_keys": list(wrong_by_sub.get(key, [])),
        })
    for s in subs:
        tier = tier_for(s["level_label"])
        priorities.append({
            "sub_skill_key": s["sub_skill_key"], "tier": tier,
            "action": TIER_ACTION[tier], "level": s["level_label"],
            "score": s["score"], "confidence": s["confidence"],
            "evidence_coverage": s["evidence_coverage"],
            "wrong_question_keys": list(wrong_by_sub.get(s["sub_skill_key"], [])),
        })
    priorities.sort(key=lambda p: (TIER_ORDER[p["tier"]],
                                   -1.0 if p["score"] is None else p["score"],
                                   p["sub_skill_key"]))

    overall = profile["skill"]
    has_gaps = any(p["tier"] == "assess" for p in priorities)
    if overall is None or overall["level_label"] == INSUFFICIENT or has_gaps:
        next_mode = "fixed"
    else:
        next_mode = "adaptive"

    return {
        "source": AGENT_RULE,
        "skill_key": skill_key,
        "overall": (None if overall is None else {
            "level": overall["level_label"], "score": overall["score"],
            "confidence": overall["confidence"],
            "evidence_coverage": overall["evidence_coverage"]}),
        "priorities": priorities,
        "next_session_mode": next_mode,
    }


def build_summary_facts(profile, sessions_completed, all_sub_keys, skill_key):
    """Pure: profile -> coach-summary facts (every number copied, none made up)."""
    subs = profile["sub_skills"]
    evidenced_keys = {s["sub_skill_key"] for s in subs}
    gaps = sorted(set(all_sub_keys) - evidenced_keys)
    strongest = sorted(
        [s for s in subs if s["level_label"] in ("advanced", "intermediate")],
        key=lambda s: (-s["score"], s["sub_skill_key"]))
    weakest = sorted(
        [s for s in subs if tier_for(s["level_label"]) == "practice"],
        key=lambda s: (s["score"], s["sub_skill_key"]))
    overall = profile["skill"]
    return {
        "source": AGENT_RULE,
        "skill_key": skill_key,
        "overall": (None if overall is None else {
            "level": overall["level_label"], "score": overall["score"],
            "confidence": overall["confidence"],
            "evidence_coverage": overall["evidence_coverage"]}),
        "sessions_completed": sessions_completed,
        "coverage": {"evidenced": len(subs), "total": len(all_sub_keys)},
        "strongest": [s["sub_skill_key"] for s in strongest],
        "weakest": [s["sub_skill_key"] for s in weakest],
        "gaps": gaps,
    }


def build_explain_facts(row):
    """Pure: an answered session_question row (joined) -> explanation facts."""
    payload = json.loads(row["payload"])
    evidence = json.loads(row["evidence"]) if row["evidence"] else None
    return {
        "source": AGENT_RULE,
        "question_key": row["question_key"],
        "question_type": row["question_type"],
        "difficulty": row["asked_difficulty"],
        "sub_skill_key": row["sub_skill_key"],
        "is_correct": bool(row["is_correct"]),
        "score": row["score"],
        "answer_text": row["answer_text"],
        "correct_answer": correct_answer_of(row["question_type"], payload),
        "explanation": row["explanation"],
        "grading": evidence,
    }


# ------------------------------------------------------ deterministic text
def _pct(x):
    return "n/a" if x is None else f"{100 * x:.0f}%"


def render_explain(facts):
    verdict = "Correct" if facts["is_correct"] else "Incorrect"
    lines = [f"{verdict}: {facts['question_key']} "
             f"({facts['question_type']}, difficulty {facts['difficulty']}, "
             f"{facts['sub_skill_key']})."]
    if facts["explanation"]:
        lines.append(f"Why: {facts['explanation']}")
    lines.append(f"Score: {_pct(facts['score'])}.")
    return "\n".join(lines)


def render_plan(facts):
    lines = []
    o = facts["overall"]
    if o is None:
        lines.append(f"No evidence yet for {facts['skill_key']}: "
                     "take a fixed-mode assessment first.")
    else:
        lines.append(f"Overall: {o['level']} "
                     f"(score {_pct(o['score'])}, coverage {_pct(o['evidence_coverage'])}).")
    for p in facts["priorities"]:
        if p["tier"] == "assess":
            lines.append(f"- {p['sub_skill_key']}: no evidence yet -> take questions.")
        else:
            wrong = (f", review missed: {', '.join(p['wrong_question_keys'])}"
                     if p["wrong_question_keys"] else "")
            lines.append(f"- {p['sub_skill_key']}: {p['tier']} "
                         f"({p['level']}, score {_pct(p['score'])}){wrong}.")
    lines.append(f"Next session mode: {facts['next_session_mode']}.")
    return "\n".join(lines)


def render_summary(facts):
    o = facts["overall"]
    cov = facts["coverage"]
    if o is None:
        head = (f"No evidence yet for {facts['skill_key']} "
                f"(0 of {cov['total']} sub-skills assessed).")
    else:
        head = (f"Overall {o['level']} — score {_pct(o['score'])}, "
                f"confidence {_pct(o['confidence'])}, "
                f"{cov['evidenced']}/{cov['total']} sub-skills assessed "
                f"over {facts['sessions_completed']} completed session(s).")
    parts = [head]
    if facts["strongest"]:
        parts.append("Strongest: " + ", ".join(facts["strongest"]) + ".")
    if facts["weakest"]:
        parts.append("Needs practice: " + ", ".join(facts["weakest"]) + ".")
    if facts["gaps"]:
        parts.append("Not yet assessed: " + ", ".join(facts["gaps"]) + ".")
    return "\n".join(parts)


# ---------------------------------------------------------------- agent
class AdvisorAgent:
    """Read-only over evidence; writes only to ai_artifacts (audit trail)."""

    def __init__(self, db_path=DB_PATH, db=None, llm=None):
        self.db = db or Database(db_path)
        self.llm = llm
        self.provider_name = getattr(llm, "name", None) or AGENT_RULE

    # --------------------------------------------------------- internals
    def _render(self, facts, render_fn, prompt_fn):
        """Deterministic narrative; an LLM may rephrase it (draft status).
        If the LLM call fails we fall back to the template and record why —
        a flaky provider must never break the advisor."""
        content = {"facts": facts, "narrative": render_fn(facts),
                   "narrative_source": "template"}
        generation, provider, status = "deterministic", AGENT_RULE, "final"
        if self.llm is not None:
            try:
                system, user = prompt_fn(facts)
                narrative = str(self.llm.complete(system, user))
                if not narrative.strip():
                    raise ValueError("provider returned empty narrative")
                content["narrative"] = narrative
                content["narrative_source"] = "llm"
                generation, status = "llm", "draft"
                provider = self.provider_name
            except Exception as exc:          # honest fallback, never silent
                content["llm_error"] = str(exc)[:500]
        return content, generation, provider, status

    @staticmethod
    def _store(c, student_id, skill_id, kind, subject_ref, content,
               generation, provider, status):
        cur = c.execute(
            "INSERT INTO ai_artifacts(student_id, skill_id, kind, subject_ref,"
            " content, generation, provider, validation_status)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (student_id, skill_id, kind, subject_ref,
             json.dumps(content, ensure_ascii=False, default=str),
             generation, provider, status))
        return {"artifact_id": cur.lastrowid, "kind": kind,
                "generation": generation, "provider": provider,
                "validation_status": status, "content": content}

    @staticmethod
    def _skill_row(c, skill_key):
        skill = c.execute(
            "SELECT id FROM framework_skills WHERE skill_key=? "
            "ORDER BY id DESC LIMIT 1", (skill_key,)).fetchone()
        if not skill:
            raise ValueError(f"unknown skill {skill_key!r}")
        return skill

    def _require_student(self, student_id):
        if not self.db.get_student(student_id):
            raise ValueError("unknown student")

    # ----------------------------------------------------------- public
    def explain_answer(self, student_id, session_question_id):
        """Stored feedback for ONE already-answered question (ownership
        enforced). The answer key is revealed only because the student has
        already submitted - same policy as submit_answer feedback."""
        self._require_student(student_id)
        with self.db.conn() as c:
            row = c.execute(
                "SELECT sq.*, q.question_key, q.question_type, q.payload,"
                "       q.explanation, ss.sub_skill_key,"
                "       ts.student_id AS owner_id, ts.skill_id AS skill_id,"
                "       sa.answer_text "
                "FROM session_questions sq "
                "JOIN questions q ON q.id = sq.question_id "
                "JOIN sub_skills ss ON ss.id = q.sub_skill_id "
                "JOIN test_sessions ts ON ts.id = sq.session_id "
                "LEFT JOIN student_answers sa ON sa.session_question_id = sq.id "
                "WHERE sq.id=?", (session_question_id,)).fetchone()
            if not row:
                raise ValueError("unknown session question")
            if row["owner_id"] != student_id:
                raise ValueError("session question belongs to another student")
            if not row["answered_at"]:
                raise ValueError("question was not answered yet")

            facts = build_explain_facts(row)
            content, gen, prov, status = self._render(
                facts, render_explain, build_explain_prompt)
            return self._store(c, student_id, row["skill_id"], "explain",
                               str(session_question_id), content,
                               gen, prov, status)

    def study_plan(self, student_id, skill_key="SK-PYTHON"):
        """Deterministic weakest-first plan from the stored profile + the
        questions the student actually missed (evidence-backed)."""
        self._require_student(student_id)
        with self.db.conn() as c:
            skill = self._skill_row(c, skill_key)
            profile = get_profile(c, student_id, skill_key)
            all_keys = [r[0] for r in c.execute(
                "SELECT sub_skill_key FROM sub_skills WHERE skill_id=? "
                "ORDER BY sub_skill_key", (skill["id"],))]
            wrong_by_sub = {}
            for r in c.execute(
                    "SELECT ss.sub_skill_key, q.question_key "
                    "FROM session_questions sq "
                    "JOIN test_sessions ts ON ts.id = sq.session_id "
                    "JOIN questions q ON q.id = sq.question_id "
                    "JOIN sub_skills ss ON ss.id = q.sub_skill_id "
                    "WHERE ts.student_id=? AND ts.skill_id=? "
                    "  AND sq.answered_at IS NOT NULL AND sq.is_correct=0 "
                    f"  AND {FIRST_ATTEMPT_SQL} "
                    "ORDER BY sq.position", (student_id, skill["id"])):
                wrong_by_sub.setdefault(r["sub_skill_key"], []).append(
                    r["question_key"])

            facts = build_plan_facts(profile, all_keys, wrong_by_sub, skill_key)
            content, gen, prov, status = self._render(
                facts, render_plan, build_plan_prompt)
            return self._store(c, student_id, skill["id"], "study_plan",
                               skill_key, content, gen, prov, status)

    def coach_summary(self, student_id, skill_key="SK-PYTHON"):
        """Narrative over the stored profile - numbers are copied, never made."""
        self._require_student(student_id)
        with self.db.conn() as c:
            skill = self._skill_row(c, skill_key)
            profile = get_profile(c, student_id, skill_key)
            all_keys = [r[0] for r in c.execute(
                "SELECT sub_skill_key FROM sub_skills WHERE skill_id=? "
                "ORDER BY sub_skill_key", (skill["id"],))]
            sessions = c.execute(
                "SELECT COUNT(*) FROM test_sessions WHERE student_id=? "
                "AND skill_id=? AND status='completed'",
                (student_id, skill["id"])).fetchone()[0]

            facts = build_summary_facts(profile, sessions, all_keys, skill_key)
            content, gen, prov, status = self._render(
                facts, render_summary, build_summary_prompt)
            return self._store(c, student_id, skill["id"], "coach_summary",
                               skill_key, content, gen, prov, status)

    def list_artifacts(self, student_id, kind=None, limit=50):
        """Audit trail, newest first. content is parsed back to a dict."""
        self._require_student(student_id)
        with self.db.conn() as c:
            sql = ("SELECT id, skill_id, kind, subject_ref, generation,"
                   "       provider, validation_status, created_at, content "
                   "FROM ai_artifacts WHERE student_id=?")
            params = [student_id]
            if kind:
                sql += " AND kind=?"
                params.append(kind)
            sql += " ORDER BY id DESC LIMIT ?"
            params.append(int(limit))
            out = []
            for r in c.execute(sql, params):
                item = dict(r)
                item["artifact_id"] = item.pop("id")
                item["content"] = json.loads(item["content"])
                out.append(item)
            return out
