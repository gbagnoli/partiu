"""Tests for the optional-integration status report.

The two invariants worth guarding: no key value ever leaves the server, and
Photon is reported with three states rather than a set/unset boolean.
"""

from unittest.mock import patch

import bcrypt
from fastapi.testclient import TestClient

from backend.settings.integrations import PUBLIC_PHOTON_URL, integration_statuses


def _by_key(statuses):
    return {s.key: s for s in statuses}


class TestStatuses:
    def test_reports_every_optional_integration(self):
        assert set(_by_key(integration_statuses())) == {
            "carto",
            "aviationstack",
            "photon",
            "routing",
            "weather",
            "kitinerary",
            "ai_suggestions",
            "ai_email",
            "ollama",
            "push",
        }

    def test_email_ai_status_obeys_disabled_mode(self, monkeypatch):
        from backend.settings.integrations import _ai_email_status

        monkeypatch.setenv("AI_EMAIL_MODE", "disabled")
        monkeypatch.setenv("AI_EMAIL_PROVIDER", "openai")
        monkeypatch.setenv("AI_EMAIL_MODEL", "test-model")
        monkeypatch.setenv("AI_EMAIL_API_KEY", "secret")
        assert _ai_email_status().state == "disabled"

    def test_an_unset_key_is_reported_with_its_env_var(self):
        from backend.settings import integrations

        with patch.object(integrations.settings, "CARTO_API_KEY", ""):
            carto = _by_key(integration_statuses())["carto"]

        assert carto.configured is False
        assert carto.state == "unset"
        assert carto.env_var == "CARTO_API_KEY"

    def test_a_set_key_is_reported_as_configured(self):
        from backend.settings import integrations

        with patch.object(integrations.settings, "AVIATIONSTACK_API_KEY", "secret-value"):
            aviationstack = _by_key(integration_statuses())["aviationstack"]

        assert aviationstack.configured is True
        assert aviationstack.state == "set"

    def test_no_key_value_is_ever_exposed(self):
        """The whole point of reporting `configured` rather than the value."""
        from backend.settings import integrations

        secret = "super-secret-key-value"
        with (
            patch.object(integrations.settings, "CARTO_API_KEY", secret),
            patch.object(integrations.settings, "AVIATIONSTACK_API_KEY", secret),
            patch.object(integrations.settings, "VAPID_PRIVATE_KEY", secret),
        ):
            rendered = repr(integration_statuses())

        assert secret not in rendered

    def test_push_offers_no_env_var_because_the_ui_generates_it(self):
        """Telling an admin to hand-edit VAPID_PRIVATE_KEY would be worse advice
        than the generate button that already exists."""
        assert _by_key(integration_statuses())["push"].env_var is None


class TestPhotonStates:
    """Photon defaults to a public instance, so a set/unset boolean would claim
    credit for something the admin never chose."""

    def test_the_default_is_reported_as_the_public_instance(self):
        from backend.settings import integrations

        with patch.object(integrations.settings, "PHOTON_URL", PUBLIC_PHOTON_URL):
            photon = _by_key(integration_statuses())["photon"]

        assert photon.configured is True
        assert photon.state == "public_instance"

    def test_a_trailing_slash_is_still_the_public_instance(self):
        from backend.settings import integrations

        with patch.object(integrations.settings, "PHOTON_URL", PUBLIC_PHOTON_URL + "/"):
            assert _by_key(integration_statuses())["photon"].state == "public_instance"

    def test_another_url_is_self_hosted(self):
        from backend.settings import integrations

        with patch.object(integrations.settings, "PHOTON_URL", "http://photon.internal:2322"):
            photon = _by_key(integration_statuses())["photon"]

        assert photon.configured is True
        assert photon.state == "self_hosted"

    def test_an_empty_url_is_disabled_not_merely_unset(self):
        from backend.settings import integrations

        with patch.object(integrations.settings, "PHOTON_URL", ""):
            photon = _by_key(integration_statuses())["photon"]

        assert photon.configured is False
        assert photon.state == "disabled"


