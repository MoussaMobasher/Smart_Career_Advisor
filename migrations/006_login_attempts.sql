-- 006_login_attempts.sql - failed sign-in counter (brute-force protection)
-- Stored in the database so that reloading the page does not reset it.
CREATE TABLE IF NOT EXISTS login_attempts (
    key        TEXT PRIMARY KEY,   -- 'student:<email>' or 'admin'
    failures   INTEGER NOT NULL,
    updated_at REAL NOT NULL       -- unix time of the last counted attempt
);
