# Skill Competency Framework — v0.1 (Pilot: Python)

> **Status:** 🟡 **DRAFT — awaiting review before any question is generated**
> **Created:** 2026-12-20 · **Phase:** P1 · **Content class:** Research-based assessment content
> **Companion files:** `SOURCES.md` (source registry) · `occupation_mapping.csv` (O*NET-SOC linkage)
>
> O*NET and ESCO define **which occupations need which skills** — they do not define how to test
> a student's proficiency. Sub-skills, objectives, and criteria below are human-authored,
> grounded in standard CS curricula and linked to registered sources; they are **not** official
> O*NET/ESCO statements and must not be presented as such.

---

## 1. Design Principles

1. **Evidence over self-report** — every proficiency claim traces to stored assessment evidence.
2. **No invented occupational requirements** — occupation↔skill links come from `occupation_mapping.csv` + O*NET files, never from guesswork.
3. **Every sub-skill is testable** — each defines learning objectives, suitable question types, an evaluation method, and a success standard *before* any question exists.
4. **Transparent scoring** — thresholds in this document are `experimental` until calibrated; the UI must show confidence and evidence coverage, not false precision.
5. **Content class tagging** — official data / research-based / AI-generated / experimental are always distinguishable (see `SOURCES.md` §2).

---

## 2. Framework Schema (targets DB tables in Phase P2)

```
Framework (e.g., "SCA Technical Skills v0.1")
 └── Skill            skill_id, name, category, dataset_skill_name*, onet_links
      └── SubSkill     sub_skill_id, name, difficulty(1-4), learning_objectives[],
                       assessment_methods[], evaluation_method, success_standard,
                       content_class, version, status(draft|reviewed|approved)
           └── Question (Phase P3)  → evidence (Phase P4-P6) → proficiency (Phase P6)
```