class TestStartupLog:
    def test_the_summary_is_info_not_a_warning(self, caplog):
        """These are optional; warning about a deliberate configuration is how
        people learn to ignore warnings."""
        import logging

        from backend.settings.integrations import log_integration_summary

        with caplog.at_level(logging.INFO, logger="backend.settings.integrations"):
            log_integration_summary()

        records = [r for r in caplog.records if "Optional integrations" in r.message]
        assert records
        assert all(r.levelno == logging.INFO for r in records)

    def test_the_summary_names_what_is_missing(self, caplog):
        import logging

        from backend.settings import integrations

        with (
            patch.object(integrations.settings, "CARTO_API_KEY", ""),
            patch.object(integrations.settings, "AVIATIONSTACK_API_KEY", "x"),
            caplog.at_level(logging.INFO, logger="backend.settings.integrations"),
        ):
            integrations.log_integration_summary()

        text = " ".join(r.getMessage() for r in caplog.records)
        assert "carto" in text
        assert "not configured" in text

    def test_the_summary_never_contains_a_key(self, caplog):
        import logging

        from backend.settings import integrations

        secret = "super-secret-key-value"
        with (
            patch.object(integrations.settings, "CARTO_API_KEY", secret),
            caplog.at_level(logging.INFO, logger="backend.settings.integrations"),
        ):
            integrations.log_integration_summary()

        assert secret not in " ".join(r.getMessage() for r in caplog.records)


