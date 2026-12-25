"""Phase 8-9: Streamlit interface for Smart Career Advisor."""
import importlib
import json
import logging
import os
import sys
from html import escape
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

# ---- Dev convenience: pick up edits of src/*.py and config.py without restarting ----
_ROOT = Path(__file__).resolve().parent
_WATCHED = sorted(_ROOT.glob("src/*.py")) + [_ROOT / "config.py"]
_RELOAD_ORDER = ["config", "src.utils", "src.translations", "src.security",
                 "src.data_processing", "src.migrations", "src.database", "src.analysis",
                 "src.recommender", "src.career", "src.job_integration",
                 "src.login_guard", "src.scoring", "src.llm_provider", "src.esco", "src.cv_builder",
                 "src.services", "src.seed", "src.review", "src.sandbox",
                 "src.assessment", "src.agent"]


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
from src.assessment import GRADABLE_TYPES
from src.llm_provider import status as llm_status   # P19: provider status
from src.recommender import ModelNotReady
from src.translations import MAJORS, interest_label, t

st.set_page_config(page_title="Smart Career Advisor", page_icon="🎯", layout="wide",
                   initial_sidebar_state="collapsed")

# Shared responsive styling. Keep this in a static asset so the desktop and
# narrow-screen layouts use the same design tokens in both languages.
_STYLE_FILE = _ROOT / "assets" / "style.css"
if _STYLE_FILE.exists():
    _style_revision = _STYLE_FILE.stat().st_mtime_ns
    _style_tag = (f"<style data-ui-style='{_style_revision}'>"
                  + _STYLE_FILE.read_text(encoding="utf-8") + "</style>")
    if hasattr(st, "html"):
        st.html(_style_tag)
    else:
        st.markdown(_style_tag, unsafe_allow_html=True)

try:
    APP_THEME = st.context.theme.type
except Exception:
    APP_THEME = "light"

PAGES = ["home", "journey", "assess", "results", "advisor", "roadmap", "admin"]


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
                           "save_", "run_", "download_", "path_", "self_delete_", "assess_")):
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


NAV_ICONS = {
    "home": "home", "journey": "assignment", "results": "auto_awesome",
    "roadmap": "route", "admin": "admin_panel_settings",
    "register": "person_add", "skills": "psychology", "interests": "interests",
    "plan": "route", "paths": "explore", "dashboard": "dashboard",
    "assess": "quiz", "advisor": "assistant",
}


def render_nav_buttons(options, state_key, widget_prefix, label_func, before_change=None):
    """Render high-contrast navigation buttons instead of themed segmented controls."""
    selected = st.session_state.get(state_key, options[0])
    columns = st.columns(len(options), gap="small")
    for column, option in zip(columns, options):
        active = option == selected
        item_state = "active" if active else "idle"
        with column:
            with st.container(key=f"nav_item_{widget_prefix}_{option}_{item_state}"):
                icon = NAV_ICONS.get(option)
                icon_markup = f":material/{icon}:" if icon else None
                if st.button(label_func(option), icon=icon_markup,
                             key=f"{widget_prefix}_button_{option}",
                             type="primary" if active else "secondary", width="stretch"):
                    if before_change:
                        before_change()
                    st.session_state[state_key] = option
                    st.rerun()
    return selected


# ------------------------------------------------------------ sidebar / state
st.session_state.setdefault("student_id", None)
st.session_state.setdefault("is_admin", False)
st.session_state.setdefault("page", "home")
st.session_state.setdefault("journey_step", "register")
st.session_state.setdefault("roadmap_section", "plan")
if st.session_state.get("pending_journey_step"):
    st.session_state.journey_step = st.session_state.pop("pending_journey_step")
if st.session_state.get("pending_page"):
    st.session_state.page = st.session_state.pop("pending_page")

with st.container(key="topbar"):
    brand_col, nav_col, utility_col = st.columns([2.35, 6.15, 1.5], vertical_alignment="center")
    with utility_col:
        lang_label = st.selectbox("Language / اللغة", ["العربية", "English"], key="lang_choice",
                                  label_visibility="collapsed")
    lang = "ar" if lang_label == "العربية" else "en"
    with brand_col:
        st.markdown(
            f"""<div class="brand-mark">
              <span class="brand-symbol" aria-hidden="true">
                <svg viewBox="0 0 40 40" fill="none"><path d="M20 3.5 36.5 13v14L20 36.5 3.5 27V13L20 3.5Z" stroke="currentColor" stroke-width="1.6"/>
                <path d="M20 10.5 29.5 16v8L20 29.5 10.5 24v-8L20 10.5Z" stroke="currentColor" stroke-width="1.6"/>
                <circle cx="20" cy="20" r="3.2" fill="currentColor"/></svg>
              </span>
              <span class="brand-copy"><strong>{escape(t(lang, 'app_title'))}</strong>
                <small>{escape(t(lang, 'brand_descriptor'))}</small></span>
            </div>""",
            unsafe_allow_html=True,
        )
    with nav_col:
        with st.container(key="primary_nav"):
            page_area = render_nav_buttons(
                PAGES, "page", "page_nav", lambda p: t(lang, "p_" + p))
        with st.container(key="mobile_nav"):
            with st.popover(t(lang, "nav_menu"), width="stretch"):
                render_nav_buttons(
                    PAGES, "page", "mobile_page_nav", lambda p: t(lang, "p_" + p))
    page = page_area
    if page_area == "journey":
        st.caption(t(lang, "journey_progress"))
        st.progress({"register": 0.25, "skills": 0.5, "interests": 0.75}.get(
            st.session_state.get("journey_step", "register"), 0.25))
        with st.container(key="journey_nav"):
            render_nav_buttons(
                ["register", "skills", "interests"], "journey_step", "journey_nav",
                lambda k: t(lang, {"register": "step_profile", "skills": "step_skills",
                                   "interests": "step_interests"}[k]),
                before_change=save_journey_step_on_change)
        with st.container(key="mobile_journey_nav"):
            with st.popover(t(lang, "journey_steps"), width="stretch"):
                render_nav_buttons(
                    ["register", "skills", "interests"], "journey_step", "mobile_journey_nav",
                    lambda k: t(lang, {"register": "step_profile", "skills": "step_skills",
                                       "interests": "step_interests"}[k]),
                    before_change=save_journey_step_on_change)
        page = st.session_state.journey_step
        st.session_state.journey_last_step = page
    elif page_area == "roadmap":
        with st.container(key="roadmap_nav"):
            render_nav_buttons(
                ["plan", "paths", "dashboard"], "roadmap_section", "roadmap_nav",
                lambda k: t(lang, {"plan": "p_plan", "paths": "p_paths",
                                   "dashboard": "p_dashboard"}[k]))
        with st.container(key="mobile_roadmap_nav"):
            with st.popover(t(lang, "roadmap_tools"), width="stretch"):
                render_nav_buttons(
                    ["plan", "paths", "dashboard"], "roadmap_section", "mobile_roadmap_nav",
                    lambda k: t(lang, {"plan": "p_plan", "paths": "p_paths",
                                       "dashboard": "p_dashboard"}[k]))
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
            "password_mismatch", "login_locked")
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


def show_career_details(rec):
    """Show the selected engine recommendation with its real supporting data."""
    @st.dialog(tr("career_details_title"))
    def _details():
        st.subheader(rec["job_title"])
        score_col, coverage_col, probability_col = st.columns(3)
        score_col.metric(tr("score"), f"{rec['score']:.1f}%")
        coverage_col.metric(tr("coverage"), f"{rec['coverage']:.1f}%")
        probability_col.metric(tr("model_probability"), f"{rec['model_prob']:.1f}%")
        st.write(f"**{tr('interest_match')}:** " + (
            "-" if rec.get("interest_fit") is None else f"{rec['interest_fit']:.1f}%"))
        postings = svc.bundle.get("job_counts", {}).get(rec["job_title"])
        if postings is not None:
            st.write(f"**{tr('job_postings')}:** {postings:,}")

        matched = sorted(rec.get("matched", []), key=lambda item: -item["importance"])
        if matched:
            st.subheader(tr("matched"))
            for item in matched:
                st.write(f"• {item['skill']} · {tr('level')} {item['level']}/5 · "
                         f"{tr('importance')}: {item['importance'] * 100:.0f}%")

        weak = rec.get("weak", [])
        if weak:
            st.subheader(tr("weak"))
            for item in weak:
                st.write(f"• {item['skill']} · {tr('level')} {item['level']}/5")

        missing = sorted(rec.get("missing", []), key=lambda item: -item["importance"])
        st.subheader(tr("missing"))
        if missing:
            for item in missing:
                st.write(f"• {item['skill']} · {tr('importance')}: "
                         f"{item['importance'] * 100:.0f}%")
        else:
            st.success(tr("no_missing"))

        profile = svc.bundle.get("profiles", {}).get(rec["job_title"], {})
        if profile:
            st.subheader(tr("required_skills"))
            st.write(", ".join(sorted(profile, key=lambda skill: -profile[skill])))

    _details()


