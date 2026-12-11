"""Phase 5: the recommendation engine.

Compatibility score for each job (0-100):
    60% skill match  : sum(share(skill) * level/5 over skills you have)
                       / sum(share(skill) over the job's key skills)
    30% model fit    : ML probability of the job / highest probability
    10% interest fit : share of your interests/major that match the job
If the student gave no interests, the weights are re-normalised.
"""
import math
import re
import sys
from pathlib import Path

import joblib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import (MODEL_FILE, TOP_N, WEIGHT_COVERAGE, WEIGHT_INTEREST,  # noqa: E402
                    WEIGHT_MODEL)
from src.data_processing import normalize_skill  # noqa: E402
from src.translations import interest_keywords  # noqa: E402
from src.utils import split_skills  # noqa: E402,F401  (needed to unpickle)


class ModelNotReady(Exception):
    pass


def load_bundle():
    if not MODEL_FILE.exists():
        raise ModelNotReady("Model file not found. Run: python run_pipeline.py")
    return joblib.load(MODEL_FILE)


def _contains(text, keyword):
    return re.search(rf"(?<![a-z0-9]){re.escape(keyword)}(?![a-z0-9])", text) is not None


class Recommender:
    def __init__(self, bundle=None):
        self.bundle = bundle or load_bundle()
        self.pipeline = self.bundle["pipeline"]
        self.profiles = self.bundle["profiles"]
        self.known_skills = set(self.bundle["all_skills"])
        self.classes = list(self.pipeline.classes_)

    # ---------------------------------------------------------------
    def _relevance(self, job, interests, major):
        """Share of the student's interests that match the job. The study major
        only counts when it matches (it never lowers the score)."""
        groups = [interest_keywords(k) for k in (interests or []) if k]
        major_words = []
        if major:
            major_words = [w for w in re.findall(r"[a-z0-9+#]{3,}", major.lower())
                           if w not in {"and", "the", "other", "science", "engineering"}]
        if not groups and not major_words:
            return None
        top_skills = list(self.profiles[job].keys())[:10]
        text = (job + " " + " ".join(top_skills)).lower()
        hits = sum(1 for g in groups if any(_contains(text, kw) for kw in g))
        total = len(groups)
        if major_words and any(_contains(text, w) for w in major_words):
            hits += 1
            total += 1
        return hits / total if total else None

    @staticmethod
    def _plan(missing):
        """Split missing skills (already sorted by importance) into 3 phases."""
        if not missing:
            return []
        size = math.ceil(len(missing) / 3)
        return [missing[i:i + size] for i in range(0, len(missing), size)]

    # ---------------------------------------------------------------
    def recommend(self, skills, interests=None, major="", top_n=TOP_N):
        """skills: {skill_name: level 1-5}. Returns a list of dicts (best first)."""
        if not skills:
            raise ValueError("At least one skill is required.")
        clean = {}
        for name, level in skills.items():
            n = normalize_skill(name)
            if n:
                clean[n] = max(1, min(5, int(level)))
        if not clean:
            raise ValueError("None of the skills are valid.")

        unknown = sorted(s for s in clean if s not in self.known_skills)
        proba = self.pipeline.predict_proba(["|".join(clean)])[0]
        max_p = float(proba.max()) or 1.0
        prob_by_job = dict(zip(self.classes, proba))

        results = []
        for job, profile in self.profiles.items():
            total = sum(profile.values()) or 1.0
            matched, missing, weak, gained = [], [], [], 0.0
            for skill, share in profile.items():          # profile is sorted by share
                level = clean.get(skill)
                if level:
                    gained += share * level / 5
                    matched.append({"skill": skill, "level": level, "importance": share})
                    if level <= 2:
                        weak.append({"skill": skill, "level": level, "importance": share})
                else:
                    missing.append({"skill": skill, "importance": share})
            coverage = gained / total
            prob = float(prob_by_job.get(job, 0.0))
            relevance = self._relevance(job, interests, major)

            if relevance is None:
                w_c = WEIGHT_COVERAGE / (WEIGHT_COVERAGE + WEIGHT_MODEL)
                w_m = 1 - w_c
                score = w_c * coverage + w_m * (prob / max_p)
            else:
                score = (WEIGHT_COVERAGE * coverage + WEIGHT_MODEL * (prob / max_p)
                         + WEIGHT_INTEREST * relevance)
            results.append({
                "job_title": job,
                "score": round(100 * score, 1),
                "coverage": round(100 * coverage, 1),
                "model_prob": round(100 * prob, 1),
                "interest_fit": None if relevance is None else round(100 * relevance, 1),
                "matched": matched,
                "missing": missing,
                "weak": weak,
                "plan": self._plan(missing),
                "unknown_skills": unknown,
            })
        results.sort(key=lambda r: (-r["score"], r["job_title"]))
        return results[:top_n]
