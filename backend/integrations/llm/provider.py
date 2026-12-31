"""Email AI provider configuration and bounded, deduplicated JSON calls."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import dataclass

from ...database import db_write
from ...integrations.ai.client import (
    AiBadAnswerError,
    AiConfig,
    AiNotConfiguredError,
    AiRateLimitError,
    AiTimeoutError,
    AiUnreachableError,
    complete_json_with_usage,
)

logger = logging.getLogger(__name__)
DAILY_LIMIT = 20
MAX_OUTPUT_TOKENS = 4096
TIMEOUT_SECONDS = 90
MAX_ATTEMPTS = 3
MAX_TRUNCATION_ATTEMPTS = 2  # initial request plus one bounded retry


def _bounded_int(name: str, default: int, maximum: int, minimum: int = 1) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        value = default
    return max(minimum, min(maximum, value))


@dataclass(frozen=True)
class EmailAiResult:
    outcome: str
    data: dict | None = None
    retryable: bool = False
    input_tokens: int = 0
    output_tokens: int = 0


def email_ai_mode() -> str:
    mode = os.getenv("AI_EMAIL_MODE", "review").strip().lower()
    return mode if mode in {"disabled", "manual", "review"} else "disabled"


def daily_limit() -> int:
    return _bounded_int("AI_EMAIL_DAILY_LIMIT", DAILY_LIMIT, 1000)


def max_output_tokens() -> int:
    return _bounded_int("AI_EMAIL_MAX_OUTPUT_TOKENS", MAX_OUTPUT_TOKENS, MAX_OUTPUT_TOKENS)


def timeout_seconds() -> int:
    return _bounded_int("AI_EMAIL_TIMEOUT", TIMEOUT_SECONDS, TIMEOUT_SECONDS)


def email_ai_consent(user_id: int) -> bool:
    from ...database import db_conn

    with db_conn() as conn:
        row = conn.execute(
            "SELECT consent FROM user_email_ai_preferences WHERE user_id=?", (user_id,)
        ).fetchone()
    return bool(row and row["consent"])


def set_email_ai_consent(user_id: int, consent: bool) -> None:
    from datetime import UTC, datetime

    with db_write() as conn:
        conn.execute("""INSERT INTO user_email_ai_preferences(user_id,consent,updated_at)
            VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET consent=excluded.consent,
            updated_at=excluded.updated_at""",
                     (user_id, int(consent), datetime.now(UTC).isoformat()))


def email_ai_settings_summary(user_id: int) -> dict:
    """Safe provider/usage diagnostics; never return endpoints or credentials."""
    from datetime import UTC, datetime

    from ...database import db_conn

    mode = email_ai_mode()
    config = email_provider_config()
    provider = config.provider if config else os.getenv("AI_EMAIL_PROVIDER", "").strip().lower() or None
    model = config.model if config else os.getenv("AI_EMAIL_MODEL", "").strip() or None
    if provider is None:
        from ...config import settings

        if settings.OLLAMA_URL:
            provider = "ollama"
            model = settings.OLLAMA_MODEL
    usage_date = datetime.now(UTC).date().isoformat()
    with db_conn() as conn:
        row = conn.execute(
            "SELECT calls,input_tokens,output_tokens,successes,failures "
            "FROM email_ai_daily_usage WHERE user_id=? AND usage_date=?",
            (user_id, usage_date),
        ).fetchone()
    return {
        "configured": config is not None,
        "available": config is not None and mode != "disabled",
        "provider": provider,
        "model": model,
        "mode": mode,
        "consent": email_ai_consent(user_id),
        "daily_limit": daily_limit(),
        "calls_today": int(row["calls"]) if row else 0,
        "input_tokens": int(row["input_tokens"]) if row else 0,
        "output_tokens": int(row["output_tokens"]) if row else 0,
        "successes": int(row["successes"]) if row else 0,
        "failures": int(row["failures"]) if row else 0,
    }


def email_provider_config() -> AiConfig | None:
    """Resolve dedicated email config; explicit consent gates shared suggestions credentials."""
    if email_ai_mode() == "disabled":
        return None
    if "AI_EMAIL_PROVIDER" in os.environ:
        provider = os.getenv("AI_EMAIL_PROVIDER", "").strip().lower()
        if provider not in {"openai", "ollama", "openai-compatible"}:
            return None
        model = os.getenv("AI_EMAIL_MODEL", "").strip()
        base_url = os.getenv("AI_EMAIL_BASE_URL", "").strip()
        api_key = os.getenv("AI_EMAIL_API_KEY", "").strip()
        # Shared credentials require explicit consent and are copied only when
        # the two feature blocks name the same provider. A key never flows from
        # a different provider endpoint.
        if (os.getenv("AI_EMAIL_USE_SUGGESTIONS_CREDENTIALS", "").lower()
                in {"1", "true", "yes"}):
            shared_provider = os.getenv("AI_SUGGESTIONS_PROVIDER", "").strip().lower()
            shared_base_url = os.getenv("AI_SUGGESTIONS_BASE_URL", "").strip()
            if shared_provider == "openai" and not shared_base_url:
                shared_base_url = "https://api.openai.com/v1"
            email_base_for_match = base_url
            if provider == "openai" and not email_base_for_match:
                email_base_for_match = "https://api.openai.com/v1"
            if (shared_provider == provider and
                    shared_base_url.rstrip("/") == email_base_for_match.rstrip("/")):
                model = model or os.getenv("AI_SUGGESTIONS_MODEL", "").strip()
                base_url = base_url or shared_base_url
                api_key = api_key or os.getenv("AI_SUGGESTIONS_API_KEY", "").strip()
        if provider == "openai":
            base_url = base_url or "https://api.openai.com/v1"
            if base_url.rstrip("/") != "https://api.openai.com/v1":
                return None
        elif provider == "ollama":
            base_url = base_url or os.getenv("OLLAMA_URL", "").strip()
            model = model or os.getenv("OLLAMA_MODEL", "").strip()
        if not model or (provider in {"openai", "openai-compatible", "ollama"} and not base_url):
            return None
        if provider == "openai" and not api_key:
            return None
        return AiConfig(provider, model, api_key, base_url, timeout_seconds(), "")
    # Existing self-hosted Ollama remains available without new provider imports.
    from ...config import settings

    if settings.OLLAMA_URL:
        return AiConfig("ollama", settings.OLLAMA_MODEL, "", settings.OLLAMA_URL,
                        timeout_seconds(), "")
    return None


def _reserve_request(user_id: int, message_id: str, config: AiConfig, schema: dict,
                     manual_retry: bool = False) -> bool:
    """Atomically count one request and claim its message key for this UTC day."""
    from datetime import UTC, datetime, timedelta

    today = datetime.now(UTC).date().isoformat()
    now = datetime.now(UTC).isoformat()
    config_identity = hashlib.sha256(
        f"{config.provider}|{config.model}|{config.base_url}|{config.api_key}".encode()
    ).hexdigest()
    schema_identity = hashlib.sha256(json.dumps(schema, sort_keys=True).encode()).hexdigest()
    with db_write() as conn:
        # Claim quota and request state under SQLite's cross-process write lock.
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute("SELECT * FROM email_ai_requests WHERE user_id=? AND message_id=?",
                                (user_id, message_id)).fetchone()
        new_cycle = False
        if existing:
            stale = (existing["outcome"] == "running" and
                     existing["updated_at"] < (datetime.now(UTC) - timedelta(minutes=5)).isoformat())
            running = existing["outcome"] == "running"
            identities_match = (existing["config_identity"] == config_identity and
                                existing["schema_identity"] == schema_identity)
            changed_identity = not identities_match
            due_retry = (identities_match and
                         existing["outcome"] in {"timeout", "unreachable", "rate_limited"}
                         and existing["next_retry_at"] and existing["next_retry_at"] <= now)
            if running:
                # Manual retries and changed identities never steal a live claim.
                if not stale:
                    return False
                if changed_identity:
                    new_cycle = True
                elif existing["attempts"] >= MAX_ATTEMPTS:
                    return False
            elif changed_identity:
                new_cycle = True
            elif manual_retry:
                # An explicit user retry starts another bounded cycle, even
                # after three automatic attempts or a response that downstream
                # validation could not use.
                new_cycle = True
            elif not (due_retry and existing["attempts"] < MAX_ATTEMPTS):
                return False

        conn.execute("""INSERT INTO email_ai_daily_usage(user_id,usage_date,calls)
            VALUES(?,?,0) ON CONFLICT(user_id,usage_date) DO NOTHING""", (user_id, today))
        changed = conn.execute(
            "UPDATE email_ai_daily_usage SET calls=calls+1 "
            "WHERE user_id=? AND usage_date=? AND calls < ?",
            (user_id, today, daily_limit()),
        ).rowcount
        if not changed:
            return False
        if existing:
            conn.execute("""UPDATE email_ai_requests SET usage_date=?, outcome='running',
                updated_at=?, next_retry_at=NULL,
                attempts=CASE WHEN ? THEN 1 ELSE attempts+1 END,
                config_identity=?, schema_identity=?
                WHERE user_id=? AND message_id=?""",
                         (today, now, int(new_cycle), config_identity, schema_identity, user_id, message_id))
        else:
            conn.execute("""INSERT INTO email_ai_requests(user_id,message_id,usage_date,outcome,
                updated_at,next_retry_at,attempts,config_identity,schema_identity)
                VALUES(?,?,?,'running',?,NULL,1,?,?)""",
                         (user_id, message_id, today, now, config_identity, schema_identity))
    return True


def _finish_request(user_id: int, message_id: str, outcome: str,
                    input_tokens: int = 0, output_tokens: int = 0, *, retryable: bool = False,
                    retry_after_seconds: int | None = None) -> None:
    from datetime import UTC, datetime, timedelta

    now_dt = datetime.now(UTC)
    today = now_dt.date().isoformat()
    next_retry = None
    if retryable:
        delay = 600 if retry_after_seconds is None else max(1, retry_after_seconds)
        next_retry = (now_dt + timedelta(seconds=min(delay, 86400))).isoformat()
    with db_write() as conn:
        conn.execute("""UPDATE email_ai_requests SET outcome=?, updated_at=?, next_retry_at=?
            WHERE user_id=? AND message_id=?""",
                     (outcome, now_dt.isoformat(), next_retry, user_id, message_id))
        conn.execute("""UPDATE email_ai_daily_usage SET input_tokens=input_tokens+?,
            output_tokens=output_tokens+?, successes=successes+?, failures=failures+?
            WHERE user_id=? AND usage_date=?""",
                     (input_tokens, output_tokens, int(outcome == "extracted"), int(outcome != "extracted"), user_id, today))


def mark_email_ai_result_failed(user_id: int, message_id: str, outcome: str) -> None:
    """Reclassify a syntactically valid but semantically wrong test answer."""
    from datetime import UTC, datetime

    today = datetime.now(UTC).date().isoformat()
    with db_write() as conn:
        row = conn.execute(
            "SELECT usage_date,outcome FROM email_ai_requests WHERE user_id=? AND message_id=?",
            (user_id, message_id),
        ).fetchone()
        if not row or row["outcome"] != "extracted":
            return
        conn.execute(
            "UPDATE email_ai_requests SET outcome=?, updated_at=? WHERE user_id=? AND message_id=?",
            (outcome, datetime.now(UTC).isoformat(), user_id, message_id),
        )
        conn.execute(
            "UPDATE email_ai_daily_usage SET successes=MAX(0,successes-1), failures=failures+1 "
            "WHERE user_id=? AND usage_date=?",
            (user_id, row["usage_date"] or today),
        )


def _reserve_retry(user_id: int, message_id: str) -> bool:
    from datetime import UTC, datetime

    today = datetime.now(UTC).date().isoformat()
    with db_write() as conn:
        conn.execute("BEGIN IMMEDIATE")
        request = conn.execute(
            "SELECT attempts,outcome FROM email_ai_requests WHERE user_id=? AND message_id=?",
            (user_id, message_id),
        ).fetchone()
        if not request or request["outcome"] != "running" or request["attempts"] >= MAX_ATTEMPTS:
            return False
        changed = conn.execute(
            "UPDATE email_ai_daily_usage SET calls=calls+1 "
            "WHERE user_id=? AND usage_date=? AND calls < ?",
            (user_id, today, daily_limit()),
        ).rowcount
        if not changed:
            return False
        changed = conn.execute(
            "UPDATE email_ai_requests SET attempts=attempts+1 "
            "WHERE user_id=? AND message_id=? AND outcome='running' AND attempts < ?",
            (user_id, message_id, MAX_ATTEMPTS),
        ).rowcount
        if not changed:
            return False
    return True


def email_ai_json(user_id: int, message_id: str, *, system: str, user: str,
                  schema: dict, manual_retry: bool = False) -> EmailAiResult:
    """Make one deduplicated, quota-accounted JSON call with one truncation retry.

    Outcomes: extracted, invalid_response, authentication_error, configuration_error,
    timeout, rate_limited, unreachable, disabled, duplicate, quota_exceeded, truncated.
    Transient transport outcomes are released for a later scheduler attempt.
    """
    config = email_provider_config()
    if config is None:
        return EmailAiResult("disabled")
    if not email_ai_consent(user_id):
        return EmailAiResult("consent_required")
    if not message_id:
        return EmailAiResult("configuration_error")
    if not _reserve_request(user_id, message_id, config, schema, manual_retry):
        # Distinguish duplicate from quota in a read of the existing claim.
        from ...database import db_conn
        with db_conn() as conn:
            duplicate = conn.execute("SELECT 1 FROM email_ai_requests WHERE user_id=? AND message_id=?",
                                     (user_id, message_id)).fetchone()
        return EmailAiResult("duplicate" if duplicate else "quota_exceeded")

    # Token totals come only from provider-reported usage. Failed requests and
    # providers without usage data add zero; do not estimate from characters.
    input_tokens = 0
    total_input_tokens = 0
    total_output_tokens = 0
    attempts = 0
    try:
        while attempts < MAX_TRUNCATION_ATTEMPTS:
            if attempts and not _reserve_retry(user_id, message_id):
                _finish_request(user_id, message_id, "truncated", total_input_tokens, total_output_tokens)
                return EmailAiResult("quota_exceeded", input_tokens=total_input_tokens,
                                     output_tokens=total_output_tokens)
            attempts += 1
            try:
                data, usage = complete_json_with_usage(
                    config, system=system, user=user, schema=schema,
                    max_tokens=max_output_tokens(),
                )
                total_input_tokens += usage.get("input_tokens", 0)
                total_output_tokens += usage.get("output_tokens", 0)
                _finish_request(user_id, message_id, "extracted", total_input_tokens, total_output_tokens)
                return EmailAiResult("extracted", data=data, input_tokens=total_input_tokens,
                                     output_tokens=total_output_tokens)
            except AiBadAnswerError as error:
                if "cut off" not in str(error).lower() and "truncated" not in str(error).lower():
                    _finish_request(user_id, message_id, "invalid_response", total_input_tokens, total_output_tokens)
                    return EmailAiResult("invalid_response", input_tokens=total_input_tokens,
                                         output_tokens=total_output_tokens)
                if attempts >= MAX_TRUNCATION_ATTEMPTS:
                    _finish_request(user_id, message_id, "truncated", total_input_tokens, total_output_tokens)
                    return EmailAiResult("truncated", input_tokens=total_input_tokens,
                                         output_tokens=total_output_tokens)
        _finish_request(user_id, message_id, "truncated", total_input_tokens, total_output_tokens)
        return EmailAiResult("truncated", input_tokens=total_input_tokens,
                             output_tokens=total_output_tokens)
    except AiNotConfiguredError:
        _finish_request(user_id, message_id, "configuration_error", input_tokens, 0)
        return EmailAiResult("configuration_error", input_tokens=input_tokens)
    except AiTimeoutError:
        _finish_request(user_id, message_id, "timeout", input_tokens, 0, retryable=True)
        return EmailAiResult("timeout", retryable=True, input_tokens=input_tokens)
    except AiRateLimitError as error:
        _finish_request(
            user_id,
            message_id,
            "rate_limited",
            input_tokens,
            0,
            retryable=True,
            retry_after_seconds=error.retry_after_seconds,
        )
        return EmailAiResult("rate_limited", retryable=True, input_tokens=input_tokens)
    except AiUnreachableError as error:
        text = str(error).lower()
        outcome = "authentication_error" if "key" in text or "auth" in text else (
            "rate_limited" if "429" in text or "rate" in text else (
                "timeout" if "timeout" in text else "unreachable"))
        retryable = outcome in {"rate_limited", "timeout", "unreachable"}
        _finish_request(user_id, message_id, outcome, input_tokens, 0, retryable=retryable)
        return EmailAiResult(outcome, retryable=retryable, input_tokens=input_tokens)
    except Exception:
        logger.warning("Unexpected email AI provider error; response details suppressed")
        _finish_request(user_id, message_id, "unreachable", input_tokens, 0, retryable=True)
        return EmailAiResult("unreachable", retryable=True, input_tokens=input_tokens)
