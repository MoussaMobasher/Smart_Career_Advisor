"""Phase 4: train, compare and save Machine Learning models."""
import json
import hashlib
import sys
from datetime import datetime
from pathlib import Path

import joblib
import pandas as pd
from sklearn.feature_extraction.text import CountVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, classification_report, f1_score, precision_score, recall_score
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.naive_bayes import BernoulliNB
from sklearn.pipeline import Pipeline
from sklearn.tree import DecisionTreeClassifier
from sklearn.ensemble import RandomForestClassifier

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import (MODEL_FILE, OUTPUTS_DIR, PROCESSED_FILE, PROFILE_SIZE,  # noqa: E402
                    RANDOM_STATE, REPORT_FILE)
from src.utils import split_skills  # noqa: E402


def make_vectorizer():
    # Each skill is one binary feature: the student either has it or not.
    return CountVectorizer(tokenizer=split_skills, token_pattern=None,
                           lowercase=False, binary=True)


def candidate_models():
    return {
        "Decision Tree": DecisionTreeClassifier(max_depth=20, random_state=RANDOM_STATE),
        "Random Forest": RandomForestClassifier(n_estimators=200, n_jobs=-1, random_state=RANDOM_STATE),
        "Logistic Regression": LogisticRegression(max_iter=2000),
        "Naive Bayes": BernoulliNB(),
    }


def build_profiles(df):
    """For each job: {skill: share of postings that list it}, top PROFILE_SIZE."""
    profiles, counts = {}, {}
    for job, group in df.groupby("job_title"):
        n = len(group)
        shares = group["skills"].str.split("|").explode().value_counts() / n
        profiles[job] = {k: round(float(v), 4) for k, v in shares.head(PROFILE_SIZE).items()}
        counts[job] = int(n)
    return profiles, counts


def run():
    if not PROCESSED_FILE.exists():
        raise FileNotFoundError("Run data processing first: python run_pipeline.py")
    df = pd.read_csv(PROCESSED_FILE)
    X, y = df["skills"].reset_index(drop=True), df["job_title"].reset_index(drop=True)
    groups = X.map(lambda value: hashlib.sha256(
        "|".join(sorted(split_skills(value))).encode("utf-8")).hexdigest())
    per_class_groups = pd.DataFrame({"job": y, "group": groups}).groupby("job")["group"].nunique()
    n_splits = min(5, int(per_class_groups.min()))
    if n_splits < 2:
        raise ValueError("Grouped evaluation needs at least two distinct skill sets per job title.")
    cv = StratifiedGroupKFold(n_splits=n_splits, shuffle=True, random_state=RANDOM_STATE)
    print(f"Grouped evaluation: {n_splits} folds | {len(X)} postings | {y.nunique()} jobs")

    results, oof_predictions = [], {}
    for name, clf in candidate_models().items():
        fold_rows, actual, predicted = [], [], []
        for train_idx, test_idx in cv.split(X, y, groups):
            pipe = Pipeline([("vec", make_vectorizer()), ("clf", clf.__class__(**clf.get_params()))])
            pipe.fit(X.iloc[train_idx], y.iloc[train_idx])
            pred = pipe.predict(X.iloc[test_idx])
            actual.extend(y.iloc[test_idx].tolist())
            predicted.extend(pred.tolist())
            fold_rows.append({
                "accuracy": accuracy_score(y.iloc[test_idx], pred),
                "precision_macro": precision_score(y.iloc[test_idx], pred, average="macro", zero_division=0),
                "recall_macro": recall_score(y.iloc[test_idx], pred, average="macro", zero_division=0),
                "f1_macro": f1_score(y.iloc[test_idx], pred, average="macro", zero_division=0),
            })
        row = {"model": name}
        for metric in ("accuracy", "precision_macro", "recall_macro", "f1_macro"):
            vals = [r[metric] for r in fold_rows]
            row[metric] = float(pd.Series(vals).mean())
            row[metric + "_std"] = float(pd.Series(vals).std(ddof=1))
        results.append(row)
        oof_predictions[name] = (actual, predicted)
        print(f"  {name:<20} acc={row['accuracy']:.3f} ± {row['accuracy_std']:.3f}  "
              f"f1_macro={row['f1_macro']:.3f} ± {row['f1_macro_std']:.3f}")

    table = pd.DataFrame(results).sort_values("f1_macro", ascending=False).reset_index(drop=True)
    table.to_csv(OUTPUTS_DIR / "model_comparison.csv", index=False)
    best_name = table.loc[0, "model"]
    print(f"\nBest model: {best_name}")

    best_actual, best_predicted = oof_predictions[best_name]
    report = classification_report(best_actual, best_predicted, zero_division=0)
    (OUTPUTS_DIR / "classification_report.txt").write_text(report, encoding="utf-8")

    # Refit the winner on ALL data for the final saved model
    final = Pipeline([("vec", make_vectorizer()), ("clf", candidate_models()[best_name])])
    final.fit(X, y)

    profiles, job_counts = build_profiles(df)
    data_source = "unknown"
    if REPORT_FILE.exists():
        data_source = json.loads(REPORT_FILE.read_text(encoding="utf-8")).get("data_source", "unknown")

    bundle = {
        "pipeline": final,
        "best_model": best_name,
        "metrics": table.to_dict("records"),
        "eval_metrics": table.to_dict("records"),
        "evaluation_method": f"{n_splits}-fold StratifiedGroupKFold by skill-set fingerprint (mean and std)",
        "profiles": profiles,
        "job_counts": job_counts,
        "all_skills": sorted(final.named_steps["vec"].vocabulary_.keys()),
        "skill_counts": {k: int(v) for k, v in
                         df["skills"].str.split("|").explode().value_counts().items()},
        "data_source": data_source,
        "trained_at": datetime.now().isoformat(timespec="seconds"),
    }
    joblib.dump(bundle, MODEL_FILE)
    print(f"Model saved: {MODEL_FILE}")

    # Refit model is distinct from the grouped estimates above.
    # Quick test on brand-new skill sets
    print("\nSanity test on new inputs:")
    for sample in ["python|sql|pandas|statistics", "html|css|javascript|react"]:
        proba = final.predict_proba([sample])[0]
        top = sorted(zip(final.classes_, proba), key=lambda p: -p[1])[:3]
        print(f"  {sample} -> " + ", ".join(f"{j} ({p:.0%})" for j, p in top))
    return bundle


if __name__ == "__main__":
    run()
