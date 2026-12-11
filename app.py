"""Phase 8-9: Streamlit interface for Smart Career Advisor."""
import importlib
import sys
from pathlib import Path

import pandas as pd
import plotly.express as px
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

from config import ADMIN_PASSWORD  # noqa: E402
from src import analysis
from src.services import CareerService, ServiceError
from src.translations import INTERESTS, MAJORS, interest_label, t

st.set_page_config(page_title="Smart Career Advisor", page_icon="🎯", layout="wide")

PAGES = ["home", "register", "skills", "interests", "results",
         "paths", "plan", "dashboard", "admin"]


@st.cache_resource
def get_service(version):
    return CareerService()          # rebuilt whenever the code version changes


svc = get_service(_code_version())


def go_to(page_key):
    """Button callback: jump to another page (also moves the sidebar selection)."""
    st.session_state["page"] = page_key


# ------------------------------------------------------------ sidebar / state
st.session_state.setdefault("student_id", None)
st.session_state.setdefault("is_admin", False)

with st.sidebar:
    lang_label = st.selectbox("Language / اللغة", ["العربية", "English"], key="lang_choice")
    lang = "ar" if lang_label == "العربية" else "en"
    st.title("🎯 " + t(lang, "app_title"))
    page = st.radio(t(lang, "nav"), PAGES, format_func=lambda p: t(lang, "p_" + p), key="page")
    if st.session_state.student_id:
        stu = svc.db.get_student(st.session_state.student_id)
        if stu:
            st.caption(f"{t(lang, 'current_student')}: **{stu['name']}**")
            if st.button(t(lang, "logout"), key="student_logout"):
                st.session_state.student_id = None
                st.rerun()

RTL_CSS = ("<style>"
           ".stApp, [data-testid='stSidebar'] {direction: rtl; text-align: right;}"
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
            "password_mismatch", "email_gmail_rule")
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
    st.title("🎯 " + tr("app_title"))
    st.write(tr("tagline"))
    demo_banner()

    # Call-to-action: goes to skills if the student is signed in, otherwise to sign-up
    signed_in = bool(st.session_state.student_id and svc.db.get_student(st.session_state.student_id))
    st.button(tr("cta_continue") if signed_in else tr("cta_start"), type="primary",
              on_click=go_to, args=("skills" if signed_in else "register",), key="cta_button")
    st.caption(tr("cta_hint"))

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
    r2[1].metric(tr("best_accuracy"), f"{ov['best_accuracy'] * 100:.1f}%")
    r2[2].metric(tr("best_f1"), f"{ov['best_f1'] * 100:.1f}%")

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
        if submitted:
            major_en = custom_major.strip() or MAJORS[majors.index(major)][0]
            try:
                # the service checks: name, email, password match + length, duplicate email
                student = svc.register_student(name, email, pw, major_en, lang,
                                               password_confirm=pw2)
                st.session_state.student_id = student["id"]
                st.success(f"{tr('account_created')} {student['name']} ✅")
            except ServiceError as e:
                show_error(e)
            except Exception as e:  # noqa: BLE001
                st.error(f"{tr('unexpected_error')}: {e}")

    with tab_login:
        with st.form("login_form"):
            l_email = st.text_input(tr("email"), key="login_email")
            l_pw = st.text_input(tr("password"), type="password", key="login_pw")
            l_submit = st.form_submit_button(tr("login"))
        if l_submit:
            try:
                student = svc.login(l_email, l_pw)
                st.session_state.student_id = student["id"]
                st.success(f"{tr('signed_in')} {student['name']} ✅")
            except ServiceError as e:
                show_error(e)
            except Exception as e:  # noqa: BLE001
                st.error(f"{tr('unexpected_error')}: {e}")

# -------------------------------------------------------------------- skills
elif page == "skills":
    st.header(tr("p_skills"))
    sid = current_student()
    if sid:
        saved = svc.db.get_student_skills(sid)
        counts = svc.bundle.get("skill_counts", {})          # most demanded skills first
        options = sorted(svc.bundle["all_skills"], key=lambda k: (-counts.get(k, 0), k))
        chosen = st.multiselect(tr("choose_skills"), options,
                                default=[k for k in options if k in saved])
        all_chosen = chosen
        levels = {}
        if all_chosen:
            st.caption(tr("rate_levels"))
            cols = st.columns(3)
            for i, skill in enumerate(all_chosen):
                with cols[i % 3]:
                    levels[skill] = st.slider(skill, 1, 5, int(saved.get(skill, 3)), key=f"lvl_{skill}")
        if st.button(tr("save"), key="save_skills"):
            try:
                svc.save_skills(sid, levels)
                st.success(tr("skills_saved"))
            except ServiceError as e:
                show_error(e)
            except Exception as e:  # noqa: BLE001
                st.error(f"{tr('unexpected_error')}: {e}")

# ----------------------------------------------------------------- interests
elif page == "interests":
    st.header(tr("p_interests"))
    sid = current_student()
    if sid:
        saved = svc.db.get_student_interests(sid)
        keys = list(INTERESTS.keys())
        chosen = st.multiselect(tr("choose_interests"), keys, default=[k for k in saved if k in keys],
                                format_func=lambda k: interest_label(k, lang))
        if st.button(tr("save"), key="save_interests"):
            try:
                svc.save_interests(sid, chosen)
                st.success(tr("interests_saved"))
            except ServiceError as e:
                show_error(e)

