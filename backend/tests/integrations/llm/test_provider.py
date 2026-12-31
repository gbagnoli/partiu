"""Mocked tests for the consent and quota checked email AI interface."""

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from backend.database import db_conn, db_write
from backend.integrations.ai.client import (
    AiBadAnswerError,
    AiRateLimitError,
    AiTimeoutError,
    AiUnreachableError,
)
from backend.integrations.llm import provider


def _consent(user_id: int) -> None:
    provider.set_email_ai_consent(user_id, True)


class TestEmailAiJson:
    def test_explicit_ollama_requires_a_nonempty_url(self, auth_client, monkeypatch):
        monkeypatch.setenv("AI_EMAIL_MODE", "manual")
        monkeypatch.setenv("AI_EMAIL_PROVIDER", "ollama")
        monkeypatch.setenv("AI_EMAIL_MODEL", "local-model")
        monkeypatch.setenv("AI_EMAIL_BASE_URL", "")
        monkeypatch.setenv("OLLAMA_URL", "")
        assert provider.email_provider_config() is None
        monkeypatch.setenv("AI_EMAIL_BASE_URL", "http://ollama:11434")
        config = provider.email_provider_config()
        assert config is not None and config.base_url == "http://ollama:11434"

    def test_requires_user_consent_before_provider_call(self, auth_client):
        with patch.object(provider, "email_provider_config", return_value=object()), patch.object(
            provider, "complete_json_with_usage"
        ) as call:
            result = provider.email_ai_json(
                1, "message-1", system="s", user="u", schema={"type": "object"}
            )
        assert result.outcome == "consent_required"
        call.assert_not_called()

    def test_enforces_atomic_per_user_daily_quota_and_deduplicates(self, auth_client, monkeypatch):
        _consent(1)
        monkeypatch.setattr(provider, "daily_limit", lambda: 2)
        config = provider.AiConfig("openai-compatible", "mock", "", "http://mock/v1", 90, "")
        with (
            patch.object(provider, "email_provider_config", return_value=config),
            patch.object(provider, "complete_json_with_usage", return_value=({"has_flight": False}, {
                "input_tokens": 30, "output_tokens": 4,
            })) as call,
        ):
            first = provider.email_ai_json(
                1, "message-1", system="s", user="u", schema={"type": "object"}
            )
            duplicate = provider.email_ai_json(
                1, "message-1", system="s", user="u", schema={"type": "object"}
            )
            second = provider.email_ai_json(
                1, "message-2", system="s", user="u", schema={"type": "object"}
            )
            over_limit = provider.email_ai_json(
                1, "message-3", system="s", user="u", schema={"type": "object"}
            )
        assert first.outcome == second.outcome == "extracted"
        assert first.input_tokens == 30 and first.output_tokens == 4
        assert duplicate.outcome == "duplicate"
        assert over_limit.outcome == "quota_exceeded"
        assert call.call_count == 2
        with db_conn() as conn:
            totals = conn.execute(
                "SELECT calls,input_tokens,output_tokens FROM email_ai_daily_usage WHERE user_id=1"
            ).fetchone()
        assert tuple(totals) == (2, 60, 8)

    def test_truncation_gets_one_bounded_retry(self, auth_client):
        _consent(1)
        config = provider.AiConfig("openai-compatible", "mock", "", "http://mock/v1", 90, "")
        with (
            patch.object(provider, "email_provider_config", return_value=config),
            patch.object(provider, "complete_json_with_usage", side_effect=AiBadAnswerError("The answer was cut off")) as call,
        ):
            result = provider.email_ai_json(
                1, "message-1", system="s", user="u", schema={"type": "object"}
            )
        assert result.outcome == "truncated"
        assert call.call_count == 2
        assert all(item.kwargs["max_tokens"] <= 4096 for item in call.call_args_list)

    def test_manual_retry_can_retry_a_settled_failure(self, auth_client):
        _consent(1)
        config = provider.AiConfig("openai-compatible", "mock", "", "http://mock/v1", 90, "")
        with (
            patch.object(provider, "email_provider_config", return_value=config),
            patch.object(provider, "complete_json_with_usage", side_effect=[
                AiBadAnswerError("The answer was not JSON"),
                ({"has_flight": False}, {"input_tokens": 9, "output_tokens": 2}),
            ]) as call,
        ):
            first = provider.email_ai_json(
                1, "message-1", system="s", user="u", schema={"type": "object"}
            )
            second = provider.email_ai_json(
                1, "message-1", system="s", user="u", schema={"type": "object"},
                manual_retry=True,
            )
        assert first.outcome == "invalid_response"
        assert second.outcome == "extracted"
        assert call.call_count == 2

    def test_rate_limit_retry_after_is_persisted_without_estimated_tokens(self, auth_client):
        _consent(1)
        config = provider.AiConfig("openai-compatible", "mock", "", "http://mock/v1", 90, "")
        with patch.object(provider, "email_provider_config", return_value=config), patch.object(
            provider, "complete_json_with_usage", side_effect=AiRateLimitError(73)
        ):
            result = provider.email_ai_json(1, "rate-limited", system="long system", user="long input", schema={})
        assert result.outcome == "rate_limited"
        with db_conn() as conn:
            request = conn.execute(
                "SELECT updated_at,next_retry_at FROM email_ai_requests WHERE user_id=1 AND message_id='rate-limited'"
            ).fetchone()
            usage = conn.execute(
                "SELECT calls,input_tokens,output_tokens,successes,failures FROM email_ai_daily_usage WHERE user_id=1"
            ).fetchone()
        from datetime import datetime

        delay = (datetime.fromisoformat(request["next_retry_at"]) - datetime.fromisoformat(request["updated_at"])).total_seconds()
        assert 72 <= delay <= 74
        assert tuple(usage) == (1, 0, 0, 0, 1)

    def test_timeout_is_typed_transient_failure_without_estimated_tokens(self, auth_client):
        _consent(1)
        config = provider.AiConfig("openai-compatible", "mock", "", "http://mock/v1", 90, "")
        with patch.object(provider, "email_provider_config", return_value=config), patch.object(
            provider, "complete_json_with_usage", side_effect=AiTimeoutError("timeout")
        ):
            result = provider.email_ai_json(1, "timed-out", system="long system", user="long input", schema={})
        assert result.outcome == "timeout" and result.retryable
        summary = provider.email_ai_settings_summary(1)
        assert summary["input_tokens"] == 0 and summary["failures"] == 1

    def test_config_and_schema_changes_start_new_request_cycles(self, auth_client):
        first_config = provider.AiConfig("openai-compatible", "model-a", "", "http://one/v1", 90, "")
        second_config = provider.AiConfig("openai-compatible", "model-b", "", "http://two/v1", 90, "")
        assert provider._reserve_request(1, "identity-change", first_config, {"type": "object"})
        provider._finish_request(1, "identity-change", "invalid_response")
        assert provider._reserve_request(1, "identity-change", second_config, {"type": "object"})
        with db_conn() as conn:
            row = conn.execute(
                "SELECT attempts,config_identity,schema_identity FROM email_ai_requests "
                "WHERE user_id=1 AND message_id='identity-change'"
            ).fetchone()
        assert row["attempts"] == 1
        assert row["config_identity"] != ""
        changed_config_identity = row["config_identity"]
        first_schema_identity = row["schema_identity"]
        provider._finish_request(1, "identity-change", "invalid_response")
        assert provider._reserve_request(1, "identity-change", second_config, {"type": "array"})
        with db_conn() as conn:
            row = conn.execute(
                "SELECT attempts,config_identity,schema_identity FROM email_ai_requests "
                "WHERE user_id=1 AND message_id='identity-change'"
            ).fetchone()
        assert row["attempts"] == 1
        assert row["config_identity"] == changed_config_identity
        assert row["schema_identity"] != first_schema_identity

    def test_manual_retry_restarts_exhausted_failure_but_cannot_steal_running_claim(self, auth_client):
        config = provider.AiConfig("openai-compatible", "mock", "", "http://mock/v1", 90, "")
        assert provider._reserve_request(1, "exhausted", config, {"type": "object"})
        with db_write() as conn:
            conn.execute(
                "UPDATE email_ai_requests SET attempts=? WHERE user_id=1 AND message_id='exhausted'",
                (provider.MAX_ATTEMPTS,),
            )
        provider._finish_request(1, "exhausted", "authentication_error")
        assert not provider._reserve_request(1, "exhausted", config, {"type": "object"})
        assert provider._reserve_request(1, "exhausted", config, {"type": "object"}, manual_retry=True)
        with db_conn() as conn:
            attempts = conn.execute(
                "SELECT attempts FROM email_ai_requests WHERE user_id=1 AND message_id='exhausted'"
            ).fetchone()[0]
        assert attempts == 1
        assert not provider._reserve_request(1, "exhausted", config, {"type": "object"}, manual_retry=True)

    def test_explicit_manual_retry_can_restart_a_settled_response(self, auth_client):
        config = provider.AiConfig("openai-compatible", "mock", "", "http://mock/v1", 90, "")
        assert provider._reserve_request(1, "settled-response", config, {"type": "object"})
        provider._finish_request(1, "settled-response", "extracted")
        assert provider._reserve_request(
            1, "settled-response", config, {"type": "object"}, manual_retry=True
        )

    def test_concurrent_reservations_cannot_exceed_daily_quota(self, auth_client, monkeypatch):
        monkeypatch.setattr(provider, "daily_limit", lambda: 1)
        config = provider.AiConfig("openai-compatible", "mock", "", "http://mock/v1", 90, "")
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(
                lambda index: provider._reserve_request(1, f"concurrent-{index}", config, {}),
                range(8),
            ))
        assert sum(results) == 1
        with db_conn() as conn:
            calls = conn.execute(
                "SELECT calls FROM email_ai_daily_usage WHERE user_id=1"
            ).fetchone()[0]
        assert calls == 1

    def test_authentication_failure_is_terminal_until_manual_retry(self, auth_client):
        _consent(1)
        config = provider.AiConfig("openai-compatible", "mock", "", "http://mock/v1", 90, "")
        with patch.object(provider, "email_provider_config", return_value=config), patch.object(
            provider, "complete_json_with_usage", side_effect=AiUnreachableError("HTTP 401 unauthorized")
        ):
            result = provider.email_ai_json(1, "auth-failure", system="s", user="u", schema={})
        assert result.outcome == "authentication_error"
        with db_conn() as conn:
            row = conn.execute(
                "SELECT attempts,outcome FROM email_ai_requests WHERE user_id=1 AND message_id='auth-failure'"
            ).fetchone()
        assert tuple(row) == (1, "authentication_error")
