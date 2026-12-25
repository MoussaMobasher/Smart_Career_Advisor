"""Limit password guessing: MAX_ATTEMPTS per account, then wait LOCK_SECONDS."""
import time

MAX_ATTEMPTS = 5
LOCK_SECONDS = 15 * 60


class LoginGuard:
    def __init__(self, db, clock=time.time):
        self.db = db
        self.clock = clock

    def acquire(self, key):
        """Count one attempt BEFORE the password is checked, so parallel
        guesses cannot all pass. False = locked, do not check the password."""
        now = self.clock()
        with self.db.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("DELETE FROM login_attempts WHERE updated_at <= ?",
                      (now - LOCK_SECONDS,))
            row = c.execute("SELECT failures FROM login_attempts WHERE key=?",
                            (key,)).fetchone()
            failures = row["failures"] if row else 0
            if failures >= MAX_ATTEMPTS:
                return False
            c.execute("INSERT OR REPLACE INTO login_attempts VALUES(?,?,?)",
                      (key, failures + 1, now))
            return True

    def reset(self, key):
        """Call after a successful sign-in."""
        with self.db.conn() as c:
            c.execute("DELETE FROM login_attempts WHERE key=?", (key,))
