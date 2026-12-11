"""Lists SUSPICIOUS skills that are still in the cleaned data, so you can add
them to skill_blocklist.txt.   Run:  python scripts/review_skills.py
(run it after python run_pipeline.py)"""
import re
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import OUTPUTS_DIR, PROCESSED_FILE  # noqa: E402

# whole words that usually mean "not a skill" (matched as complete words)
SUSPECT_TOKENS = {
    "plan", "insurance", "salary", "bonus", "pto", "vacation", "holiday", "leave",
    "clearance", "degree", "years", "experience", "ability", "willing", "travel",
    "shift", "weekend", "weekends", "equal", "employer", "retirement", "pension",
    "stock", "policy", "policies", "hours", "perks", "wellness", "flexible", "growth",
    "diversity", "inclusion", "applicant", "401k",
}
# word beginnings (citizen -> citizenship, citizens ...)
SUSPECT_PREFIXES = ("citizen", "authoriz", "eligib", "licen", "opportunit", "relocat",
                    "reimburs", "sponsor", "benefit")


def reasons(skill):
    out = []
    tokens = re.findall(r"[a-z0-9]+", skill)
    if any(t in SUSPECT_TOKENS or t.startswith(SUSPECT_PREFIXES) for t in tokens):
        out.append("suspect word")
    if not re.search(r"[a-z]", skill):          # only digits / symbols
        out.append("no letters")
    if len(tokens) >= 4:
        out.append("long phrase")
    return ", ".join(out)


def main():
    if not PROCESSED_FILE.exists():
        sys.exit("Run python run_pipeline.py first.")
    df = pd.read_csv(PROCESSED_FILE)
    counts = df["skills"].str.split("|").explode().value_counts()
    rows = [(k, int(v), reasons(k)) for k, v in counts.items()]
    sus = pd.DataFrame([r for r in rows if r[2]], columns=["skill", "count", "why"])
    sus.to_csv(OUTPUTS_DIR / "skills_review.csv", index=False, encoding="utf-8")
    print(f"Skills in data: {len(counts)} | suspicious: {len(sus)}")
    print("\nTop suspicious skills (add the bad ones to skill_blocklist.txt):\n")
    print(sus.head(80).to_string(index=False))
    print(f"\nFull list saved: {OUTPUTS_DIR / 'skills_review.csv'}")


if __name__ == "__main__":
    main()
