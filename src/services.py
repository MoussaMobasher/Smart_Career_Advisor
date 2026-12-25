"""Phase 7: backend services (validation + glue between DB, model, recommender)."""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import (ALLOW_EDU_EMAILS, ALLOWED_EMAIL_DOMAINS, DB_PATH, REPORT_FILE,  # noqa: E402
                    TOP_N)
from src.data_processing import normalize_skill  # noqa: E402
from src.database import Database  # noqa: E402
from src.career import (CareerIntelligence,  # noqa: E402
                        assessed_skill_levels, merge_skill_sources)
from src.job_integration import (OccupationIntel, build_skill_gap,  # noqa: E402
                                 build_skill_index)
from src.scoring import FIRST_ATTEMPT_SQL, get_profile  # noqa: E402
from src.security import hash_password, verify_password  # noqa: E402
from src.login_guard import LoginGuard  # noqa: E402
from src.recommender import ModelNotReady, Recommender, load_bundle  # noqa: E402
from src import llm_provider  # noqa: E402  # P19: configured LLM or None
from src import esco  # noqa: E402  # P20: read-only ESCO cross-reference

EMAIL_RE = re.compile(r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")
EDU_RE = re.compile(r"(?:\.edu(?:\.[a-z]{2,})?|\.ac\.[a-z]{2,})$")


def validate_name(name):
    """Letters are required (numbers allowed, but not numbers only)."""
    name = (name or "").strip()
    letters = re.findall(r"[^\W\d_]", name)
    if len(name) > 60 or len(letters) < 2:
        raise ServiceError("name_invalid")
    return name


def validate_email(email):
    """Valid format AND a well-known provider (or a university address)."""
    email = (email or "").strip().lower()
    if not EMAIL_RE.fullmatch(email) or ".." in email or email.count("@") != 1:
        raise ServiceError("email_invalid")
    local, domain = email.rsplit("@", 1)
    if local.startswith(".") or local.endswith("."):
        raise ServiceError("email_invalid")
    if domain in ALLOWED_EMAIL_DOMAINS or (ALLOW_EDU_EMAILS and EDU_RE.search(domain)):
        return email
    raise ServiceError("email_domain")


class ServiceError(Exception):
    """Error with a message that is safe to show to the user."""


class CareerService:
    def __init__(self, db_path=DB_PATH, bundle=None, require_model=False):
        self.db = Database(db_path)
        self.career_intel = CareerIntelligence()   # P8: O*NET enrichment
        self.occupation_intel = OccupationIntel()  # P10: tasks/skills/gaps
        self._bundle = bundle
        self._recommender = None
        self._assessment = None        # P11: lazy UI facade members
        self._cv_builder = None
        self._advisor = None           # P12: advisor facade member
        try:
            self._ensure_model()
            self.db.sync_jobs(self.bundle["profiles"], self.bundle["job_counts"])
        except ModelNotReady:
            if require_model:
                raise

    # ------------------------------------------------------------ model
    def _ensure_model(self):
        if self._bundle is None:
            self._bundle = load_bundle()
        if self._recommender is None:
            self._recommender = Recommender(self._bundle)

    @property
    def bundle(self):
        self._ensure_model()
        return self._bundle

    @property
    def recommender(self):
        self._ensure_model()
        return self._recommender

    @property
    def model_ready(self):
        try:
            self._ensure_model()
            return True
        except ModelNotReady:
            return False

    # --------------------------------------------------------- students
    def register_student(self, name, email, password, major="", language="ar",
                         password_confirm=None):
        """Create a NEW account. An email can only be registered once.
        If password_confirm is given it must match the password."""
        name = validate_name(name)
        email = validate_email(email)
        if password_confirm is not None and password != password_confirm:
            raise ServiceError("password_mismatch")
        if len(password or "") < 6 or len(password) > 128:
            raise ServiceError("password_short")
        if self.db.get_student_by_email(email):
            raise ServiceError("email_exists")
        sid = self.db.add_student(name, email, major, language, hash_password(password))
        return self.db.get_student(sid)

    def login(self, email, password):
        """Sign in with email + password. The error is the same for a wrong
        email and a wrong password (so emails cannot be probed)."""
        email = (email or "").strip().lower()
        guard, key = LoginGuard(self.db), "student:" + email[:254]
        if not guard.acquire(key):
            raise ServiceError("login_locked")
        stored = self.db.get_password_hash(email)
        if stored is None and self.db.get_student_by_email(email):
            raise ServiceError("account_no_password")      # old account from before passwords
        if not stored or not verify_password(password or "", stored):
            raise ServiceError("login_failed")
        guard.reset(key)
        return self.db.get_student_by_email(email)

    def admin_login(self, password, password_hash):
        """True/False for the password check; ServiceError while locked."""
        guard = LoginGuard(self.db)
        if not guard.acquire("admin"):
            raise ServiceError("login_locked")
        ok = verify_password(password or "", password_hash)
        if ok:
            guard.reset("admin")
        return ok

    def get_student(self, student_id):
        s = self.db.get_student(student_id)
        if not s:
            raise ServiceError("Student not found.")
        return s

    def delete_student(self, student_id):
        return self.db.delete_student(student_id)

    # ---------------------------------------------------------- saving
    def save_skills(self, student_id, skills):
        """skills: {name: level}. Names are normalised; invalid ones dropped."""
        self.get_student(student_id)
        clean = {}
        for name, level in (skills or {}).items():
            n = normalize_skill(name)
            if n:
                clean[n] = max(1, min(5, int(level)))
        if not clean:
            raise ServiceError("no_skills")
        if self.model_ready:                       # only skills from the dataset are allowed
            known = set(self.bundle["all_skills"])
            if any(n not in known for n in clean):
                raise ServiceError("unknown_skill")
        self.db.set_student_skills(student_id, clean)
        return clean

    def save_interests(self, student_id, interests):
        self.get_student(student_id)
        interests = [i for i in (interests or []) if i]
        if not interests:
            raise ServiceError("no_interests")
        self.db.set_student_interests(student_id, interests)
        return interests

    # ------------------------------------------------------ assessment
    def assessed_skills(self, student_id):
        """P8: assessment-derived skill levels for the recommender.
        {} when the student has no proficiency profile yet (or it is still
        'insufficient_evidence') — a missing level is never guessed."""
        self.get_student(student_id)
        try:
            with self.db.conn() as c:
                profile = get_profile(c, student_id, "SK-PYTHON")
        except ValueError:
            return {}
        known = set(self.bundle["all_skills"]) if self.model_ready else None
        return assessed_skill_levels(profile, known_skills=known)

    def occupation_brief(self, student_id, job_title, intel=None):
        """P10: everything O*NET knows about an occupation + the student's
        exact-name skill gap against its demanded technologies.

        Raises ServiceError('unknown_occupation') when the title has no P1
        mapping — an unmapped occupation is reported, never invented."""
        self.get_student(student_id)
        occ = self.career_intel.occupation_for(job_title)
        if occ is None:
            raise ServiceError("unknown_occupation")
        intel = intel or self.occupation_intel
        code = occ["onet_soc_code"]
        detail = self.career_intel.onet_record(code) or {}

        assessed = self.assessed_skills(student_id)
        declared = self.db.get_student_skills(student_id)
        index = build_skill_index(assessed, declared)
        gap = build_skill_gap(index, intel.technology_names(code))

        return {
            "occupation": {**occ, "description": detail.get("description")
                           or None},
            "soc_code": code,
            "tasks": intel.tasks(code),
            "essential_skills": intel.essential_skills(code),
            "technology_gap": gap,
            "onet_files_available": intel.available,
            # P20: ESCO v1.2.1 cross-reference — None unless ESCO files are
            # present AND the title matches an ESCO occupation literally
            # (exact-name rule). Absence renders as "no block", never a guess.
            "esco": esco.cross_reference(job_title),
        }

    # ---------------------------------------------------- P11 UI facade
    # Thin, UI-facing wrappers over the assessment / CV layers. They only
    # translate ValueError into ServiceError (the UI's error channel) and
    # never grade, score or decide anything themselves - the deterministic
    # engines stay the single source of truth.

    @property
    def assessment(self):
        if self._assessment is None:
            from src.assessment import AssessmentService   # lazy: heavy import
            self._assessment = AssessmentService(db=self.db)
        return self._assessment

    @property
    def cv_builder(self):
        if self._cv_builder is None:
            from src.cv_builder import CVBuilder
            # P19: pass the configured provider (None when SCA_LLM_* unset ->
            # identical template behaviour to before P19).
            self._cv_builder = CVBuilder(db=self.db, llm=llm_provider.from_env())
        return self._cv_builder

    @property
    def advisor(self):
        if self._advisor is None:
            from src.agent import AdvisorAgent
            self._advisor = AdvisorAgent(db=self.db, llm=llm_provider.from_env())
        return self._advisor

    @staticmethod
    def llm_status():
        """P19: UI-safe provider status (never includes the API key)."""
        return llm_provider.status()

    @staticmethod
    def _wrap(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ValueError as e:
            raise ServiceError(str(e)) from e

    # -------------------------------------------------------- testing (P4)
    def start_test(self, student_id, mode="fixed"):
        self.get_student(student_id)
        return self._wrap(self.assessment.start_session, student_id, mode=mode)

    # The signed-in student id is required: a session id alone grants nothing.
    def next_question(self, student_id, session_id):
        self.get_student(student_id)
        return self._wrap(self.assessment.get_next_question, session_id,
                          student_id=student_id)

    def answer_question(self, student_id, session_id, question_id, answer_text):
        self.get_student(student_id)
        return self._wrap(self.assessment.submit_answer, session_id,
                          question_id, answer_text, student_id=student_id)

    def finish_test(self, student_id, session_id):
        self.get_student(student_id)
        return self._wrap(self.assessment.complete_session, session_id,
                          student_id=student_id)

    def test_report(self, student_id, session_id):
        self.get_student(student_id)
        return self._wrap(self.assessment.get_report, session_id,
                          student_id=student_id)

    def list_tests(self, student_id):
        self.get_student(student_id)
        return self.assessment.list_sessions(student_id)

    # -------------------------------------------- proficiency profile (P6)
    def skill_profile(self, student_id):
        """Read-only P6 view for the UI: measured levels + evidence counters.

        `sub_skills` keeps EVERY sub-skill (including those with no evidence)
        so the UI can show 'not assessed yet' honestly instead of hiding it.
        """
        self.get_student(student_id)
        with self.db.conn() as c:
            profile = get_profile(c, student_id, "SK-PYTHON")
            skill = c.execute(
                "SELECT id FROM framework_skills WHERE skill_key='SK-PYTHON' "
                "ORDER BY id DESC LIMIT 1").fetchone()
            names, counters = {}, {
                "sessions_completed": 0, "questions_answered": 0,
                "questions_correct": 0, "max_difficulty": None}
            if skill:
                names = dict(c.execute(
                    "SELECT sub_skill_key, name FROM sub_skills WHERE skill_id=?",
                    (skill["id"],)))
                row = c.execute(
                    "SELECT (SELECT COUNT(*) FROM test_sessions "
                    "         WHERE student_id=? AND skill_id=? "
                    "           AND status='completed') AS sessions,"
                    "       COUNT(sq.id) AS answered,"
                    "       COALESCE(SUM(sq.is_correct), 0) AS correct,"
                    "       MAX(sq.asked_difficulty) AS max_difficulty "
                    "FROM session_questions sq "
                    "JOIN test_sessions ts ON ts.id = sq.session_id "
                    "WHERE ts.student_id=? AND ts.skill_id=? "
                    "  AND sq.answered_at IS NOT NULL "
                    f"  AND {FIRST_ATTEMPT_SQL}",
                    (student_id, skill["id"],
                     student_id, skill["id"])).fetchone()
                counters = {"sessions_completed": row["sessions"],
                            "questions_answered": row["answered"],
                            "questions_correct": row["correct"],
                            "max_difficulty": row["max_difficulty"]}
        return {"profile": profile, "sub_skill_names": names,
                "evidence": counters}

    # ------------------------------------------------------------ CV (P9)
    def build_cv(self, student_id, target_job=None, language=None):
        self.get_student(student_id)
        return self._wrap(self.cv_builder.build, student_id,
                          target_job=target_job, language=language)

    def list_cvs(self, student_id):
        self.get_student(student_id)
        return self.cv_builder.list_documents(student_id)

    def get_cv(self, student_id, cv_id):
        return self._wrap(self.cv_builder.get_document, student_id, cv_id)

    # ------------------------------------------------------- advisor (P7)
    def coach_summary(self, student_id):
        """Generate + store a coach artifact from the stored evidence."""
        self.get_student(student_id)
        return self._wrap(self.advisor.coach_summary, student_id)

    def study_plan(self, student_id):
        """Generate + store an evidence-backed study plan artifact."""
        self.get_student(student_id)
        return self._wrap(self.advisor.study_plan, student_id)

    def list_artifacts(self, student_id, kind=None, limit=50):
        self.get_student(student_id)
        return self._wrap(self.advisor.list_artifacts, student_id,
                          kind=kind, limit=limit)

    # --------------------------------------------------- review gate (P13)
    def review_bank(self, status="all", key=None):
        """Read-only structured self-check over the question bank (admin UI).

        Runs the SAME deterministic verify_question checks as the CLI tool;
        never writes anything.
        """
        from src.review import collect
        return self._wrap(collect, self.db.path, status=status, key=key)

    def approve_bank(self, status="draft"):
        """Two-step gate: self-check first, flip draft -> approved only if
        every item passes. Raises ServiceError on any issue (nothing is
        written on refusal). The human-confirmation step lives in the UI.
        """
        from src.review import approve_checked
        return self._wrap(approve_checked, self.db.path, status=status)

    # --------------------------------------------- question bank edit (P15)
    def bank_list(self):
        """Lightweight index for pickers (no grader execution)."""
        from src.bank_editor import list_questions
        return self._wrap(list_questions, self.db.path)

    def bank_get(self, key):
        from src.bank_editor import get_question
        return self._wrap(get_question, self.db.path, key=key)

    def bank_sub_skills(self):
        from src.bank_editor import sub_skill_options
        return self._wrap(sub_skill_options, self.db.path)

    def bank_update(self, key, stem_en=None, difficulty=None, payload=None,
                    note=None):
        """Content edit: both validators must pass (else ServiceError and
        nothing written); approved/reviewed items reset to draft."""
        from src.bank_editor import update_question
        return self._wrap(update_question, self.db.path, key=key,
                          stem_en=stem_en, difficulty=difficulty,
                          payload=payload, note=note)

    def bank_create(self, question_key, question_type, difficulty, stem_en,
                    payload):
        from src.bank_editor import create_question
        return self._wrap(create_question, self.db.path,
                          question_key=question_key,
                          question_type=question_type, difficulty=difficulty,
                          stem_en=stem_en, payload=payload)

    def bank_delete(self, key):
        """Refused (ServiceError) while the item was ever served."""
        from src.bank_editor import delete_question
        return self._wrap(delete_question, self.db.path, key=key)

    def run_assessment(self, student_id, top_n=TOP_N):
        student = self.get_student(student_id)
        # P8: evidence-based levels override self-reported ones for assessed
        # skills; students without a profile keep the exact legacy input.
        assessed = self.assessed_skills(student_id)
        skills = merge_skill_sources(assessed, self.db.get_student_skills(student_id))
        if not skills:
            raise ServiceError("need_skills")
        for learned in self.db.get_learning_progress(student_id):
            skills.setdefault(learned, 3)
        interests = self.db.get_student_interests(student_id)
        try:
            recs = self.recommender.recommend(skills, interests, student.get("major") or "", top_n)
        except ModelNotReady as e:
            raise ServiceError(str(e))
        self.career_intel.enrich(recs)      # P8: additive 'onet' key, no score changes
        aid = self.db.save_assessment(student_id, recs, self.bundle.get("data_source", "unknown"))
        return {"assessment_id": aid, "recommendations": recs}

    def latest_results(self, student_id):
        aid = self.db.latest_assessment_id(student_id)
        if aid is None:
            return None
        return {"assessment_id": aid, "recommendations": self.db.get_recommendations(aid)}

    # --------------------------------------------------------- overview
    def overview(self):
        """Live numbers for the Home page. Nothing here is hard-coded:
        - jobs / students / assessments : SQLite database
        - skills, best model, metrics   : the trained model file
        - postings                      : the data-cleaning report"""
        b = self.bundle
        eval_metrics = b.get("eval_metrics")
        metrics = eval_metrics or b["metrics"]
        best = next((m for m in metrics if m["model"] == b["best_model"]), None)
        if best is None:
            best = {"accuracy": 0.0, "f1_macro": 0.0}
        report = {}
        if REPORT_FILE.exists():
            report = json.loads(REPORT_FILE.read_text(encoding="utf-8"))
        db_stats = self.db.stats()
        return {
            "jobs": db_stats["jobs"],
            "students": db_stats["students"],
            "assessments": db_stats["assessments"],
            "skills": len(b["all_skills"]),
            "postings": report.get("final_rows"),
            "best_model": b["best_model"],
            "best_accuracy": best["accuracy"],
            "best_f1": best["f1_macro"],
            "best_accuracy_std": best.get("accuracy_std") if eval_metrics else None,
            "best_f1_std": best.get("f1_macro_std") if eval_metrics else None,
            "evaluation_method": b.get("evaluation_method", ""),
            "evaluation_available": bool(eval_metrics),
            "metrics": metrics,
            "data_source": b.get("data_source"),
            "trained_at": b.get("trained_at"),
        }

    # ----------------------------------------------------------- admin
    def admin_stats(self):
        s = self.db.stats()
        s["model_ready"] = self.model_ready
        return s
