"""Phase 8-9: Streamlit interface for Smart Career Advisor."""
import importlib
import logging
import os
import sys
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

# ---- Dev convenience: pick up edits of src/*.py and config.py without restarting ----
_ROOT = Path(__file__).resolve().parent
_WATCHED = sorted(_ROOT.glob("src/*.py")) + [_ROOT / "config.py"]
_RELOAD_ORDER = ["config", "src.utils", "src.translations", "src.security",
                 "src.data_processing", "src.database", "src.analysis",
                 "src.recommender", "src.services"]


def _code_version():
    return max(p.stat().st_mtime for p in _WATCHED if p.exists())


@st.cache_resource(show_spinner=False)
def _reload_backend(version):
    """Runs once per code change (the version is the cache key) and BEFORE the
    imports below, so the app and the backend always use the same new classes."""
    for name in _RELOAD_ORDER:
        if name in sys.modules:
            importlib.reload(sys.modules[name])
    return version


_reload_backend(_code_version())

from src import analysis
from src.services import CareerService, ServiceError
from src.security import verify_password
from src.translations import MAJORS, interest_label, t

st.set_page_config(page_title="Smart Career Advisor", page_icon="🎯", layout="wide",
                   initial_sidebar_state="collapsed")

# Shared responsive styling. Keep this in a static asset so the desktop and
# narrow-screen layouts use the same design tokens in both languages.
_STYLE_FILE = _ROOT / "assets" / "style.css"
if _STYLE_FILE.exists():
    _style_tag = "<style>" + _STYLE_FILE.read_text(encoding="utf-8") + "</style>"
    if hasattr(st, "html"):
        st.html(_style_tag)
    else:
        st.markdown(_style_tag, unsafe_allow_html=True)

try:
    APP_THEME = st.context.theme.type
except Exception:
    APP_THEME = "light"
if APP_THEME == "dark":
    _dark_tokens = """
    <style>
    .stApp {
      color-scheme: dark;
      --app-bg: #171a20;
      --surface: #1e232b;
      --surface-subtle: #282e38;
      --text: #edf0f5;
      --muted: #a9b1bf;
      --border: #3a424f;
      --shell-border: #303742;
      --shell-shadow: 0 18px 55px rgba(0, 0, 0, .34);
      --card-peach: #43352e;
      --card-mint: #263e38;
      --card-lavender: #373149;
      --card-sky: #263b46;
      --card-metric: rgba(255, 255, 255, .07);
      --pill-bg: rgba(18, 20, 24, .42);
      --pill-text: #f4f6f9;
      --button-bg: #e7ebf1;
      --button-text: #171a20;
      --button-hover-bg: #80d4f6;
      --button-hover-text: #111;
      --step-surface: #282e37;
      background-color: var(--app-bg) !important;
      background-image:
        radial-gradient(ellipse at 16% 8%, transparent 0 155px, rgba(255,255,255,.06) 156px 157px, transparent 158px),
        radial-gradient(ellipse at 57% 0%, transparent 0 205px, rgba(255,255,255,.045) 206px 207px, transparent 208px),
        linear-gradient(135deg, #15181e, #20252d 55%, #171a20) !important;
    }
    </style>
    """
    if hasattr(st, "html"):
        st.html(_dark_tokens)
    else:
        st.markdown(_dark_tokens, unsafe_allow_html=True)

PAGES = ["home", "journey", "results", "roadmap", "admin"]


@st.cache_resource
def get_service(version):
    return CareerService()          # rebuilt whenever the code version changes


svc = get_service(_code_version())


def go_to(page_key):
    """Navigate to an area and its current step."""
    if page_key in {"register", "skills", "interests"}:
        st.session_state["page"] = "journey"
        st.session_state["journey_step"] = page_key
    elif page_key in {"paths", "plan", "dashboard"}:
        st.session_state["page"] = "roadmap"
        st.session_state["roadmap_section"] = page_key
    else:
        st.session_state["page"] = page_key


def admin_hash():
    """Read only a pre-hashed admin credential; never accept a plaintext secret."""
    value = os.environ.get("ADMIN_PASSWORD_HASH", "").strip()
    try:
        value = value or str(st.secrets.get("admin_password_hash", "")).strip()
    except Exception:
        pass
    return value if value.startswith("pbkdf2$") else ""


def clear_student_widgets():
    for key in list(st.session_state):
        if key.startswith(("skills_", "lvl_", "interest_", "journey_", "learned_", "plan_",
                           "save_", "run_", "download_", "path_", "self_delete_")):
            del st.session_state[key]


