-- 001_assessment_schema.sql — Assessment engine schema (Phase P2, 2026-12-20)
--
-- Design rules:
--   * NEW TABLES ONLY. Legacy tables (students, skills, interests, jobs,
--     student_skills, student_interests, job_skills, assessments,
--     recommendations, learning_progress) are untouched -> backward compatible.
--   * The legacy table `assessments` means "a recommendation run" and is
--     deliberately NOT reused. Skill tests live in `test_sessions` (decision C1).
--   * `skill_proficiency` is the evidence-based source of truth for ability
--     (audit conflict C2); legacy `student_skills.level` stays self-report.
--   * All CHECK constraints mirror the enums documented in
--     docs/research/COMPETENCY_FRAMEWORK.md (content classes, validation status).
--   * Every statement is idempotent (IF NOT EXISTS) so a partially applied file
--     can be safely re-run.

-- ------------------------------------------------------------ frameworks
CREATE TABLE IF NOT EXISTS competency_frameworks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    code        TEXT NOT NULL UNIQUE,          -- e.g. 'SCA-TECH-v0.1'
    name        TEXT NOT NULL,
    version     TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'draft'
                CHECK(status IN ('draft', 'reviewed', 'approved')),
    source      TEXT,                          -- provenance / attribution note
    created_at  TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS framework_skills (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    framework_id        INTEGER NOT NULL REFERENCES competency_frameworks(id) ON DELETE CASCADE,
    skill_key           TEXT NOT NULL,         -- e.g. 'SK-PYTHON'
    name                TEXT NOT NULL,
    category            TEXT,
    dataset_skill_name  TEXT,                  -- link to legacy skills.name (free text, no FK)
    content_class       TEXT NOT NULL DEFAULT 'research_based'
                        CHECK(content_class IN ('official', 'research_based', 'ai_generated', 'experimental')),
    status              TEXT NOT NULL DEFAULT 'draft'
                        CHECK(status IN ('draft', 'reviewed', 'approved')),
    UNIQUE (framework_id, skill_key)
);

CREATE TABLE IF NOT EXISTS sub_skills (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_id            INTEGER NOT NULL REFERENCES framework_skills(id) ON DELETE CASCADE,
    sub_skill_key       TEXT NOT NULL,         -- e.g. 'PY-01'
    name                TEXT NOT NULL,
    difficulty          INTEGER NOT NULL CHECK(difficulty BETWEEN 1 AND 4),
    learning_objectives TEXT NOT NULL,         -- JSON array of strings
    evaluation_method   TEXT,
    success_standard    TEXT,
    content_class       TEXT NOT NULL DEFAULT 'research_based'
                        CHECK(content_class IN ('official', 'research_based', 'ai_generated', 'experimental')),
    status              TEXT NOT NULL DEFAULT 'draft'
                        CHECK(status IN ('draft', 'reviewed', 'approved')),
    version             INTEGER NOT NULL DEFAULT 1,
    UNIQUE (skill_id, sub_skill_key)
);

-- -------------------------------------------------------------- questions
CREATE TABLE IF NOT EXISTS questions (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    sub_skill_id       INTEGER NOT NULL REFERENCES sub_skills(id),
    question_key       TEXT UNIQUE,            -- stable external id (e.g. 'PY-04-q-0007')
    question_type      TEXT NOT NULL
                       CHECK(question_type IN ('mcq', 'code_output', 'debug', 'coding', 'practical', 'scenario')),
    difficulty         INTEGER NOT NULL CHECK(difficulty BETWEEN 1 AND 4),
    stem               TEXT NOT NULL,          -- JSON: {"en": "...", "ar": null|"..."}
    payload            TEXT NOT NULL,          -- JSON: options/answer/rubric/hidden tests per type
    explanation        TEXT,
    learning_objective TEXT,
    source             TEXT,                  -- provenance (e.g. 'human', 'adapted:ONET-task-1234')
    generated_by       TEXT,                   -- NULL for human-authored; 'llm:<model>' otherwise
    validation_status  TEXT NOT NULL DEFAULT 'draft'
                       CHECK(validation_status IN ('draft', 'reviewed', 'approved')),
    version            INTEGER NOT NULL DEFAULT 1,
    created_at         TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_questions_sub_skill ON questions(sub_skill_id);
CREATE INDEX IF NOT EXISTS idx_questions_status ON questions(validation_status, question_type);

CREATE TABLE IF NOT EXISTS question_versions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    question_id  INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    version      INTEGER NOT NULL,
    snapshot     TEXT NOT NULL,                -- full JSON copy of the row
    changed_by   TEXT,
    note         TEXT,
    changed_at   TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (question_id, version)
);

-- ----------------------------------------------------------- test sessions
CREATE TABLE IF NOT EXISTS test_sessions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id     INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    framework_id   INTEGER REFERENCES competency_frameworks(id),
    status         TEXT NOT NULL DEFAULT 'in_progress'
                   CHECK(status IN ('in_progress', 'completed', 'abandoned')),
    mode           TEXT NOT NULL DEFAULT 'adaptive'
                   CHECK(mode IN ('fixed', 'adaptive')),
    started_at     TEXT DEFAULT CURRENT_TIMESTAMP,
    completed_at   TEXT,
    final_report   TEXT                       -- JSON summary written at completion
);

