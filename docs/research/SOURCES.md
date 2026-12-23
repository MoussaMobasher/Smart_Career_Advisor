# Research Sources Registry — Smart Career Advisor

> **Status:** Active · **Maintained since:** 2026-12-20 · **Phase:** P1 (Research & Competency Framework)
>
> Every source used by the assessment and career-intelligence system must be registered here
> **before** its data enters the product. Unregistered data must not be presented as authoritative.

---

## 1. Registered Sources

### 1.1 O*NET 31.1 Database — official occupational data

| Field | Value |
|---|---|
| Provider | National Center for O*NET Development, sponsored by U.S. Department of Labor, Employment and Training Administration (USDOL/ETA) |
| Version | **O*NET 31.1** (page updated 2026-12-15) |
| Retrieved | **2026-12-20** |
| License | **CC BY 4.0** (Creative Commons Attribution 4.0 International) |
| Source URL | https://www.onetcenter.org/database.html |
| Local copies | `data/external/onet/` (gitignored raw data; URLs + hashes recorded here for reproducibility) |

**Files downloaded (direct CSV links, no registration required):**

| File | Rows | Size | SHA-256 (first 16) | Purpose in project |
|---|---|---|---|---|
| `occupation_data.csv` | 1,016 | 262 KB | `68C4D31D8C550772`* | O*NET-SOC codes + titles + descriptions → occupation mapping |
| `essential_skills.csv` | 18,200 | 2.2 MB | `A09EAE1D6609686E`* | Content Model skill importance/level per occupation |
| `software_skills.csv` | 31,821 | 3.4 MB | `74D3F02019CAC940`* | Hot/In-Demand technologies per occupation |
| `task_statements.csv` | 18,838 | 3.4 MB | `F1513C52E88DC29D`* | Real job tasks → practical assessment scenarios |

\* Full SHA-256 available via `Get-FileHash data\external\onet\*.csv -Algorithm SHA256`.

**Attribution requirements (CC BY 4.0 + O*NET trademark rules):**
1. Credit "O*NET 31.1 Database" by the U.S. Department of Labor, Employment and Training Administration (USDOL/ETA) as original source.
2. Link to the CC BY 4.0 license: https://creativecommons.org/licenses/by/4.0/
3. Indicate where changes were made (our mapping/adaptations must be labeled as modified).
4. Use "O*NET" as an adjective (e.g., "O*NET data", "based on O*NET data") — never as noun/verb, never possessive/plural. O*NET® is a trademark of USDOL/ETA.

**Not yet downloaded (available when needed):**
- Competency Frameworks (Excel + JSON-LD CTDL ASN): Software Skills / Essential Skills / Transferable Skills Competencies — https://www.onetcenter.org/database.html#frameworks
- O*NET Web Services (REST API, always latest data): requires free developer signup — https://services.onetcenter.org/developer/signup (optional; offline CSV chosen for reproducibility)

---

### 1.2 ESCO — European Skills, Competences, Qualifications and Occupations

