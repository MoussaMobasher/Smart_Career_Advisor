-- 002_session_skill.sql — record which skill a test session targets (Phase P4)
--
-- Why: P2 created test_sessions with framework_id only. A session, however,
-- draws its questions from ONE skill's approved pool (start_session(skill_key)),
-- so the target must be stored for resume, reporting and evidence joins.
--
-- Idempotency note: ALTER TABLE ADD COLUMN cannot be guarded with IF NOT EXISTS
-- in SQLite. If a crash happens between executescript (implicit COMMIT) and the
-- schema_version insert, re-running hits "duplicate column name"; src/migrations.py
-- treats that specific error as "already applied" and records the version.

ALTER TABLE test_sessions ADD COLUMN skill_id INTEGER REFERENCES framework_skills(id);

CREATE INDEX IF NOT EXISTS idx_test_sessions_skill ON test_sessions(skill_id);
