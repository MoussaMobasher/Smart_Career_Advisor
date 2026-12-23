"""Phase P19 LLM-provider tests. Run from the project root:
python -m unittest discover -s tests -t . -v

Contract under test:
  * the provider is a single OpenAI-compatible HTTP client over stdlib
    urllib (no SDK, no new dependency) configured by SCA_LLM_* env vars;
  * with no key/model the system behaves EXACTLY as before P19 (template,
    validation_status='final') — the provider is optional by construction;
  * every failure raises LLMError whose message NEVER contains the API key,
    and the agent/CV fall back to the template while recording the error;
  * LLM output is stored draft + generation='llm', facts stay byte-equal to
    the template run, and no evidence table is ever touched;
  * status()/describe() are UI-safe (no key leakage).
"""
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.cv_builder import CVBuilder  # noqa: E402
from src.llm_provider import (DEFAULT_BASE_URL,  # noqa: E402
                              DEFAULT_TIMEOUT, LLMError,
                              OpenAICompatProvider, from_env, status)
from src.seed import approve_all, seed  # noqa: E402
from src.services import CareerService  # noqa: E402
from tests.test_career import fake_bundle  # noqa: E402

API_KEY = "sk-test-super-secret-key-123"
MODEL = "test-model"


def _env(**over):
    """A minimal env mapping for from_env (no os.environ mutation)."""
    base = {"SCA_LLM_API_KEY": API_KEY, "SCA_LLM_MODEL": MODEL}
    base.update(over)
    return base


def _ok_response(payload):
    """Mock context-manager response whose .read() returns payload bytes."""
    resp = mock.MagicMock()
    resp.read.return_value = payload
    ctx = mock.MagicMock()
    ctx.__enter__.return_value = resp
    return ctx


class TestFromEnv(unittest.TestCase):

    def test_no_config_returns_none(self):
        self.assertIsNone(from_env({}))
        self.assertIsNone(from_env({"SCA_LLM_API_KEY": API_KEY}))
        self.assertIsNone(from_env({"SCA_LLM_MODEL": MODEL}))

    def test_blank_values_return_none(self):
        self.assertIsNone(from_env({"SCA_LLM_API_KEY": "   ",
                                    "SCA_LLM_MODEL": "  "}))

    def test_full_config_builds_provider_with_defaults(self):
        p = from_env(_env())
        self.assertIsInstance(p, OpenAICompatProvider)
        self.assertEqual(p.base_url, DEFAULT_BASE_URL)
        self.assertEqual(p.model, MODEL)
        self.assertEqual(p.timeout, DEFAULT_TIMEOUT)
        self.assertEqual(p.name, f"openai-compat:{MODEL}")

    def test_custom_base_url_and_timeout(self):
        p = from_env(_env(SCA_LLM_BASE_URL="http://localhost:11434/v1/",
                          SCA_LLM_TIMEOUT="5"))
        self.assertEqual(p.base_url, "http://localhost:11434/v1")
        self.assertEqual(p.timeout, 5.0)

    def test_invalid_timeout_falls_back_instead_of_crashing(self):
        self.assertEqual(
            from_env(_env(SCA_LLM_TIMEOUT="abc")).timeout, DEFAULT_TIMEOUT)
        self.assertEqual(
            from_env(_env(SCA_LLM_TIMEOUT="-2")).timeout, DEFAULT_TIMEOUT)

    def test_status_is_ui_safe_and_matches_config(self):
        off = status({})
        self.assertFalse(off["configured"])
        on = status(_env())
        self.assertTrue(on["configured"])
        self.assertEqual(on["provider"], f"openai-compat:{MODEL}")
        self.assertNotIn(API_KEY, json.dumps(on))


