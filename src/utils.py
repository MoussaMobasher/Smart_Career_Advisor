"""Small helpers shared across modules (must stay importable for joblib)."""


def split_skills(text):
    """Tokenizer used by the model: 'python|sql' -> ['python', 'sql']."""
    if not isinstance(text, str):
        return []
    return [s for s in text.split("|") if s]
