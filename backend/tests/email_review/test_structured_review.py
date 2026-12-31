"""Structured review, privacy, and selected mixed reservation imports."""

import sqlite3
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from backend.email_review.service import (
    CandidateClosedError,
    CandidateNotFoundError,
    EmailReviewService,
    _email_text,
    _mask_sensitive,
)
from backend.integrations.llm.provider import EmailAiResult
from backend.trips.service import trip_service

from .helpers import email, make_user, seed_airports


class TestStructuredExtraction:
    def test_masking_preserves_dates_and_only_restores_local_reference(self):
        source = (
            "Booking reference: PVNQDY\nGuest name: A Traveller\n"
            "Email guest@example.test phone +1 415 555 0100 "
            "Date 2027-05-01 https://booking.example.test/?token=secret"
        )

        masked, substitutions = _mask_sensitive(source)

        assert "PVNQDY" not in masked
        assert "A Traveller" not in masked
        assert "guest@example.test" not in masked
        assert "+1 415 555 0100" not in masked
        assert "2027-05-01" in masked
        assert "secret" not in masked
        assert any(value == "PVNQDY" for value in substitutions.values())

    def test_only_pnr_tokens_can_be_restored(self):
        masked, substitutions = _mask_sensitive(
            "Booking reference: PVNQDY\nPayment reference: PAY12345\n"
            "Ticket number: TKT12345\nDate of birth: 1985-04-03\nCard number: 4111 1111 1111 1111"
        )
        assert any(value == "PVNQDY" for value in substitutions.values())
        assert "PAY12345" not in masked and "TKT12345" not in masked
        assert "1985-04-03" not in masked and "4111 1111 1111 1111" not in masked
        assert all(value == "PVNQDY" for value in substitutions.values())

    def test_ai_text_includes_pdf_and_allowlisted_calendar_without_duplicate_html(self):
        class Message:
            body = "Plain booking content"
            html_body = "<p>Duplicate booking content</p>"
            ics_texts = ["Flight: O66175\nDetails: guest@example.test http://secret\nDeparture (UTC): 20270501T100000Z"]

            def get_pdf_text(self):
                return "PDF ticket content"

        text = _email_text(Message())
        assert "Plain booking content" in text
        assert "Duplicate booking content" not in text
        assert "PDF ticket content" in text
        assert "Flight: O66175" in text and "Departure (UTC):" in text
        assert "guest@example.test" not in text and "Details:" not in text

    def test_provider_call_is_mocked_and_mixed_result_is_grounded(self, test_db, monkeypatch):
        seed_airports(test_db)
        user_id = make_user(test_db)
        from backend.integrations.llm import provider

        provider.set_email_ai_consent(user_id, True)
        monkeypatch.setenv("AI_EMAIL_MODE", "manual")
        monkeypatch.setattr(provider, "email_provider_config", lambda: object())
        source = (
            "Booking reference: PVNQDY\nGuest name: A Traveller\n"
            "TP123 FLN 2027-05-01 10:00 GRU 11:00. "
            "Marriott Florianopolis, 22 Example Street, BR, check-in 2027-05-01, "
            "check-out 2027-05-04. Contact guest@example.test."
        )
        message = email(subject="TP123 hotel booking", body=source)
        service = EmailReviewService()
        service.consider_manual(message, user_id)
        candidate = service._repository.get_by_message_id(user_id, message.message_id)
        assert candidate is not None
        payload = {
            "classification": "booking",
            "reservations": [
                {
                    "type": "flight",
                    "flight_number": "TP123",
                    "departure_airport": "FLN",
                    "arrival_airport": "GRU",
                    "departure_time": "2027-05-01T10:00",
                    "arrival_time": "2027-05-01T11:00",
                    "booking_reference": "[LOCAL_PRIVATE_0]",
                    "seat": None,
                    "cabin": None,
                    "airline": None,
                },
                {
                    "type": "stay",
                    "name": "Marriott Florianopolis",
                    "check_in": "2027-05-01",
                    "check_out": "2027-05-04",
                    "address": "22 Example Street",
                    "country_code": "BR",
                    "booking_reference": "[LOCAL_PRIVATE_0]",
                },
            ],
            "warnings": [],
        }

        def fake_provider(user_id_arg, message_id, *, system, user: str, schema, manual_retry=False):
            assert "PVNQDY" not in user
            assert "guest@example.test" not in user
            assert "2027-05-01" in user
            assert "[URL_REMOVED]" not in user  # URLs are stripped before the call.
            assert schema["properties"]["reservations"]["items"]["anyOf"]
            return EmailAiResult("extracted", data=payload)

        with patch.object(provider, "email_ai_json", side_effect=fake_provider):
            result = service.extract(user_id, candidate["id"])

        assert result["outcome"] == "extracted"
        assert result["reservations"][0]["booking_reference"] == "PVNQDY"
        assert result["reservations"][1]["booking_reference"] == "PVNQDY"
        with sqlite3.connect(test_db) as conn:
            (stored_body,) = conn.execute(
                "SELECT body_text FROM email_candidates WHERE id=?", (candidate["id"],)
            ).fetchone()
        assert "PVNQDY" not in stored_body

    def test_duplicate_provider_reply_does_not_replace_saved_review_result(self, test_db, monkeypatch):
        user_id = make_user(test_db)
        from backend.integrations.llm import provider

        provider.set_email_ai_consent(user_id, True)
        monkeypatch.setenv("AI_EMAIL_MODE", "manual")
        monkeypatch.setattr(provider, "email_provider_config", lambda: object())
        service = EmailReviewService()
        message = email()
        assert service.consider_manual(message, user_id)
        candidate = service._repository.get_by_message_id(user_id, message.message_id)
        assert candidate
        previous = [{"type": "flight", "flight_number": "O66175"}]
        service._repository.set_ai_result(user_id, candidate["id"], "incomplete", previous, ["old warning"])
        with patch.object(provider, "email_ai_json", return_value=EmailAiResult("duplicate")):
            result = service.extract(user_id, candidate["id"])
        assert result["outcome"] == "incomplete"
        assert result["reservations"] == previous
        assert result["warnings"] == ["old warning"]