class TestComplete(unittest.TestCase):
    """HTTP behaviour with urlopen mocked — never a real network call."""

    def setUp(self):
        self.provider = from_env(_env())
        patcher = mock.patch("src.llm_provider.urllib.request.urlopen")
        self.urlopen = patcher.start()
        self.addCleanup(patcher.stop)

    def _body(self):
        req = self.urlopen.call_args[0][0]
        return req, json.loads(req.data.decode("utf-8"))

    def test_posts_chat_completions_with_auth_and_messages(self):
        self.urlopen.return_value = _ok_response(
            json.dumps({"choices": [{"message": {"content": "  TEXT  "}}]}
                       ).encode("utf-8"))
        out = self.provider.complete("SYS", "USER")
        req, body = self._body()
        self.assertEqual(out, "TEXT")              # stripped, never None
        self.assertEqual(req.full_url,
                         DEFAULT_BASE_URL + "/chat/completions")
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(req.get_header("Authorization"),
                         f"Bearer {API_KEY}")
        self.assertEqual(body["model"], MODEL)
        self.assertEqual(body["temperature"], 0.0)
        self.assertEqual(body["messages"], [
            {"role": "system", "content": "SYS"},
            {"role": "user", "content": "USER"}])
        # timeout is passed to urlopen
        self.assertEqual(self.urlopen.call_args[1]["timeout"],
                         DEFAULT_TIMEOUT)

    def test_http_error_raises_llm_error_without_leaking_key(self):
        err = urllib.error.HTTPError(
            "https://api.openai.com/v1/chat/completions", 401, "Unauthorized",
            {}, io.BytesIO(json.dumps(
                {"error": {"message": f"bad key {API_KEY}"}}).encode()))
        self.urlopen.side_effect = err
        with self.assertRaises(LLMError) as ctx:
            self.provider.complete("S", "U")
        msg = str(ctx.exception)
        self.assertIn("401", msg)
        self.assertNotIn(API_KEY, msg)            # redacted
        self.assertIn("***", msg)

    def test_network_error_raises_llm_error(self):
        self.urlopen.side_effect = urllib.error.URLError("connection refused")
        with self.assertRaises(LLMError) as ctx:
            self.provider.complete("S", "U")
        self.assertIn("network error", str(ctx.exception))
        self.assertNotIn(API_KEY, str(ctx.exception))

    def test_malformed_json_raises_llm_error(self):
        self.urlopen.return_value = _ok_response(b"<html>gateway</html>")
        with self.assertRaises(LLMError) as ctx:
            self.provider.complete("S", "U")
        self.assertIn("response shape", str(ctx.exception))

    def test_missing_choices_raises_llm_error(self):
        self.urlopen.return_value = _ok_response(
            json.dumps({"choices": []}).encode())
        with self.assertRaises(LLMError):
            self.provider.complete("S", "U")

    def test_empty_narrative_raises_llm_error(self):
        self.urlopen.return_value = _ok_response(json.dumps(
            {"choices": [{"message": {"content": "   "}}]}).encode())
        with self.assertRaises(LLMError) as ctx:
            self.provider.complete("S", "U")
        self.assertIn("empty", str(ctx.exception))