# ------------------------------------------------------------------- results
elif page == "results":
    st.header(tr("p_results"))
    demo_banner()
    sid = current_student()
    if sid:
        if st.button(tr("run"), type="primary"):
            try:
                with st.spinner("..."):
                    svc.run_assessment(sid)
            except ServiceError as e:
                show_error(e)
            except Exception as e:  # noqa: BLE001
                st.error(f"{tr('unexpected_error')}: {e}")
        latest = svc.latest_results(sid)
        if not latest:
            st.info(tr("no_results"))
        else:
            recs = latest["recommendations"]
            st.subheader(tr("top3"))
            st.caption(tr("formula"))
            if recs and max(r["coverage"] for r in recs) < 15:
                st.warning(tr("low_match"))
            if recs and recs[0].get("unknown_skills"):
                st.caption(f"{tr('unknown_skills')}: {', '.join(recs[0]['unknown_skills'])}")
            for i, r in enumerate(recs, 1):
                with st.container(border=True):
                    a, b = st.columns([3, 1])
                    a.subheader(f"#{i}  {r['job_title']}")
                    b.metric(tr("score"), f"{r['score']:.0f}%")
                    st.progress(min(max(r["score"] / 100, 0.0), 1.0))
                    m1, m2, m3 = st.columns(3)
                    m1.metric(tr("coverage"), f"{r['coverage']:.0f}%")
                    m2.metric(tr("model_match"), f"{r['model_prob']:.0f}%")
                    m3.metric(tr("interest_match"),
                              "-" if r["interest_fit"] is None else f"{r['interest_fit']:.0f}%")
                    st.markdown(f"**{tr('matched')}:** " + (", ".join(m["skill"] for m in r["matched"]) or "-"))
                    if r["missing"]:
                        st.markdown(f"**{tr('missing')}:** " + ", ".join(m["skill"] for m in r["missing"][:8]))
                    else:
                        st.success(tr("no_missing"))
            st.plotly_chart(score_chart(recs), use_container_width=True)

# --------------------------------------------------------------------- paths
elif page == "paths":
    st.header(tr("p_paths"))
    demo_banner()
    b = svc.bundle
    job = st.selectbox(tr("select_job"), sorted(b["profiles"]))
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
            st.info(tr("no_plan"))
        else:
            recs = latest["recommendations"]
            job = st.radio(tr("plan_for"), [r["job_title"] for r in recs], horizontal=True)
            rec = next(r for r in recs if r["job_title"] == job)
            st.progress(min(max(rec["coverage"] / 100, 0.0), 1.0), text=f"{tr('coverage')}: {rec['coverage']:.0f}%")
            if rec["weak"]:
                st.markdown(f"**{tr('weak')}:** " + ", ".join(f"{w['skill']} ({w['level']}/5)" for w in rec["weak"]))
            if not rec["plan"]:
                st.success(tr("no_missing"))
            st.caption(tr("phase_hint"))
            for n, phase in enumerate(rec["plan"], 1):
                with st.container(border=True):
                    st.markdown(f"**{tr('phase')} {n}**")
                    for item in phase:
                        st.progress(min(item["importance"], 1.0),
                                    text=f"{item['skill']}  ({item['importance'] * 100:.0f}%)")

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
            st.info(tr("no_history"))

# --------------------------------------------------------------------- admin
elif page == "admin":
    st.header(tr("p_admin"))
    if not st.session_state.is_admin:
        pwd = st.text_input(tr("admin_password"), type="password")
        if st.button(tr("login")):
            if pwd == ADMIN_PASSWORD:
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
            st.caption(f"{tr('data_source')}: {svc.bundle.get('data_source')}")
            mt = pd.DataFrame(svc.bundle["metrics"])
            mt = pd.DataFrame({
                tr("model_name"): mt["model"],
                tr("best_accuracy"): (mt["accuracy"] * 100).round(1),
                "Precision": (mt["precision_macro"] * 100).round(1),
                "Recall": (mt["recall_macro"] * 100).round(1),
                tr("best_f1"): (mt["f1_macro"] * 100).round(1),
            })
            st.dataframe(mt, use_container_width=True, hide_index=True)
            try:
                df = analysis.load_clean()
                st.subheader(tr("data_analysis"))
                st.plotly_chart(analysis.job_distribution_fig(df), use_container_width=True)
                st.plotly_chart(analysis.top_skills_fig(df), use_container_width=True)
                st.plotly_chart(analysis.heatmap_fig(df), use_container_width=True)
            except FileNotFoundError:
                pass
        st.subheader(tr("all_students"))
        students = svc.db.list_students()
        if students:
            st.dataframe(pd.DataFrame(students), use_container_width=True, hide_index=True)
            del_id = st.number_input(tr("delete_student"), min_value=0, step=1)
            if st.button(tr("delete")) and del_id:
                if svc.delete_student(int(del_id)):
                    if st.session_state.student_id == int(del_id):
                        st.session_state.student_id = None
                    st.success(tr("deleted"))
                    st.rerun()
        else:
            st.info(tr("no_students"))
