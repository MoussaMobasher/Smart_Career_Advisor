"""Phase P20: ESCO cross-reference — European classification, read-only.

Provenance (docs/research/SOURCES.md §1.2, manual download per §3):
  * ESCO v1.2.1 (Release v6.4.0), European Commission DG Employment
  * Source: https://esco.ec.europa.eu/en/use-esco/download
  * License: CC BY 4.0 — free for any purpose with attribution
  * Local copy: data/external/esco/ (zip SHA-256 recorded in SOURCES.md
    and mirrored in ESCO_ZIP_SHA256 below)

Project rules this module keeps:
  * NO fuzzy matching: a query matches an ESCO concept only when its
    NORMALISED LITERAL equals one of the concept's preferred/alt/hidden
    labels (lowercase, punctuation -> space, whitespace collapsed).
    "devops" never silently matches "devops engineer" — a false match
    would overstate the cross-reference (same honest rule as the O*NET
    gap matching, SOURCES.md §5.4).
  * Missing files -> everything reports unavailable and returns []/None:
    the product looks EXACTLY as before P20 (no errors, no placeholders,
    no invented concepts). ESCO is an optional enrichment.
  * ESCO never writes to the database. It is a pure read-only reference;
    the UI shows a block ONLY when a literal match exists, always with
    attribution (version + licence) so the source is never anonymous.
  * Plain CSV parsing (stdlib csv), lazy module caches — no new
    dependency, nothing loaded until first use.
"""
import csv
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import DATA_EXTERNAL, OCCUPATION_MAPPING  # noqa: E402

ESCO_DIR = DATA_EXTERNAL / "esco"
ESCO_EXTRACTED = ESCO_DIR / "v1.2.1"          # zip extracts here
ESCO_ZIP = ESCO_DIR / "ESCO dataset - v1.2.1 - classification - en - csv.zip"
ESCO_VERSION = "v1.2.1"
ESCO_SOURCE_URL = "https://esco.ec.europa.eu/en/use-esco/download"
ESCO_LICENSE = "CC BY 4.0"
# SHA-256 of the exact zip this project was audited against (SOURCES.md §1.2)
ESCO_ZIP_SHA256 = ("f9761b0b52be1828b38a3e5e0ae59a93a7b0ce358"
                   "bc800f52f57a8b002adeb3e")

_FILES = {
    "occupations": "occupations_en.csv",
    "skills": "skills_en.csv",
    "relations": "occupationSkillRelations_en.csv",
    "isco": "ISCOGroups_en.csv",
}

# per-directory lazy state: {str(dir): {...}} — nothing loads at import.
_cache = {}

_NON_WORD = re.compile(r"[\W_]+")


def normalize(label):
    """The ONE matching rule: lowercase, punctuation -> space, collapse.

    Literals only — this is deliberately NOT fuzzy matching."""
    return " ".join(_NON_WORD.sub(" ", (label or "").lower()).split())


def _state(directory=None):
    key = str(Path(directory or ESCO_EXTRACTED))
    if key not in _cache:
        _cache[key] = {"occ": None, "skill": None, "skill_by_uri": None,
                       "isco": None, "essential": None}
    return _cache[key], Path(key)


def reset_cache(directory=None):
    """Drop the lazy indexes (tests / after replacing the files)."""
    _cache.pop(str(Path(directory or ESCO_EXTRACTED)), None)


def _path(directory, name):
    return Path(directory) / name


def _has(directory, *names):
    return all(_path(directory, n).exists() for n in names)


def available(directory=None):
    """True when the extracted classification files exist (matching only
    needs occupations + skills; the cross-reference adds relations + ISCO)."""
    _, d = _state(directory)
    return _has(d, _FILES["occupations"], _FILES["skills"])


