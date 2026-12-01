from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import requests
from google.genai import errors as genai_errors
from sqlalchemy import func, select

from config import Settings
from dealscout.llm import generate_explanation
from dealscout.models import LLMCache, LLMUsage


class GeminiModels:
    def __init__(
        self,
        text=(
            "The deterministic BUY result follows from the supplied recorded prices. "
            "It does not rely on live marketplace access or a future-price forecast. "
            "Use it as transparent decision support rather than a guarantee."
        ),
        error=None,
    ):
        self.text, self.error, self.calls, self.last_kwargs = text, error, 0, None

    def generate_content(self, **kwargs):
        self.calls += 1
        self.last_kwargs = kwargs
        if self.error:
            raise self.error
        return SimpleNamespace(text=self.text)


class GeminiClient:
    def __init__(
        self,
        text=(
            "The deterministic BUY result follows from the supplied recorded prices. "
            "It does not rely on live marketplace access or a future-price forecast. "
            "Use it as transparent decision support rather than a guarantee."
        ),
        error=None,
    ):
        self.models = GeminiModels(text, error)


class GroqResponse:
    def __init__(self, status=200, data=None):
        self.status_code = status
        self._data = data or {
            "choices": [
                {
                    "message": {
                        "content": (
                            "The WAIT result follows from the supplied recorded prices. "
                            "It does not claim live marketplace access or predict a future discount. "
                            "Treat this as decision support, not a guarantee."
                        )
                    }
                }
            ]
        }

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError()

    def json(self):
        return self._data


class GroqHTTP:
    def __init__(self, response=None, error=None):
        self.response, self.error, self.calls = response or GroqResponse(), error, 0

    def post(self, *_args, **_kwargs):
        self.calls += 1
        if self.error:
            raise self.error
        return self.response


def gemini_settings(**changes):
    base = Settings(
        llm_provider="gemini",
        gemini_api_key="test-key",
        gemini_model="gemini-3.1-flash-lite",
        llm_max_requests_per_day=5,
    )
    return replace(base, **changes)


def groq_settings(**changes):
    base = Settings(
        llm_provider="groq",
        groq_api_key="test-key",
        groq_model="openai/gpt-oss-20b",
        llm_max_requests_per_day=5,
    )
    return replace(base, **changes)


def api_error(code):
    return genai_errors.ClientError(code, {"error": {"message": "sanitized test error"}})


def test_missing_gemini_credentials_uses_fallback(session):
    settings = gemini_settings(gemini_api_key="")
    result = generate_explanation(session, {"recommendation": "WAIT"}, "Wait.", settings)
    assert result.source == "deterministic fallback"
    assert result.provider == "gemini"
    assert result.model == "gemini-3.1-flash-lite"
    assert "not configured" in result.error


def test_gemini_success_prompt_and_cache(session):
    client = GeminiClient()
    facts = {"recommendation": "BUY", "current_price_inr": 90}
    first = generate_explanation(session, facts, "Buy.", gemini_settings(), gemini_client=client)
    second = generate_explanation(session, facts, "Buy.", gemini_settings(), gemini_client=client)
    assert first.source == "AI-generated"
    assert first.provider == "gemini"
    assert second.cached is True
    assert client.models.calls == 1
    assert '"recommendation":"BUY"' in client.models.last_kwargs["contents"]
    assert "Never change the recommendation" in client.models.last_kwargs["config"].system_instruction
    assert client.models.last_kwargs["config"].max_output_tokens == 600
    assert client.models.last_kwargs["config"].thinking_config.thinking_level.value == "MINIMAL"
    assert session.scalar(select(func.count()).select_from(LLMCache)) == 1


def test_gemini_429_enables_provider_cooldown(session):
    start = datetime.now(timezone.utc).replace(hour=1)
    limited = generate_explanation(
        session, {"a": 1}, "Fallback", gemini_settings(), gemini_client=GeminiClient(error=api_error(429)), now=start
    )
    assert "quota" in limited.error.lower()
    second_client = GeminiClient()
    cooldown = generate_explanation(
        session, {"a": 2}, "Fallback", gemini_settings(), gemini_client=second_client, now=start + timedelta(minutes=5)
    )
    assert "cooldown" in cooldown.error.lower()
    assert second_client.models.calls == 0


def test_gemini_timeout_and_network_error_fallback(session):
    timeout = generate_explanation(
        session,
        {"a": 1},
        "Fallback",
        gemini_settings(),
        gemini_client=GeminiClient(error=httpx.ReadTimeout("timeout")),
    )
    assert "timed out" in timeout.error
    network = generate_explanation(
        session,
        {"a": 2},
        "Fallback",
        gemini_settings(),
        gemini_client=GeminiClient(error=httpx.ConnectError("offline")),
    )
    assert "connect" in network.error