def show_path_profile(title, profile, postings, recommendation=None):
    """Open real role requirements, adding fit and gaps only for a saved profile."""
    @st.dialog(tr("career_details_title"))
    def _details():
        st.subheader(title)
        st.caption(f"{tr('postings')}: {postings:,}")
        if recommendation:
            score_col, coverage_col = st.columns(2)
            score_col.metric(tr("score"), f"{recommendation['score']:.1f}%")
            coverage_col.metric(tr("coverage"), f"{recommendation['coverage']:.1f}%")
            st.subheader(tr("matched"))
            matched = recommendation.get("matched", [])
            st.write(", ".join(item["skill"] for item in matched) or "—")
            st.subheader(tr("missing"))
            missing = recommendation.get("missing", [])
            st.write(", ".join(item["skill"] for item in missing) or tr("no_missing"))
        st.subheader(tr("required_skills"))
        required = sorted(profile, key=lambda skill: -profile[skill])
        for skill in required:
            st.write(f"• {skill} · {tr('importance')}: {profile[skill] * 100:.0f}%")

    _details()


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
    ov = svc.overview()
    job_counts = svc.bundle.get("job_counts", {})
    top_roles = sorted(job_counts.items(), key=lambda item: item[1], reverse=True)[:3]
    role_rows = "".join(
        f"""<div class="signal-role"><span class="signal-rank">0{index}</span>
          <strong>{escape(str(title))}</strong><span class="signal-postings">{int(count):,}</span></div>"""
        for index, (title, count) in enumerate(top_roles, start=1)
    ) or f'<div class="signal-empty">{escape(tr("no_career_signals"))}</div>'
    accuracy_pct = max(0.0, min(100.0, float(ov["best_accuracy"]) * 100))
    f1_pct = max(0.0, min(100.0, float(ov["best_f1"]) * 100))
    data_source = escape(str(ov.get("data_source") or "—")).upper()
    top_job_records = f"{int(top_roles[0][1]):,}" if top_roles else "—"

    with st.container(key="home_hero"):
        signed_in = bool(st.session_state.student_id and svc.db.get_student(st.session_state.student_id))
        hero_copy, hero_visual = st.columns([1.03, .97], vertical_alignment="center")
        with hero_copy:
            st.markdown(
                f'<div class="hero-kicker"><span class="hero-kicker-mark">✦</span>{escape(tr("hero_kicker"))}</div>',
                unsafe_allow_html=True,
            )
            st.markdown(f'<h1 class="hero-title">{escape(tr("hero_title"))}</h1>',
                        unsafe_allow_html=True)
            st.markdown(f'<p class="hero-description">{escape(tr("tagline"))}</p>',
                        unsafe_allow_html=True)
            demo_banner()
            primary_col, secondary_col = st.columns([1.05, .95], vertical_alignment="center")
            with primary_col:
                st.button(
                    tr("cta_continue") if signed_in else tr("cta_start"),
                    type="primary", icon=":material/arrow_forward:",
                    on_click=go_to, args=("skills" if signed_in else "register",),
                    key="cta_button", width="stretch",
                )
            with secondary_col:
                st.button(
                    tr("hero_secondary"), icon=":material/explore:",
                    on_click=go_to, args=("paths",), key="home_explore_button",
                    width="stretch",
                )
            st.markdown(
                f'<div class="hero-footnote"><span class="footnote-spark">✳</span>{escape(tr("cta_hint"))}</div>',
                unsafe_allow_html=True,
            )

        with hero_visual:
            st.markdown(
                f"""<section class="intelligence-visual" dir="{'rtl' if lang == 'ar' else 'ltr'}">
                  <div class="visual-orbit orbit-a"></div><div class="visual-orbit orbit-b"></div>
                  <div class="visual-topline"><span class="visual-status"><i></i>{escape(tr('hero_panel_label'))}</span>
                    <span class="visual-source">{data_source}</span></div>
                  <div class="visual-core">
                    <span class="visual-core-icon"><svg viewBox="0 0 44 44" fill="none" aria-hidden="true">
                      <path d="M22 4 38 13v18L22 40 6 31V13L22 4Z" stroke="currentColor" stroke-width="1.5"/>
                      <path d="M22 12 31 17v10l-9 5-9-5V17l9-5Z" stroke="currentColor" stroke-width="1.5"/>
                      <circle cx="22" cy="22" r="3" fill="currentColor"/></svg></span>
                    <span class="visual-core-copy"><small>{escape(tr('hero_panel_title'))}</small>
                      <strong>{escape(str(top_roles[0][0])) if top_roles else '—'}</strong>
                      <span>{top_job_records} {escape(tr('hero_panel_records'))}</span></span>
                    <span class="visual-accuracy" style="--score:{accuracy_pct:.1f}%"><strong>{accuracy_pct:.0f}</strong><small>%</small></span>
                  </div>
                  <div class="signal-list">{role_rows}</div>
                  <div class="visual-bottomline"><span class="visual-bottom-label">{escape(tr('hero_panel_model'))}</span>
                    <strong>{escape(str(ov['best_model']))}</strong><span class="visual-model-score">{escape(tr('hero_panel_accuracy'))} · {accuracy_pct:.1f}%</span></div>
                  <div class="visual-glow"></div>
                </section>""",
                unsafe_allow_html=True,
            )

    stat_icons = {
        "careers": '<svg viewBox="0 0 24 24" fill="none"><rect x="3.5" y="7" width="17" height="13" rx="2"/><path d="M8.5 7V4.5h7V7M3.5 12h17M10 12v2h4v-2"/></svg>',
        "skills": '<svg viewBox="0 0 24 24" fill="none"><path d="m12 3 1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8L12 3Z"/><path d="m19 16 .8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8L19 16Z"/></svg>',
        "postings": '<svg viewBox="0 0 24 24" fill="none"><path d="M4 19.5h16M6.5 16V11m5 5V5m5 11V8"/><circle cx="6.5" cy="8" r="1.2"/><circle cx="11.5" cy="3" r="1.2"/><circle cx="16.5" cy="6" r="1.2"/></svg>',
        "students": '<svg viewBox="0 0 24 24" fill="none"><circle cx="9" cy="8" r="3"/><path d="M3.5 20v-1.5A5.5 5.5 0 0 1 9 13h1.2M16 13.5a3 3 0 1 0 0-6M14.5 14.5h1a5 5 0 0 1 5 5V20"/></svg>',
    }
    stat_values = [
        ("careers", tr("stat_jobs"), f"{ov['jobs']:,}"),
        ("skills", tr("stat_skills"), f"{ov['skills']:,}"),
        ("postings", tr("stat_postings"), "—" if ov["postings"] is None else f"{ov['postings']:,}"),
        ("students", tr("stat_students"), f"{ov['students']:,}"),
    ]
    count_cards = "".join(
        f"""<article class="data-stat"><div class="data-stat-head"><span class="data-stat-icon">{stat_icons[icon]}</span>
          <span class="data-stat-source">{escape(tr('stats_data_source'))}</span></div>
          <strong class="data-stat-value">{escape(value)}</strong><span class="data-stat-label">{escape(label)}</span></article>"""
        for icon, label, value in stat_values
    )
    model_cards = f"""<article class="quality-stat quality-accuracy"><div class="quality-icon">✦</div>
      <div class="quality-main"><span class="quality-label">{escape(tr('best_accuracy'))}</span>
        <strong class="quality-value">{accuracy_pct:.1f}<small>%</small></strong>
        <span class="quality-foot">{escape(str(ov['best_model']))}</span></div>
      <span class="quality-ring" style="--score:{accuracy_pct:.1f}%"><span>{accuracy_pct:.0f}<small>%</small></span></span>
      <div class="quality-track"><i style="width:{accuracy_pct:.1f}%"></i></div></article>
      <article class="quality-stat quality-f1"><div class="quality-icon">⌁</div>
      <div class="quality-main"><span class="quality-label">{escape(tr('best_f1'))}</span>
        <strong class="quality-value">{f1_pct:.1f}<small>%</small></strong>
        <span class="quality-foot">{escape(tr('stats_model_source'))}</span></div>
      <span class="quality-ring f1-ring" style="--score:{f1_pct:.1f}%"><span>{f1_pct:.0f}<small>%</small></span></span>
      <div class="quality-track"><i style="width:{f1_pct:.1f}%"></i></div></article>"""
    with st.container(key="home_overview"):
        st.markdown(
            f"""<section class="overview-section"><header class="section-heading-row">
              <div><span class="section-kicker">{escape(tr('stats_kicker'))}</span>
                <h2>{escape(tr('home_stats'))}</h2></div>
              <p>{escape(tr('stats_note'))}</p></header>
              <div class="overview-grid">{count_cards}{model_cards}</div>
            </section>""",
            unsafe_allow_html=True,
        )

    step_items = "".join(
        f"""<li class="process-step"><span class="process-number">0{index}</span>
          <div class="process-copy"><h3>{escape(tr('step' + str(index)))}</h3>
            <p>{escape(tr('step' + str(index) + '_desc'))}</p></div></li>"""
        for index in range(1, 6)
    )
    with st.container(key="home_steps_grid"):
        st.markdown(
            f"""<section class="process-section" dir="{'rtl' if lang == 'ar' else 'ltr'}">
              <header class="section-heading-row"><div><span class="section-kicker">{escape(tr('steps_kicker'))}</span>
                <h2>{escape(tr('home_steps'))}</h2></div><p>{escape(tr('steps_note'))}</p></header>
              <ol class="process-timeline">{step_items}</ol></section>""",
            unsafe_allow_html=True,
        )

    # A signed-in visitor sees recommendations from their real profile. The
    # public preview instead shows dataset roles and labels them as such.
    home_student_id = st.session_state.student_id
    home_student = svc.db.get_student(home_student_id) if home_student_id else None
    home_skills = svc.db.get_student_skills(home_student_id) if home_student else {}
    home_interests = svc.db.get_student_interests(home_student_id) if home_student else []
    home_recommendations = []
    if home_student and home_skills:
        try:
            home_recommendations = svc.recommender.recommend(
                home_skills, home_interests, home_student.get("major") or "", top_n=3)
        except (ModelNotReady, ValueError):
            home_recommendations = []

    career_preview_cards = []
    if home_recommendations:
        for rank, recommendation in enumerate(home_recommendations, start=1):
            title = recommendation["job_title"]
            matched = sorted(recommendation.get("matched", []),
                             key=lambda item: -item.get("importance", 0))[:3]
            skills_text = " · ".join(escape(item["skill"]) for item in matched) or "—"
            fit = max(0.0, min(100.0, float(recommendation["score"])))
            career_preview_cards.append(
                f"""<article class="landing-career-card landing-career-personal">
                  <div class="landing-career-index">0{rank}</div>
                  <div class="landing-career-main"><span>{escape(tr('career_preview_fit'))}</span>
                    <h3>{escape(title)}</h3><div class="landing-career-skills">{skills_text}</div></div>
                  <div class="landing-career-fit"><strong>{fit:.0f}%</strong><i><b style="width:{fit:.1f}%"></b></i></div>
                </article>""")
        career_source_label = tr("career_preview_personal")
    else:
        for rank, (title, count) in enumerate(top_roles[:3], start=1):
            profile = svc.bundle.get("profiles", {}).get(title, {})
            leading_skills = sorted(profile, key=lambda skill: -profile[skill])[:3]
            skills_text = " · ".join(escape(skill) for skill in leading_skills) or "—"
            career_preview_cards.append(
                f"""<article class="landing-career-card">
                  <div class="landing-career-index">0{rank}</div>
                  <div class="landing-career-main"><span>{escape(tr('career_preview_records'))}</span>
                    <h3>{escape(str(title))}</h3><div class="landing-career-skills">{skills_text}</div></div>
                  <div class="landing-career-count"><strong>{int(count):,}</strong><small>{escape(tr('career_preview_records'))}</small></div>
                </article>""")
        career_source_label = tr("career_preview_dataset")
    career_preview_html = "".join(career_preview_cards) or (
        f'<div class="landing-empty">{escape(tr("career_preview_empty"))}</div>')
    with st.container(key="home_career_preview"):
        st.markdown(
            f"""<section class="landing-career-section" dir="{'rtl' if lang == 'ar' else 'ltr'}">
              <div class="landing-section-intro"><span class="section-kicker">{escape(tr('career_preview_kicker'))}</span>
                <h2>{escape(tr('career_preview_title'))}</h2><p>{escape(tr('career_preview_description'))}</p></div>
              <div class="landing-career-board"><div class="landing-career-board-head">
                <span class="board-pulse"></span><strong>{escape(career_source_label)}</strong>
                <span>{len(home_recommendations) if home_recommendations else len(top_roles)} / {len(svc.bundle.get('profiles', {}))}</span>
              </div>{career_preview_html}</div></section>""",
            unsafe_allow_html=True,
        )
        st.button(tr("career_preview_open"), on_click=go_to, args=("paths",),
                  key="home_career_preview_open", icon=":material/arrow_outward:")

    feature_items = [
        ("01", tr("feature_match_title"), tr("feature_match_body"), "↗"),
        ("02", tr("feature_gap_title"), tr("feature_gap_body"), "⌁"),
        ("03", tr("feature_plan_title"), tr("feature_plan_body"), "✳"),
    ]
    feature_rows = "".join(
        f"""<article class="platform-feature"><span class="feature-order">{number}</span>
          <div><h3>{escape(title)}</h3><p>{escape(description)}</p></div>
          <span class="feature-arrow" aria-hidden="true">{symbol}</span></article>"""
        for number, title, description, symbol in feature_items
    )
    with st.container(key="home_features"):
        st.markdown(
            f"""<section class="platform-features" dir="{'rtl' if lang == 'ar' else 'ltr'}">
              <div class="feature-editorial"><span class="section-kicker">{escape(tr('feature_kicker'))}</span>
                <h2>{escape(tr('feature_title'))}</h2><p>{escape(tr('feature_note'))}</p>
                <div class="feature-live-signal"><span class="signal-pulse"></span>
                  <span><small>{escape(tr('stats_data_source'))}</small><strong>{len(svc.bundle.get('profiles', {}))} {escape(tr('stat_jobs'))} · {len(svc.bundle.get('all_skills', [])):,} {escape(tr('stat_skills'))}</strong></span>
                </div></div><div class="feature-list">{feature_rows}</div></section>""",
            unsafe_allow_html=True,
        )

    assessment_saved_count = len(home_skills)
    with st.container(key="home_assessment_intro"):
        st.markdown(
            f"""<section class="assessment-intro" dir="{'rtl' if lang == 'ar' else 'ltr'}">
              <div class="assessment-intro-orb"><div class="assessment-orbit orbit-one"></div>
                <div class="assessment-orbit orbit-two"></div><div class="assessment-orbit-core">✦</div>
                <span class="assessment-orbit-chip chip-one">SKILLS</span><span class="assessment-orbit-chip chip-two">MATCH</span>
              </div><div class="assessment-intro-copy"><span class="section-kicker">{escape(tr('assessment_intro_kicker'))}</span>
                <h2>{escape(tr('assessment_intro_title'))}</h2><p>{escape(tr('assessment_intro_body'))}</p>
                <span class="assessment-dataset-count"><strong>{len(svc.bundle.get('all_skills', [])):,}</strong> {escape(tr('assessment_intro_count'))}</span>
              </div></section>""",
            unsafe_allow_html=True,
        )
        st.button(tr("assessment_intro_action"), on_click=go_to,
                  args=("skills" if home_student else "register",), key="home_assessment_action",
                  icon=":material/arrow_forward:")

    roadmap_rec = home_recommendations[0] if home_recommendations else None
    roadmap_rows = []
    roadmap_completion = 0
    roadmap_total = 0
    if roadmap_rec:
        roadmap_skills = [item["skill"] for phase in roadmap_rec.get("plan", []) for item in phase]
        completed_skills = set(svc.db.get_learning_progress(home_student_id))
        roadmap_total = len(roadmap_skills)
        roadmap_completion = sum(skill in completed_skills for skill in roadmap_skills)
        for skill in roadmap_skills[:4]:
            is_complete = skill in completed_skills
            roadmap_rows.append(
                f"<li class={'completed' if is_complete else ''}><span>{'✓' if is_complete else '○'}</span>{escape(skill)}</li>")
    roadmap_rows_html = "".join(roadmap_rows)
    roadmap_preview_content = (
        f"""<div class="roadmap-preview-live"><div class="roadmap-preview-target">
          <span>{escape(tr('dashboard_top_match'))}</span><strong>{escape(roadmap_rec['job_title'])}</strong>
          <small>{roadmap_rec['score']:.0f}% {escape(tr('career_preview_fit'))}</small></div>
          <ol>{roadmap_rows_html}</ol><div class="roadmap-preview-progress"><span>{escape(tr('roadmap_preview_progress'))}</span>
          <strong>{roadmap_completion} / {roadmap_total}</strong><i><b style="width:{(roadmap_completion / roadmap_total * 100) if roadmap_total else 0:.1f}%"></b></i></div></div>"""
        if roadmap_rec else f'<div class="roadmap-preview-empty"><span>✳</span><p>{escape(tr("roadmap_preview_empty"))}</p></div>')
    with st.container(key="home_roadmap_preview"):
        st.markdown(
            f"""<section class="roadmap-preview" dir="{'rtl' if lang == 'ar' else 'ltr'}">
              <div class="roadmap-preview-copy"><span class="section-kicker">{escape(tr('roadmap_preview_kicker'))}</span>
                <h2>{escape(tr('roadmap_preview_title'))}</h2><p>{escape(tr('roadmap_preview_body'))}</p>
              </div><div class="roadmap-preview-visual">{roadmap_preview_content}</div></section>""",
            unsafe_allow_html=True,
        )
        st.button(tr("roadmap_preview_action") if home_student else tr("cta_start"),
                  on_click=go_to, args=("plan" if home_student else "register",),
                  key="home_roadmap_action", icon=":material/route:")

    faq_items = [(tr(f"faq_q{index}"), tr(f"faq_a{index}")) for index in range(1, 5)]
    with st.container(key="home_faq"):
        st.markdown(
            f"""<section class="faq-heading" dir="{'rtl' if lang == 'ar' else 'ltr'}">
              <span class="section-kicker">{escape(tr('faq_kicker'))}</span><h2>{escape(tr('faq_title'))}</h2></section>""",
            unsafe_allow_html=True,
        )
        faq_left, faq_right = st.columns(2, gap="large")
        for index, (question, answer) in enumerate(faq_items):
            with (faq_left if index % 2 == 0 else faq_right):
                with st.expander(question):
                    st.write(answer)

    with st.container(key="model_analytics"):
        eval_note = f"{tr('eval_note')} {ov['evaluation_method']}" if ov["evaluation_available"] else tr("eval_missing")
        st.caption(eval_note)
        with st.expander(tr("model_comparison"), expanded=False):
            mdf = pd.DataFrame(ov["metrics"])
            chart_df = mdf.melt(id_vars="model", value_vars=["accuracy", "f1_macro"],
                                var_name="metric", value_name="value")
            chart_df["value"] = chart_df["value"] * 100
            chart_df["metric"] = chart_df["metric"].map({"accuracy": tr("best_accuracy"), "f1_macro": tr("best_f1")})
            fig = px.bar(chart_df, x="model", y="value", color="metric", barmode="group", range_y=[0, 100])
            fig.update_layout(xaxis_title=None, yaxis_title="%", legend_title=None)
            st.plotly_chart(fig, width="stretch")
            st.caption(f"{tr('selected_by')}  |  {tr('trained_at')}: {ov['trained_at']}  |  "
                       f"{tr('data_source')}: {ov['data_source']}")

    with st.container(key="home_footer"):
        st.markdown(
            f"""<footer class="product-footer" dir="{'rtl' if lang == 'ar' else 'ltr'}">
              <div class="footer-brand"><span class="footer-brand-symbol">✦</span>
                <div><strong>{escape(t(lang, 'app_title'))}</strong><span>{escape(tr('footer_line'))}</span></div></div>
              <small>{escape(tr('footer_rights'))}</small></footer>""",
            unsafe_allow_html=True,
        )
        footer_cta, footer_space = st.columns([1, 5])
        footer_cta.button(tr("cta_continue") if home_student else tr("cta_start"), on_click=go_to,
                          args=("skills" if home_student else "register",),
                          key="home_footer_cta", type="primary")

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
    sid = current_student()
    if sid:
        saved = svc.db.get_student_skills(sid)
        student = svc.db.get_student(sid)
        with st.container(key="skill_assessment_intro"):
            st.markdown(
                f"""<section class="skill-assessment-banner" dir="{'rtl' if lang == 'ar' else 'ltr'}">
                  <div><span>{escape(tr('assessment_intro_kicker'))}</span>
                    <h1>{escape(tr('assessment_intro_title_page'))}</h1>
                    <p>{escape(tr('assessment_intro_page_body'))}</p></div>
                  <div class="skill-assessment-count"><strong>{len(saved):,}</strong>
                    <span>{escape(tr('assessment_selected_count'))}</span></div></section>""",
                unsafe_allow_html=True,
            )
        with st.container(key="skill_assessment"):
            st.subheader(tr("choose_skills"))
            st.caption(f"{len(svc.bundle['all_skills']):,} {tr('assessment_intro_count')}")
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
                default=[s for s in popular_visible if s in saved], placeholder=tr("choose_placeholder"))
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
                        default=[s for s in skills_in_group if s in saved], placeholder=tr("choose_placeholder")))
            all_chosen = list(dict.fromkeys(skill for selection in selections for skill in selection))
            levels = {}
            if all_chosen:
                st.markdown(f'<div class="assessment-rating-heading"><h2>{escape(tr("rate_levels"))}</h2><span>{len(all_chosen)} {escape(tr("assessment_selected_count"))}</span></div>',
                            unsafe_allow_html=True)
                st.caption(tr("level_dots_help"))
                for skill in all_chosen:
                    levels[skill] = st.radio(skill, [1, 2, 3, 4, 5], index=int(saved.get(skill, 3)) - 1,
                                             format_func=lambda value: f"{value} ●", horizontal=True,
                                             key=f"lvl_{sid}_{skill}", help=tr("level_dots_help"))
            if st.button(tr("save"), key=f"save_skills_{sid}", type="primary",
                         icon=":material/save:"):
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
    sid = current_student()
    if sid:
        saved = svc.db.get_student_interests(sid)
        # Hide categories that are not represented by the current dataset.
        keys = svc.recommender.supported_interests()
        with st.container(key="interest_assessment_intro"):
            st.markdown(
                f"""<section class="skill-assessment-banner" dir="{'rtl' if lang == 'ar' else 'ltr'}">
                  <div><span>{escape(tr('assessment_intro_kicker'))}</span>
                    <h1>{escape(tr('interest_intro_title'))}</h1>
                    <p>{escape(tr('interest_intro_body'))}</p></div>
                  <div class="skill-assessment-count"><strong>{len(keys):,}</strong>
                    <span>{escape(tr('interest_supported_count'))}</span></div></section>""",
                unsafe_allow_html=True,
            )
        with st.container(key="interest_assessment"):
            st.subheader(tr("choose_interests"))
            chosen = st.multiselect(
                tr("choose_interests"), keys, default=[k for k in saved if k in keys],
                format_func=lambda k: interest_label(k, lang), key=f"interest_{sid}",
                placeholder=tr("choose_placeholder"))
            if st.button(tr("save"), key=f"save_interests_{sid}", type="primary",
                         icon=":material/auto_awesome:"):
                try:
                    svc.save_interests(sid, chosen)
                    st.success(tr("interests_saved"))
                    with st.spinner("..."):
                        svc.run_assessment(sid)
                    st.session_state.pending_page = "results"
                    st.rerun()
                except ServiceError as e:
                    show_error(e)

