"""Shared proxy login is a pinned existing admin, resolved on every request."""

import pytest

from backend.config import ProxyAdminConfig, _proxy_admin_from_env, settings
from backend.database import db_write


class TestProxyAdminAuth:
    @pytest.mark.parametrize("value", ["", " ", "null", "[]", '{"user_id":0,"logins":[]}'])
    def test_explicit_malformed_config_is_not_disabled(self, monkeypatch, value):
        monkeypatch.setenv("PARTIU_PROXY_ADMIN", value)
        with pytest.raises(RuntimeError):
            _proxy_admin_from_env()

    def test_config_absence_keeps_native_mode(self, monkeypatch):
        monkeypatch.delenv("PARTIU_PROXY_ADMIN", raising=False)
        assert _proxy_admin_from_env() is None

    def test_exact_allowlist_and_no_native_fallback(self, client, monkeypatch):
        setup = client.post("/api/auth/setup", json={"username": "admin", "password": "password123"})
        assert setup.status_code == 200
        user_id = setup.json()["id"]
        cookie = client.cookies.get("session")
        monkeypatch.setattr(
            settings,
            "PARTIU_PROXY_ADMIN",
            ProxyAdminConfig(user_id=user_id, logins=("one@example.org", "two@example.org")),
        )

        assert client.get("/api/auth/me").status_code == 401  # old native cookie is not fallback
        assert client.get(
            "/api/auth/me", headers={"X-Partiu-Verified-User": "ONE@example.org"}
        ).status_code == 401
        assert client.get(
            "/api/auth/me", headers={"X-Partiu-Verified-User": "unknown@example.org"}
        ).status_code == 401
        response = client.get(
            "/api/auth/me", headers={"X-Partiu-Verified-User": "one@example.org"}
        )
        assert response.status_code == 200
        assert response.json()["id"] == user_id
        matching_pair = client.get(
            "/api/auth/me",
            headers={
                "X-Partiu-Verified-User": "one@example.org",
                "X-Skillet-User": "one@example.org",
            },
        )
        assert matching_pair.status_code == 200
        conflict = client.get(
            "/api/auth/me",
            headers={
                "X-Partiu-Verified-User": "one@example.org",
                "X-Skillet-User": "two@example.org",
            },
        )
        assert conflict.status_code == 401
        duplicate_skillet = client.get(
            "/api/auth/me",
            headers=[
                ("X-Partiu-Verified-User", "one@example.org"),
                ("X-Skillet-User", "one@example.org"),
                ("X-Skillet-User", "one@example.org"),
            ],
        )
        assert duplicate_skillet.status_code == 401
        assert client.post(
            "/api/auth/login", json={"username": "admin", "password": "password123"}
        ).status_code == 404
        assert client.post(
            "/api/auth/setup", json={"username": "other", "password": "password123"}
        ).status_code == 404
        assert client.post("/api/auth/oidc/start", json={}).status_code == 404
        assert client.get("/api/auth/public-config").json() == {
            "demo": False,
            "demo_username": "",
            "demo_password": "",
            "oidc_enabled": False,
            "oidc_provider_name": "",
            "password_login": False,
            "proxy_auth": True,
        }
        # A duplicate identity field is rejected, even when one value is valid.
        duplicate = client.get(
            "/api/auth/me",
            headers=[
                ("X-Partiu-Verified-User", "one@example.org"),
                ("X-Partiu-Verified-User", "two@example.org"),
            ],
        )
        assert duplicate.status_code == 401
        assert cookie  # proves this client had a native session before proxy mode

    def test_missing_or_demoted_pinned_admin_fails_closed(self, client, monkeypatch):
        setup = client.post("/api/auth/setup", json={"username": "admin", "password": "password123"})
        user_id = setup.json()["id"]
        monkeypatch.setattr(
            settings,
            "PARTIU_PROXY_ADMIN",
            ProxyAdminConfig(user_id=user_id, logins=("one@example.org",)),
        )
        headers = {"X-Partiu-Verified-User": "one@example.org"}
        assert client.get("/api/auth/me", headers=headers).status_code == 200
        with db_write() as conn:
            conn.execute("UPDATE users SET is_admin = 0 WHERE id = ?", (user_id,))
        assert client.get("/api/auth/me", headers=headers).status_code == 403

    def test_calendar_management_uses_pinned_identity_and_feed_stays_token_only(
        self, client, monkeypatch
    ):
        setup = client.post("/api/auth/setup", json={"username": "admin", "password": "password123"})
        user_id = setup.json()["id"]
        created = client.post(
            "/api/calendar-subscriptions", json={"name": "Travel", "scope": "all"}
        )
        assert created.status_code == 201
        feed_path = created.json()["feed_path"]
        monkeypatch.setattr(
            settings,
            "PARTIU_PROXY_ADMIN",
            ProxyAdminConfig(user_id=user_id, logins=("one@example.org",)),
        )
        client.cookies.clear()
        headers = {"X-Partiu-Verified-User": "one@example.org"}
        assert client.get("/api/calendar-subscriptions", headers=headers).status_code == 200
        assert client.get(
            "/api/calendar-subscriptions", headers={"X-Partiu-Verified-User": "forged@example.org"}
        ).status_code == 401
        # Feed capability remains its own exact token and does not require the
        # trusted identity header or a browser session.
        assert client.get(feed_path).status_code == 200
        head = client.head(feed_path)
        assert head.status_code == 200 and head.content == b""