\* `dataset_skill_name` links to the existing 1,137 skills in `all_skills` (the recommender's vocabulary), solving audit conflict **C3** for this cluster.

**Planned tables:** `competency_frameworks`, `framework_skills`, `sub_skills`, `learning_objectives`.

**Implemented (P3):** the framework + Python pilot are seeded from
`seeds/python_framework_v1.json` via `python -m src.seed` (idempotent, never overwrites).
27 items (13 mcq, 14 code_output) exist with `validation_status=draft` and
`generated_by=llm:mimo-v2.6-flash` per the item-writing rules; question payload
schemas are enforced by `src/seed.py:validate_question` and covered in
`tests/test_question_bank.py`.

**Review + approval (P1 gate, completed):** `python -m src.review` prints every
stored item (answer keys included — a review tool, never served to students) and
runs the automated self-check: mcq keys must satisfy `grade_mcq`, `code_output`
expectations are verified by **actually executing the code** and comparing real
output, and coding/debug reference solutions must pass all of their own hidden
tests. On 2026-12-21 all 31 items passed with 0 issues, the human reviewer
approved, and `python -m src.review --approve` flipped **31/31 to
`validation_status=approved`** on the live database (`tests/test_review.py`
locks the tool's behaviour: it never writes without `--approve` and refuses to
approve a bank containing any failing item).

**Implemented (P5):** the bank also ships 4 sandbox-graded items (3 coding, 1 debug)
whose payloads follow `{starter, tests[], reference_solution, timeout_s}` — hidden
tests are never exposed before submission (`src/assessment.py:_public_question`).
Execution runs in `src/sandbox.py` (separate process, timeout + output budget +
best-effort network/process blocking). The sandbox is explicitly **not** a security
boundary against adversarial code — see the module docstring for honest limits.
Total: 31 items, **all `approved`** (2026-12-21 — see the review gate above;
any newly seeded item still starts as `draft`).

**Implemented (P6):** proficiency is decided by the deterministic engine
`src/scoring.py` (`rule_v1`, versioned via `method`): accuracy bands
(beginner/developing/intermediate/advanced) + a difficulty cap (a claim can never
exceed the hardest item actually attempted) + a coverage floor (a sub-skill needs
≥2 answered items, the skill rollup needs ≥1/3 of sub-skills) + a coverage-scaled
confidence heuristic. All numeric thresholds are **draft/experimental** pending
item analysis (P13). Adaptive testing (`mode='adaptive'`) walks the target
difficulty ±1 with the answer history and stops on ceiling/floor convergence or
an item cap — rule-based, **not IRT**, stated honestly.

**Implemented (P7):** `src/agent.py` — an advisor agent that READS the
deterministic engines' outputs and never writes to them (enforced by test).
Deterministic `facts` (weakest-first plan tiers, coverage, stored explanations)
are authoritative (`agent_rule_v1`); an optional LLM provider (assumption A5,
resolved in P19 — `src/llm_provider.py`) may only rephrase the narrative and
is persisted with
`validation_status='draft'` until human review. All artifacts are audited in
the `ai_artifacts` table (migration 003). Without a provider the agent is
fully functional on templates — plain Python, no LangChain.

**Implemented (P8):** `src/career.py` bridges the proficiency profile to job
recommendations: levels map through the documented `LEVEL_TO_SCALE`
(beginner→1 … advanced→4, never 5 — the assessment covers fundamentals only),
`insufficient_evidence` contributes nothing (never guessed), and evidence
overrides self-reported levels while all other legacy inputs pass through
unchanged. Each recommendation is enriched with the P1 O*NET mapping
(`occupation_mapping.csv`) + `occupation_data.csv` description; unmatched jobs
get `onet=None` (no invented occupations), and mapping confidence/DATA QUALITY
notes pass through verbatim.

**Implemented (P9):** `src/cv_builder.py` — an evidence-based CV generated
from stored rows only (students / skill_proficiency / student_answers counts /
O*NET mapping). Measured vs declared skills are visibly separated (evidence
beats self-report, same rule as P8); `insufficient_evidence` and never-
attempted sub-skills never appear; coaching content (weaknesses) stays in the
P7 agent, not on the CV. Bilingual en/ar renderers; optional LLM may rephrase
ONLY the summary from a facts-only prompt → `validation_status='draft'`
(project rule), deterministic documents are `'final'`. Stored in
`cv_documents` (migration 004).

**Implemented (P10):** `src/job_integration.py` — `CareerService.
occupation_brief()` returns O*NET tasks, essential-skill importance/level and
a technology skill gap against the student's profile, read verbatim from the
downloaded CSVs. The gap is an exact-name set operation over O*NET's own
`Hot Technology`/`In Demand` flags (no fuzzy matching — `MySQL` never silently
satisfies `sql`); matched tools carry `source='assessed'` (measured level) or
`source='declared'` (self-report). Usage limits documented in
`docs/research/SOURCES.md §5`.

**Implemented (P11):** the Streamlit UI now covers the whole evidence chain.
New top-level page **Skill test** (`app.py`, `assess` step machine: intro →
quiz → done): one attempt per question, the current question is fetched
EXACTLY once per display (`get_next_question` inserts an asked-row, so the
page caches it in session state), all four gradable types render (mcq radio /
predicted-output input / code area with starter), feedback reveals the stored
correct answer only after submission, and the session resumes after leaving.
The **Results** page gained a measured *Skill profile* block (P6 levels +
evidence counters from `CareerService.skill_profile`) and a *CV from evidence*
block (P9 build/preview/download, ar/en). The **Career paths** page gained the
*Occupation brief* (P10 tasks / essential skills / tool gap, 30 mapped
titles). New thin facade methods in `src/services.py` only translate
`ValueError`→`ServiceError` — grading and scoring stay in their engines
(`tests/test_ui_facade.py`, 13 tests). Verified headlessly with
`streamlit.testing.v1.AppTest`: every page renders without exception and a
full 31-question session was driven through the real widgets (throwaway
student, DB restored to baseline afterwards).

**Implemented (P12):** advisor page + CV PDF export. `app.py` gained a
top-level **AI advisor** page that renders stored `ai_artifacts`
(coach summary + study plan) with final/draft status badges, provider and
artifact history — generation goes through `CareerService.coach_summary /
study_plan / list_artifacts` (thin ValueError→ServiceError wrappers over
`AdvisorAgent`). `src/report_pdf.py` gained `build_cv_pdf()` — a pure
renderer over the stored CV document string (same font + Arabic-shaping
policy as `build_report`; no content is invented). Tests:
`tests/test_advisor_pdf.py`. Verified headlessly: the advisor page
generates both artifacts through the real buttons and the CV PDF download
button renders on the results page (throwaway students, DB restored).

**Implemented (P13):** admin review gate. `src/review.py` gained two
structured, non-printing entry points for UIs — `collect()` (read-only
self-check: same `verify_question` checks as the CLI, returns per-item
issues + a printable human-review block with answer keys) and
`approve_checked()` (two-step gate: self-check the drafts, REFUSE with
`ValueError` — writing nothing — if any item fails, only then flip
draft→approved). `CareerService.review_bank / approve_bank` wrap them
(`ValueError`→`ServiceError`) against the service's own DB path. The admin
page renders the results table, full items, and an approve button that
stays disabled until a human ticks "I have read the items". Tests:
`tests/test_review_gate.py`. Also fixed a pre-existing admin-page crash
(`ov` was only defined in the home branch). Verified headlessly: login →
self-check (31 items, 0 issues) → button gated → approve (no-op on the
already-approved bank) → DB unchanged.

**Implemented (P14):** threshold calibration. New `src/calibration.py`
runs three read-only checks over the REAL `level_for` /
`compute_from_rows` code: (1) an invariant harness that enumerates the
full evidence grid (n=1..8 × correct × difficulty 1..4) and asserts
min-evidence, difficulty cap, accuracy/difficulty monotonicity, confidence
bounds and rollup coverage-floor properties; (2) a computed boundary
table (minimal items/correct per level per difficulty cap — no hardcoded
claims); (3) an empirical report over real completed sessions that
returns `status='insufficient_data'` below `min_sessions` and proposes NO
threshold change (there is no learner-response dataset in this project —
fitting on nothing would be pseudo-precision). The harness found one
real over-claim: `level_for(2, 2, 4) == 'advanced'` (top level from two
answers). Fixed in `src/scoring.py` as `MIN_ADVANCED_EVIDENCE = 3`
(band 'advanced' with <3 items clamps to 'intermediate', sub-skill and
rollup alike) — applied while rule_v1 was still draft AND before any
`skill_proficiency` row existed (verified 0 rows), so the version string
stays `rule_v1`; any future threshold change must ship as `rule_v2`.
Tests: `tests/test_calibration.py` (10) + regression in
`tests/test_scoring.py`. CLI: `python -m src.calibration`.

**Implemented (P15):** question-bank editing from the admin UI. New
`src/bank_editor.py` (`list/get/update/create/delete` + `sub_skill_options`)
enforces, server-side: `seed.validate_question` (schema) AND
`review.verify_question` (stored answers through their own graders) before
ANY write — a refusal raises `ValueError` and writes nothing. Editing an
approved/reviewed item resets it to `draft` (approval covered the old
text); every edit stores the pre-edit row in `question_versions` (audit
table shipped unused since migration 001) with `changed_by`/note and bumps
`version`. Create always starts `draft`, `source='manual'`; delete is
refused while `session_questions` references the item (answered evidence
must stay reproducible). Facade: `CareerService.bank_*`. Admin UI: item
picker + stem/difficulty/payload-JSON form, create expander (all six
gradable types — P17 made `practical`/`scenario` gradable), delete behind a
confirm checkbox; ar/en strings. Tests: `tests/test_bank_editor.py` (14).
Verified headlessly end-to-end on the real DB with exact restore: edit
(approved→draft, v2) → two-step re-approve (31/31) → create
(`draft`/`manual`) → delete → row/version snapshots restored byte-for-byte
(`v1 d1 approved`, integrity ok).

**Implemented (P16):** operating characteristics + a threshold-fitting
pipeline (both read-only, in `src/calibration.py`). (1) EXACT combinatorics
(no Monte Carlo) over the REAL approved-bank difficulty mix: for a
hypothesised per-item accuracy p, the exact probability of each awarded
level for a full-bank attempt, plus over/under-claim rates versus band(p),
under two declared models (`homogeneous`; `difficulty_sensitive` with a
fixed logistic slope — an ASSUMPTION, not an estimate). Assumptions are
explicit (A1 independent Bernoulli responses, A2 homogeneous p, A3
difficulty slope): this is theory about the rule, never measured learner
accuracy. A sub-skill view shows the small-sample risk directly (n=3,
true p=0.7 → 'advanced' with probability 0.343). (2) `fit_thresholds()`
reads real rollup score rows and proposes band boundaries ONLY behind
three refusal gates — too few rows (<5), a single observed level, or
overlapping adjacent level groups — below which it proposes NOTHING; it
never writes, and applying a proposal is a manual `rule_v2` edit. With 0
completed sessions today it honestly reports `insufficient_data`.
Tests: `tests/test_calibration.py` (23 total). CLI: `python -m src.calibration`.

**Implemented (P17):** deterministic graders for the two remaining types.
`grade_scenario` scores a free-text answer against a stored keyword
rubric (`{rubric: [{id, keywords[], weight}], min_score}`): each criterion
matches when ANY of its normalised keywords occurs as a substring
(case/whitespace-insensitive — stated in the item rules; authoring must
avoid ambiguous fragments); score = matched weight / total weight;
`is_correct = score >= min_score`; evidence lists every criterion and
whether it matched (never invents feedback). `grade_practical` runs the
same hidden tests as `coding` PLUS static acceptance patterns against the
source (`required` regexes must all match, `forbidden` none may);
`is_correct = tests all pass AND all patterns satisfied`;
`score = tests_score × static_fraction` (honest partial credit); an
uncompilable pattern counts as FAILED (refused at authoring by
`validate_question`, and a broken check must never pass at grading).
Integration: `GRADABLE_TYPES` now lists all six types and drives the pool
SQL (single source); `_public_question` serves scenario with an EMPTY
payload (the rubric is the answer key) and practical with `starter` only;
`correct_answer_of` returns None for scenario; the UI gained a scenario
text area (label + caption in ar/en) and offers all six types in the admin
create form; `review.verify_question` self-checks both types (synthetic
all-keywords answer must reach `min_score`, empty answer must NOT pass;
reference solution must pass its own tests AND patterns) so the two-step
gate covers them; `format_question` prints rubric/tests for reviewers.
No production items of these types were added — they will be authored via
the P15 UI and approved through the gate. Tests:
`tests/test_practical_scenario.py` (43). Verified headlessly: admin create
form offers all six types with ar/en labels; production DB baseline
unchanged (31 approved, integrity ok).

**Implemented (P18):** Arabic question translations with a draft/approval
gate (display-only). New table `question_translations` (migration 005)
mirrors each English question with `lang='ar'` — the approved English rows
are NEVER edited and remain the single grading source. Stored overlays
carry display text only (`stem.ar`, mcq `options` with the SAME ids a/b/c/d,
`explanation`); forbidden keys (`answer`, `tests`, `rubric`, …) are refused
by construction. `src/question_i18n.py` loads
`seeds/translations_ar_v1.json` (31 items, `source: llm:mimo-v2.6-flash`)
all-or-nothing with structural checks only (Arabic script present, option
ids match English order, explanation required when the English has one) —
translation QUALITY is the human reviewer's job. Loading is idempotent:
identical content keeps its status, changed content resets that row to
`draft`; the loader can never write `approved`. Serving
(`served_translation`) returns APPROVED rows only — draft ≡ missing to the
learner (English fallback plus an honest `assess_no_translation` caption in
Arabic UI). Approval is two-step: `python -m src.review
--review-translations` prints EN vs AR side by side, then
`--approve-translations` re-runs the self-check and refuses the WHOLE
batch (nothing flipped) if any row fails; `submit_answer` feedback gains
`explanation_ar`/`correct_answer_ar` only from approved rows. Grading is
byte-identical in Arabic (option ids unchanged — verified). Also added
`SCA_DB_PATH` env override in `config.py` so interactive UI smokes run
against a throwaway database (survives `app.py`'s module reload).
Tests: `tests/test_question_i18n.py` (26). Production state (updated
2026-12-23): the loader HAS been run against the production DB under the
documented two-step gate — `question_translations` holds **31 approved
rows** (`--review-translations` self-check 31/31, 0 issues, EN/AR printed
side by side; `--approve-translations` re-checked and flipped the whole
batch at 21:57:56). The Arabic quiz therefore serves the approved Arabic
stems/overlays now; grading remains byte-identical (the English rows are
the only grading source, untouched), and any edit to the translation file
resets the affected row to `draft` — serving then falls back to English
plus the caption until re-approval (verified: approved row returns
`stem_ar` + overlay, unknown/draft returns None).

**Implemented (P19):** the LLM provider (assumption A5 resolved). ONE
deliberately narrow adapter — `src/llm_provider.OpenAICompatProvider`,
an OpenAI-compatible `POST {base}/chat/completions` client built ONLY on
the standard library (`urllib`, no SDK, no new dependency, no
LangChain/CrewAI): any compatible gateway works (OpenAI, DeepSeek, Groq,
Azure-compatible proxies, local Ollama/LM-Studio) via
`SCA_LLM_BASE_URL`. Configuration is lazy environment variables:
`SCA_LLM_API_KEY` + `SCA_LLM_MODEL` enable it (optional
`SCA_LLM_BASE_URL`, `SCA_LLM_TIMEOUT` — invalid values fall back to
defaults, never crash); ABSENT -> `from_env()` returns None and the
system behaves exactly as before P19 (deterministic templates,
`validation_status='final'`). `complete(system, user)` raises `LLMError`
on HTTP/network/shape/empty failures with the API key REDACTED (`***`) —
the agent/CV catch it, fall back to their template, and record the error
in the artifact; a flaky provider never breaks the app. Wiring:
`CareerService.advisor`/`cv_builder` now pass `llm_provider.from_env()`
(duck type `.name` + `.complete()` unchanged), and the advisor page shows
an honest status caption via `llm_status()` (provider name only — never
the key). Governance unchanged and re-tested: LLM output is stored
`generation='llm'`, `validation_status='draft'`, facts byte-identical to
the template run, and no evidence table is ever touched. Tests:
`tests/test_llm_provider.py` (19) — request shape/auth, every failure
mode redacted, no-env == template (byte-level), draft + facts equality,
fallback + error recording, evidence untouched, CV path. Verified
headlessly: advisor smoke in two processes (off/on) with faked urlopen —
caption ar/en, draft artifact with the provider narrative, correct
`/chat/completions` POST; production DB untouched. Full suite: 392.

**Implemented (P20):** the ESCO cross-reference (final open data action in
`SOURCES.md §3` closed). The manual download completed 2026-12-23 —
ESCO **v1.2.1** (European Commission, `CC BY 4.0`), zip SHA-256 recorded
in `SOURCES.md §1.2` and asserted against the constant in `src/esco.py`.
`src/esco.py` is deliberately narrow and read-only: plain `csv`, lazy
indexes, **nothing loads until first use**, and if the files are absent
everything reports unavailable and the product renders exactly as before
P20 (no block, no error, no placeholder). Matching is **normalised
literal only** — lowercase, punctuation → space, whitespace collapsed —
never fuzzy: an unmatched query produces nothing instead of a guess (the
same honest rule as the O*NET gap matching), ESCO's own alt/hidden labels
count because they are ESCO's own synonyms, and conflicts resolve to the
first row (documented). Only `essential` relations are shown (never
`optional` — the label must not overstate). The occupation brief gains an
`esco` field: `None` on no-match (every P10/P11 consumer unchanged), else
a block carrying the preferred label, ISCO group, essential-skill labels,
and attribution (`ESCO v1.2.1 · CC BY 4.0 · exact-name match only`) that
the UI renders with the attribution caption; three ar/en UI strings were
added. ESCO never writes to the database (asserted: evidence/proficiency
counts unchanged across matched and unmatched briefs). CLI:
`python -m src.esco --report` prints provenance + honest coverage (our
titles: 14/30 literal matches; sub-skills: 0/9 — reported as-is). Data
stays gitignored under `data/`. Tests: `tests/test_esco.py` (23) —
unavailable/half-downloaded never crash, literal-only matching on
fixtures and on the real dataset, `optional` excluded, zip hash vs
recorded provenance, brief integration (block/None + no writes), CLI,
UI strings. Verified interactively (AppTest, temp DB): match → block +
expander + O*NET table intact; no match → no block; English labels —
production untouched. AppTest gotcha documented in the smoke: widget
proxies go stale across reruns (re-acquire after each run). Full suite:
415.

---

## 3. Proficiency Scale (calibrated in P14 — thresholds validated; data-fitting pipeline ready in P16, activation blocked on real sessions)

| Label | Descriptor (what the student can do) | Draft evidence rule* |
|---|---|---|
| **Beginner** | Performs single-step tasks with guidance; understands core vocabulary | Correct on difficulty-1 items, limited coverage |
| **Developing** | Completes routine tasks independently in familiar contexts | Solid difficulty-1..2 across most sub-skills |
| **Intermediate** | Combines concepts to solve standard problems; debugs own code | Difficulty-2..3 with acceptable consistency |
| **Advanced** | Handles novel/edge cases, designs solutions, justifies trade-offs | Difficulty-3..4 + practical/coding evidence |
| **Insufficient evidence** | — | Shown whenever coverage/confidence is below the rule's floor |

\* Exact numeric cut-offs are **experimental assumptions** — to be set only after item analysis and expert review (P13). Until then the engine reports raw results + confidence and avoids hard labels where evidence is thin.

---

## 4. Assessment Method Catalog

| Code | Method | Deterministic? | Notes |
|---|---|---|---|
| `mcq` | Multiple choice, exactly one correct answer | ✅ answer-key | Distractors must be plausible; no ambiguous wording |
| `code_output` | Predict output of a code snippet | ✅ exact match | Whitespace-normalized comparison |
| `debug` | Find/fix the bug in given code | ✅ (fixed) or rubric | Stored with an explicit fix + tests |
| `coding` | Write code against hidden test cases | ✅ via sandbox | P5: isolated execution, no network, time/memory limits |
| `practical` | Structured task with checklist rubric | ✅ checklist + rubric | P17: hidden tests + `required`/`forbidden` acceptance regexes (transparent proxy, no environment/IO simulation claimed) |
| `scenario` | Problem-solving / reasoning about trade-offs | ✅ keyword rubric | P17: deterministic keyword/weight rubric (`min_score` threshold); AI scoring is NOT used for the decision |

---

## 5. Pilot Cluster — Python (`SK-PYTHON`)

- **Category:** Programming · **Dataset skill link:** `python` (top skill: 5,246 postings)
- **Related occupations:** via `occupation_mapping.csv` — 15-1252.00 Software Developers, 15-2051.00 Data Scientists, 15-1243.00 Database Architects, … (11 of the 30 mapped roles list Python prominently in `software_skills.csv`)

| Sub-skill ID | Sub-skill | Difficulty | Learning objectives (student can…) | Primary methods | Evaluation | Success standard (draft) |
|---|---|---|---|---|---|---|
| `PY-01` | Variables & assignment | 1 | Declare variables; predict scope/shadowing effects; trace reassignment | `mcq`, `code_output` | Answer key | ≥70% correct across approved difficulty-1 items |
| `PY-02` | Data types & coercion | 1 | Identify types; predict implicit conversions; choose correct type for data | `mcq`, `code_output` | Answer key | ≥70% correct; no systematic str/int confusion |
| `PY-03` | Conditions | 1 | Trace `if/elif/else`; evaluate truthiness; avoid common comparison bugs | `code_output`, `debug` | Exact output / fixed diff | ≥70% incl. edge cases (empty, 0, None) |
| `PY-04` | Loops | 2 | Trace `for/while`; predict iteration counts; use `range` correctly; spot infinite loops | `code_output`, `debug` | Exact output / fixed diff | ≥70% on difficulty ≤2 with nested loops included |
| `PY-05` | Functions | 2 | Write functions with params/returns; trace call stack; explain default/mutable args | `mcq`, `coding`, `debug` | Tests + rubric | All hidden tests pass for basic signatures; explain pass-by-reference |
| `PY-06` | OOP | 3 | Design classes; distinguish state vs behavior; apply inheritance/composition appropriately | `mcq`, `coding`, `scenario` | Tests + rubric | Hidden tests pass; correct use of `self`; justified design choice in scenario |
| `PY-07` | Exception handling | 3 | Use `try/except/else/finally`; choose specific exceptions; avoid swallowing errors | `debug`, `coding`, `mcq` | Tests + rubric | Catches the right exception type in ≥70% items; no bare `except` in coding |
| `PY-08` | Data structures | 3 | Select list/dict/set/tuple; trace operations & complexity; use comprehensions | `code_output`, `coding` | Exact output / tests | ≥70% incl. one complexity-reasoning item per set |
| `PY-09` | Problem solving | 4 | Decompose a novel problem; produce a correct, readable solution; justify complexity | `coding`, `scenario` | Hidden tests + expert rubric | All functional tests + rubric score ≥ threshold set at calibration |

**Item-writing rules (bind P3/P8):**
- MCQ: one correct answer, 3–4 distractors targeting real misconceptions (e.g., mutable default argument), no "all of the above".
- Coding: statement + input/output spec + constraints + hidden tests incl. edge cases (empty input, large n) + scoring criteria.
- Every item stores: `skill_id`, `sub_skill_id`, `difficulty`, `learning_objective`, `source`, `validation_status`, `version`.
- AI-generated items start at `validation_status=draft` and require human review before `approved`.

---

## 6. Open Questions for Review (blocking P3)

1. **Cluster order:** Python first (pilot), then SQL / JavaScript / Machine Learning — agree?
2. **Success standard:** is 70% a reasonable *draft* floor, or do you prefer 60/75? (Marked experimental either way.)
3. **`problem solving` as a sub-skill** of Python vs a separate cross-cutting skill — current draft keeps it inside Python (PY-09).
4. **Language of items:** English questions with Arabic UI labels (recommended for technical terms), or fully bilingual items?
5. **Physical-security classes** (`Security Officer/Supervisor/Shift Supervisor`) — keep or exclude from the assessment scope? (See `SOURCES.md` §4.1.)
