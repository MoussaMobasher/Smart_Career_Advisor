"""Phase 2: load raw job data, clean it, normalise it, save it.

Expected raw data (CSV files in data/raw/):
  * ONE file containing a job-title column and a skills column, OR
  * TWO files (job postings + job skills) sharing a key such as job_link.
Column names are detected automatically.
"""
import json
import re
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import (DATA_RAW, MAX_PER_TITLE, MAX_TITLES, MIN_JOBS_PER_TITLE,
                    MIN_SKILL_COUNT, PROCESSED_FILE, RANDOM_STATE, REPORT_FILE,
                    TITLE_KEYWORDS)

TITLE_CANDS = ["job_title", "jobtitle", "job title", "title", "position",
               "role", "job_role", "designation", "category"]
SKILL_CANDS = ["job_skills", "skills", "skill", "required_skills",
               "key_skills", "skills_required", "skillset", "job skills"]
KEY_CANDS = ["job_link", "job_id", "link", "url", "id"]

SKILL_ALIASES = {
    "py": "python", "python3": "python", "js": "javascript", "ts": "typescript",
    "ml": "machine learning", "dl": "deep learning", "sklearn": "scikit-learn",
    "scikit learn": "scikit-learn", "powerbi": "power bi", "microsoft power bi": "power bi",
    "ms excel": "excel", "microsoft excel": "excel", "postgres": "postgresql",
    "node": "node.js", "nodejs": "node.js", "node js": "node.js",
    "reactjs": "react", "react.js": "react", "react js": "react",
    "vuejs": "vue", "vue.js": "vue", "angularjs": "angular", "golang": "go",
    "tf": "tensorflow", "k8s": "kubernetes", "c sharp": "c#", "mysql server": "mysql",
    "natural language processing": "nlp", "amazon web services": "aws",
    "google cloud platform": "gcp", "google cloud": "gcp", "ms sql server": "sql server",
    "communication skills": "communication", "problem-solving": "problem solving",
    "written and verbal communication": "communication",
    "verbal and written communication": "communication",
    "amazon web services aws": "aws", "aws tools and services": "aws",
    "team work": "teamwork", "team-work": "teamwork", "ci cd": "ci/cd",
}

# Different spellings of the same job are merged so the model is not confused.
TITLE_ALIASES = {
    "Software Developer": "Software Engineer",
    "Software Development Engineer": "Software Engineer",
    "Software Engineer Developer": "Software Engineer",
    "Front End Developer": "Frontend Developer",
    "Front End Engineer": "Frontend Developer",
    "Frontend Engineer": "Frontend Developer",
    "Back End Developer": "Backend Developer",
    "Back End Engineer": "Backend Developer",
    "Backend Engineer": "Backend Developer",
    "Fullstack Developer": "Full Stack Developer",
    "Full Stack Engineer": "Full Stack Developer",
    "Fullstack Engineer": "Full Stack Developer",
    "Cyber Security Analyst": "Cybersecurity Analyst",
    "Information Security Analyst": "Cybersecurity Analyst",
    "Security Analyst": "Cybersecurity Analyst",
    "Quality Assurance Engineer": "Qa Engineer",
    "Qa Tester": "Qa Engineer",
    "Software Qa Engineer": "Qa Engineer",
    "Ml Engineer": "Machine Learning Engineer",
    "Data Science": "Data Scientist",
    "Ux Designer": "Ui Ux Designer",
    "Ux Ui Designer": "Ui Ux Designer",
    "Site Reliability Engineer": "Devops Engineer",
    "Sre": "Devops Engineer",
}

# Things that appear in the "skills" column but are not skills.
NON_SKILLS = {
    "us citizenship", "u.s. citizenship", "citizenship", "security clearance",
    "clearance", "top secret", "top secret clearance", "secret clearance",
    "work authorization", "bachelor's degree", "master's degree", "degree",
    "experience", "engineering", "data", "technology",
}

BLOCKLIST_FILE = Path(__file__).resolve().parents[1] / "skill_blocklist.txt"
MAX_SKILL_WORDS = 4          # longer "skills" are sentences, not skills

_BLOCK = None                # cache: (exact set, [compiled regexes])


