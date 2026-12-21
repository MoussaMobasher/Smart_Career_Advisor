"""Phase P8: Career Intelligence — assessment profile -> career
recommendations + O*NET occupation enrichment.

Rules (honest, tested in tests/test_career.py):
  * Proficiency levels reach the recommender ONLY through the documented
    LEVEL_TO_SCALE table (beginner=1 ... advanced=4). 'insufficient_evidence'
    and coverage gaps contribute NO skill — a missing level is never guessed.
    Assessed levels deliberately top out at 4: the assessment covers one
    skill's fundamentals, so it never asserts an expert self-report of 5.
  * Evidence beats self-report: for an assessed skill the profile level
    overrides the self-reported level; all other self-reported skills pass
    through untouched. Students WITHOUT a profile keep the exact legacy
    input (merging an empty assessed dict is a no-op).
  * O*NET enrichment attaches only data that exists in the downloaded P1
    files (sources: docs/research/SOURCES.md). Unmatched jobs get
    onet=None — nothing is invented. Mapping confidence (high/medium/low)
    and DATA QUALITY notes pass through verbatim.
  * The O*NET directory is gitignored (redistribution not licensed by us):
    if it is absent, enrichment still returns the mapping row and
    description=None — never a crash, never an invented description.
"""
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import OCCUPATION_MAPPING, ONET_DIR  # noqa: E402

# proficiency level -> recommender skill scale (1-5). Deliberately <= 4.
LEVEL_TO_SCALE = {"beginner": 1, "developing": 2,
                  "intermediate": 3, "advanced": 4}

# framework skill_key -> name in the model's skill vocabulary
ASSESSMENT_SKILLS = {"SK-PYTHON": "python"}


# ------------------------------------------------------------- pure rules
def assessed_skill_levels(profile, skill_key="SK-PYTHON", known_skills=None):
    """scoring profile -> {skill: level} for the recommender.

    Only a real rollup level present in LEVEL_TO_SCALE contributes; no
    evidence, 'insufficient_evidence', an unknown skill_key or a skill the
    model does not know all yield {} (nothing is guessed)."""
    if not isinstance(profile, dict):
        return {}
    rollup = profile.get("skill")
    if not rollup or rollup.get("level_label") not in LEVEL_TO_SCALE:
        return {}
    name = ASSESSMENT_SKILLS.get(skill_key)
    if not name:
        return {}
    if known_skills is not None and name not in known_skills:
        return {}
    return {name: LEVEL_TO_SCALE[rollup["level_label"]]}


def merge_skill_sources(assessed, self_reported):
    """Evidence wins per skill; every other self-reported skill is untouched."""
    merged = dict(self_reported or {})
    merged.update(assessed or {})
    return merged


def normalize_title(title):
    return " ".join(str(title or "").lower().split())


def load_occupation_mapping(path=OCCUPATION_MAPPING):
    """occupation_mapping.csv (P1) -> {normalized our_title: {...}}.
    Rows without a title or O*NET code are skipped (data quality first)."""
    out = {}
    path = Path(path)
    if not path.exists():
        return out
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            code = (row.get("onet_soc_code") or "").strip()
            title = (row.get("our_title") or "").strip()
            if not code or not title:
                continue
            out[normalize_title(title)] = {
                "our_title": title,                 # display name for the UI
                "onet_soc_code": code,
                "onet_title": (row.get("onet_title") or "").strip(),
                "confidence": (row.get("confidence") or "").strip(),
                "note": (row.get("note") or "").strip(),
            }
    return out


# ------------------------------------------------------------ enrichment
class CareerIntelligence:
    """Adds an additive 'onet' key to recommender output. Never mutates
    scores; never invents an occupation."""

    def __init__(self, mapping_path=OCCUPATION_MAPPING, onet_dir=ONET_DIR):
        self.mapping_path = Path(mapping_path)
        self.onet_dir = Path(onet_dir)
        self._mapping = None
        self._onet_index = None

    @property
    def mapping(self):
        if self._mapping is None:
            self._mapping = load_occupation_mapping(self.mapping_path)
        return self._mapping

    def occupation_for(self, job_title):
        """The P1 mapping row for a dataset job title, or None."""
        return self.mapping.get(normalize_title(job_title))

    def _onet_records(self):
        """Lazy {soc_code: {title, description}} from occupation_data.csv.
        Missing directory (gitignored) -> {} — enrichment degrades honestly."""
        if self._onet_index is None:
            index = {}
            path = self.onet_dir / "occupation_data.csv"
            if path.exists():
                with open(path, newline="", encoding="utf-8") as f:
                    for row in csv.DictReader(f):
                        code = (row.get("O*NET-SOC Code") or "").strip()
                        if code:
                            index[code] = {
                                "title": (row.get("Title") or "").strip(),
                                "description": (row.get("Description") or "").strip(),
                            }
            self._onet_index = index
        return self._onet_index

    def onet_record(self, soc_code):
        return self._onet_records().get(soc_code)

    def enrich_one(self, recommendation):
        occ = self.occupation_for(recommendation.get("job_title", ""))
        if occ is None:
            recommendation["onet"] = None      # unknown job: admit it, no fiction
            return recommendation
        detail = self.onet_record(occ["onet_soc_code"]) or {}
        recommendation["onet"] = {
            **occ,
            "description": detail.get("description") or None,
        }
        return recommendation

    def enrich(self, recommendations):
        """In-place additive enrichment; returns the same list."""
        for rec in recommendations:
            self.enrich_one(rec)
        return recommendations
