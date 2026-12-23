-- 005_question_translations.sql — Arabic display text for the bank (Phase P18)
--
-- Why: the app is bilingual (ar/en) but every question is English-only. A
-- translation is AI-generated CONTENT, so it follows the same rule as
-- ai_artifacts: it gets its OWN store with its OWN lifecycle - it starts
-- status='draft' and is never served before a human approves it. The
-- approved English questions are never modified (evidence and reproduction
-- stay byte-identical), and grading NEVER reads this table: an overlay may
-- only carry display strings (mcq `options` with the SAME option ids +
-- `explanation`), so translating a question can never change a grade, an
-- answer key or a hidden test.
--
-- stem:    JSON {"ar": "..."}  - the Arabic question stem
-- overlay: JSON {"options":[...], "explanation":"..."} or NULL - a sparse
--          display layer merged over the ENGLISH payload at serve time.
-- source:  provenance ('llm:<model>' for AI translation, 'human' otherwise)
--
-- Idempotency: CREATE TABLE/INDEX IF NOT EXISTS (crash-safe re-run).

CREATE TABLE IF NOT EXISTS question_translations (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    lang        TEXT NOT NULL CHECK(lang IN ('ar')),
    stem        TEXT NOT NULL,                 -- JSON {"ar": "..."}
    overlay     TEXT,                          -- JSON or NULL
    status      TEXT NOT NULL DEFAULT 'draft'
                CHECK(status IN ('draft', 'approved')),
    source      TEXT NOT NULL,                 -- 'llm:<model>' | 'human'
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at  TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(question_id, lang)
);

CREATE INDEX IF NOT EXISTS idx_question_translations_status
    ON question_translations(status);