def save_journey_step_on_change():
    """Persist the step being left so moving through the wizard never loses input."""
    previous = st.session_state.get("journey_last_step")
    sid = st.session_state.get("student_id")
    if not sid or previous not in {"skills", "interests"}:
        return
    try:
        if previous == "skills":
            saved = svc.db.get_student_skills(sid)
            selected = []
            for key, values in st.session_state.items():
                if key.startswith(f"skills_{sid}_") and isinstance(values, list):
                    selected.extend(values)
            selected = list(dict.fromkeys(selected))
            levels = {skill: st.session_state.get(f"lvl_{sid}_{skill}", saved.get(skill, 3))
                      for skill in selected}
            if levels:
                svc.save_skills(sid, levels)
        else:
            selected = st.session_state.get(f"interest_{sid}", [])
            if selected:
                svc.save_interests(sid, selected)
    except ServiceError as e:
        st.error(tr(str(e)))


# ------------------------------------------------------------ sidebar / state
st.session_state.setdefault("student_id", None)
st.session_state.setdefault("is_admin", False)
st.session_state.setdefault("journey_step", "register")
st.session_state.setdefault("roadmap_section", "plan")
if st.session_state.get("pending_journey_step"):
    st.session_state.journey_step = st.session_state.pop("pending_journey_step")
if st.session_state.get("pending_page"):
    st.session_state.page = st.session_state.pop("pending_page")

with st.container(key="topbar"):
    brand_col, nav_col, utility_col = st.columns([1.6, 6.4, 2.2], vertical_alignment="center")
    with utility_col:
        lang_label = st.selectbox("Language / اللغة", ["العربية", "English"], key="lang_choice",
                                  label_visibility="collapsed")
    lang = "ar" if lang_label == "العربية" else "en"
    with brand_col:
        st.markdown(f"<div class='brand-mark'>🎯 <strong>{t(lang, 'app_title')}</strong></div>",
                    unsafe_allow_html=True)
    with nav_col:
        page_area = st.segmented_control(t(lang, "nav"), PAGES, default="home",
                                         format_func=lambda p: t(lang, "p_" + p), key="page",
                                         width="stretch", label_visibility="collapsed")
    page = page_area
    if page_area == "journey":
        st.progress({"register": 0.25, "skills": 0.5, "interests": 0.75}.get(
            st.session_state.get("journey_step", "register"), 0.25), text=t(lang, "journey_progress"))
        st.segmented_control(t(lang, "journey_steps"), ["register", "skills", "interests"],
                             default="register",
                             format_func=lambda k: t(lang, {"register": "step_profile", "skills": "step_skills",
                                                       "interests": "step_interests"}[k]), key="journey_step",
                             on_change=save_journey_step_on_change, width="stretch")
        page = st.session_state.journey_step
        st.session_state.journey_last_step = page
    elif page_area == "roadmap":
        st.segmented_control(t(lang, "roadmap_tools"), ["plan", "paths", "dashboard"], default="plan",
                             format_func=lambda k: t(lang, {"plan": "p_plan", "paths": "p_paths",
                                                       "dashboard": "p_dashboard"}[k]), key="roadmap_section",
                             width="stretch")
        page = st.session_state.roadmap_section
    user_col, logout_col = st.columns([5, 1])
    if st.session_state.student_id:
        stu = svc.db.get_student(st.session_state.student_id)
        if stu:
            user_col.caption(f"{t(lang, 'current_student')}: **{stu['name']}**")
            if logout_col.button(t(lang, "logout"), key="student_logout"):
                st.session_state.student_id = None
                clear_student_widgets()
                st.rerun()

RTL_CSS = ("<style>"
           ".stApp {direction: rtl; text-align: right;}"
           ".js-plotly-plot, .stProgress, [data-testid='stSlider'] {direction: ltr;}"
           "[data-testid='stSlider'] [data-testid='stWidgetLabel'] {width: 100%; direction: rtl; text-align: right;}"
           "</style>")
if lang == "ar":
    if hasattr(st, "html"):                       # Streamlit >= 1.33
        st.html(RTL_CSS)
    else:
        st.markdown(RTL_CSS, unsafe_allow_html=True)


def tr(key):
    return t(lang, key)


def show_error(e):
    """ServiceError carries either a translation key or a plain message."""
    msg = str(e)
    keys = ("name_required", "name_invalid", "email_invalid", "email_domain",
            "no_skills", "no_interests", "need_skills", "password_short",
            "email_exists", "login_failed", "account_no_password", "unknown_skill",
            "password_mismatch")
    st.error(tr(msg) if msg in keys else msg)


def current_student():
    sid = st.session_state.student_id
    if not sid or not svc.db.get_student(sid):
        st.warning(tr("need_student"))
        return None
    return sid


def demo_banner():
    if svc.model_ready and svc.bundle.get("data_source") == "demo":
        st.warning(tr("demo_warning"))