| Field | Value |
|---|---|
| Provider | European Commission, DG Employment, Social Affairs and Inclusion |
| Version | **ESCO v1.2.1** (last update 2025-12-10), Release **v6.4.0** |
| Retrieved (pages) | **2026-12-20** |
| License | Free of charge for any purpose; content licensed **CC BY 4.0** unless otherwise indicated (ESCO copyright notice: https://esco.ec.europa.eu/en/copyright-notice-esco-skills-competences; EU reuse rules: Commission Decision 2011/833/EU) |
| Source URLs | Classification: https://esco.ec.europa.eu/en/classification · Download: https://esco.ec.europa.eu/en/use-esco/download · API: https://esco.ec.europa.eu/en/use-esco/use-esco-services-api |
| Local copy | **Downloaded 2026-12-23** (manual email flow, §3): `data/external/esco/ESCO dataset - v1.2.1 - classification - en - csv.zip` → extracted to `data/external/esco/v1.2.1/` (19 CSV files). SHA-256 (zip): `f9761b0b52be1828b38a3e5e0ae59a93a7b0ce358bc800f52f57a8b002adeb3e`. Parsed by `src/esco.py` (read-only, exact-name matching only). |

**Download options:** 28 ESCO languages; formats RDF, TTL, ODS, **CSV**, XML, JSON-LD; filters allow selecting only occupations or only skills.

**Known technical caveat (official notice):** XML/JSON-LD archives may extract as empty with the default Windows extractor — use 7-Zip.

---

### 1.3 Job-market raw dataset (existing project data)

| Field | Value |
|---|---|
| Files | `data/raw/linkedin_job_postings.csv`, `job_skills.csv`, `job_summary.csv` (Kaggle-style LinkedIn Jobs & Skills export) |
| Volume | 1,296,381 raw rows → 15,776 cleaned postings, 30 job titles, 1,137 unique skills |
| Local status | Present, gitignored; cleaned derivative in `data/processed/jobs_clean.csv` |
| License | 🔶 **Unverified** — origin inferred from file names (assumption A2 in the Phase-1 audit). Kaggle dataset page/license must be checked and registered before publication. |
| Used for | ML recommendation model + job skill profiles (`importance` shares) |

---

### 1.4 LLM provider (for AI question generation — Phase P8)

| Field | Value |
|---|---|
| Status | ⏳ **Pending decision** (deferred by approval of 2026-12-20) |
| Constraint | API key must live in `.env` (gitignored); responses validated with Pydantic before storage; token/cost limits logged |

---

## 2. Content Classification Policy

Every piece of assessment content must be tagged with exactly one class (per original project spec §4):

| Class | Definition | Examples in this project |
|---|---|---|
| **Official occupational data** | Verbatim or directly derived from a registered source | O*NET-SOC codes, ESCO concepts, O*NET importance ratings |
| **Research-based assessment content** | Human-authored learning objectives/sub-skills grounded in standard curricula and registered sources, reviewed before use | `COMPETENCY_FRAMEWORK.md` sub-skills |
| **AI-generated content** | LLM-produced questions/summaries that passed validation but were not human-reviewed item-by-item | Future question bank entries with `generated_by=llm` |
| **Experimental assumptions** | Unvalidated thresholds, weights, heuristics | Draft proficiency cut-offs, adaptive rules |

> **Rule:** Never present AI-generated or experimental content as scientifically validated.
> Question bank entries carry `validation_status` (`draft` → `reviewed` → `approved`) and `version`.

---

## 3. Open Actions (P1 backlog)

- [x] ESCO download (manual email flow): select **v1.2.1**, content = occupations + skills & competences, format **CSV**, language **English**; store in `data/external/esco/`; record file hashes here. — **Done 2026-12-23**: zip SHA-256 `f9761b0b52be1828b38a3e5e0ae59a93a7b0ce358bc800f52f57a8b002adeb3e` (matches the hash constant in `src/esco.py`, asserted by `tests/test_esco.py`); extract = 3,043 occupations · 13,960 skills · 67,600 essential relations.
- [ ] Check and register the Kaggle LinkedIn dataset license (assumption A2).
- [ ] Decide whether to register for O*NET Web Services (only if live lookups become necessary).
- [ ] Re-verify all source versions at each release (O*NET updates quarterly; ESCO annually).
- [ ] Add attribution block to `README.md` before any public submission (O*NET credit text from §1.1).

---

## 4. Data-Quality Findings (from P1 mapping work)

1. **Physical-security titles in an IT dataset:** `Security Officer`, `Security Supervisor`, `Security Shift Supervisor` (3 of 30 classes) map to O*NET-SOC **33-9032.00 / 33-1091.00** (guard/first-line supervision), not cybersecurity. They entered through `TITLE_KEYWORDS = [... "security" ...]` in `config.py`. Decision needed: keep (they are real job-market classes), retrain without them, or tighten the keyword filter. **Flagged, not changed.**
2. **Ambiguous titles:** `Automation Engineer`, `Developer`, `It Specialist` lack a distinct O*NET-SOC; mapping confidence recorded in `occupation_mapping.csv`.
3. **Skill spelling duplicates in source data:** e.g., `problem solving` (1,519) vs `problemsolving` (1,259) — candidate for an alias in `SKILL_ALIASES` (`src/data_processing.py`); **flagged, not changed** (would alter the model).

---

## 5. Job-Data Usage Limits (P10)

What the platform's "job integration" does and does **not** claim:

1. **No live job feed.** Job classes and posting counts come from the Kaggle
   LinkedIn snapshot (§1.3, license **unverified — A2**), not from a live job
   board API. Recommendations are relative to that snapshot's distribution.
2. **O*NET usage is verbatim and offline.** `src/job_integration.py` reads the
   downloaded P1 CSVs only: task statements, essential-skill importance/level,
   and technology skills. Nothing is paraphrased by code; the O*NET files are
   gitignored (redistribution not licensed by us — §1.1 attribution applies).
3. **"Demanded tools" = O*NET's own flags.** The skill-gap input is filtered
   to rows with `Hot Technology='Y'` **or** `In Demand='Y'`. This is O*NET's
   curation, not ours, and is stated wherever the gap is shown.
4. **Exact-name gap matching only.** The student's assessed/declared skills
   are compared to O*NET tool names by lower-cased exact match. No fuzzy
   matching: `MySQL` does **not** silently satisfy `sql` (a false "matched"
   would overstate readiness). Extending the alias map is future work.
5. **ESCO cross-reference is literal-match only (P20).** The download
   completed 2026-12-23 (§1.2/§3); `src/esco.py` now offers an optional
   read-only cross-reference in the occupation brief — matched ONLY when a
   title's normalised literal equals one of ESCO's own labels (no fuzzy
   matching, same honest rule as §5.4), always shown with attribution
   (version + `CC BY 4.0`), `essential` relations only, and ESCO never
   writes to the database. Unmatched titles show no ESCO block at all.
