-- 003_agent_artifacts.sql — audit store for advisor-agent output (Phase P7)
--
-- Why: the AI advisor must be accountable. Every artifact it produces (answer
-- explanation, study plan, coach summary) is persisted with provenance:
--   * generation='deterministic' -> template rendering of stored evidence;
--     authoritative, validation_status='final'
--   * generation='llm'           -> narrative written by an LLM provider;
--     ALWAYS stored 'draft' until human review (project rule: AI-generated
--     content starts draft)
-- The deterministic `facts` JSON inside content is the source of truth; an LLM
-- narrative may only rephrase it, never decide proficiency, plan order or any
-- number (project rule: the AI never owns the proficiency decision).
--
-- Idempotency: CREATE TABLE/INDEX IF NOT EXISTS (crash-safe re-run).

CREATE TABLE IF NOT EXISTS ai_artifacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    skill_id INTEGER REFERENCES framework_skills(id) ON DELETE SET NULL,
    kind TEXT NOT NULL CHECK (kind IN ('explain', 'study_plan', 'coach_summary')),
    subject_ref TEXT,
    content TEXT NOT NULL,
    generation TEXT NOT NULL CHECK (generation IN ('deterministic', 'llm')),
    provider TEXT NOT NULL,
    validation_status TEXT NOT NULL DEFAULT 'draft'
        CHECK (validation_status IN ('draft', 'approved', 'rejected', 'final')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_ai_artifacts_student_kind
    ON ai_artifacts(student_id, kind);
