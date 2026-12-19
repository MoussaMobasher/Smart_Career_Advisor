"""Phase 3: exploratory analysis + charts (saved to outputs/)."""
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import OUTPUTS_DIR, PROCESSED_FILE  # noqa: E402
from src.translations import t  # noqa: E402


def load_clean():
    if not PROCESSED_FILE.exists():
        raise FileNotFoundError("Run data processing first: python run_pipeline.py")
    return pd.read_csv(PROCESSED_FILE)


def job_counts(df):
    return df["job_title"].value_counts().rename_axis("job_title").reset_index(name="postings")


def skill_counts(df):
    s = df["skills"].str.split("|").explode()
    return s.value_counts().rename_axis("skill").reset_index(name="count")


def skill_job_matrix(df, top_skills=20, top_jobs=12):
    """Share (0-1) of postings of each job that list each skill."""
    top_s = skill_counts(df).head(top_skills)["skill"].tolist()
    top_j = job_counts(df).head(top_jobs)["job_title"].tolist()
    rows = {}
    for job in top_j:
        sub = df[df["job_title"] == job]["skills"].str.split("|")
        n = len(sub)
        exploded = sub.explode().value_counts()
        rows[job] = [exploded.get(s, 0) / n for s in top_s]
    return pd.DataFrame(rows, index=top_s).T


def job_distribution_fig(df, lang="en"):
    import plotly.express as px
    d = job_counts(df).head(20)
    fig = px.bar(d, x="postings", y="job_title", orientation="h", title=t(lang, "chart_job_distribution"))
    return fig.update_yaxes(autorange="reversed", dtick=1).update_layout(height=max(320, 28 * len(d) + 120))


def top_skills_fig(df, n=20, lang="en"):
    import plotly.express as px
    d = skill_counts(df).head(n)
    fig = px.bar(d, x="count", y="skill", orientation="h", title=t(lang, "chart_top_skills"))
    return fig.update_yaxes(autorange="reversed", dtick=1).update_layout(height=max(320, 28 * len(d) + 120))


def heatmap_fig(df, lang="en"):
    import plotly.express as px
    m = skill_job_matrix(df)
    return px.imshow(m, aspect="auto", color_continuous_scale="Blues",
                     title=t(lang, "chart_skill_demand"),
                     labels=dict(color=t(lang, "posting_share")))


def run():
    df = load_clean()
    jc, sc, mat = job_counts(df), skill_counts(df), skill_job_matrix(df)
    jc.to_csv(OUTPUTS_DIR / "job_distribution.csv", index=False)
    sc.to_csv(OUTPUTS_DIR / "skill_counts.csv", index=False)
    mat.to_csv(OUTPUTS_DIR / "skill_job_matrix.csv")

    summary = {
        "rows": int(len(df)),
        "job_titles": int(df["job_title"].nunique()),
        "unique_skills": int(len(sc)),
        "avg_skills_per_posting": round(float(df["n_skills"].mean()), 2),
        "top_5_jobs": jc.head(5).to_dict("records"),
        "top_10_skills": sc.head(10).to_dict("records"),
    }
    (OUTPUTS_DIR / "analysis_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    try:
        job_distribution_fig(df).write_html(OUTPUTS_DIR / "job_distribution.html")
        top_skills_fig(df).write_html(OUTPUTS_DIR / "top_skills.html")
        heatmap_fig(df).write_html(OUTPUTS_DIR / "skill_job_heatmap.html")
        print("Charts saved to outputs/*.html")
    except ImportError:
        print("plotly not installed: charts skipped (CSV/JSON results still saved).")

    print("Analysis summary:")
    print(json.dumps(summary, indent=2))
    return summary


if __name__ == "__main__":
    run()