# ------------------------------------------------------------------ assess
elif page == "assess":
    # P11: evidence-based skill test UI. The engine (src/assessment.py) stays
    # authoritative: this page only collects answers and renders feedback.
    demo_banner()
    st.markdown(
        f"""<section class="results-page-hero" dir="{'rtl' if lang == 'ar' else 'ltr'}">
          <span class="section-kicker">{escape(tr('assess_eyebrow'))}</span>
          <h1>{escape(tr('assess_title'))}</h1><p>{escape(tr('assess_description'))}</p></section>""",
        unsafe_allow_html=True,
    )
    sid = current_student()
    if not sid:
        st.info(tr("assess_login_first"))
        st.button(tr("step_profile"), on_click=go_to, args=("register",),
                  key="assess_go_register", type="primary")
    else:
        # quiz state belongs to one student: drop it when the account changes
        if st.session_state.get("assess_owner") != sid:
            for k in [k for k in st.session_state if k.startswith("assess_")]:
                del st.session_state[k]
            st.session_state["assess_owner"] = sid
        st.session_state.setdefault("assess_step", "intro")
        st.session_state.setdefault("assess_session_id", None)
        st.session_state.setdefault("assess_pool", None)
        st.session_state.setdefault("assess_q", None)
        st.session_state.setdefault("assess_fb", None)
        step = st.session_state.assess_step

        def _start_or_resume(session_id, pool=None):
            st.session_state.assess_session_id = session_id
            st.session_state.assess_pool = pool
            st.session_state.assess_q = None
            st.session_state.assess_fb = None
            st.session_state.assess_step = "quiz"
            st.rerun()

        if step == "intro":
            running = [t_ for t_ in svc.list_tests(sid)
                       if t_["status"] == "in_progress"]
            if running and not st.session_state.assess_session_id:
                st.info(tr("assess_leave_note"))
                if st.button(tr("assess_resume"), key="assess_resume_btn",
                             type="primary"):
                    _start_or_resume(running[-1]["id"])
            with st.container(key="assess_howto"):
                st.markdown(f"### {tr('assess_how_title')}")
                st.caption(tr("assess_how_body"))
            mode = st.radio(
                tr("assess_mode"), ["fixed", "adaptive"],
                format_func=lambda m: tr("assess_mode_" + m),
                key=f"assess_mode_{sid}", horizontal=True)
            if st.button(tr("assess_start"), key="assess_start_btn",
                         type="primary", width="stretch"):
                try:
                    res = svc.start_test(sid, mode=mode)
                    _start_or_resume(res["session_id"], res.get("pool_size"))
                except ServiceError as e:
                    show_error(e)

        elif step == "quiz":
            session_id = st.session_state.assess_session_id
            q = st.session_state.assess_q
            if q is None:                       # fetch EXACTLY once per question
                try:
                    q = svc.next_question(sid, session_id)
                except ServiceError as e:
                    show_error(e)
                    q = None
                if q is None:                   # pool exhausted -> finish
                    try:
                        svc.finish_test(sid, session_id)
                    except ServiceError as e:
                        show_error(e)
                    st.session_state.assess_step = "done"
                    st.rerun()
                st.session_state.assess_q = q
                st.rerun()

            pool = st.session_state.assess_pool
            prog_col, leave_col = st.columns([5, 1], vertical_alignment="center")
            prog_col.caption(tr("assess_progress").format(
                pos=q["position"], pool=pool if pool else "?"))
            if leave_col.button(tr("assess_leave"), key="assess_leave_btn"):
                st.session_state.assess_step = "intro"
                st.session_state.assess_q = None
                st.session_state.assess_fb = None
                st.rerun()
            st.progress(min(1.0, q["position"] / max(1, int(pool or q["position"]))))
            st.caption(tr("assess_question_meta").format(
                d=q["difficulty"], sub=q["sub_skill_key"]))
            st.info(tr("assess_single_attempt"))
            # P18: approved Arabic stem when the UI is in Arabic; otherwise
            # (or when no approved translation exists) show English + note.
            stem_text = q["stem"].get("en") or ""
            if lang == "ar":
                if q.get("stem_ar"):
                    stem_text = q["stem_ar"]
                else:
                    st.caption(tr("assess_no_translation"))
            st.markdown(stem_text)

            payload = q["payload"]
            answer = None
            if q["question_type"] == "mcq":
                options = payload.get("options") or []
                if lang == "ar" and (q.get("payload_ar") or {}).get("options"):
                    # approved Arabic options carry the SAME ids, so the
                    # submitted answer and the grade are unchanged
                    options = q["payload_ar"]["options"]
                ids = [o["id"] for o in options]
                labels = {o["id"]: f"{o['id']}) {o.get('text', '')}"
                          for o in options}
                picked = st.radio(tr("assess_question_meta").format(
                    d=q["difficulty"], sub=q["sub_skill_key"]),
                    ids, format_func=lambda i: labels[i],
                    key=f"assess_mcq_{q['question_id']}",
                    label_visibility="collapsed")
                answer = picked
            elif q["question_type"] == "code_output":
                st.code(payload.get("code", ""), language="python")
                answer = st.text_input(
                    tr("assess_predict"),
                    key=f"assess_out_{q['question_id']}")
            elif q["question_type"] == "scenario":
                # free-text answer graded against the stored rubric (P17)
                st.caption(tr("assess_rubric_note"))
                answer = st.text_area(
                    tr("assess_write_answer"),
                    key=f"assess_scen_{q['question_id']}", height=220)
            else:                               # coding / debug / practical
                starter = payload.get("starter") or ""
                if starter:
                    st.caption(tr("assess_starter"))
                    st.code(starter, language="python")
                st.caption(tr("assess_hidden_tests"))
                answer = st.text_area(
                    tr("assess_write_code"),
                    key=f"assess_code_{q['question_id']}", height=220)

            fb = st.session_state.assess_fb
            if fb is None:
                if st.button(tr("assess_submit"), key="assess_submit_btn",
                             type="primary"):
                    text = "" if answer is None else str(answer)
                    if not text.strip():
                        st.warning(tr("assess_single_attempt"))
                    else:
                        try:
                            fb = svc.answer_question(sid, session_id,
                                                     q["question_id"], text)
                            st.session_state.assess_fb = fb
                            for k in (f"assess_mcq_{q['question_id']}",
                                      f"assess_out_{q['question_id']}",
                                      f"assess_code_{q['question_id']}",
                                      f"assess_scen_{q['question_id']}"):
                                st.session_state.pop(k, None)
                            st.rerun()
                        except ServiceError as e:
                            show_error(e)
            else:
                (st.success if fb["is_correct"] else st.error)(
                    tr("assess_correct") if fb["is_correct"]
                    else tr("assess_incorrect"))
                st.caption(f"{tr('assess_scored')}: {fb['score'] * 100:.0f}%")
                feedback = fb.get("feedback") or {}
                # P18: Arabic feedback only from the approved translation,
                # English stays the fallback (same values, other language).
                shown_answer = feedback.get("correct_answer")
                shown_explanation = feedback.get("explanation")
                if lang == "ar":
                    shown_answer = (feedback.get("correct_answer_ar")
                                    or shown_answer)
                    shown_explanation = (feedback.get("explanation_ar")
                                         or shown_explanation)
                if not fb["is_correct"] and shown_answer:
                    st.markdown(f"**{tr('assess_correct_answer')}:** "
                                f"`{shown_answer}`")
                if shown_explanation:
                    st.caption(str(shown_explanation))
                if st.button(tr("assess_next"), key="assess_next_btn",
                             type="primary"):
                    st.session_state.assess_q = None
                    st.session_state.assess_fb = None
                    st.rerun()

        elif step == "done":
            report = svc.test_report(sid, st.session_state.assess_session_id)
            st.success(tr("assess_done_title"))
            accuracy = report.get("accuracy")
            accuracy_pct = f"{accuracy * 100:.0f}%" if isinstance(
                accuracy, (int, float)) else "-"
            st.markdown(
                "### " + tr("assess_done_summary").format(
                    correct=report.get("correct", 0),
                    answered=report.get("answered", 0),
                    accuracy=accuracy_pct))
            st.caption(tr("assess_done_profile"))
            rows = report.get("by_sub_skill") or []
            if rows:
                table = []
                for r in rows:
                    acc = r.get("accuracy")
                    table.append({
                        "sub_skill": r["sub_skill_key"],
                        tr("ev_answered"): r.get("answered", 0),
                        tr("ev_correct"): r.get("correct", 0),
                        "accuracy": (f"{acc * 100:.0f}%"
                                     if isinstance(acc, (int, float)) else "-"),
                    })
                st.dataframe(table, width="stretch", hide_index=True)
            done_col, retake_col = st.columns(2)
            if done_col.button(tr("assess_finish"), key="assess_done_results",
                               type="primary", width="stretch"):
                for k in ("assess_session_id", "assess_q", "assess_fb",
                          "assess_pool"):
                    st.session_state.pop(k, None)
                st.session_state.assess_step = "intro"
                go_to("results")
                st.rerun()
            if retake_col.button(tr("assess_retake"), key="assess_done_retake",
                                 width="stretch"):
                for k in ("assess_session_id", "assess_q", "assess_fb",
                          "assess_pool"):
                    st.session_state.pop(k, None)
                st.session_state.assess_step = "intro"
                st.rerun()

