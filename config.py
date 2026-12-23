"""Central configuration for Smart Career Advisor."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_RAW = BASE_DIR / "data" / "raw"
DATA_PROCESSED = BASE_DIR / "data" / "processed"
MODELS_DIR = BASE_DIR / "models"
OUTPUTS_DIR = BASE_DIR / "outputs"
DB_DIR = BASE_DIR / "database"
DATA_EXTERNAL = BASE_DIR / "data" / "external"
ONET_DIR = DATA_EXTERNAL / "onet"                    # P8: downloaded O*NET 31.1
DOCS_RESEARCH = BASE_DIR / "docs" / "research"
OCCUPATION_MAPPING = DOCS_RESEARCH / "occupation_mapping.csv"   # P1 mapping

PROCESSED_FILE = DATA_PROCESSED / "jobs_clean.csv"
REPORT_FILE = DATA_PROCESSED / "cleaning_report.json"
MODEL_FILE = MODELS_DIR / "best_model.joblib"
# Database location. SCA_DB_PATH overrides it so tests / interactive UI smokes
# can point the app at a throwaway database. It must be an environment
# variable (not a patched attribute) because app.py's _reload_backend
# re-imports this module on every boot. Unset -> identical to before.
DB_PATH = Path(os.environ.get("SCA_DB_PATH") or (DB_DIR / "career_advisor.db"))

# Data preparation settings
MIN_JOBS_PER_TITLE = 30     # job titles with fewer postings are dropped
MAX_TITLES = 30             # keep the N most common job titles
MAX_PER_TITLE = 3000        # cap per title (keeps classes balanced + fast)
MIN_SKILL_COUNT = 40        # skills seen fewer times than this are dropped

# Keep only job titles that contain one of these words (whole words).
# The LinkedIn dataset covers ALL industries (nurses, sales...). Leave the
# list empty [] to keep every job.
TITLE_KEYWORDS = [
    "software", "developer", "programmer", "data", "devops", "cloud",
    "security", "cybersecurity", "network", "web", "frontend", "backend",
    "full stack", "fullstack", "mobile", "qa", "tester", "ux", "ui", "it",
    "database", "machine learning", "systems", "sre", "automation",
]

# Recommendation settings
TOP_N = 3
PROFILE_SIZE = 20           # skills kept per job profile
WEIGHT_COVERAGE = 0.60
WEIGHT_MODEL = 0.30
WEIGHT_INTEREST = 0.10

RANDOM_STATE = 42

# Registration: only these well-known email providers are accepted.
ALLOWED_EMAIL_DOMAINS = {
    "gmail.com", "googlemail.com", "yahoo.com", "ymail.com", "outlook.com",
    "hotmail.com", "live.com", "msn.com", "icloud.com", "me.com",
    "protonmail.com", "proton.me", "aol.com", "zoho.com", "gmx.com",
    "outlook.sa", "hotmail.sa", "yahoo.co.uk", "yahoo.sa",
}
ALLOW_EDU_EMAILS = True     # also accept university emails (.edu, .edu.eg, .ac.uk ...)

for _d in (DATA_RAW, DATA_PROCESSED, MODELS_DIR, OUTPUTS_DIR, DB_DIR, DATA_EXTERNAL):
    _d.mkdir(parents=True, exist_ok=True)