def test_gemini_unavailable_model_and_malformed_response(session):
    unavailable = generate_explanation(
        session,
        {"a": 1},
        "Fallback",
        gemini_settings(),
        gemini_client=GeminiClient(error=api_error(404)),
    )
    assert "unavailable" in unavailable.error
    malformed = generate_explanation(
        session, {"a": 2}, "Fallback", gemini_settings(), gemini_client=GeminiClient(text="")
    )
    assert "invalid" in malformed.error


def test_truncated_fragment_is_not_cached_and_can_be_retried(session):
    facts = {"recommendation": "WAIT", "current_price_inr": 100}
    fragment = generate_explanation(
        session,
        facts,
        "Fallback",
        gemini_settings(),
        gemini_client=GeminiClient(text="Based on the synthetic demo dataset"),
    )
    assert fragment.source == "deterministic fallback"
    assert "invalid" in fragment.error
    assert session.scalar(select(func.count()).select_from(LLMCache)) == 0
    retried = generate_explanation(
        session,
        facts,
        "Fallback",
        gemini_settings(),
        gemini_client=GeminiClient(
            text=(
                "The deterministic WAIT result follows from the supplied recorded prices. "
                "It does not rely on live marketplace access or a future-price forecast. "
                "Use it as transparent decision support rather than a guarantee."
            )
        ),
    )
    assert retried.source == "AI-generated"


def test_ungrounded_recommendation_or_number_is_rejected(session):
    settings = gemini_settings()
    contradiction = generate_explanation(
        session,
        {"recommendation": "WAIT", "current_price_inr": 100},
        "Fallback",
        settings,
        gemini_client=GeminiClient(
            text=(
                "The recommendation is BUY because the recorded price looks attractive. "
                "This is decision support based only on supplied observations. "
                "It is not a guarantee."
            )
        ),
    )
    assert contradiction.source == "deterministic fallback"
    assert "ungrounded" in contradiction.error
    invented = generate_explanation(
        session,
        {"recommendation": "BUY", "current_price_inr": 100},
        "Fallback",
        settings,
        gemini_client=GeminiClient(
            text=(
                "The deterministic BUY result follows from the supplied price of 100. "
                "A price of 75 was not supplied and must not be invented. "
                "Use the result as decision support rather than a guarantee."
            )
        ),
    )
    assert invented.source == "deterministic fallback"
    assert "ungrounded" in invented.error


def test_supplied_numeric_rounding_is_accepted(session):
    result = generate_explanation(
        session,
        {"recommendation": "WAIT", "historical_median_inr": 9008.545, "reduction_pct": 1.893},
        "Fallback",
        gemini_settings(),
        gemini_client=GeminiClient(
            text=(
                "The deterministic WAIT recommendation uses the supplied median of 9,008.55. "
                "The recorded reduction rounds to 1.89%. "
                "This remains decision support rather than a guarantee."
            )
        ),
    )
    assert result.source == "AI-generated"


def test_gemini_server_error_retries_once_then_falls_back(session):
    client = GeminiClient(error=api_error(503))
    result = generate_explanation(session, {"recommendation": "WAIT"}, "Fallback", gemini_settings(), gemini_client=client)
    assert result.source == "deterministic fallback"
    assert "temporarily unavailable" in result.error
    assert client.models.calls == 2


def test_daily_budget_is_provider_scoped(session):
    settings = gemini_settings(llm_max_requests_per_day=1)
    session.add(LLMUsage(provider="groq", model="other", status="success"))
    session.flush()
    assert generate_explanation(session, {"a": 1}, "F", settings, gemini_client=GeminiClient()).source == "AI-generated"
    blocked_client = GeminiClient()
    result = generate_explanation(session, {"a": 2}, "F", settings, gemini_client=blocked_client)
    assert "budget" in result.error.lower()
    assert blocked_client.models.calls == 0


def test_groq_remains_an_explicit_optional_provider(session):
    http = GroqHTTP()
    result = generate_explanation(session, {"recommendation": "WAIT"}, "Wait.", groq_settings(), http=http)
    assert result.source == "AI-generated"
    assert result.provider == "groq"
    assert http.calls == 1


def test_unsupported_provider_fails_closed(session):
    settings = replace(gemini_settings(), llm_provider="local-model")
    result = generate_explanation(session, {"a": 1}, "Fallback", settings)
    assert result.source == "deterministic fallback"
    assert "Unsupported" in result.error