class TestSelectedMixedImport:
    def _candidate(self, service, user_id):
        message = email()
        assert service.consider(message, user_id)
        return service._repository.get_by_message_id(user_id, message.message_id)["id"]

    @staticmethod
    def _mixed():
        return [
            {
                "type": "flight",
                "flight_number": "O66175",
                "departure_airport": "FLN",
                "arrival_airport": "GRU",
                "departure_time": "2027-05-01T10:00",
                "arrival_time": "2027-05-01T11:30",
                "booking_reference": "PVNQDY",
                "seat": "12A",
            },
            {
                "type": "stay",
                "name": "Hotel Example",
                "check_in": "2027-05-01",
                "check_out": "2027-05-04",
                "address": "22 Example Street",
                "country_code": "BR",
                "booking_reference": "PVNQDY",
            },
        ]

    def test_imports_user_confirmed_mixed_results_into_existing_trip_once(self, test_db):
        seed_airports(test_db)
        user_id = make_user(test_db)
        other_user_id = make_user(test_db)
        trip_id = trip_service.create_trip(
            user_id, "Existing trip", [], "2027-05-01", "2027-05-04", "FLN", "GRU"
        )
        service = EmailReviewService()
        candidate_id = self._candidate(service, user_id)

        result = service.import_reservations(
            user_id, candidate_id, self._mixed(), trip_id=trip_id
        )

        assert len(result["flight_ids"]) == len(result["stay_ids"]) == 1
        assert trip_id in result["trip_ids"]
        with pytest.raises(CandidateClosedError):
            service.import_reservations(user_id, candidate_id, self._mixed(), trip_id=trip_id)
        with pytest.raises(CandidateNotFoundError):
            service.import_reservations(other_user_id, candidate_id, self._mixed(), trip_id=trip_id)

    def test_validation_is_complete_before_any_import(self, test_db):
        seed_airports(test_db)
        user_id = make_user(test_db)
        trip_id = trip_service.create_trip(
            user_id, "Existing trip", [], "2027-05-01", "2027-05-04", "FLN", "GRU"
        )
        service = EmailReviewService()
        candidate_id = self._candidate(service, user_id)
        invalid = self._mixed()
        invalid[1]["check_out"] = "2027-04-30"

        with pytest.raises(ValueError, match="check-out"):
            service.import_reservations(user_id, candidate_id, invalid, trip_id=trip_id)

        with sqlite3.connect(test_db) as conn:
            assert conn.execute("SELECT COUNT(*) FROM flights").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM trip_stays").fetchone()[0] == 0
        candidate = service._repository.get(user_id, candidate_id)
        assert candidate is not None and candidate["status"] == "pending"

    def test_selected_duplicate_stays_and_excessive_nights_are_rejected(self, test_db):
        seed_airports(test_db)
        user_id = make_user(test_db)
        trip_id = trip_service.create_trip(
            user_id, "Existing trip", [], "2027-05-01", "2027-05-04", "FLN", "GRU"
        )
        service = EmailReviewService()
        candidate_id = self._candidate(service, user_id)
        stay = {
            "type": "stay",
            "name": "Hotel Example",
            "check_in": "2027-05-01",
            "check_out": "2027-05-04",
            "booking_reference": "PVNQDY",
        }
        with pytest.raises(ValueError, match="duplicate stay"):
            service.import_reservations(user_id, candidate_id, [stay, dict(stay)], trip_id=trip_id)
        excessive = {**stay, "check_out": "2028-05-02"}
        with pytest.raises(ValueError, match="longer than"):
            service.import_reservations(user_id, candidate_id, [excessive], trip_id=trip_id)

    def test_stale_mixed_import_recovery_removes_preallocated_stays(self, test_db):
        from backend.database import db_write
        from backend.stays.service import stay_service

        seed_airports(test_db)
        user_id = make_user(test_db)
        trip_id = trip_service.create_trip(
            user_id, "Existing trip", [], "2027-05-01", "2027-05-04", "FLN", "GRU"
        )
        service = EmailReviewService()
        candidate_id = self._candidate(service, user_id)
        stay_id = "preallocated-stay-id"
        assert service._repository.claim_for_import(user_id, candidate_id)
        service._repository.record_imported_stay(user_id, candidate_id, stay_id)
        stay_service.create_stay(
            trip_id,
            user_id,
            {
                "kind": "hotel",
                "place": {"name": "Hotel Example", "lat": None, "lon": None},
                "check_in_datetime": "2027-05-01T15:00",
                "check_out_datetime": "2027-05-04T11:00",
            },
            stay_id=stay_id,
        )
        with db_write() as conn:
            conn.execute(
                "UPDATE email_candidates SET updated_at=? WHERE id=?",
                ((datetime.now(UTC) - timedelta(minutes=20)).isoformat(), candidate_id),
            )

        pending = service.list_pending(user_id)

        assert len(pending) == 1 and pending[0]["id"] == candidate_id
        with sqlite3.connect(test_db) as conn:
            assert conn.execute("SELECT COUNT(*) FROM trip_stays WHERE id=?", (stay_id,)).fetchone()[0] == 0

    def test_expiry_keeps_legacy_review_candidates(self, test_db):
        from backend.database import db_write

        seed_airports(test_db)
        user_id = make_user(test_db)
        service = EmailReviewService()
        candidate_id = self._candidate(service, user_id)
        with db_write() as conn:
            conn.execute(
                "UPDATE email_candidates SET created_at='2000-01-01T00:00:00+00:00' WHERE id=?",
                (candidate_id,),
            )

        assert service.count_pending(user_id) == 1


class TestDueAiRetry:
    def test_scheduler_retries_only_old_transient_failures_in_review_mode(
        self, test_db, monkeypatch
    ):
        from backend.database import db_write

        seed_airports(test_db)
        user_id = make_user(test_db)
        service = EmailReviewService()
        candidate_id = TestSelectedMixedImport()._candidate(service, user_id)
        service._repository.set_ai_result(user_id, candidate_id, "unreachable")
        with db_write() as conn:
            conn.execute(
                "UPDATE email_candidates SET ai_updated_at=? WHERE id=?",
                ((datetime.now(UTC) - timedelta(minutes=12)).isoformat(), candidate_id),
            )
        monkeypatch.setenv("AI_EMAIL_MODE", "review")

        with patch.object(service, "extract", return_value={"outcome": "incomplete"}) as extract:
            assert service.retry_due_ai() == 1

        extract.assert_called_once_with(user_id, candidate_id, automatic=True)

    def test_manual_mode_does_not_scheduler_retry(self, test_db, monkeypatch):
        monkeypatch.setenv("AI_EMAIL_MODE", "manual")
        service = EmailReviewService()

        with patch.object(service, "extract") as extract:
            assert service.retry_due_ai() == 0

        extract.assert_not_called()
