"""Black-box tests of /api/email-review."""

from unittest.mock import patch

from backend.email_review.service import email_review_service

from .helpers import email, seed_airports


def _offer(test_db, auth_client):
    seed_airports(test_db)
    me = auth_client.get("/api/auth/me").json()
    email_review_service.consider(email(), me["id"])
    return auth_client.get("/api/email-review").json()["items"][0]["id"]


class TestEmailReviewApi:
    def test_list_and_count(self, test_db, auth_client):
        _offer(test_db, auth_client)
        body = auth_client.get("/api/email-review").json()
        assert len(body["items"]) == 1 and body["items"][0]["hints"]["airports"] == ["FLN", "GRU"]
        assert "ai_available" in body
        assert "structured_ai_available" in body and "ai_consent" in body
        assert auth_client.get("/api/email-review").headers["cache-control"] == "private, no-store"
        assert auth_client.get("/api/email-review/count").json() == {"count": 1}

    def test_manual_eml_submission_is_authenticated_review_only(self, test_db, auth_client, monkeypatch):
        from backend.integrations.llm import provider

        user_id = auth_client.get("/api/auth/me").json()["id"]
        provider.set_email_ai_consent(user_id, True)
        monkeypatch.setattr(provider, "email_ai_mode", lambda: "manual")
        monkeypatch.setattr(provider, "email_provider_config", lambda: object())
        raw = (
            "From: agent@example.test\nMessage-ID: <manual@example.test>\n"
            "Subject: Partial booking\nContent-Type: text/plain; charset=utf-8\n\n"
            "TP123 FLN 2027-05-01 10:00 GRU 11:00"
        )
        response = auth_client.post("/api/email-review/manual", json={"eml": raw})
        assert response.status_code == 201
        candidate = email_review_service._repository.get(user_id, response.json()["candidate_id"])
        assert candidate and candidate["manual_only"]
        assert auth_client.get("/api/email-review").json()["items"][0]["manual_only"]

    def test_typed_import_payload_works_on_legacy_import_path(self, test_db, auth_client):
        cid = _offer(test_db, auth_client)
        from backend.email_review import routes

        with patch.object(
            routes.email_review_service,
            "import_reservations",
            return_value={"flight_ids": ["f"], "stay_ids": [], "trip_ids": []},
        ) as importer:
            response = auth_client.post(
                f"/api/email-review/{cid}/import",
                json={
                    "reservations": [
                        {
                            "type": "flight",
                            "flight_number": "TP123",
                            "departure_airport": "FLN",
                            "arrival_airport": "GRU",
                            "departure_time": "2027-05-01T10:00",
                            "arrival_time": "2027-05-01T11:00",
                        }
                    ]
                },
            )
        assert response.status_code == 200
        assert response.json() == {"flight_ids": ["f"], "stay_ids": [], "trip_ids": []}
        importer.assert_called_once()

    def test_dismiss(self, test_db, auth_client):
        cid = _offer(test_db, auth_client)
        assert auth_client.post(f"/api/email-review/{cid}/dismiss").status_code == 204
        assert auth_client.get("/api/email-review/count").json() == {"count": 0}

    def test_unknown_email_is_404(self, test_db, auth_client):
        assert auth_client.post("/api/email-review/nope/dismiss").status_code == 404

    def test_ignore_list_and_stop_ignoring(self, test_db, auth_client):
        cid = _offer(test_db, auth_client)
        assert auth_client.post(f"/api/email-review/{cid}/ignore-sender").json() == {"dismissed": 1}
        domains = [s["domain"] for s in auth_client.get("/api/email-review/ignored-senders").json()]
        assert domains == ["maxmilhas.example"]
        r = auth_client.delete("/api/email-review/ignored-senders/maxmilhas.example")
        assert r.status_code == 204
        assert auth_client.get("/api/email-review/ignored-senders").json() == []
        assert (
            auth_client.delete("/api/email-review/ignored-senders/maxmilhas.example").status_code
            == 404
        )

    def test_import_validates_before_saving(self, test_db, auth_client):
        cid = _offer(test_db, auth_client)
        leg = {
            "flight_number": "not a flight",
            "departure_airport": "FLN",
            "arrival_airport": "GRU",
            "departure_datetime": "2018-11-16T15:40",
            "arrival_datetime": "2018-11-16T17:00",
        }
        r = auth_client.post(f"/api/email-review/{cid}/import", json={"legs": [leg]})
        assert r.status_code == 422

    def test_shared_credentials_without_explicit_reuse_do_not_enable_drafts(
        self, test_db, auth_client, monkeypatch
    ):
        monkeypatch.setenv("AI_EMAIL_PROVIDER", "openai")
        monkeypatch.setenv("AI_SUGGESTIONS_PROVIDER", "openai")
        monkeypatch.setenv("AI_SUGGESTIONS_MODEL", "test-model")
        monkeypatch.setenv("AI_SUGGESTIONS_API_KEY", "private-value")
        monkeypatch.setenv("AI_SUGGESTIONS_BASE_URL", "https://api.openai.com/v1")

        body = auth_client.get("/api/email-review").json()

        assert body["ai_available"] is False
        assert "private-value" not in str(body)

    def test_draft_without_an_llm_is_409(self, test_db, auth_client):
        cid = _offer(test_db, auth_client)
        with patch("backend.integrations.llm.parser.llm_available", return_value=False):
            assert auth_client.post(f"/api/email-review/{cid}/draft").status_code == 409

    def test_draft_with_the_llm_down_is_503_with_a_code(self, test_db, auth_client):
        from backend.integrations.llm.parser import LlmUnreachableError

        cid = _offer(test_db, auth_client)
        with (
            patch("backend.integrations.llm.parser.llm_available", return_value=True),
            patch(
                "backend.integrations.llm.parser.llm_draft_flights",
                side_effect=LlmUnreachableError("x"),
            ),
        ):
            r = auth_client.post(f"/api/email-review/{cid}/draft")
        assert r.status_code == 503
        assert r.json()["detail"]["error"] == "ai_unreachable"
        assert "Ollama" not in r.json()["detail"]["message"]

    def test_importing_twice_is_409(self, test_db, auth_client):
        cid = _offer(test_db, auth_client)
        leg = {
            "flight_number": "O66175",
            "departure_airport": "FLN",
            "arrival_airport": "GRU",
            "departure_datetime": "2018-11-16T15:40",
            "arrival_datetime": "2018-11-16T17:00",
        }
        assert (
            auth_client.post(f"/api/email-review/{cid}/import", json={"legs": [leg]}).status_code
            == 200
        )
        assert (
            auth_client.post(f"/api/email-review/{cid}/import", json={"legs": [leg]}).status_code
            == 409
        )