def score_chart(recs):
    df = pd.DataFrame({
        "job": [r["job_title"] for r in recs],
        tr("score"): [r["score"] for r in recs],
        tr("coverage"): [r["coverage"] for r in recs],
    }).melt(id_vars="job", var_name="metric", value_name="percent")
    fig = px.bar(df, x="job", y="percent", color="metric", barmode="group", range_y=[0, 100])
    fig.update_layout(xaxis_title=None, yaxis_title="%", legend_title=None)
    return fig


def _skill_group(skill):
    name = skill.lower()
    groups = {
        "programming": ("python", "java", "javascript", "typescript", "c++", "c#", "go", "ruby", "php"),
        "data": ("data", "sql", "statistics", "machine learning", "analytics", "excel", "tableau", "power bi"),
        "cloud": ("aws", "azure", "gcp", "cloud", "docker", "kubernetes", "devops", "linux"),
        "web": ("html", "css", "react", "vue", "angular", "node.js", "frontend", "backend"),
        "security": ("security", "siem", "penetration", "cybersecurity", "owasp"),
        "design": ("design", "ux", "ui", "figma", "user experience"),
        "testing": ("testing", "selenium", "quality assurance", "qa", "test automation"),
        "soft_skills": ("communication", "teamwork", "leadership", "problem solving", "project management"),
    }
    for key, terms in groups.items():
        if any(term in name for term in terms):
            return key
    return "other"


def _resource_links(skill):
    name = skill.lower()
    if any(x in name for x in ("python", "sql", "data", "machine learning", "statistics")):
        return [("Kaggle Learn", "https://www.kaggle.com/learn"),
                ("freeCodeCamp", "https://www.freecodecamp.org/learn/")]
    if any(x in name for x in ("html", "css", "javascript", "react", "web", "node")):
        return [("MDN Web Docs", "https://developer.mozilla.org/"),
                ("freeCodeCamp", "https://www.freecodecamp.org/learn/")]
    if any(x in name for x in ("aws", "cloud", "docker", "kubernetes", "devops")):
        return [("Microsoft Learn", "https://learn.microsoft.com/training/"),
                ("freeCodeCamp", "https://www.freecodecamp.org/learn/")]
    if any(x in name for x in ("security", "siem", "penetration", "owasp")):
        return [("OWASP", "https://owasp.org/www-project-top-ten/"),
                ("Cisco Skills for All", "https://skillsforall.com/")]
    return [("freeCodeCamp", "https://www.freecodecamp.org/learn/"),
            ("Microsoft Learn", "https://learn.microsoft.com/training/")]


# --------------------------------------------------------------- not ready
if not svc.model_ready:
    st.title("🎯 " + tr("app_title"))
    st.error(tr("not_ready_title"))
    st.write(tr("not_ready_body"))
    st.code("python run_pipeline.py\npython -m streamlit run app.py", language="bash")
    if page != "admin":
        st.stop()

# ---------------------------------------------------------------------- home
if page == "home":
    with st.container(key="home_hero"):
        st.title("🎯 " + tr("app_title"))
        st.write(tr("tagline"))
        demo_banner()

        # Call-to-action: goes to skills if the student is signed in, otherwise to sign-up
        signed_in = bool(st.session_state.student_id and svc.db.get_student(st.session_state.student_id))
        st.button(tr("cta_continue") if signed_in else tr("cta_start"), type="primary",
                  on_click=go_to, args=("skills" if signed_in else "register",), key="cta_button")
        st.caption(tr("cta_hint"))

    with st.container(key="home_steps_grid"):
        st.subheader(tr("home_steps"))
        cols = st.columns(5)
        for c, k in zip(cols, ["step1", "step2", "step3", "step4", "step5"]):
            with c.container(border=True):
                st.write(tr(k))

    # System overview: every number comes from the database / trained model / data report
    ov = svc.overview()
    st.subheader(tr("home_stats"))
    r1 = st.columns(4)
    r1[0].metric(tr("stat_jobs"), f"{ov['jobs']:,}")
    r1[1].metric(tr("stat_skills"), f"{ov['skills']:,}")
    r1[2].metric(tr("stat_postings"), "-" if ov["postings"] is None else f"{ov['postings']:,}")
    r1[3].metric(tr("stat_students"), f"{ov['students']:,}")
    r2 = st.columns(3)
    r2[0].metric(tr("stat_model"), ov["best_model"])
    acc_value = f"{ov['best_accuracy'] * 100:.1f}%"
    f1_value = f"{ov['best_f1'] * 100:.1f}%"
    if ov["evaluation_available"]:
        acc_value += f" ± {ov['best_accuracy_std'] * 100:.1f}%"
        f1_value += f" ± {ov['best_f1_std'] * 100:.1f}%"
    r2[1].metric(tr("best_accuracy"), acc_value)
    r2[2].metric(tr("best_f1"), f1_value)
    st.caption(f"{tr('eval_note')} {ov['evaluation_method']}" if ov["evaluation_available"] else tr("eval_missing"))

    with st.expander(tr("model_comparison"), expanded=True):
        mdf = pd.DataFrame(ov["metrics"])
        chart_df = mdf.melt(id_vars="model", value_vars=["accuracy", "f1_macro"],
                            var_name="metric", value_name="value")
        chart_df["value"] = chart_df["value"] * 100
        chart_df["metric"] = chart_df["metric"].map({"accuracy": tr("best_accuracy"), "f1_macro": tr("best_f1")})
        fig = px.bar(chart_df, x="model", y="value", color="metric", barmode="group", range_y=[0, 100])
        fig.update_layout(xaxis_title=None, yaxis_title="%", legend_title=None)
        st.plotly_chart(fig, use_container_width=True)
        st.caption(f"{tr('selected_by')}  |  {tr('trained_at')}: {ov['trained_at']}  |  "
                   f"{tr('data_source')}: {ov['data_source']}")