def _label_index(path, extra_cols, state, key):
    """norm-label -> concept record (preferred labels win: they are read
    first, setdefault keeps the first writer). One pass over the CSV."""
    if state[key] is not None:
        return state[key]
    idx = {"by_label": {}, "concepts": 0, "by_uri": {}}
    if not path.exists():
        state[key] = idx
        return idx
    with open(path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            idx["concepts"] += 1
            rec = {"uri": row.get("conceptUri") or "",
                   "preferredLabel": row.get("preferredLabel") or ""}
            for col in extra_cols:
                rec[col] = row.get(col) or None
            idx["by_uri"][rec["uri"]] = rec
            # labels: preferred first, then alt, then hidden
            for col in ("preferredLabel", "altLabels", "hiddenLabels"):
                for part in (row.get(col) or "").split("\n"):
                    k = normalize(part)
                    if k:
                        idx["by_label"].setdefault(k, rec)
    state[key] = idx
    return idx


def _occupation_index(directory=None):
    state, d = _state(directory)
    return _label_index(_path(d, _FILES["occupations"]),
                        ("iscoGroup",), state, "occ")


def _skill_index(directory=None):
    state, d = _state(directory)
    return _label_index(_path(d, _FILES["skills"]),
                        ("skillType", "reuseLevel"), state, "skill")


def _isco_index(directory=None):
    state, d = _state(directory)
    if state["isco"] is not None:
        return state["isco"]
    idx = {}
    path = _path(d, _FILES["isco"])
    if path.exists():
        with open(path, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                code = (row.get("code") or "").strip()
                if code and code not in idx:
                    idx[code] = row.get("preferredLabel") or ""
    state["isco"] = idx
    return idx


def _essential_index(directory=None):
    """occupationUri -> [essential skillUri, ...] (67.6k rows, built once).

    'optional' relations are deliberately excluded: the product labels the
    list 'ESCO essential skills' and must not overstate."""
    state, d = _state(directory)
    if state["essential"] is not None:
        return state["essential"]
    idx = {}
    path = _path(d, _FILES["relations"])
    if path.exists():
        with open(path, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                if (row.get("relationType") or "").strip() == "essential":
                    idx.setdefault(row.get("occupationUri") or "",
                                   []).append(row.get("skillUri") or "")
    state["essential"] = idx
    return idx


# ------------------------------------------------------------------ queries
def status(directory=None):
    """UI/CLI-safe dataset status. Never raises; unavailable -> zeros."""
    _, d = _state(directory)
    base = {"version": ESCO_VERSION, "license": ESCO_LICENSE,
            "source_url": ESCO_SOURCE_URL,
            "zip_present": ESCO_ZIP.exists() if directory is None
            else (d.parent / ESCO_ZIP.name).exists(),
            "zip_sha256": ESCO_ZIP_SHA256}
    if not available(d):
        return {**base, "available": False, "occupations": 0, "skills": 0,
                "essential_relations": 0}
    occ = _occupation_index(d)
    sk = _skill_index(d)
    ess = _essential_index(d)
    return {**base, "available": True,
            "occupations": occ["concepts"], "skills": sk["concepts"],
            "essential_relations": sum(len(v) for v in ess.values())}


def match_occupations(titles, directory=None):
    """Literal matches only. One entry PER QUERY (query kept for audit);
    unmatched titles simply produce nothing — never a guess."""
    if not available(directory):
        return []
    idx = _occupation_index(directory)["by_label"]
    isco = _isco_index(directory)
    out = []
    for title in titles or []:
        rec = idx.get(normalize(title))
        if not rec:
            continue
        group = rec.get("iscoGroup") or None
        out.append({"query": title, "uri": rec["uri"],
                    "preferredLabel": rec["preferredLabel"],
                    "isco_group": group,
                    "isco_label": isco.get(group) if group else None})
    return out


def match_skills(names, directory=None):
    """Literal matches against ESCO skills/knowledge/competences."""
    if not available(directory):
        return []
    idx = _skill_index(directory)["by_label"]
    out = []
    for name in names or []:
        rec = idx.get(normalize(name))
        if not rec:
            continue
        out.append({"query": name, "uri": rec["uri"],
                    "preferredLabel": rec["preferredLabel"],
                    "skillType": rec.get("skillType"),
                    "reuseLevel": rec.get("reuseLevel")})
    return out


def essential_skills(occupation_uri, directory=None):
    """ESSENTIAL ESCO skills of one occupation (labels resolved from the
    skills file). [] when unavailable / unknown / no relations."""
    if not occupation_uri or not available(directory):
        return []
    uris = _essential_index(directory).get(occupation_uri) or []
    if not uris:
        return []
    labels = _skill_index(directory)["by_uri"]
    out = []
    for uri in uris:
        rec = labels.get(uri)
        out.append({"uri": uri,
                    "label": (rec or {}).get("preferredLabel") or uri})
    return out


def cross_reference(job_title, directory=None):
    """The one-stop block for the occupation brief: None unless ESCO is
    available AND the title matches an ESCO occupation literally. The
    caller renders it only when not None (absence is invisible)."""
    if not available(directory):
        return None
    hits = match_occupations([job_title], directory=directory)
    if not hits:
        return None
    hit = hits[0]
    skills = essential_skills(hit["uri"], directory=directory)
    return {**hit,
            "essential_count": len(skills),
            "essential_skills": [s["label"] for s in skills],
            "source": f"ESCO {ESCO_VERSION}",
            "license": ESCO_LICENSE,
            "source_url": ESCO_SOURCE_URL,
            "match": "exact-name"}


# --------------------------------------------------------------------- CLI
def _report(directory=None):
    """Read-only coverage report: dataset status + how many of OUR job
    titles and sub-skills match ESCO literally (honest numbers either way)."""
    st = status(directory)
    lines = [f"ESCO {st['version']} · {st['license']} · {st['source_url']}",
             f"available: {st['available']} · occupations: "
             f"{st['occupations']} · skills: {st['skills']} · "
             f"essential relations: {st['essential_relations']} · "
             f"zip sha256: {st['zip_sha256']}"]
    if not st["available"]:
        lines.append("extracted files not found — nothing to match "
                     "(the product stays ESCO-free by design)")
        return lines

    titles = []
    mapping_path = Path(OCCUPATION_MAPPING)
    if mapping_path.exists():
        with open(mapping_path, encoding="utf-8-sig", newline="") as f:
            titles = [r.get("our_title") for r in csv.DictReader(f)
                      if (r.get("our_title") or "").strip()]
    occ_hits = match_occupations(titles, directory=directory)
    lines.append(f"job titles matched: {len(occ_hits)}/{len(titles)}")
    for h in occ_hits:
        lines.append(f"  + {h['query']!r} -> {h['preferredLabel']!r}"
                     + (f" (ISCO {h['isco_group']})" if h["isco_group"]
                        else ""))

    try:
        import sqlite3
        from config import DB_PATH
        conn = sqlite3.connect(str(DB_PATH))
        subs = [r[0] for r in
                conn.execute("SELECT name FROM sub_skills ORDER BY name")]
        conn.close()
    except Exception:                                   # noqa: BLE001
        subs = []
    sk_hits = match_skills(subs, directory=directory)
    lines.append(f"sub-skills matched: {len(sk_hits)}/{len(subs)}")
    for h in sk_hits:
        lines.append(f"  + {h['query']!r} -> {h['preferredLabel']!r}")
    lines.append("matching rule: normalised literal only (no fuzzy) — "
                 "unmatched concepts are reported as unmatched, never guessed")
    return lines


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] not in ("--report", "-r"):
        print("usage: python -m src.esco [--report]")
        return 2
    for line in _report():
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