# ---------------------------------------------------------------- advisor
elif page == "advisor":
    # P12: surface the P7 advisor artifacts. Facts/narrative come from the
    # agent layer; this page only renders stored ai_artifacts (audit trail).
    demo_banner()
    st.markdown(
        f"""<section class="results-page-hero" dir="{'rtl' if lang == 'ar' else 'ltr'}">
          <span class="section-kicker">{escape(tr('advisor_eyebrow'))}</span>
          <h1>{escape(tr('advisor_title'))}</h1><p>{escape(tr('advisor_description'))}</p></section>""",
        unsafe_allow_html=True,
    )
    sid = current_student()
    if not sid:
        st.info(tr("assess_login_first"))
        st.button(tr("step_profile"), on_click=go_to, args=("register",),
                  key="advisor_go_register", type="primary")
    else:
        # P19: honest provider status — configured (AI wording, draft) or
        # not (deterministic templates, final). Never shows the API key.
        _llm = llm_status()
        if _llm["configured"]:
            st.caption(tr("advisor_llm_on").format(provider=_llm["provider"]))
        else:
            st.caption(tr("advisor_llm_off"))
        for kind, label_key in (("coach_summary", "advisor_coach"),
                                ("study_plan", "advisor_plan")):
            with st.container(key=f"advisor_block_{kind}"):
                st.subheader(tr(label_key))
                try:
                    history = svc.list_artifacts(sid, kind=kind, limit=10)
                except ServiceError as e:
                    show_error(e)
                    history = []
                latest = history[0] if history else None
                gen_col, hist_col = st.columns([4, 1])
                if gen_col.button(tr("advisor_generate"),
                                  key=f"advisor_gen_{kind}",
                                  type="primary" if latest is None
                                  else "secondary"):
                    try:
                        latest = (svc.coach_summary(sid) if kind == "coach_summary"
                                  else svc.study_plan(sid))
                    except ServiceError as e:
                        show_error(e)
                if latest is None:
                    st.caption(tr("advisor_no_artifact"))
                    continue
                content = latest.get("content") or {}
                status_key = ("advisor_final"
                              if latest["validation_status"] == "final"
                              else "advisor_draft")
                st.caption(f"{tr(status_key)} · {latest['provider']} · "
                           f"{latest.get('created_at') or ''}")
                st.markdown(content.get("narrative") or "")
                if content.get("llm_error"):
                    st.caption(f"LLM: {content['llm_error']}")
                with st.expander(tr("advisor_facts")):
                    st.json(content.get("facts") or {})
                if hist_col:
                    with st.expander(tr("advisor_history")):
                        for item in history:
                            st.caption(
                                f"#{item['artifact_id']} · "
                                f"{item.get('created_at') or ''} · "
                                f"{item['generation']} · "
                                f"{item['validation_status']}")