elif page == "register":
    st.header(tr("p_register"))
    majors = [ar if lang == "ar" else en for en, ar in MAJORS]
    tab_new, tab_login = st.tabs([tr("tab_register"), tr("tab_login")])

    with tab_new:
        with st.form("register_form"):
            name = st.text_input(tr("name"))
            email = st.text_input(tr("email"))
            pw = st.text_input(tr("password"), type="password")
            pw2 = st.text_input(tr("password_confirm"), type="password")
            major = st.selectbox(tr("major"), majors)
            custom_major = st.text_input(tr("major_custom"), max_chars=60)
            submitted = st.form_submit_button(tr("create_account"))
        st.caption(tr("privacy_note"))
        if submitted:
            major_en = custom_major.strip() or MAJORS[majors.index(major)][0]
            try:
                # the service checks: name, email, password match + length, duplicate email
                student = svc.register_student(name, email, pw, major_en, lang,
                                               password_confirm=pw2)
                st.session_state.student_id = student["id"]
                st.session_state.pending_journey_step = "skills"
                st.success(f"{tr('account_created')} {student['name']} ✅")
                st.rerun()
            except ServiceError as e:
                show_error(e)
            except Exception:  # noqa: BLE001
                logging.getLogger(__name__).exception("Account creation failed")
                st.error(tr("unexpected_error"))

    with tab_login:
        with st.form("login_form"):
            l_email = st.text_input(tr("email"), key="login_email")
            l_pw = st.text_input(tr("password"), type="password", key="login_pw")
            l_submit = st.form_submit_button(tr("login"))
        if l_submit:
            try:
                student = svc.login(l_email, l_pw)
                st.session_state.student_id = student["id"]
                st.session_state.pending_journey_step = "skills"
                st.success(f"{tr('signed_in')} {student['name']} ✅")
                st.rerun()
            except ServiceError as e:
                show_error(e)
            except Exception:  # noqa: BLE001
                logging.getLogger(__name__).exception("Account sign-in failed")
                st.error(tr("unexpected_error"))

