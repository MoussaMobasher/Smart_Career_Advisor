"""Phase 5: the recommendation engine.

Compatibility score for each job (0-100):
    60% skill match  : sum(share(skill) * level/5 over skills you have)
                       / sum(share(skill) over the job's key skills)
30% model rank   : relative model probability used for ranking
10% interest fit : TF-IDF cosine similarity to interests and study major
If the student gave no interests, the weights are re-normalised.
"""
import math
import re
import sys
from pathlib import Path

import joblib
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import (MODEL_FILE, TOP_N, WEIGHT_COVERAGE, WEIGHT_INTEREST,  # noqa: E402
                    WEIGHT_MODEL)
from src.data_processing import normalize_skill  # noqa: E402
from src.translations import INTERESTS, interest_keywords  # noqa: E402
from src.utils import split_skills  # noqa: E402,F401  (needed to unpickle)


class ModelNotReady(Exception):
    pass


def load_bundle():
    if not MODEL_FILE.exists():
        raise ModelNotReady("Model file not found. Run: python run_pipeline.py")
    return joblib.load(MODEL_FILE)


class Recommender:
    def __init__(self, bundle=None):
        self.bundle = bundle or load_bundle()
        self.pipeline = self.bundle["pipeline"]
        self.profiles = self.bundle["profiles"]
        self.known_skills = set(self.bundle["all_skills"])
        self.classes = list(self.pipeline.classes_)
        self.jobs = list(self.profiles)
        job_texts = [self._job_text(job) for job in self.jobs]
        self.interest_vectorizer = TfidfVectorizer(ngram_range=(1, 2), token_pattern=r"(?u)[a-z0-9][a-z0-9+#.-]*")
        self.job_vectors = self.interest_vectorizer.fit_transform(job_texts)

    def _job_text(self, job):
        return (job + " " + " ".join(list(self.profiles[job])[:15])).lower()

    def supported_interests(self):
        """Only offer categories represented by at least one job profile."""
        supported = []
        for key in INTERESTS:
            query = " ".join(interest_keywords(key))
            if cosine_similarity(self.job_vectors, self.interest_vectorizer.transform([query])).max() > 0:
                supported.append(key)
        return supported

    # ---------------------------------------------------------------
    def _relevance(self, job, interests, major):
        """Continuous cosine similarity between job profiles and student goals."""
        groups = [interest_keywords(k) for k in (interests or []) if k]
        query_terms = [term for group in groups for term in group]
        if major:
            query_terms.extend(re.findall(r"[a-z0-9+#.-]{3,}", major.lower()))
        if not query_terms:
            return None
        query = self.interest_vectorizer.transform([" ".join(query_terms)])
        similarities = cosine_similarity(self.job_vectors, query).ravel()
        peak = float(similarities.max())
        if peak <= 0:
            return 0.05
        # Relative relevance is bounded away from 0/100 so it reads as a fit
        # signal, not a certainty or a probability.
        return 0.05 + 0.90 * float(similarities[self.jobs.index(job)]) / peak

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
            model_rank = prob / max_p
            relevance = self._relevance(job, interests, major)

            if relevance is None:
                w_c = WEIGHT_COVERAGE / (WEIGHT_COVERAGE + WEIGHT_MODEL)
                w_m = 1 - w_c
                score = w_c * coverage + w_m * model_rank
            else:
                score = (WEIGHT_COVERAGE * coverage + WEIGHT_MODEL * model_rank
                         + WEIGHT_INTEREST * relevance)
            results.append({
                "job_title": job,
                "score": round(100 * score, 1),
                "coverage": round(100 * coverage, 1),
                "model_prob": round(100 * prob, 1),
                "model_rank": round(100 * model_rank, 1),
                "interest_fit": None if relevance is None else round(100 * relevance, 1),
                "matched": matched,
                "missing": missing,
                "weak": weak,
                "plan": self._plan(missing),
                "unknown_skills": unknown,
            })
        results.sort(key=lambda r: (-r["score"], r["job_title"]))
        return results[:top_n]
