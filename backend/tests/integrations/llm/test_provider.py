"""Mocked tests for the consent and quota checked email AI interface."""

from unittest.mock import patch

from backend.database import db_conn
from backend.integrations.ai.client import AiBadAnswerError
from backend.integrations.llm import provider


def _consent(user_id: int) -> None:
    provider.set_email_ai_consent(user_id, True)


class TestEmailAiJson:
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
