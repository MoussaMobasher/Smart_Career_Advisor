-- 004_cv_documents.sql — store for evidence-based CV drafts (Phase P9)
--
-- Why: a CV is a document, not a chat artifact: it needs its own lifecycle
-- (language, optional target occupation, regeneration history) while keeping
-- the same provenance discipline as ai_artifacts:
--   * generation='deterministic' -> template rendering of stored facts,
--     validation_status='final'
--   * generation='llm'           -> the summary paragraph was written by an
--     LLM provider -> ALWAYS 'draft' until human review (project rule)
-- content holds {facts, summary, document}: `facts` is the deterministic
-- source of truth (every number copied from skill_proficiency /
-- assessment_evidence / students), `document` never invents skills.
--
-- Idempotency: CREATE TABLE/INDEX IF NOT EXISTS (crash-safe re-run).

CREATE TABLE IF NOT EXISTS cv_documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    language TEXT NOT NULL DEFAULT 'en' CHECK (language IN ('en', 'ar')),
    target_job TEXT,
    content TEXT NOT NULL,
    generation TEXT NOT NULL CHECK (generation IN ('deterministic', 'llm')),
    provider TEXT NOT NULL,
    validation_status TEXT NOT NULL DEFAULT 'draft'
        CHECK (validation_status IN ('draft', 'approved', 'rejected', 'final')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_cv_documents_student ON cv_documents(student_id);