class TestEndpoint:
    def test_email_ai_consent_is_per_user_and_config_is_reported_without_secrets(
        self, auth_client, monkeypatch
    ):
        monkeypatch.setenv("AI_EMAIL_MODE", "manual")
        monkeypatch.setenv("AI_EMAIL_PROVIDER", "openai")
        monkeypatch.setenv("AI_EMAIL_MODEL", "test-model")
        monkeypatch.setenv("AI_EMAIL_API_KEY", "never-return-this")
        initial = auth_client.get("/api/settings/email-ai")
        assert initial.status_code == 200
        assert initial.json() == {
            "configured": True,
            "available": True,
            "consent": False,
            "mode": "manual",
            "provider": "openai",
            "model": "test-model",
            "daily_limit": 20,
            "calls_today": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "successes": 0,
            "failures": 0,
        }
        saved = auth_client.put("/api/settings/email-ai", json={"consent": True})
        assert saved.json()["consent"] is True
        assert "never-return-this" not in saved.text

    def test_synthetic_provider_test_requires_cost_ack_and_uses_daily_quota(
        self, auth_client, monkeypatch
    ):
        from backend.integrations.llm import provider

        secret = "never-return-test-secret"
        monkeypatch.setenv("AI_EMAIL_MODE", "manual")
        monkeypatch.setenv("AI_EMAIL_PROVIDER", "openai")
        monkeypatch.setenv("AI_EMAIL_MODEL", "synthetic-test-model")
        monkeypatch.setenv("AI_EMAIL_API_KEY", secret)
        auth_client.put("/api/settings/email-ai", json={"consent": True})
        with patch.object(provider, "complete_json_with_usage", return_value=(
            {"hotel_name": "Saffron Lantern Inn", "check_in": "2030-04-12", "check_out": "2030-04-15"},
            {"input_tokens": 13, "output_tokens": 2},
        )) as call:
            refused = auth_client.post("/api/settings/email-ai/test", json={"confirm_cost": False})
            assert refused.status_code == 400
            call.assert_not_called()
            tested = auth_client.post("/api/settings/email-ai/test", json={"confirm_cost": True})
        assert tested.status_code == 200
        assert tested.json() == {
            "outcome": "extracted", "input_tokens": 13, "output_tokens": 2,
            "calls_today": 1, "daily_limit": 20,
        }
        assert secret not in tested.text
        call.assert_called_once()
        assert "Saffron Lantern Inn" in call.call_args.kwargs["user"]
        assert "2030-04-12" in call.call_args.kwargs["user"]

    def test_synthetic_provider_test_marks_wrong_values_as_failure(self, auth_client, monkeypatch):
        from backend.database import db_conn
        from backend.integrations.llm import provider

        monkeypatch.setenv("AI_EMAIL_MODE", "manual")
        monkeypatch.setenv("AI_EMAIL_PROVIDER", "openai")
        monkeypatch.setenv("AI_EMAIL_MODEL", "synthetic-test-model")
        monkeypatch.setenv("AI_EMAIL_API_KEY", "test-secret")
        auth_client.put("/api/settings/email-ai", json={"consent": True})
        with patch.object(provider, "complete_json_with_usage", return_value=(
            {"hotel_name": "Wrong Hotel", "check_in": "2030-04-12", "check_out": "2030-04-15"},
            {"input_tokens": 9, "output_tokens": 3},
        )):
            response = auth_client.post("/api/settings/email-ai/test", json={"confirm_cost": True})
        assert response.json()["outcome"] == "invalid_response"
        with db_conn() as conn:
            row = conn.execute(
                "SELECT successes,failures FROM email_ai_daily_usage WHERE user_id=1"
            ).fetchone()
        assert tuple(row) == (0, 1)

    def test_admin_gets_the_status_list(self, auth_client):
        r = auth_client.get("/api/settings/admin/integrations")
        assert r.status_code == 200
        keys = {row["key"] for row in r.json()}
        assert {
            "carto",
            "aviationstack",
            "photon",
            "routing",
            "weather",
            "kitinerary",
            "ai_suggestions",
            "ai_email",
            "ollama",
            "push",
        } == keys

    def test_the_response_carries_no_key_material(self, auth_client):
        from backend.settings import integrations

        secret = "super-secret-key-value"
        with patch.object(integrations.settings, "CARTO_API_KEY", secret):
            body = auth_client.get("/api/settings/admin/integrations").text

        assert secret not in body

    def test_the_ai_key_is_reported_but_never_sent(self, auth_client, monkeypatch):
        secret = "sk-ai-secret-value"
        monkeypatch.setenv("AI_SUGGESTIONS_PROVIDER", "anthropic")
        monkeypatch.setenv("AI_SUGGESTIONS_API_KEY", secret)
        r = auth_client.get("/api/settings/admin/integrations")
        row = next(x for x in r.json() if x["key"] == "ai_suggestions")
        assert row["configured"] is True and row["env_var"] == "AI_SUGGESTIONS_PROVIDER"
        assert secret not in r.text

    def test_unauthenticated_is_refused(self, client):
        assert client.get("/api/settings/admin/integrations").status_code == 401

    def test_a_non_admin_is_refused(self, api_app, auth_client):
        """Every one of these is a server-level setting, so a regular user can
        do nothing with the answer."""
        from backend.database import db_write

        with db_write() as conn:
            ph = bcrypt.hashpw(b"pass1234", bcrypt.gensalt()).decode()
            conn.execute(
                "INSERT OR IGNORE INTO users (username, password_hash, is_admin) VALUES (?, ?, 0)",
                ("integ_regular", ph),
            )
        c = TestClient(api_app, raise_server_exceptions=True, base_url="https://testserver")
        assert (
            c.post(
                "/api/auth/login", json={"username": "integ_regular", "password": "pass1234"}
            ).status_code
            == 200
        )

        assert c.get("/api/settings/admin/integrations").status_code == 403


class TestKitineraryStatus:
    def _status(self):
        return _by_key(integration_statuses())["kitinerary"]

    def test_installed_binary_is_configured(self, tmp_path):
        from backend.settings import integrations

        binary = tmp_path / "kitinerary-extractor"
        binary.write_text("#!/bin/sh\n")
        binary.chmod(0o755)
        with patch.object(integrations.settings, "KITINERARY_EXTRACTOR", str(binary)):
            status = self._status()
        assert (status.configured, status.state) == (True, "set")
        assert status.env_var == "KITINERARY_EXTRACTOR"

    def test_a_missing_binary_is_not_configured(self, tmp_path):
        from backend.settings import integrations

        with patch.object(integrations.settings, "KITINERARY_EXTRACTOR", str(tmp_path / "nope")):
            status = self._status()
        assert (status.configured, status.state) == (False, "unset")

    def test_emptied_variable_is_disabled(self):
        from backend.settings import integrations

        with patch.object(integrations.settings, "KITINERARY_EXTRACTOR", ""):
            status = self._status()
        assert (status.configured, status.state) == (False, "disabled")
