"""On-demand cloud explanation providers with cache, budget, cooldown, and fallback.

The LLM only explains facts and a recommendation produced by the deterministic
engine. Gemini is the default provider; Groq remains an explicitly configured
alternative. Neither provider is called by scheduled monitoring.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

import httpx
import requests
from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from config import Settings
from dealscout.models import LLMCache, LLMUsage

GROQ_ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
SUPPORTED_PROVIDERS = frozenset({"gemini", "groq"})


@dataclass(frozen=True)
class ExplanationResult:
    text: str
    source: str
    provider: str
    model: str
    cached: bool = False
    error: str | None = None


class ProviderFailure(Exception):
    """A sanitized provider failure safe to show in the UI and usage table."""

    def __init__(self, status: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _fallback(text: str, provider: str, model: str, error: str) -> ExplanationResult:
    return ExplanationResult(text, "deterministic fallback", provider, model, error=error)


def _prompt(facts: dict[str, object]) -> tuple[str, str]:
    canonical = json.dumps(facts, sort_keys=True, default=str, separators=(",", ":"))
    system = (
        "You explain an existing deterministic DealScout recommendation. Never change the recommendation, "
        "invent numerical values, claim access to live marketplace data, present future discounts as facts, "
        "or claim predictive accuracy. Explicitly describe the result as decision support."
    )
    return system, "Explain these supplied facts in 3-5 concise, understandable sentences:\n" + canonical


def _valid_explanation(text: str) -> bool:
    """Reject empty, oversized, or visibly truncated provider output."""
    return 80 <= len(text) <= 4000 and len(re.findall(r"[.!?](?:\s|$)", text)) >= 2


def _grounded_explanation(text: str, facts: dict[str, object]) -> bool:
    if not _valid_explanation(text):
        return False
    recommendation = str(facts.get("recommendation", "")).upper()
    upper = text.upper()
    if recommendation in {"BUY", "WAIT"}:
        if recommendation not in upper:
            return False
        contradictory = "WAIT" if recommendation == "BUY" else "BUY"
        contradiction_patterns = (
            rf"\bRECOMMEND(?:ATION)?\s+(?:IS\s+|TO\s+)?{contradictory}\b",
            rf"\bSHOULD\s+{contradictory}\b",
        )
        if any(re.search(pattern, upper) for pattern in contradiction_patterns):
            return False
    supplied = json.dumps(facts, sort_keys=True, default=str)
    source_tokens = [token.replace(",", "") for token in re.findall(r"(?<!\w)-?\d[\d,]*(?:\.\d+)?", supplied)]
    returned_tokens = [token.replace(",", "") for token in re.findall(r"(?<!\w)-?\d[\d,]*(?:\.\d+)?", text)]
    try:
        source_numbers = [Decimal(token) for token in source_tokens]
        for token in returned_tokens:
            returned = Decimal(token)
            decimal_places = len(token.partition(".")[2]) if "." in token else 0
            quantum = Decimal(1).scaleb(-decimal_places)
            if not any(source.quantize(quantum, rounding=ROUND_HALF_UP) == returned for source in source_numbers):
                return False
    except InvalidOperation:
        return False
    return True


def _thinking_level(model: str) -> genai_types.ThinkingLevel:
    return genai_types.ThinkingLevel.MINIMAL if "flash-lite" in model.lower() else genai_types.ThinkingLevel.LOW


def _gemini_text(
    *,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    timeout_seconds: int,
    client: Any | None = None,
) -> str:
    owned_client = client is None
    selected_client = client or genai.Client(
        api_key=api_key,
        http_options=genai_types.HttpOptions(timeout=timeout_seconds * 1000),
    )
    try:
        response = None
        for attempt in range(2):
            try:
                response = selected_client.models.generate_content(
                    model=model,
                    contents=user_prompt,
                    config=genai_types.GenerateContentConfig(
                        system_instruction=system_prompt,
                        temperature=0.2,
                        max_output_tokens=600,
                        thinking_config=genai_types.ThinkingConfig(
                            thinking_level=_thinking_level(model),
                        ),
                    ),
                )
                break
            except genai_errors.APIError as exc:
                code = int(getattr(exc, "code", 0) or 0)
                if code < 500 or attempt == 1:
                    raise
        if response is None:
            raise ProviderFailure("server_error", "Gemini service is temporarily unavailable")
        text = str(response.text or "").strip()
        if not _valid_explanation(text):
            raise ProviderFailure("invalid_response", "Gemini returned an invalid explanation")
        return text
    except genai_errors.APIError as exc:
        code = int(getattr(exc, "code", 0) or 0)
        if code == 429:
            raise ProviderFailure("quota_exhausted", "Gemini rate limit or quota exhausted") from exc
        if code in {401, 403}:
            raise ProviderFailure("invalid_credentials", "Gemini credentials were rejected") from exc
        if code == 404:
            raise ProviderFailure("model_unavailable", "Configured Gemini model is unavailable") from exc
        if code >= 500:
            raise ProviderFailure("server_error", "Gemini service is temporarily unavailable") from exc
        raise ProviderFailure("api_error", f"Gemini request failed with status {code or 'unknown'}") from exc
    except (httpx.TimeoutException, requests.Timeout, TimeoutError) as exc:
        raise ProviderFailure("network_error", "Gemini request timed out") from exc
    except (httpx.NetworkError, requests.ConnectionError) as exc:
        raise ProviderFailure("network_error", "Gemini could not connect") from exc
    except ProviderFailure:
        raise
    except (AttributeError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ProviderFailure("invalid_response", "Gemini returned an invalid response") from exc
    finally:
        if owned_client:
            selected_client.close()


def _groq_text(
    *,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    timeout_seconds: int,
    http: requests.Session | None = None,
) -> str:
    client = http or requests.Session()
    try:
        response = client.post(
            GROQ_ENDPOINT,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.2,
                "max_tokens": 600,
            },
            timeout=timeout_seconds,
        )
        if response.status_code == 429:
            raise ProviderFailure("quota_exhausted", "Groq rate limit or quota exhausted")
        if response.status_code in {401, 403}:
            raise ProviderFailure("invalid_credentials", "Groq credentials were rejected")
        if response.status_code == 404:
            raise ProviderFailure("model_unavailable", "Configured Groq model is unavailable")
        if response.status_code >= 500:
            raise ProviderFailure("server_error", "Groq service is temporarily unavailable")
        response.raise_for_status()
        data = response.json()
        text = str(data["choices"][0]["message"]["content"]).strip()
        if not _valid_explanation(text):
            raise ValueError("Invalid explanation response")
        return text
    except ProviderFailure:
        raise
    except (requests.Timeout, requests.ConnectionError) as exc:
        raise ProviderFailure("network_error", "Groq request timed out or could not connect") from exc
    except (requests.RequestException, KeyError, IndexError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ProviderFailure("invalid_response", "Groq returned an invalid response") from exc


def generate_explanation(
    session: Session,
    facts: dict[str, object],
    deterministic_explanation: str,
    settings: Settings,
    *,
    http: requests.Session | None = None,
    gemini_client: Any | None = None,
    now: datetime | None = None,
) -> ExplanationResult:
    """Generate or retrieve a grounded explanation without altering the decision."""
    timestamp = now or datetime.now(timezone.utc)
    provider = settings.llm_provider.strip().lower()
    model = settings.llm_model
    api_key = settings.llm_api_key
    canonical = json.dumps(facts, sort_keys=True, default=str, separators=(",", ":"))
    key = hashlib.sha256(f"{provider}:{model}:{canonical}".encode()).hexdigest()
    cached = session.scalar(
        select(LLMCache).where(
            LLMCache.input_hash == key,
            LLMCache.provider == provider,
            LLMCache.model == model,
        )
    )
    if cached:
        if _grounded_explanation(cached.explanation, facts):
            return ExplanationResult(cached.explanation, "AI-generated", cached.provider, cached.model, cached=True)
        session.delete(cached)
        session.flush()
    if provider not in SUPPORTED_PROVIDERS:
        return _fallback(deterministic_explanation, provider, model, "Unsupported LLM provider")
    if not api_key:
        return _fallback(deterministic_explanation, provider, model, f"{provider.title()} API key is not configured")

    day_start = timestamp.replace(hour=0, minute=0, second=0, microsecond=0)
    used = session.scalar(
        select(func.count())
        .select_from(LLMUsage)
        .where(LLMUsage.provider == provider, LLMUsage.requested_at >= day_start)
    ) or 0
    if used >= settings.llm_max_requests_per_day:
        return _fallback(deterministic_explanation, provider, model, "Daily LLM request budget reached")
    quota_event = session.scalar(
        select(LLMUsage)
        .where(
            LLMUsage.provider == provider,
            LLMUsage.status == "quota_exhausted",
            LLMUsage.requested_at >= timestamp - timedelta(hours=1),
        )
        .order_by(LLMUsage.requested_at.desc())
        .limit(1)
    )
    if quota_event:
        return _fallback(deterministic_explanation, provider, model, "LLM quota cooldown is active")

    usage = LLMUsage(provider=provider, model=model, status="requested", requested_at=timestamp)
    session.add(usage)
    session.flush()
    system_prompt, user_prompt = _prompt(facts)
    try:
        if provider == "gemini":
            text = _gemini_text(
                api_key=api_key,
                model=model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                timeout_seconds=settings.llm_timeout_seconds,
                client=gemini_client,
            )
        else:
            text = _groq_text(
                api_key=api_key,
                model=model,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                timeout_seconds=settings.llm_timeout_seconds,
                http=http,
            )
    except ProviderFailure as exc:
        usage.status = exc.status
        return _fallback(deterministic_explanation, provider, model, exc.message)

    if not _grounded_explanation(text, facts):
        usage.status = "invalid_response"
        return _fallback(deterministic_explanation, provider, model, "LLM returned an ungrounded explanation")
    usage.status = "success"
    session.add(LLMCache(input_hash=key, provider=provider, model=model, explanation=text))
    session.flush()
    return ExplanationResult(text, "AI-generated", provider, model)
