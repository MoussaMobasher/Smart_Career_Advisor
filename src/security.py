"""Password hashing (PBKDF2-SHA256 with a random salt). Passwords are never stored."""
import hashlib
import hmac
import secrets

ITERATIONS = 200_000


def hash_password(password):
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode(), ITERATIONS).hex()
    return f"pbkdf2${ITERATIONS}${salt}${digest}"


def verify_password(password, stored):
    try:
        scheme, iters, salt, digest = (stored or "").split("$")
        if scheme != "pbkdf2":
            return False
        test = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode(), int(iters)).hex()
        return hmac.compare_digest(test, digest)
    except (ValueError, AttributeError):
        return False
