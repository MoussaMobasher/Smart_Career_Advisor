"""Phase P10: Job Integration — occupation demands from the downloaded O*NET
files + an evidence-based skill gap against the student's profile.

Honesty rules (tested in tests/test_job_integration.py):
  * Every task, essential skill and technology name is read VERBATIM from the
    O*NET 31.1 CSVs (P1 download; sources: docs/research/SOURCES.md). Nothing
    is invented, summarised or paraphrased by code.
  * The skill gap is a FACT SET OPERATION: O*NET's own demand flags
    (Hot Technology='Y' or In Demand='Y') vs the student's assessed + declared
    skills, compared by exact lower-cased name. NO fuzzy guessing — the
    documented limitation is that 'MySQL' does not silently count as 'sql'
    (false confidence would be worse than an honest miss).
  * A matched tool carries a measured level ONLY when the skill was actually
    assessed (source='assessed'); self-reported matches are labelled
    source='declared'. The gap never claims proficiency.
  * Missing O*NET files (gitignored — redistribution not licensed by us)
    degrade to empty results with available=False; never a crash.
"""
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import ONET_DIR  # noqa: E402
from src.career import normalize_title  # noqa: E402


# ------------------------------------------------------------ skill gap
def build_skill_index(assessed, declared):
    """Merge P8-style skill dicts into a gap index with provenance.
    Evidence beats self-report: an assessed skill keeps source='assessed'
    and its measured level; other declared skills keep source='declared'."""
    index = {}
    for name, level in (declared or {}).items():
        key = normalize_title(name)
        if key:
            index[key] = {"name": name, "source": "declared", "level": level}
    for name, level in (assessed or {}).items():
        key = normalize_title(name)
        if key:
            index[key] = {"name": name, "source": "assessed", "level": level}
    return index


def build_skill_gap(skills_by_name, required_tools):
    """Exact-name set operation: which demanded tools the student has, and
    which are missing. Sorted for stable, auditable output."""
    matched, missing = [], []
    for tool in sorted({t for t in required_tools if t and t.strip()}):
        info = skills_by_name.get(normalize_title(tool))
        if info:
            matched.append({"tool": tool, **info})
        else:
            missing.append(tool)
    return {"matched": matched, "missing": missing,
            "required_count": len(matched) + len(missing),
            "matched_count": len(matched)}


# ------------------------------------------------------- O*NET file access
class OccupationIntel:
    """Lazy, fault-tolerant reader over the three unused P1 O*NET CSVs."""

    def __init__(self, onet_dir=ONET_DIR):
        self.onet_dir = Path(onet_dir)
        self._cache = {}

    @property
    def available(self):
        return any((self.onet_dir / name).exists() for name in
                   ("task_statements.csv", "essential_skills.csv",
                    "software_skills.csv"))

    def _rows(self, filename):
        """All rows of a CSV indexed by O*NET-SOC Code (cached; missing file
        -> {})."""
        if filename not in self._cache:
            index = {}
            path = self.onet_dir / filename
            if path.exists():
                with open(path, newline="", encoding="utf-8") as f:
                    for row in csv.DictReader(f):
                        code = (row.get("O*NET-SOC Code") or "").strip()
                        if code:
                            index.setdefault(code, []).append(row)
            self._cache[filename] = index
        return self._cache[filename]

    # -------------------------------------------------------------- tasks
    def tasks(self, soc_code, limit=5):
        """First `limit` O*NET task statements, verbatim."""
        rows = self._rows("task_statements.csv").get(soc_code, [])
        return [r["Task"].strip() for r in rows[:limit] if r.get("Task")]

    # ---------------------------------------------------- essential skills
    def essential_skills(self, soc_code, limit=6):
        """Top essential skills by O*NET Importance (IM), with the paired
        Level (LV) when present: [{'name', 'importance', 'level'}]."""
        merged = {}
        for r in self._rows("essential_skills.csv").get(soc_code, []):
            name = (r.get("Element Name") or "").strip()
            if not name:
                continue
            slot = merged.setdefault(name, {"name": name,
                                            "importance": None,
                                            "level": None})
            try:
                value = float(r.get("Data Value"))
            except (TypeError, ValueError):
                continue
            if r.get("Scale ID") == "IM":
                slot["importance"] = value
            elif r.get("Scale ID") == "LV":
                slot["level"] = value
        ranked = [s for s in merged.values() if s["importance"] is not None]
        ranked.sort(key=lambda s: (-s["importance"], s["name"]))
        return ranked[:limit]

    # -------------------------------------------------- technology skills
    def technology_skills(self, soc_code, hot_only=True):
        """O*NET technology rows. hot_only=True keeps O*NET's own demand
        flags (Hot Technology='Y' OR In Demand='Y') — the defensible subset
        of 'tools this occupation values'."""
        rows = self._rows("software_skills.csv").get(soc_code, [])
        out = []
        for r in rows:
            tool = (r.get("Workplace Example") or "").strip()
            if not tool:
                continue
            hot = (r.get("Hot Technology") or "").strip() == "Y"
            demand = (r.get("In Demand") or "").strip() == "Y"
            if hot_only and not (hot or demand):
                continue
            out.append({"tool": tool,
                        "category": (r.get("Element Name") or "").strip(),
                        "hot": hot, "in_demand": demand})
        out.sort(key=lambda t: (t["tool"].lower(), t["category"]))
        return out

    def technology_names(self, soc_code, hot_only=True):
        """Unique tool names for the gap set-operation."""
        return sorted({t["tool"] for t in
                       self.technology_skills(soc_code, hot_only=hot_only)})