# -------------------------------------------------------------------- skills
elif page == "skills":
    st.header(tr("p_skills"))
    sid = current_student()
    if sid:
        saved = svc.db.get_student_skills(sid)
        student = svc.db.get_student(sid)
        major_terms = {part.lower() for part in (student.get("major") or "").replace("/", " ").split()
                       if len(part) > 2 and part.lower() not in {"science", "engineering", "studies"}}
        matching_jobs = [job for job in svc.bundle["profiles"]
                         if any(term in job.lower() for term in major_terms)]
        demand = {}
        for job in matching_jobs:
            for skill, share in svc.bundle["profiles"][job].items():
                demand[skill] = demand.get(skill, 0) + share * svc.bundle["job_counts"].get(job, 0)
        if not demand:
            demand = svc.bundle.get("skill_counts", {})
        ordered = sorted(svc.bundle["all_skills"], key=lambda k: (-demand.get(k, 0), k))
        popular = ordered[:12]
        query = st.text_input(tr("search_skills"), key=f"skills_search_{sid}").strip().lower()
        popular_state_key = f"skills_{sid}_popular"
        popular_selected = st.session_state.get(popular_state_key, [s for s in popular if s in saved])
        popular_visible = [s for s in popular if query in s.lower() or s in popular_selected]
        popular_chosen = st.multiselect(
            tr("popular_skills"), popular_visible, key=f"skills_{sid}_popular",
            default=[s for s in popular_visible if s in saved])
        grouped = {}
        for skill in ordered:
            selected_in_group = st.session_state.get(f"skills_{sid}_{_skill_group(skill)}", [])
            if skill not in popular and (query in skill.lower() or skill in selected_in_group):
                grouped.setdefault(_skill_group(skill), []).append(skill)
        group_keys = ["programming", "data", "cloud", "web", "security", "design", "testing", "soft_skills", "other"]
        selections = [popular_chosen]
        for group in group_keys:
            skills_in_group = grouped.get(group, [])
            if not skills_in_group:
                continue
            with st.expander(tr("skill_group_" + group), expanded=bool(query)):
                selections.append(st.multiselect(
                    tr("choose_skills"), skills_in_group, key=f"skills_{sid}_{group}",
                    default=[s for s in skills_in_group if s in saved]))
        all_chosen = list(dict.fromkeys(skill for selection in selections for skill in selection))
        levels = {}
        if all_chosen:
            st.caption(tr("rate_levels"))
            st.caption(tr("level_dots_help"))
            for skill in all_chosen:
                levels[skill] = st.radio(skill, [1, 2, 3, 4, 5], index=int(saved.get(skill, 3)) - 1,
                                         format_func=lambda value: f"● {value}", horizontal=True,
                                         key=f"lvl_{sid}_{skill}", help=tr("level_dots_help"))
        if st.button(tr("save"), key=f"save_skills_{sid}"):
            try:
                svc.save_skills(sid, levels)
                st.success(tr("skills_saved"))
                st.session_state.pending_journey_step = "interests"
                st.rerun()
            except ServiceError as e:
                show_error(e)
            except Exception:  # noqa: BLE001
                logging.getLogger(__name__).exception("Skill assessment failed")
                st.error(tr("unexpected_error"))

# ----------------------------------------------------------------- interests
elif page == "interests":
    st.header(tr("p_interests"))
    sid = current_student()
    if sid:
        saved = svc.db.get_student_interests(sid)
        # Hide categories that are not represented by the current dataset.
        keys = svc.recommender.supported_interests()
        chosen = st.multiselect(tr("choose_interests"), keys, default=[k for k in saved if k in keys],
                                format_func=lambda k: interest_label(k, lang), key=f"interest_{sid}")
        if st.button(tr("save"), key=f"save_interests_{sid}"):
            try:
                svc.save_interests(sid, chosen)
                st.success(tr("interests_saved"))
                with st.spinner("..."):
                    svc.run_assessment(sid)
                st.session_state.pending_page = "results"
                st.rerun()
            except ServiceError as e:
                show_error(e)

