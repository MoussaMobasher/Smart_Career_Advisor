"""Phase P19: the LLM provider (assumption A5 resolved — provider chosen).

Choice (documented, deliberately narrow): ONE OpenAI-compatible
chat-completions client over plain HTTP using ONLY the standard library
(urllib) — no SDK, no LangChain/CrewAI, no new dependency. Any gateway that
speaks POST {base}/chat/completions works: OpenAI, DeepSeek, Groq, an
Azure-compatible proxy, or a local Ollama/LM-Studio server. No vendor lock.

Contract (same duck type src/agent.py / src/cv_builder.py already use):
  * `.name`  -> human-readable provider id (recorded in ai_artifacts.provider)
  * `.complete(system, user) -> str`  -> the rephrased narrative
  * any failure raises LLMError with a message that NEVER contains the API
    key (redacted) — the caller (agent/CV) falls back to its deterministic
    template and records the error; a flaky provider never breaks the app.

Configuration (environment variables, all read lazily so tests can patch):
  SCA_LLM_API_KEY   required to enable; absent -> provider is None (off)
  SCA_LLM_MODEL     required to enable (e.g. gpt-4o-mini, deepseek-chat)
  SCA_LLM_BASE_URL  optional, default https://api.openai.com/v1
  SCA_LLM_TIMEOUT   optional seconds, default 30 (invalid -> default)

Project rules this module must not break:
  * the LLM never owns any decision — it rephrases facts only (agent/CV
    prompts are facts-only; grading/scoring never call this module);
  * LLM output is persisted as validation_status='draft' until human review
    (enforced in agent/CV, not here);
  * with no key configured everything works exactly as before P19
    (deterministic templates, status 'final').
"""
import json
import os
import urllib.error
import urllib.request

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_TIMEOUT = 30.0
DEFAULT_TEMPERATURE = 0.0        # reproducible rephrasing
ENDPOINT_PATH = "/chat/completions"


class LLMError(Exception):
    """Provider failure. The message is safe to store and display:
    the API key is redacted before it ever reaches the exception."""


def _redact(text, secret):
    if secret and secret in text:
        return text.replace(secret, "***")
    return text


class OpenAICompatProvider:
    """Minimal OpenAI-compatible chat-completions client (stdlib only)."""

    def __init__(self, base_url=DEFAULT_BASE_URL, api_key="", model="",
                 timeout=DEFAULT_TIMEOUT, temperature=DEFAULT_TEMPERATURE):
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = float(timeout)
        self.temperature = float(temperature)

    @property
    def name(self):
        return f"openai-compat:{self.model}"

    def complete(self, system, user):
        """POST /chat/completions and return choices[0].message.content.

        Raises LLMError on HTTP/network/shape/empty problems — never
        returns None or a partial string (the caller needs a clear signal
        to fall back to its template)."""
        url = self.base_url + ENDPOINT_PATH
        body = json.dumps({
            "model": self.model,
            "messages": [{"role": "system", "content": str(system)},
                         {"role": "user", "content": str(user)}],
            "temperature": self.temperature,
        }, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url, data=body, method="POST",
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {self.api_key}"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:400]
            except Exception:                       # noqa: BLE001
                detail = str(exc.reason or "")
            raise LLMError(_redact(
                f"HTTP {exc.code}: {detail}", self.api_key)) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise LLMError(_redact(
                f"network error: {exc}", self.api_key)) from exc

        try:
            data = json.loads(raw.decode("utf-8"))
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError(
                f"unexpected response shape ({type(exc).__name__})") from exc
        if not isinstance(content, str) or not content.strip():
            raise LLMError("provider returned empty narrative")
        return content.strip()

    def describe(self):
        """UI-safe status (never includes the API key)."""
        return {"configured": True, "provider": self.name,
                "model": self.model, "base_url": self.base_url,
                "timeout": self.timeout}


def from_env(env=None):
    """Build the provider from SCA_LLM_* variables, or None when not
    configured (no key/model -> the system stays fully template-driven).
    Invalid timeout values fall back to the default rather than crashing."""
    env = os.environ if env is None else env
    api_key = (env.get("SCA_LLM_API_KEY") or "").strip()
    model = (env.get("SCA_LLM_MODEL") or "").strip()
    if not api_key or not model:
        return None
    base = (env.get("SCA_LLM_BASE_URL") or "").strip() or DEFAULT_BASE_URL
    try:
        timeout = float(env.get("SCA_LLM_TIMEOUT") or DEFAULT_TIMEOUT)
        if timeout <= 0:
            timeout = DEFAULT_TIMEOUT
    except ValueError:
        timeout = DEFAULT_TIMEOUT
    return OpenAICompatProvider(base_url=base, api_key=api_key,
                                model=model, timeout=timeout)


def status(env=None):
    """UI-safe dict describing whether an LLM is configured. Never leaks
    the key; used by the advisor page caption."""
    provider = from_env(env)
    if provider is None:
        return {"configured": False, "provider": None,
                "model": None, "base_url": None}
    return provider.describe()