def _strip_chars(text):
    text = str(text).lower().strip()
    text = re.sub(r"[\[\]\"'()]", "", text)          # "401(k) plan" -> "401k plan"
    return re.sub(r"\s+", " ", text).strip()


def _load_blocklist():
    exact, patterns = set(NON_SKILLS), []
    if BLOCKLIST_FILE.exists():
        for line in BLOCKLIST_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.lower().startswith("re:"):
                patterns.append(re.compile(line[3:].strip(), re.IGNORECASE))
            else:
                exact.add(_strip_chars(line))
    return exact, patterns


def is_blocked(skill):
    """True if the skill matches the blocklist (exact name or regex)."""
    global _BLOCK
    if _BLOCK is None:
        _BLOCK = _load_blocklist()
    exact, patterns = _BLOCK
    return skill in exact or any(p.search(skill) for p in patterns)


SENIORITY = {"senior", "junior", "sr", "jr", "lead", "principal", "intern",
             "internship", "trainee", "staff", "entry", "level", "head",
             "chief", "i", "ii", "iii", "iv"}


# ----------------------------------------------------------------- helpers
def normalize_skill(value):
    """Return a clean, lower-case canonical skill name ('' if invalid)."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    s = str(value).lower().strip()
    s = re.sub(r"[\[\]\"'()]", "", s)
    s = re.sub(r"\s+", " ", s).strip(" -_:*").rstrip(".")   # keep a leading dot (".net")
    s = SKILL_ALIASES.get(s, s)
    if len(s) < 2 or len(s) > 40 or len(s.split()) > MAX_SKILL_WORDS or is_blocked(s):
        return ""
    return s


def parse_skills(value):
    """Split a raw skills cell into a sorted list of unique clean skills."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return []
    parts = re.split(r"[,;|\n\u2022]", str(value))
    out = {normalize_skill(p) for p in parts}
    out.discard("")
    return sorted(out)