# ------------------------------------------------------------------- results
elif page == "results":
    st.header(tr("p_results"))
    demo_banner()
    sid = current_student()
    if sid:
        if st.button(tr("run"), type="primary", key=f"run_assessment_{sid}"):
            try:
                with st.spinner("..."):
                    svc.run_assessment(sid)
            except ServiceError as e:
                show_error(e)
            except Exception:  # noqa: BLE001
                logging.getLogger(__name__).exception("Recommendation generation failed")
                st.error(tr("unexpected_error"))
        latest = svc.latest_results(sid)
        if not latest:
            st.info(f"✨ {tr('no_results')}")
        else:
            recs = latest["recommendations"]
            title_col, score_col = st.columns([4, 1], vertical_alignment="center")
            title_col.subheader(tr("top3"))
            title_col.caption(tr("formula"))
            if recs:
                score_fig = go.Figure(go.Indicator(
                    mode="gauge+number", value=recs[0]["score"], number={"suffix": "%", "font": {"size": 24}},
                    title={"text": tr("best_match"), "font": {"size": 12}},
                    gauge={"axis": {"range": [0, 100], "visible": False}, "bar": {"color": "#80D4F6"},
                           "bgcolor": "#343b46" if APP_THEME == "dark" else "#e5e7eb", "borderwidth": 0,
                           "steps": [{"range": [0, 100], "color": "#2b313a" if APP_THEME == "dark" else "#f1f5f9"}]}
                ))
                score_fig.update_layout(height=116, width=150, margin={"t": 14, "b": 0, "l": 4, "r": 4},
                                        paper_bgcolor="rgba(0,0,0,0)",
                                        font_color="#edf0f5" if APP_THEME == "dark" else "#191919")
                score_col.plotly_chart(score_fig, use_container_width=False, config={"displayModeBar": False})
            if recs and max(r["coverage"] for r in recs) < 15:
                st.warning(tr("low_match"))
            if recs and recs[0].get("unknown_skills"):
                st.caption(f"{tr('unknown_skills')}: {', '.join(recs[0]['unknown_skills'])}")
            with st.container(key="career_filterbar"):
                search_col, sort_col, coverage_col = st.columns([2, 1.2, 1.4], vertical_alignment="center")
                search_text = search_col.text_input(tr("search_careers"), key=f"career_search_{sid}").strip().lower()
                sort_mode = sort_col.selectbox(tr("sort_by"), ["score", "coverage", "interest"],
                                               format_func=lambda key: tr("sort_" + key),
                                               key=f"career_sort_{sid}")
                min_coverage = coverage_col.slider(tr("min_coverage"), 0, 100, 0, 5,
                                                   key=f"career_min_coverage_{sid}")
            filtered = [r for r in recs if search_text in r["job_title"].lower()
                        and r["coverage"] >= min_coverage]
            sort_key = {"score": "score", "coverage": "coverage", "interest": "interest_fit"}[sort_mode]
            filtered.sort(key=lambda r: (-(r.get(sort_key) or 0), r["job_title"]))
            filters_col, jobs_col = st.columns([1.05, 3.95], gap="large")
            with filters_col:
                with st.container(key="career_promo"):
                    st.markdown(f"### {tr('career_tip_title')}")
                    st.caption(tr("career_tip_body"))
                    st.button(tr("view_plan"), on_click=go_to, args=("plan",), key=f"career_plan_{sid}")
                st.subheader(tr("profile_filters"))
                student = svc.db.get_student(sid)
                st.caption(f"**{tr('major')}:** {student.get('major') or '-'}")
                student_skills = svc.db.get_student_skills(sid)
                st.caption(f"**{tr('skills_count')}:** {len(student_skills)}")
                st.caption(f"**{tr('showing_results')}:** {len(filtered)} / {len(recs)}")
            with jobs_col:
                st.subheader(f"{tr('recommended_jobs')}  ·  {len(filtered)}")
                if not filtered:
                    st.info(tr("no_filtered_jobs"))
                else:
                    card_cols = st.columns(min(3, len(filtered)), gap="medium")
                    for i, r in enumerate(filtered):
                        with card_cols[i % len(card_cols)]:
                            with st.container(border=True, key=f"career_card_{i % 4}"):
                                st.caption(f"{tr('career_recommendation')}  #{i + 1}")
                                st.subheader(r["job_title"])
                                st.markdown(f"<span class='career-score-pill'>{r['score']:.0f}% {tr('score')}</span>",
                                            unsafe_allow_html=True)
                                st.markdown("")
                                matched = sorted(r["matched"], key=lambda item: -item["importance"])[:3]
                                st.caption(f"{tr('top_contributors')}: " +
                                           (", ".join(item["skill"] for item in matched) or "-"))
                                st.metric(tr("coverage"), f"{r['coverage']:.0f}%")
                                with st.expander(tr("why_this_job")):
                                    st.markdown(f"**{tr('model_probability')}:** {r['model_prob']:.1f}%")
                                    st.markdown(f"**{tr('interest_match')}:** " +
                                                ("-" if r["interest_fit"] is None else f"{r['interest_fit']:.0f}%"))
                                    st.markdown(f"**{tr('top_contributors')}:** " + (
                                        ", ".join(f"{item['skill']} ({item['importance'] * 100:.0f}%)"
                                                  for item in matched) or "-"))
                                    st.markdown(f"**{tr('missing')}:** " + (
                                        ", ".join(item["skill"] for item in r["missing"][:3]) or tr("no_missing")))
            if len(filtered) > 1:
                st.plotly_chart(score_chart(filtered), use_container_width=True)
            try:
                from src.report_pdf import build_report
                pdf = build_report(svc.db.get_student(sid), recs, lang)
                st.download_button(tr("download_pdf"), pdf, file_name=f"career-report-{sid}.pdf",
                                   mime="application/pdf", key=f"download_report_{sid}")
            except (ModuleNotFoundError, RuntimeError) as e:
                st.caption(f"{tr('pdf_unavailable')}: {e}")

# --------------------------------------------------------------------- paths
elif page == "paths":
    st.header(tr("p_paths"))
    demo_banner()
    b = svc.bundle
    sid_for_key = st.session_state.student_id or "guest"
    job = st.selectbox(tr("select_job"), sorted(b["profiles"]), key=f"path_job_{sid_for_key}")
    profile = b["profiles"][job]
    st.metric(tr("postings"), b["job_counts"].get(job, 0))
    df = pd.DataFrame({"skill": list(profile), tr("importance"): [v * 100 for v in profile.values()]})
    fig = px.bar(df, x=tr("importance"), y="skill", orientation="h", title=tr("required_skills"))
    fig.update_yaxes(autorange="reversed", dtick=1)
    fig.update_layout(height=max(320, 28 * len(df) + 120))
    st.plotly_chart(fig, use_container_width=True)
    sid = st.session_state.student_id
    if sid and svc.db.get_student(sid):
        mine = svc.db.get_student_skills(sid)
        if mine:
            st.subheader(tr("your_gap"))
            have = [s for s in profile if s in mine]
            lack = [s for s in profile if s not in mine]
            st.markdown(f"**{tr('matched')}:** " + (", ".join(have) or "-"))
            st.markdown(f"**{tr('missing')}:** " + (", ".join(lack) or "-"))

