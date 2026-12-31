"""Typed transport errors and Retry-After parsing for the shared AI client."""

from unittest.mock import Mock, patch

import httpx
import pytest

from backend.integrations.ai import client


class TestAiClientTransportErrors:
    def test_http_429_is_typed_and_keeps_retry_after(self):
        response = Mock(status_code=429, headers={"retry-after": "42"})
        config = client.AiConfig("openai-compatible", "m", "", "http://mock/v1", 4, "")
        with patch.object(client.httpx, "post", return_value=response):
            with pytest.raises(client.AiRateLimitError) as caught:
                client.complete_json_with_usage(config, system="s", user="u", schema={})
        assert caught.value.retry_after_seconds == 42

    def test_timeout_is_typed(self):
        config = client.AiConfig("openai-compatible", "m", "", "http://mock/v1", 4, "")
        with patch.object(client.httpx, "post", side_effect=httpx.ReadTimeout("slow")):
            with pytest.raises(client.AiTimeoutError):
                client.complete_json_with_usage(config, system="s", user="u", schema={})