# ------------------------------------------------------------------- results
elif page == "results":
    demo_banner()
    st.markdown(
        f"""<section class="results-page-hero" dir="{'rtl' if lang == 'ar' else 'ltr'}">
          <span class="section-kicker">{escape(tr('results_eyebrow'))}</span>
          <h1>{escape(tr('results_title'))}</h1><p>{escape(tr('results_description'))}</p></section>""",
        unsafe_allow_html=True,
    )
    sid = current_student()
    if sid:
        # ---- P11: measured skill profile (P6) — deterministic, never claimed
        try:
            prof_data = svc.skill_profile(sid)
        except ServiceError as e:
            show_error(e)
            prof_data = None
        if prof_data:
            with st.container(key="skill_profile_block"):
                st.subheader(tr("skill_profile_title"))
                st.caption(tr("skill_profile_desc"))
                profile = prof_data.get("profile") or {}
                evidence = prof_data.get("evidence") or {}
                names = prof_data.get("sub_skill_names") or {}
                subs = profile.get("sub_skills") or []
                overall = profile.get("skill")
                if not overall and not any(
                        s.get("level_label") not in (None, "insufficient_evidence")
                        for s in subs):
                    st.info(tr("no_evidence"))
                else:
                    head_cols = st.columns([1.2, 4], vertical_alignment="center")
                    level_key = "level_" + (overall or {}).get(
                        "level_label", "insufficient_evidence")
                    head_cols[0].metric(tr("overall_level"), tr(level_key))
                    ev_cols = st.columns(4)
                    ev_cols[0].metric(tr("ev_sessions"),
                                      evidence.get("sessions_completed", 0))
                    ev_cols[1].metric(tr("ev_answered"),
                                      evidence.get("questions_answered", 0))
                    ev_cols[2].metric(tr("ev_correct"),
                                      evidence.get("questions_correct", 0))
                    ev_cols[3].metric(tr("ev_max_difficulty"),
                                      evidence.get("max_difficulty") or "-")
                    table = []
                    for s in subs:
                        level = s.get("level_label")
                        measured = level in ("beginner", "developing",
                                             "intermediate", "advanced")
                        table.append({
                            "Sub-skill": f"{names.get(s.get('sub_skill_key'), s.get('sub_skill_key'))} ({s.get('sub_skill_key')})",
                            tr("level_label"): tr("level_" + level) if level else "-",
                            tr("score_label"): (f"{s.get('score', 0) * 100:.0f}%"
                                                if measured else "-"),
                            tr("confidence_label"):
                                f"{(s.get('confidence') or 0) * 100:.0f}%",
                            tr("coverage_label"):
                                f"{(s.get('evidence_coverage') or 0) * 100:.0f}%",
                        })
                    st.dataframe(table, width="stretch", hide_index=True)
                    st.caption(f"{tr('evidence_title')}: "
                               f"{evidence.get('questions_answered', 0)} × "
                               f"{tr('ev_answered')} · "
                               f"rule_v1")

        # ---- P9: evidence-based CV (build + preview + download)
        with st.container(key="cv_block"):
            st.subheader(tr("cv_heading"))
            cv_lang_col, cv_target_col, cv_btn_col = st.columns([1, 2, 1])
            cv_lang = cv_lang_col.selectbox(
                tr("cv_language"), ["ar", "en"], key=f"cv_lang_{sid}",
                format_func=lambda x: "العربية" if x == "ar" else "English")
            cv_target = cv_target_col.text_input(
                tr("cv_target_job"), key=f"cv_target_{sid}")
            if cv_btn_col.button(tr("cv_build"), key=f"cv_build_{sid}",
                                 type="primary"):
                try:
                    svc.build_cv(sid, target_job=cv_target.strip() or None,
                                 language=cv_lang)
                    st.success(tr("cv_generated"))
                except ServiceError as e:
                    show_error(e)
            try:
                cv_docs = svc.list_cvs(sid)
            except ServiceError as e:
                show_error(e)
                cv_docs = []
            if not cv_docs:
                st.caption(tr("cv_empty"))
            else:
                latest = cv_docs[0]
                status_key = ("cv_status_final"
                              if latest["validation_status"] == "final"
                              else "cv_status_draft")
                st.caption(f"{tr(status_key)} · {latest['created_at']}")
                document = (latest.get("content") or {}).get("document", "")
                st.text(document)
                st.download_button(tr("cv_download"), document,
                                   file_name=f"cv-{sid}.md",
                                   mime="text/markdown",
                                   key=f"cv_dl_{sid}")
                try:
                    from src.report_pdf import build_cv_pdf
                    pdf_bytes = build_cv_pdf(
                        document,
                        language=latest.get("language") or "en")
                    st.download_button(tr("cv_download_pdf"), pdf_bytes,
                                       file_name=f"cv-{sid}.pdf",
                                       mime="application/pdf",
                                       key=f"cv_pdf_{sid}")
                except (ModuleNotFoundError, RuntimeError) as e:
                    st.caption(f"{tr('pdf_unavailable')}: {e}")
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
                score_col.plotly_chart(score_fig, width="content", config={"displayModeBar": False})
            if recs and max(r["coverage"] for r in recs) < 15:
                st.warning(tr("low_match"))
            if recs and recs[0].get("unknown_skills"):
                st.caption(f"{tr('unknown_skills')}: {', '.join(recs[0]['unknown_skills'])}")
            with st.container(key="career_filterbar"):
                search_col = st.container()
                sort_col, coverage_col = st.columns([1, 1], vertical_alignment="center")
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
                                st.markdown(
                                    f"""<div class="result-coverage-row"><span>{escape(tr('coverage'))}</span>
                                      <strong>{r['coverage']:.0f}%</strong><i><b style="width:{r['coverage']:.1f}%"></b></i></div>""",
                                    unsafe_allow_html=True,
                                )
                                if st.button(tr("career_details_button"), key=f"career_details_{sid}_{i}",
                                             width="stretch"):
                                    show_career_details(r)
                                with st.expander(tr("why_this_job")):
                                    st.markdown(f"**{tr('model_probability')}:** {r['model_prob']:.1f}%")
                                    st.markdown(f"**{tr('interest_match')}:** " +
                                                ("-" if r["interest_fit"] is None else f"{r['interest_fit']:.0f}%"))
                                    st.markdown(f"**{tr('top_contributors')}:** " + (
                                        ", ".join(f"{item['skill']} ({item['importance'] * 100:.0f}%)"
                                                  for item in matched) or "-"))
                                    st.markdown(f"**{tr('missing')}:** " + (
                                        ", ".join(item["skill"] for item in r["missing"][:3]) or tr("no_missing")))
            try:
                from src.report_pdf import build_report
                pdf = build_report(svc.db.get_student(sid), recs, lang)
                st.download_button(tr("download_pdf"), pdf, file_name=f"career-report-{sid}.pdf",
                                   mime="application/pdf", key=f"download_report_{sid}")
            except (ModuleNotFoundError, RuntimeError) as e:
                st.caption(f"{tr('pdf_unavailable')}: {e}")
            if len(filtered) > 1:
                st.plotly_chart(score_chart(filtered), width="stretch")