CREATE INDEX IF NOT EXISTS idx_test_sessions_student ON test_sessions(student_id, status);

CREATE TABLE IF NOT EXISTS session_questions (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id        INTEGER NOT NULL REFERENCES test_sessions(id) ON DELETE CASCADE,
    question_id       INTEGER NOT NULL REFERENCES questions(id),
    position          INTEGER NOT NULL,
    asked_difficulty  INTEGER,                -- difficulty at ask time (adaptive drift)
    answered_at       TEXT,
    is_correct        INTEGER CHECK(is_correct IN (0, 1) OR is_correct IS NULL),
    score             REAL CHECK(score IS NULL OR (score >= 0 AND score <= 1)),
    evidence          TEXT,                   -- JSON grading explanation
    UNIQUE (session_id, question_id)
);

CREATE INDEX IF NOT EXISTS idx_session_questions_session ON session_questions(session_id, position);

CREATE TABLE IF NOT EXISTS student_answers (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    session_question_id INTEGER NOT NULL REFERENCES session_questions(id) ON DELETE CASCADE,
    answer_text         TEXT,                 -- MCQ choice / code / free text
    attempt             INTEGER NOT NULL DEFAULT 1,
    submitted_at        TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_student_answers_sq ON student_answers(session_question_id);

-- ------------------------------------------------------- coding + grading
CREATE TABLE IF NOT EXISTS coding_submissions (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    session_question_id INTEGER NOT NULL REFERENCES session_questions(id) ON DELETE CASCADE,
    code                TEXT NOT NULL,
    language            TEXT,
    runtime_status      TEXT                  -- 'passed' | 'failed' | 'timeout' | 'error'
                        CHECK(runtime_status IS NULL OR
                              runtime_status IN ('passed', 'failed', 'timeout', 'error')),
    submitted_at        TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_coding_submissions_sq ON coding_submissions(session_question_id);

CREATE TABLE IF NOT EXISTS test_case_results (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    submission_id INTEGER NOT NULL REFERENCES coding_submissions(id) ON DELETE CASCADE,
    case_name     TEXT,
    visibility    TEXT NOT NULL DEFAULT 'hidden'
                  CHECK(visibility IN ('public', 'hidden')),
    passed        INTEGER NOT NULL CHECK(passed IN (0, 1)),
    runtime_ms    INTEGER,
    detail        TEXT
);

CREATE INDEX IF NOT EXISTS idx_test_case_results_submission ON test_case_results(submission_id);

-- ----------------------------------------------------- proficiency (C2 SoT)
CREATE TABLE IF NOT EXISTS skill_proficiency (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id        INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    skill_id          INTEGER NOT NULL REFERENCES framework_skills(id) ON DELETE CASCADE,
    sub_skill_id      INTEGER REFERENCES sub_skills(id) ON DELETE CASCADE,  -- NULL = skill rollup
    level_label       TEXT NOT NULL
                      CHECK(level_label IN ('beginner', 'developing', 'intermediate',
                                            'advanced', 'insufficient_evidence')),
    score             REAL,                   -- raw score 0..1 (kept separate from label)
    confidence        REAL CHECK(confidence IS NULL OR (confidence >= 0 AND confidence <= 1)),
    evidence_coverage REAL CHECK(evidence_coverage IS NULL OR (evidence_coverage >= 0 AND evidence_coverage <= 1)),
    method            TEXT NOT NULL DEFAULT 'rule_v1',   -- scoring engine version
    updated_at        TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (student_id, skill_id, sub_skill_id)
);

-- one rollup row per (student, skill); SQLite UNIQUE treats NULLs as distinct,
-- so a partial unique index enforces it:
CREATE UNIQUE INDEX IF NOT EXISTS idx_proficiency_rollup
    ON skill_proficiency(student_id, skill_id) WHERE sub_skill_id IS NULL;
CREATE INDEX IF NOT EXISTS idx_proficiency_student ON skill_proficiency(student_id);

CREATE TABLE IF NOT EXISTS assessment_evidence (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id   INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    session_id   INTEGER REFERENCES test_sessions(id) ON DELETE SET NULL,
    skill_id     INTEGER REFERENCES framework_skills(id),
    sub_skill_id INTEGER REFERENCES sub_skills(id),
    evidence_type TEXT NOT NULL,              -- 'session_question' | 'coding_submission' | 'expert_review'
    ref_id       INTEGER,                     -- id in the source table (documented per type)
    payload      TEXT,                        -- JSON snapshot for auditability
    created_at   TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_evidence_student ON assessment_evidence(student_id, skill_id);
CREATE INDEX IF NOT EXISTS idx_evidence_session ON assessment_evidence(session_id);

-- ------------------------------------------- indexes on EXISTING tables (audit C8)
CREATE INDEX IF NOT EXISTS idx_recommendations_assessment ON recommendations(assessment_id);
CREATE INDEX IF NOT EXISTS idx_recommendations_student ON recommendations(student_id);
CREATE INDEX IF NOT EXISTS idx_assessments_student ON assessments(student_id);
CREATE INDEX IF NOT EXISTS idx_student_skills_skill ON student_skills(skill_id);
CREATE INDEX IF NOT EXISTS idx_student_interests_interest ON student_interests(interest_id);
CREATE INDEX IF NOT EXISTS idx_job_skills_skill ON job_skills(skill_id);