class _ServiceBase(unittest.TestCase):
    """Seeded bank + CareerService wired like the real app (from_env)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "t.db"
        from src.database import Database
        self.db = Database(self.path)
        seed(self.path)
        approve_all(self.path)
        self.svc = CareerService(db_path=self.path, bundle=fake_bundle())
        self.student_id = self.db.add_student("Lina", "lina.test@gmail.com")

    def _counts(self):
        import sqlite3
        c = sqlite3.connect(self.path)
        try:
            return {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                    for t in ("skill_proficiency", "assessment_evidence",
                              "ai_artifacts")}
        finally:
            c.close()


class TestServiceWiring(_ServiceBase):

    def test_no_env_means_template_final_exactly_as_before_p19(self):
        art = self.svc.coach_summary(self.student_id)
        self.assertEqual(art["generation"], "deterministic")
        self.assertEqual(art["provider"], "agent_rule_v1")
        self.assertEqual(art["validation_status"], "final")
        self.assertNotIn("llm_error", art["content"])

    def test_llm_status_facade_never_leaks_key(self):
        with mock.patch.dict(os.environ, _env(), clear=False):
            info = self.svc.llm_status()
        self.assertTrue(info["configured"])
        self.assertNotIn(API_KEY, json.dumps(info))
        with mock.patch.dict(os.environ,
                             {"SCA_LLM_API_KEY": "", "SCA_LLM_MODEL": ""}):
            self.assertFalse(self.svc.llm_status()["configured"])

    def test_configured_env_makes_agent_use_provider_as_draft(self):
        with mock.patch.dict(os.environ, _env(), clear=False), \
                mock.patch.object(OpenAICompatProvider, "complete",
                                  return_value="COACH NARRATIVE"):
            art = self.svc.coach_summary(self.student_id)
        self.assertEqual(art["generation"], "llm")
        self.assertEqual(art["validation_status"], "draft")
        self.assertEqual(art["provider"], f"openai-compat:{MODEL}")
        self.assertEqual(art["content"]["narrative"], "COACH NARRATIVE")
        self.assertEqual(art["content"]["narrative_source"], "llm")
        # facts are byte-identical to a template run (LLM rewords, never decides)
        from src.agent import AdvisorAgent
        template = AdvisorAgent(db=self.svc.db).coach_summary(self.student_id)
        self.assertEqual(art["content"]["facts"], template["content"]["facts"])

    def test_provider_failure_falls_back_to_template_and_records_error(self):
        # the real provider redacts the key BEFORE raising (tested above);
        # here the agent must fall back to the template and record the error.
        with mock.patch.dict(os.environ, _env(), clear=False), \
                mock.patch.object(
                    OpenAICompatProvider, "complete",
                    side_effect=LLMError("HTTP 500: upstream unavailable")):
            art = self.svc.coach_summary(self.student_id)
        self.assertEqual(art["generation"], "deterministic")   # honest fallback
        self.assertEqual(art["validation_status"], "final")
        self.assertIn("HTTP 500", art["content"]["llm_error"])
        self.assertNotIn(API_KEY, json.dumps(art["content"]))
        self.assertTrue(art["content"]["narrative"])           # template text

    def test_llm_call_never_touches_evidence_tables(self):
        before = self._counts()
        with mock.patch.dict(os.environ, _env(), clear=False), \
                mock.patch.object(OpenAICompatProvider, "complete",
                                  return_value="NARRATIVE"):
            self.svc.coach_summary(self.student_id)
            self.svc.study_plan(self.student_id)
        after = self._counts()
        self.assertEqual(after["skill_proficiency"],
                         before["skill_proficiency"])
        self.assertEqual(after["assessment_evidence"],
                         before["assessment_evidence"])
        self.assertEqual(after["ai_artifacts"], before["ai_artifacts"] + 2)

    def test_cv_summary_also_goes_through_the_provider(self):
        with mock.patch.dict(os.environ, _env(), clear=False), \
                mock.patch.object(OpenAICompatProvider, "complete",
                                  return_value="CV SUMMARY"):
            cv = self.svc.cv_builder.build(self.student_id, language="en")
        summary = cv["content"]["summary"]
        self.assertEqual(summary["source"], "llm")
        self.assertEqual(summary["text"], "CV SUMMARY")
        self.assertEqual(cv["generation"], "llm")
        self.assertEqual(cv["validation_status"], "draft")
        self.assertEqual(cv["provider"], f"openai-compat:{MODEL}")

    def test_cv_without_env_stays_template_final(self):
        cv = CVBuilder(db=self.db).build(self.student_id, language="en")
        self.assertEqual(cv["generation"], "deterministic")
        self.assertEqual(cv["validation_status"], "final")


if __name__ == "__main__":
    unittest.main()