# --------------------------------------------------------------------- paths
elif page == "paths":
    demo_banner()
    b = svc.bundle
    sid_for_key = st.session_state.student_id or "guest"
    sid = st.session_state.student_id
    student = svc.db.get_student(sid) if sid else None
    student_skills = svc.db.get_student_skills(sid) if student else {}
    student_interests = svc.db.get_student_interests(sid) if student else []
    path_recommendations = []
    if student and student_skills:
        path_recommendations = svc.recommender.recommend(
            student_skills, student_interests, student.get("major") or "",
            top_n=len(b.get("profiles", {})))
    recommendation_by_title = {rec["job_title"]: rec for rec in path_recommendations}
    all_titles = sorted(b.get("profiles", {}))
    counts = b.get("job_counts", {})
    max_records = max([int(counts.get(title, 0)) for title in all_titles] or [0])
    st.markdown(
        f"""<section class="career-explorer-intro" dir="{'rtl' if lang == 'ar' else 'ltr'}">
          <div><span class="section-kicker">{escape(tr('paths_eyebrow'))}</span>
            <h1>{escape(tr('paths_title'))}</h1><p>{escape(tr('paths_description'))}</p></div>
          <span class="career-result-count">{len(all_titles)} {escape(tr('stat_jobs'))}</span></section>""",
        unsafe_allow_html=True,
    )
    with st.container(key="career_explorer_filters"):
        search_col, sort_col, count_col = st.columns([1.5, 1, 1], vertical_alignment="bottom")
        query = search_col.text_input(tr("paths_search_label"), key=f"paths_search_{sid_for_key}").strip().lower()
        sort_options = ["popularity", "compatibility"] if path_recommendations else ["popularity"]
        sort_mode = sort_col.selectbox(
            tr("paths_sort_label"), sort_options,
            format_func=lambda key: tr("paths_sort_" + key), key=f"paths_sort_{sid_for_key}")
        min_records = count_col.slider(
            tr("paths_min_records"), 0, max_records, 0,
            step=max(1, max_records // 100), key=f"paths_min_records_{sid_for_key}")
    filtered_titles = [title for title in all_titles
                       if query in title.lower() and int(counts.get(title, 0)) >= min_records]
    if sort_mode == "compatibility" and path_recommendations:
        filtered_titles.sort(key=lambda title: -recommendation_by_title.get(title, {}).get("score", 0))
    else:
        filtered_titles.sort(key=lambda title: (-int(counts.get(title, 0)), title))
    st.caption(f"{tr('showing_results')}: {len(filtered_titles)} / {len(all_titles)}")
    if not student_skills:
        st.info(tr("paths_signed_out"))

    if filtered_titles:
        for row_start in range(0, len(filtered_titles), 3):
            row_titles = filtered_titles[row_start:row_start + 3]
            card_columns = st.columns(3, gap="medium")
            for offset, title in enumerate(row_titles):
                profile = b["profiles"][title]
                role_count = int(counts.get(title, 0))
                recommendation = recommendation_by_title.get(title)
                required = sorted(profile, key=lambda skill: -profile[skill])[:4]
                chips = "".join(f"<span>{escape(skill)}</span>" for skill in required)
                if recommendation:
                    fit = max(0.0, min(100.0, float(recommendation["score"])))
                    match_html = (
                        f"<strong>{fit:.0f}% <small>{escape(tr('career_preview_fit'))}</small></strong>"
                        f"<div class='career-fit-bar'><i style='width:{fit:.1f}%'></i></div>")
                    detail = " · ".join(item["skill"] for item in recommendation.get("missing", [])[:2])
                    summary = f"{escape(tr('missing'))}: {escape(detail) if detail else escape(tr('no_missing'))}"
                else:
                    match_html = f"<strong>{role_count:,}<small> {escape(tr('paths_record_label'))}</small></strong>"
                    summary = escape(tr("paths_role_skills"))
                card_key = f"path_card_{sid_for_key}_{row_start + offset}"
                with card_columns[offset]:
                    with st.container(key=card_key):
                        st.markdown(
                            f"""<article class="career-path-card" dir="{'rtl' if lang == 'ar' else 'ltr'}">
                              <span>{escape(tr('career_preview_kicker'))} · {row_start + offset + 1:02d}</span>
                              <h3>{escape(title)}</h3><p>{summary}</p>{match_html}
                              <div class="career-card-skill-list">{chips}</div></article>""",
                            unsafe_allow_html=True,
                        )
                        if st.button(tr("career_details_button"), key=f"path_details_{sid_for_key}_{row_start + offset}",
                                     width="stretch"):
                            show_path_profile(title, profile, role_count, recommendation)
    else:
        st.info(tr("paths_no_match"))

    with st.container(key="career_comparison"):
        st.markdown(f"### {tr('paths_compare_title')}")
        compare_default = filtered_titles[:2] if len(filtered_titles) >= 2 else []
        compared_titles = st.multiselect(
            tr("paths_compare_label"), all_titles, default=compare_default,
            max_selections=3, key=f"career_compare_{sid_for_key}")
        if len(compared_titles) >= 2:
            shared = set.intersection(*(set(b["profiles"][title]) for title in compared_titles))
            compare_cols = st.columns(len(compared_titles), gap="medium")
            for col, title in zip(compare_cols, compared_titles):
                profile = b["profiles"][title]
                rec = recommendation_by_title.get(title)
                with col:
                    skill_names = sorted(profile, key=lambda skill: -profile[skill])[:7]
                    skill_rows = "".join(f"<li>{escape(skill)}</li>" for skill in skill_names)
                    fit_line = (f"<p><strong>{rec['score']:.0f}%</strong> {escape(tr('career_preview_fit'))}</p>"
                                if rec else "")
                    st.markdown(
                        f"""<article class="career-compare" dir="{'rtl' if lang == 'ar' else 'ltr'}">
                          <div><h3>{escape(title)}</h3>{fit_line}<p>{int(counts.get(title, 0)):,} {escape(tr('paths_record_label'))}</p>
                          <ul>{skill_rows}</ul></div></article>""",
                        unsafe_allow_html=True,
                    )
            st.caption(f"{tr('paths_shared_skills')}: " + (", ".join(sorted(shared)) or "—"))

    # ---- P11: occupation brief (P10) — tasks / essential skills / tool gap
    with st.container(key="occupation_brief_block"):
        st.markdown(f"### {tr('occ_heading')}")
        mapping = svc.career_intel.mapping
        if not mapping:
            st.caption(tr("occ_no_mapping"))
        elif not sid:
            st.info(tr("assess_login_first"))
        else:
            titles = sorted((m.get("our_title") or key
                             for key, m in mapping.items()), key=str.lower)
            pick = st.selectbox(tr("occ_heading"), titles,
                                key=f"occ_pick_{sid_for_key}")
            try:
                brief = svc.occupation_brief(sid, pick)
            except ServiceError as e:
                show_error(e)
                brief = None
            if brief:
                occ = brief["occupation"]
                st.markdown(f"**{occ.get('onet_title') or pick}** · "
                            f"`{brief['soc_code']}` · {occ.get('confidence') or '-'}")
                if occ.get("description"):
                    st.caption(occ["description"])
                task_col, skill_col = st.columns(2, gap="large")
                with task_col:
                    st.caption(f"**{tr('occ_tasks')}**")
                    for i, task in enumerate(brief.get("tasks") or [], 1):
                        st.markdown(f"{i}. {task}")
                with skill_col:
                    st.caption(f"**{tr('occ_essential')}**")
                    ess = brief.get("essential_skills") or []
                    if ess:
                        st.dataframe(
                            [{"skill": s["name"],
                              tr("score_label"): s.get("importance"),
                              tr("level_label"): s.get("level")}
                             for s in ess],
                            width="stretch", hide_index=True)
                gap = brief.get("technology_gap") or {}
                st.markdown(f"**{tr('occ_gap_title')}** · "
                            f"{tr('occ_demanded')}: {gap.get('required_count', 0)}")
                matched = gap.get("matched") or []
                if matched:
                    chips = " ".join(
                        f"<span>{escape(m['tool'])} "
                        f"({escape(tr('occ_' + m['source']))}: {m['level']})</span>"
                        for m in matched)
                    st.markdown(f"{tr('occ_matched')}: <div class='career-card-skill-list'>"
                                f"{chips}</div>", unsafe_allow_html=True)
                missing = gap.get("missing") or []
                if missing:
                    with st.expander(f"{tr('occ_missing')} ({len(missing)})"):
                        st.caption(", ".join(missing))
                # P20: ESCO cross-reference — rendered ONLY on a literal
                # match (None otherwise) and always with attribution.
                esco_ref = brief.get("esco")
                if esco_ref:
                    head = esco_ref["preferredLabel"]
                    if esco_ref.get("isco_label"):
                        head += (f" · ISCO {esco_ref['isco_group']} — "
                                 f"{esco_ref['isco_label']}")
                    st.markdown(f"**{tr('occ_esco_title')}** · {escape(head)}")
                    if esco_ref["essential_skills"]:
                        with st.expander(
                                f"{tr('occ_esco_skills')} "
                                f"({esco_ref['essential_count']})"):
                            st.caption(", ".join(esco_ref["essential_skills"]))
                    st.caption(tr("occ_esco_source").format(
                        source=esco_ref["source"],
                        license=esco_ref["license"],
                        match=esco_ref["match"]))
                st.caption(tr("occ_hint"))

# ---------------------------------------------------------------------- plan
elif page == "plan":
    sid = current_student()
    if sid:
        latest = svc.latest_results(sid)
        roadmap_top = latest["recommendations"][0] if latest and latest["recommendations"] else None
        roadmap_target = (
            f"<p>{escape(roadmap_top['job_title'])} · {roadmap_top['score']:.0f}% {escape(tr('career_preview_fit'))}</p>"
            if roadmap_top else "")
        roadmap_readiness = f"{roadmap_top['coverage']:.0f}%" if roadmap_top else "—"
        st.markdown(
            f"""<section class="roadmap-hero" dir="{'rtl' if lang == 'ar' else 'ltr'}">
              <div><span class="section-kicker">{escape(tr('roadmap_eyebrow'))}</span>
                <h1>{escape(tr('roadmap_title'))}</h1><p>{escape(tr('roadmap_description'))}</p>{roadmap_target}</div>
              <div class="roadmap-hero-stat"><strong>{roadmap_readiness}</strong>
                <span>{escape(tr('dashboard_readiness'))}</span></div></section>""",
            unsafe_allow_html=True,
        )
        if not latest or not latest["recommendations"]:
            st.markdown(
                f"""<section class="roadmap-empty" dir="{'rtl' if lang == 'ar' else 'ltr'}">
                  <span>✳</span><h2>{escape(tr('roadmap_empty_title'))}</h2>
                  <p>{escape(tr('roadmap_empty_body'))}</p></section>""",
                unsafe_allow_html=True,
            )
            st.button(tr("go_to_results"), on_click=go_to, args=("skills",),
                      key=f"plan_cta_{sid}", type="primary")
        else:
            recs = latest["recommendations"]
            job = st.radio(tr("plan_for"), [r["job_title"] for r in recs], horizontal=True,
                           key=f"plan_job_{sid}")
            rec = next(r for r in recs if r["job_title"] == job)
            if rec["weak"]:
                st.caption(f"{tr('weak')}: " + ", ".join(
                    f"{w['skill']} ({w['level']}/5)" for w in rec["weak"]))
            progress = set(svc.db.get_learning_progress(sid))
            plan_skills = [item["skill"] for phase in rec["plan"] for item in phase]
            done_count = sum(skill in progress for skill in plan_skills)
            completion_ratio = done_count / len(plan_skills) if plan_skills else 0
            if plan_skills:
                st.progress(completion_ratio,
                            text=f"{tr('learning_progress')}: {done_count}/{len(plan_skills)}")
            else:
                st.success(tr("no_missing"))
            if rec["plan"]:
                st.caption(tr("phase_hint"))
            for n, phase in enumerate(rec["plan"], 1):
                with st.container(key=f"roadmap_phase_{n}"):
                    phase_label = tr("phase")
                    stage_ratio = sum(item["skill"] in progress for item in phase) / max(1, len(phase))
                    st.markdown(
                        f"""<div class="roadmap-phase-heading" dir="{'rtl' if lang == 'ar' else 'ltr'}">
                          <span>0{n}</span><div><h2>{escape(phase_label)} {n}</h2>
                            <small>{stage_ratio:.0%} · {escape(tr('roadmap_complete_label'))}</small></div></div>""",
                        unsafe_allow_html=True,
                    )
                    for item in phase:
                        skill = item["skill"]
                        importance = float(item["importance"])
                        skill_col, resource_col = st.columns([1.25, .75], vertical_alignment="center")
                        with skill_col:
                            st.markdown(
                                f"""<div class="roadmap-skill-item" dir="{'rtl' if lang == 'ar' else 'ltr'}">
                                  <strong>{escape(skill)}</strong><span>{escape(tr('posting_share'))}: {importance * 100:.0f}%</span>
                                  <small>{escape(tr('estimated_weeks'))}: {1 if importance >= .75 else 2} {escape(tr('weeks'))}</small>
                                </div>""",
                                unsafe_allow_html=True,
                            )
                            learned = st.checkbox(tr("i_learned_it"), value=skill in progress,
                                                  key=f"learned_{sid}_{skill}")
                            if learned != (skill in progress):
                                svc.db.set_learning_progress(sid, skill, learned)
                                svc.run_assessment(sid)
                                st.rerun()
                        with resource_col:
                            links = _resource_links(skill)
                            st.markdown(f"**{tr('free_resources')}**")
                            for label, url in links:
                                st.link_button(label, url, width="stretch")

# ----------------------------------------------------------------- dashboard
elif page == "dashboard":
    sid = current_student()
    if sid:
        stu = svc.db.get_student(sid)
        hist = svc.db.list_assessments(sid)
        skills = svc.db.get_student_skills(sid)
        learning_progress = set(svc.db.get_learning_progress(sid))
        latest = svc.latest_results(sid)
        latest_recs = latest["recommendations"] if latest else []
        latest_top = latest_recs[0] if latest_recs else None
        plan_skills = ([item["skill"] for phase in latest_top.get("plan", []) for item in phase]
                       if latest_top else [])
        plan_completed = sum(skill in learning_progress for skill in plan_skills)
        plan_percentage = (plan_completed / len(plan_skills) * 100) if plan_skills else 0
        proficiency_average = (sum(skills.values()) / len(skills)) if skills else 0

        with st.container(key="student_dashboard"):
            st.markdown(
                f"""<section class="dashboard-hero" dir="{'rtl' if lang == 'ar' else 'ltr'}">
                  <div class="dashboard-hero-copy"><span>{escape(tr('dashboard_greeting'))}</span>
                    <h1>{escape(stu['name'])}</h1><p>{escape(tr('dashboard_subtitle'))}</p>
                    <p>{escape(tr('major'))}: {escape(stu.get('major') or '—')} · {escape(tr('email'))}: {escape(stu.get('email') or '—')}</p></div>
                  <div class="dashboard-highlight"><span>{escape(tr('dashboard_hero_label'))}</span>
                    {f'<strong>{escape(latest_top["job_title"])}</strong><small>{latest_top["score"]:.0f}% · {escape(tr("career_preview_fit"))} · {escape(tr("dashboard_readiness"))}: {latest_top["coverage"]:.0f}%</small>' if latest_top else f'<strong>{escape(tr("dashboard_no_match"))}</strong>'}
                  </div></section>""",
                unsafe_allow_html=True,
            )
            stat_strip = "".join(
                f"<article class='dashboard-overview-item'><span>{escape(label)}</span><strong>{escape(value)}</strong></article>"
                for label, value in [
                    (tr("dashboard_skill_total"), f"{len(skills):,}"),
                    (tr("dashboard_assessments_total"), f"{len(hist):,}"),
                    (tr("dashboard_learning_total"), f"{len(learning_progress):,}"),
                    (tr("dashboard_profile_strength"), f"{proficiency_average:.1f}/5" if skills else "—"),
                ])
            dashboard_direction = "rtl" if lang == "ar" else "ltr"
            st.markdown(f'<div class="dashboard-overview" dir="{dashboard_direction}">{stat_strip}</div>',
                        unsafe_allow_html=True)

            chart_col, activity_col = st.columns([1.15, .85], gap="large")
            with chart_col:
                with st.container(key="dashboard_skills_panel"):
                    st.markdown(f'<h2>{escape(tr("dashboard_skill_overview"))}</h2>',
                                unsafe_allow_html=True)
                    if skills:
                        skill_rows = sorted(skills.items(), key=lambda item: (-item[1], item[0]))[:12]
                        skill_df = pd.DataFrame({"skill": [item[0] for item in skill_rows],
                                                 "level": [item[1] for item in skill_rows]})
                        skill_fig = px.bar(skill_df, x="level", y="skill", orientation="h",
                                           range_x=[0, 5], color="level",
                                           color_continuous_scale=["#7cced6", "#4a77d5"],
                                           labels={"skill": tr("stat_skills"), "level": tr("level")})
                        skill_fig.update_layout(height=max(290, 25 * len(skill_rows) + 80),
                                                margin={"l": 10, "r": 12, "t": 10, "b": 10},
                                                coloraxis_showscale=False, paper_bgcolor="rgba(0,0,0,0)",
                                                plot_bgcolor="rgba(0,0,0,0)")
                        skill_fig.update_xaxes(dtick=1, gridcolor="rgba(130,150,175,.16)")
                        skill_fig.update_yaxes(autorange="reversed", automargin=True)
                        st.plotly_chart(skill_fig, width="stretch", config={"displayModeBar": False})
                    else:
                        st.info(tr("dashboard_no_match"))
                        st.button(tr("dashboard_update_skills"), on_click=go_to, args=("skills",),
                                  key=f"dashboard_add_skills_{sid}")

            with activity_col:
                with st.container(key="dashboard_careers_panel"):
                    st.markdown(f'<h2>{escape(tr("dashboard_career_paths"))}</h2>', unsafe_allow_html=True)
                    if latest_recs:
                        career_rows = "".join(
                            f"<div class='dashboard-career-row'><span>0{index}</span><div><strong>{escape(rec['job_title'])}</strong><small>{escape(tr('missing'))}: {escape(', '.join(item['skill'] for item in rec.get('missing', [])[:3]) or tr('no_missing'))}</small></div><b>{rec['score']:.0f}%</b></div>"
                            for index, rec in enumerate(latest_recs[:3], start=1))
                        st.markdown(f'<div class="dashboard-career-list">{career_rows}</div>',
                                    unsafe_allow_html=True)
                        st.button(tr("dashboard_review"), on_click=go_to, args=("results",),
                                  key=f"dashboard_review_results_{sid}")
                    else:
                        st.info(tr("dashboard_no_match"))
                        st.button(tr("go_to_results"), on_click=go_to, args=("skills",),
                                  key=f"dashboard_first_assessment_{sid}")

                with st.container(key="dashboard_progress_panel"):
                    st.markdown(f'<h2>{escape(tr("dashboard_learning_progress"))}</h2>',
                                unsafe_allow_html=True)
                    if plan_skills:
                        st.markdown(
                            f"""<div class="dashboard-progress-line"><span>{escape(tr('roadmap_complete_label'))}</span>
                              <strong>{plan_completed} / {len(plan_skills)}</strong><i><b style="width:{plan_percentage:.1f}%"></b></i></div>""",
                            unsafe_allow_html=True,
                        )
                        upcoming = [skill for skill in plan_skills if skill not in learning_progress][:4]
                        if upcoming:
                            st.caption(tr("phase_hint") + ": " + " · ".join(upcoming))
                        st.button(tr("view_plan"), on_click=go_to, args=("plan",),
                                  key=f"dashboard_open_plan_{sid}")
                    else:
                        st.info(tr("dashboard_no_learning"))
                        st.button(tr("view_plan"), on_click=go_to, args=("plan",),
                                  key=f"dashboard_open_empty_plan_{sid}")

            with st.container(key="dashboard_history_panel"):
                st.markdown(f'<h2>{escape(tr("dashboard_recent_activity"))}</h2>', unsafe_allow_html=True)
                if hist:
                    history_rows = []
                    for assessment in reversed(hist[-5:]):
                        best_job = assessment.get("best_job") or "—"
                        score = assessment.get("best_score")
                        score_text = "—" if score is None else f"{float(score):.0f}%"
                        history_rows.append(
                            f"<div class='dashboard-history-row'><div><strong>{escape(best_job)}</strong><br><small>{escape(str(assessment.get('created_at') or '—'))}</small></div><em>{score_text}</em></div>")
                    st.markdown(f'<div class="dashboard-history">{"".join(history_rows)}</div>',
                                unsafe_allow_html=True)
                    score_history = pd.DataFrame(
                        [{"created_at": item.get("created_at"), "best_score": item.get("best_score")}
                         for item in hist if item.get("best_score") is not None])
                    if not score_history.empty:
                        history_fig = px.line(
                            score_history, x="created_at", y="best_score", markers=True,
                            range_y=[0, 100], labels={"created_at": tr("date"),
                                                     "best_score": tr("score")})
                        history_fig.update_traces(line_color="#43c5d6", marker_color="#5f75db")
                        history_fig.update_layout(height=220, margin={"l": 10, "r": 10, "t": 15, "b": 10},
                                                  paper_bgcolor="rgba(0,0,0,0)",
                                                  plot_bgcolor="rgba(0,0,0,0)")
                        history_fig.update_xaxes(gridcolor="rgba(130,150,175,.12)")
                        history_fig.update_yaxes(gridcolor="rgba(130,150,175,.16)")
                        st.plotly_chart(history_fig, width="stretch",
                                        config={"displayModeBar": False})
                else:
                    st.info(tr("no_history"))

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
            pwd = st.text_input(tr("admin_password"), type="password", key="admin_password_input",
                                placeholder=tr("input_placeholder"))
            if st.button(tr("login"), key="admin_login"):
                try:
                    if svc.admin_login(pwd, configured_hash):
                        st.session_state.is_admin = True
                        st.rerun()
                    else:
                        st.error(tr("wrong_password"))
                except ServiceError as e:
                    show_error(e)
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
                            width="stretch")
        if svc.model_ready:
            st.subheader(tr("model_perf"))
            ov = svc.overview()   # only the home branch defines it; admin must not depend on it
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
            st.dataframe(mt, width="stretch", hide_index=True)
            try:
                df = analysis.load_clean()
                st.subheader(tr("data_analysis"))
                st.plotly_chart(analysis.job_distribution_fig(df, lang), width="stretch")
                st.plotly_chart(analysis.top_skills_fig(df, lang=lang), width="stretch")
                st.plotly_chart(analysis.heatmap_fig(df, lang), width="stretch")
            except FileNotFoundError:
                pass

        # ---- P13: question-bank review gate (UI over src/review.py)
        st.subheader(tr("review_heading"))
        st.caption(tr("review_hint"))
        flash = st.session_state.pop("review_flash", None)
        if flash:
            st.success(flash)
        rr1, rr2 = st.columns([3, 1])
        review_status = rr1.selectbox(
            tr("review_filter"), ["all", "draft", "approved"],
            key="review_status_filter",
            format_func=lambda s: tr(f"review_status_{s}"))
        if rr2.button(tr("review_run"), key="review_run_btn",
                      type="primary"):
            try:
                st.session_state["review_result"] = svc.review_bank(
                    status=review_status)
            except ServiceError as e:
                show_error(e)
        result = st.session_state.get("review_result")
        if result is None:
            st.caption(tr("review_never_run"))
        else:
            rc1, rc2, rc3 = st.columns(3)
            rc1.metric(tr("review_total"), result["total"])
            rc2.metric(tr("review_issues"), result["with_issues"])
            rc3.metric(tr("review_approved_count"), result["approved"])
            table = pd.DataFrame({
                tr("review_qkey"): [i["question_key"] for i in result["items"]],
                tr("review_qtype"): [i["question_type"]
                                     for i in result["items"]],
                tr("review_difficulty"): [i["difficulty"]
                                          for i in result["items"]],
                tr("review_status_col"): [i["validation_status"]
                                          for i in result["items"]],
                tr("review_check"): ["✅" if i["ok"] else "❌"
                                     for i in result["items"]],
                tr("review_issues_col"): ["; ".join(i["issues"])
                                          for i in result["items"]],
            })
            st.dataframe(table, width="stretch", hide_index=True)
            with st.expander(tr("review_items")):
                for item in result["items"]:
                    st.code(item["printable"], language=None)
            if result["with_issues"]:
                st.error(tr("review_blocked"))
            else:
                # two-step gate: automated self-check (done) + a human
                # explicitly confirming they READ the items
                confirmed = st.checkbox(tr("review_confirm"),
                                        key="review_confirm_box")
                if st.button(tr("review_approve"), key="review_approve_btn",
                             type="primary", disabled=not confirmed):
                    try:
                        outcome = svc.approve_bank()
                        st.session_state.pop("review_result", None)
                        st.session_state["review_flash"] = (
                            f"{tr('review_approved')}: "
                            f"{outcome['approved']}")
                        st.rerun()
                    except ServiceError as e:
                        st.error(tr("review_refused"))
                        st.caption(str(e))

        # ---- P15: question-bank editing (create / update / delete)
        st.subheader(tr("bank_heading"))
        st.caption(tr("bank_hint"))
        bank_flash = st.session_state.pop("bank_flash", None)
        if bank_flash:
            st.success(bank_flash)
        bank_items = svc.bank_list()
        bank_by_key = {i["question_key"]: i for i in bank_items}
        bk1, bk2 = st.columns([4, 1])
        selected_q = bk1.selectbox(
            tr("bank_select"), list(bank_by_key), key="bank_select_q",
            format_func=lambda k: (f"{k} · {bank_by_key[k]['question_type']} · "
                                   f"d{bank_by_key[k]['difficulty']} · "
                                   f"{bank_by_key[k]['validation_status']}"))
        bank_meta = bank_by_key[selected_q]
        if bank_meta["validation_status"] in ("approved", "reviewed"):
            st.warning(tr("bank_reset_warning"))
        if bank_meta["times_asked"]:
            st.caption(tr("bank_served").format(n=bank_meta["times_asked"]))
        bank_q = svc.bank_get(selected_q)
        with st.form(key=f"bank_form_{selected_q}"):
            bank_stem = st.text_area(
                tr("bank_stem"), value=bank_q["stem"].get("en", ""),
                height=150, key=f"bank_stem_{selected_q}")
            bank_diff = st.selectbox(
                tr("bank_difficulty"), [1, 2, 3, 4],
                index=int(bank_q["difficulty"]) - 1,
                key=f"bank_diff_{selected_q}")
            bank_payload = st.text_area(
                tr("bank_payload"),
                value=json.dumps(bank_q["payload"], indent=2,
                                 ensure_ascii=False),
                height=260, key=f"bank_payload_{selected_q}")
            bank_saved = st.form_submit_button(tr("bank_save"),
                                               type="primary")
        if bank_saved:
            try:
                parsed = json.loads(bank_payload)
            except ValueError:
                st.error(tr("bank_bad_json"))
            else:
                try:
                    outcome = svc.bank_update(
                        selected_q, stem_en=bank_stem,
                        difficulty=bank_diff, payload=parsed)
                    st.session_state["bank_flash"] = (
                        f"{tr('bank_saved')} · {outcome['question_key']} · "
                        f"v{outcome['version']} · "
                        f"{outcome['status_before']} → "
                        f"{outcome['status_after']}")
                    st.rerun()
                except ServiceError as e:
                    show_error(e)
        bd1, bd2 = st.columns([4, 1])
        bank_confirmed = bd1.checkbox(tr("bank_delete_confirm"),
                                      key="bank_delete_box")
        if bd2.button(tr("bank_delete"), key="bank_delete_btn",
                      disabled=not bank_confirmed):
            try:
                outcome = svc.bank_delete(selected_q)
                st.session_state["bank_flash"] = tr("bank_deleted").format(
                    key=outcome["deleted"])
                st.rerun()
            except ServiceError as e:
                show_error(e)

        with st.expander(tr("bank_create_toggle")):
            st.caption(tr("bank_prefixes") + " " + ", ".join(
                sorted({i["sub_skill_key"] for i in bank_items})))
            cc1, cc2, cc3 = st.columns([2, 2, 1])
            new_key = cc1.text_input(tr("bank_new_key"),
                                     key="bank_new_key_input",
                                     placeholder="PY-01-q-0032")
            new_type = cc2.selectbox(
                tr("bank_new_type"), list(GRADABLE_TYPES),
                key="bank_new_type_input",
                format_func=lambda t: tr(f"qtype_{t}"))
            new_diff = cc3.selectbox(tr("bank_difficulty"), [1, 2, 3, 4],
                                     key="bank_new_diff_input")
            new_stem = st.text_area(tr("bank_stem"), key="bank_new_stem_input",
                                    height=120)
            new_payload = st.text_area(
                tr("bank_payload"), key="bank_new_payload_input", height=200,
                placeholder='{"options": [...], "answer": "..."}')
            if st.button(tr("bank_create"), key="bank_create_btn",
                         type="primary"):
                try:
                    parsed = json.loads(new_payload)
                except ValueError:
                    st.error(tr("bank_bad_json"))
                else:
                    try:
                        outcome = svc.bank_create(
                            question_key=new_key.strip(),
                            question_type=new_type, difficulty=new_diff,
                            stem_en=new_stem, payload=parsed)
                        st.session_state["bank_flash"] = (
                            f"{tr('bank_created')} · "
                            f"{outcome['question_key']} · "
                            f"{outcome['sub_skill_key']} · draft")
                        st.rerun()
                    except ServiceError as e:
                        show_error(e)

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