# ---------------------------------------------------------------------- plan
elif page == "plan":
    st.header(tr("p_plan"))
    sid = current_student()
    if sid:
        latest = svc.latest_results(sid)
        if not latest:
            st.info(f"🧭 {tr('no_plan')}")
            st.button(tr("go_to_results"), on_click=go_to, args=("results",), key=f"plan_cta_{sid}")
        else:
            recs = latest["recommendations"]
            job = st.radio(tr("plan_for"), [r["job_title"] for r in recs], horizontal=True,
                           key=f"plan_job_{sid}")
            rec = next(r for r in recs if r["job_title"] == job)
            if rec["weak"]:
                st.markdown(f"**{tr('weak')}:** " + ", ".join(f"{w['skill']} ({w['level']}/5)" for w in rec["weak"]))
            if not rec["plan"]:
                st.success(tr("no_missing"))
            st.caption(tr("phase_hint"))
            progress = svc.db.get_learning_progress(sid)
            plan_skills = [item["skill"] for phase in rec["plan"] for item in phase]
            done_count = sum(skill in progress for skill in plan_skills)
            if plan_skills:
                st.progress(done_count / len(plan_skills), text=f"{tr('learning_progress')}: {done_count}/{len(plan_skills)}")
            for n, phase in enumerate(rec["plan"], 1):
                with st.container(border=True):
                    st.markdown(f"**◉ {tr('phase')} {n}**")
                    for item in phase:
                        skill = item["skill"]
                        st.markdown(f"**{skill}** · {tr('posting_share')}: {item['importance'] * 100:.0f}% · "
                                    f"{tr('estimated_weeks')}: {1 if item['importance'] >= .75 else 2} {tr('weeks')}")
                        links = _resource_links(skill)
                        st.markdown(f"{tr('free_resources')}: " + " · ".join(
                            f"[{label}]({url})" for label, url in links))
                        learned = st.checkbox(tr("i_learned_it"), value=skill in progress,
                                              key=f"learned_{sid}_{skill}")
                        if learned != (skill in progress):
                            svc.db.set_learning_progress(sid, skill, learned)
                            svc.run_assessment(sid)
                            st.rerun()

# ----------------------------------------------------------------- dashboard
elif page == "dashboard":
    st.header(tr("p_dashboard"))
    sid = current_student()
    if sid:
        stu = svc.db.get_student(sid)
        hist = svc.db.list_assessments(sid)
        skills = svc.db.get_student_skills(sid)
        c1, c2, c3 = st.columns(3)
        c1.metric(tr("name"), stu["name"])
        c2.metric(tr("skills_count"), len(skills))
        c3.metric(tr("assessments"), len(hist))
        st.caption(f"{tr('email')}: {stu['email']} | {tr('major')}: {stu['major']}")
        if skills:
            st.subheader(tr("my_skills"))
            df = pd.DataFrame({"skill": list(skills), tr("level"): list(skills.values())})
            st.plotly_chart(px.bar(df, x=tr("level"), y="skill", orientation="h", range_x=[0, 5],
                                   labels={"skill": tr("stat_skills")}),
                            use_container_width=True)
        st.subheader(tr("history"))
        if hist:
            h = pd.DataFrame(hist)
            st.dataframe(h.rename(columns={"created_at": tr("date"), "best_job": tr("best_job"),
                                           "best_score": tr("score")})[[tr("date"), tr("best_job"), tr("score")]],
                         use_container_width=True, hide_index=True)
            st.plotly_chart(px.line(h, x="created_at", y="best_score", markers=True, range_y=[0, 100],
                                    labels={"created_at": tr("date"), "best_score": tr("score")}),
                            use_container_width=True)
        else:
            st.info(f"📈 {tr('no_history')}")
            st.button(tr("go_to_skills"), on_click=go_to, args=("skills",), key=f"history_cta_{sid}")
        st.divider()
        st.caption(tr("privacy_note"))
        if st.button(tr("delete_my_account"), key=f"self_delete_{sid}"):
            st.session_state.self_delete_requested = sid
            st.rerun()
        if st.session_state.get("self_delete_requested") == sid:
            @st.dialog(tr("confirm_delete"))
            def confirm_self_delete():
                typed = st.text_input(tr("confirm_email"), key=f"self_delete_email_{sid}")
                if st.button(tr("delete"), type="primary", key=f"self_delete_confirm_{sid}"):
                    if typed.strip().lower() != stu["email"].lower():
                        st.error(tr("email_mismatch"))
                        return
                    svc.delete_student(sid)
                    st.session_state.student_id = None
                    st.session_state.self_delete_requested = None
                    clear_student_widgets()
                    st.success(tr("account_deleted"))
                    st.rerun()
            confirm_self_delete()