def normalize_title(value):
    """'Senior Data Analyst (Remote) - NYC' -> 'Data Analyst'."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    t = str(value).lower()
    t = re.sub(r"\(.*?\)", " ", t)
    t = re.sub(r"\s[-\u2013\u2014]\s.*$|[,|:@].*$", "", t)
    t = t.replace("-", " ")
    t = re.sub(r"[^a-z0-9+#. ]", " ", t)
    words = [w.rstrip(".") for w in t.split()]          # "sr." -> "sr" (keeps ".net")
    words = [w for w in words if w and w not in SENIORITY]
    title = " ".join(words).title().strip()
    return TITLE_ALIASES.get(title, title)


def _read_csv(path, usecols=None, nrows=None):
    last_err = None
    for enc in ("utf-8", "utf-8-sig", "latin-1"):
        try:
            return pd.read_csv(path, usecols=usecols, nrows=nrows, encoding=enc,
                               on_bad_lines="skip", low_memory=False)
        except UnicodeDecodeError as e:
            last_err = e
    raise last_err


def _find(columns, candidates):
    lower = {c.lower().strip(): c for c in columns}
    for cand in candidates:
        if cand in lower:
            return lower[cand]
    return None


# ------------------------------------------------------------------ loading
def load_raw():
    """Load raw CSVs. Returns (DataFrame[title_raw, skills_raw], info dict)."""
    files = sorted(DATA_RAW.glob("*.csv"))
    if not files:
        raise FileNotFoundError(
            f"No CSV files found in {DATA_RAW}.\n"
            "Put your real dataset there (see README), or run "
            "'python scripts/make_demo_data.py' for a TEST-ONLY demo file.")
    real = [f for f in files if not f.name.lower().startswith("demo")]
    use = real or files
    source = "real" if real else "demo"

    both, title_only, skills_only = [], [], []
    for f in use:
        cols = list(_read_csv(f, nrows=0).columns)
        tcol, scol = _find(cols, TITLE_CANDS), _find(cols, SKILL_CANDS)
        kcol = _find(cols, KEY_CANDS)
        if tcol and scol:
            both.append((f, tcol, scol))
        elif tcol:
            title_only.append((f, tcol, kcol))
        elif scol:
            skills_only.append((f, scol, kcol))

    frames = []
    for f, tcol, scol in both:
        df = _read_csv(f, usecols=[tcol, scol])
        frames.append(df.rename(columns={tcol: "title_raw", scol: "skills_raw"}))

    for tf, tcol, tkey in title_only:
        for sf, scol, skey in skills_only:
            if tkey and skey:
                t_df = _read_csv(tf, usecols=[tkey, tcol]).rename(
                    columns={tkey: "_key", tcol: "title_raw"})
                s_df = _read_csv(sf, usecols=[skey, scol]).rename(
                    columns={skey: "_key", scol: "skills_raw"})
                merged = t_df.merge(s_df, on="_key", how="inner")
                frames.append(merged[["title_raw", "skills_raw"]])

    if not frames:
        raise ValueError(
            "Could not find a job-title column and a skills column.\n"
            f"Files checked: {[f.name for f in use]}\n"
            f"Title column names I look for: {TITLE_CANDS}\n"
            f"Skills column names I look for: {SKILL_CANDS}\n"
            "Rename your columns or edit the lists at the top of "
            "src/data_processing.py")
    raw = pd.concat(frames, ignore_index=True)
    return raw, {"files": [f.name for f in use], "data_source": source}


# ----------------------------------------------------------------- pipeline
def clean(raw):
    """Full cleaning. Returns (clean_df[job_title, skills, n_skills], stats)."""
    stats = {"raw_rows": int(len(raw))}

    df = raw.dropna(subset=["title_raw", "skills_raw"]).copy()
    stats["after_dropna"] = int(len(df))

    df = df.drop_duplicates(["title_raw", "skills_raw"])
    stats["after_raw_dedup"] = int(len(df))

    df["job_title"] = df["title_raw"].map(normalize_title)
    df = df[df["job_title"].str.len() >= 3]
    stats["after_valid_titles"] = int(len(df))

    if TITLE_KEYWORDS:
        pattern = r"\b(?:" + "|".join(re.escape(k) for k in TITLE_KEYWORDS) + r")\b"
        df = df[df["job_title"].str.lower().str.contains(pattern, regex=True)]
        stats["after_title_keyword_filter"] = int(len(df))

    counts = df["job_title"].value_counts()
    keep = counts[counts >= MIN_JOBS_PER_TITLE].head(MAX_TITLES).index
    df = df[df["job_title"].isin(keep)]
    if df.empty:
        raise ValueError(
            f"No job title has at least {MIN_JOBS_PER_TITLE} postings. "
            "Lower MIN_JOBS_PER_TITLE in config.py or use a bigger dataset.")
    stats["titles_kept"] = int(df["job_title"].nunique())

    df = (df.sample(frac=1, random_state=RANDOM_STATE)
            .groupby("job_title").head(MAX_PER_TITLE))

    df["skills_list"] = df["skills_raw"].map(parse_skills)

    skill_counts = df["skills_list"].explode().value_counts()
    valid = set(skill_counts[skill_counts >= MIN_SKILL_COUNT].index)
    df["skills_list"] = df["skills_list"].map(lambda L: [s for s in L if s in valid])
    df = df[df["skills_list"].map(len) >= 1]
    stats["after_empty_skills"] = int(len(df))

    df["skills"] = df["skills_list"].map("|".join)
    df = df.drop_duplicates(["job_title", "skills"])
    stats["after_final_dedup"] = int(len(df))

    # titles may have dropped below the minimum after filtering
    counts = df["job_title"].value_counts()
    df = df[df["job_title"].isin(counts[counts >= 2].index)]

    df["n_skills"] = df["skills_list"].map(len)
    out = df[["job_title", "skills", "n_skills"]].reset_index(drop=True)
    stats["final_rows"] = int(len(out))
    stats["final_titles"] = int(out["job_title"].nunique())
    stats["final_unique_skills"] = int(len(valid))
    return out, stats


def run():
    raw, info = load_raw()
    out, stats = clean(raw)
    out.to_csv(PROCESSED_FILE, index=False, encoding="utf-8")
    report = {**info, **stats}
    REPORT_FILE.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("Cleaning report:")
    for k, v in report.items():
        print(f"  {k}: {v}")
    if info["data_source"] == "demo":
        print("\nWARNING: using DEMO data. Results are NOT real career advice.")
    print(f"\nSaved: {PROCESSED_FILE}")
    return out, report


if __name__ == "__main__":
    run()