# --------------------------------------------------------------------- admin
elif page == "admin":
    st.header(tr("p_admin"))
    if not st.session_state.is_admin:
        configured_hash = admin_hash()
        if not configured_hash:
            st.warning(tr("admin_unconfigured"))
        else:
            pwd = st.text_input(tr("admin_password"), type="password", key="admin_password_input")
            if st.button(tr("login"), key="admin_login"):
                if verify_password(pwd, configured_hash):
                    st.session_state.is_admin = True
                    st.rerun()
                else:
                    st.error(tr("wrong_password"))
    else:
        if st.button(tr("logout")):
            st.session_state.is_admin = False
            st.rerun()
        s = svc.admin_stats()
        c1, c2, c3 = st.columns(3)
        c1.metric(tr("students"), s["students"])
        c2.metric(tr("total_assessments"), s["assessments"])
        c3.metric(tr("stat_jobs"), s["jobs"])
        if s["popular_jobs"]:
            st.subheader(tr("popular_jobs"))
            st.plotly_chart(px.bar(pd.DataFrame(s["popular_jobs"]), x="job", y="times"),
                            use_container_width=True)
        if svc.model_ready:
            st.subheader(tr("model_perf"))
            st.caption((f"{tr('data_source')}: {svc.bundle.get('data_source')} · {ov['evaluation_method']}"
                        if ov["evaluation_available"] else tr("eval_missing")))
            mt = pd.DataFrame(svc.bundle.get("eval_metrics", svc.bundle["metrics"]))
            if ov["evaluation_available"]:
                for metric in ("accuracy_std", "precision_macro_std", "recall_macro_std", "f1_macro_std"):
                    if metric not in mt:
                        mt[metric] = 0.0
                show_metric = lambda mean, std: (mean * 100).round(1).astype(str) + " ± " + (std * 100).round(1).astype(str)
                precision_label, recall_label = tr("precision"), tr("recall")
            else:
                show_metric = lambda mean, _std: (mean * 100).round(1)
                precision_label, recall_label = "Precision", "Recall"
            mt = pd.DataFrame({tr("model_name"): mt["model"],
                               tr("best_accuracy"): show_metric(mt["accuracy"], mt.get("accuracy_std")),
                               precision_label: show_metric(mt["precision_macro"], mt.get("precision_macro_std")),
                               recall_label: show_metric(mt["recall_macro"], mt.get("recall_macro_std")),
                               tr("best_f1"): show_metric(mt["f1_macro"], mt.get("f1_macro_std"))})
            st.dataframe(mt, use_container_width=True, hide_index=True)
            try:
                df = analysis.load_clean()
                st.subheader(tr("data_analysis"))
                st.plotly_chart(analysis.job_distribution_fig(df, lang), use_container_width=True)
                st.plotly_chart(analysis.top_skills_fig(df, lang=lang), use_container_width=True)
                st.plotly_chart(analysis.heatmap_fig(df, lang), use_container_width=True)
            except FileNotFoundError:
                pass
        st.subheader(tr("all_students"))
        students = svc.db.list_students()
        if students:
            for student in students:
                left, right = st.columns([4, 1])
                left.write(f"**{student['name']}** · {student['email']} · {student['major']}")
                if right.button(tr("delete"), key=f"delete_student_{student['id']}"):
                    st.session_state.delete_student_id = student["id"]
                    st.rerun()
            delete_id = st.session_state.get("delete_student_id")
            delete_student = svc.db.get_student(delete_id) if delete_id else None
            if delete_student:
                @st.dialog(tr("confirm_delete"))
                def confirm_student_delete():
                    typed_email = st.text_input(tr("confirm_email"), key=f"confirm_delete_email_{delete_id}")
                    if st.button(tr("delete"), type="primary", key=f"confirm_delete_button_{delete_id}"):
                        if typed_email.strip().lower() != delete_student["email"].lower():
                            st.error(tr("email_mismatch"))
                            return
                        svc.delete_student(delete_id)
                        if st.session_state.student_id == delete_id:
                            st.session_state.student_id = None
                            clear_student_widgets()
                        st.session_state.delete_student_id = None
                        st.success(tr("deleted"))
                        st.rerun()
                confirm_student_delete()
        else:
            st.info(tr("no_students"))
