"""End-to-end mocked review import and parser archive workflow."""

import io
import json
import sqlite3
import zipfile
from unittest.mock import patch

import pytest

from backend.email_review.service import (
    CandidateClosedError,
    CandidateNotFoundError,
    email_review_service,
)
from backend.integrations.llm import provider
from backend.parser_samples import service as samples
from backend.sync.pipeline import _process_emails
from backend.tests.email_review.helpers import email, make_user, seed_airports
from backend.trips.service import trip_service
from tools.parse_eml import _compare, _replay


class TestReviewedBookingArchive:
    def test_invalid_domain_response_is_counted_as_provider_failure(self, test_db, monkeypatch):
        monkeypatch.setenv("AI_EMAIL_MODE", "review")
        monkeypatch.setenv("AI_EMAIL_PROVIDER", "openai")
        monkeypatch.setenv("AI_EMAIL_MODEL", "synthetic-test-model")
        monkeypatch.setenv("AI_EMAIL_API_KEY", "synthetic-test-key")
        user_id = make_user(test_db)
        provider.set_email_ai_consent(user_id, True)
        candidate_id = email_review_service.submit_manual(
            email(subject="Manual hotel booking", body="Hotel Example, April 12 to 15"), user_id
        )

        with (
            patch.object(
                provider,
                "complete_json_with_usage",
                return_value=({"classification": "booking", "reservations": [], "warnings": []},
                              {"input_tokens": 30, "output_tokens": 8}),
            ),
            patch(
                "backend.email_review.ai_schema.parse_response",
                side_effect=ValueError("synthetic schema failure"),
            ),
        ):
            result = email_review_service.extract(user_id, candidate_id)

        assert result["outcome"] == "invalid_response"
        with sqlite3.connect(test_db) as conn:
            usage = conn.execute(
                "SELECT successes,failures,input_tokens,output_tokens "
                "FROM email_ai_daily_usage WHERE user_id=?",
                (user_id,),
            ).fetchone()
        assert usage == (0, 1, 30, 8)

    def test_forwarded_hotel_review_import_archive_and_replay(self, test_db, monkeypatch, tmp_path):
        monkeypatch.setattr(samples.settings, "PARSER_SAMPLES_ENABLED", True)
        monkeypatch.setattr(samples, "_sample_dir", lambda: tmp_path / "private-samples")
        monkeypatch.setenv("AI_EMAIL_MODE", "review")
        monkeypatch.setenv("AI_EMAIL_PROVIDER", "openai")
        monkeypatch.setenv("AI_EMAIL_MODEL", "synthetic-test-model")
        monkeypatch.setenv("AI_EMAIL_API_KEY", "synthetic-test-key")

        seed_airports(test_db)
        user_id = make_user(test_db)
        other_user_id = make_user(test_db)
        trip_id = trip_service.create_trip(
            user_id, "Lisbon", [], "2027-04-12", "2027-04-15", "FLN", "LIS"
        )
        samples.set_enabled(user_id, True)
        provider.set_email_ai_consent(user_id, True)

        message = email(
            subject="Fwd: Hotel booking confirmation",
            body=(
                "Hotel Example Lisbon\nGuest: Jane Doe\nBooking reference: ABC123\n"
                "Check-in: 2027-04-12\nCheck-out: 2027-04-15"
            ),
            sender="Sample Sender <sample@hotel.example>",
        )
        message.raw_eml = (
            f"From: {message.sender}\nSubject: {message.subject}\n"
            f"Message-ID: {message.message_id}\n\n{message.body}"
        ).encode()

        provider_payload = {
            "classification": "booking",
            "reservations": [
                {
                    "type": "stay",
                    "name": "Hotel Example Lisbon",
                    "address": None,
                    "country_code": None,
                    "booking_reference": "[LOCAL_PRIVATE_0]",
                    "check_in": "2027-04-12",
                    "check_out": "2027-04-15",
                }
            ],
            "warnings": [],
        }

        def fake_json_call(config, *, system, user, schema, max_tokens):
            assert "Jane Doe" not in user
            assert "ABC123" not in user
            assert "2027-04-12" in user
            assert schema["properties"]["reservations"]["items"]["anyOf"]
            assert max_tokens > 0
            return provider_payload, {"input_tokens": 200, "output_tokens": 40}

        with (
            patch.object(provider, "complete_json_with_usage", side_effect=fake_json_call) as calls,
            patch("backend.sync.pipeline.import_lodging_from_email", return_value=[]),
        ):
            _process_emails([message], user_id, use_llm=True, log_received=lambda _msg: True)

            candidates = email_review_service.list_pending(user_id)
            assert len(candidates) == 1
            candidate_id = candidates[0]["id"]
            assert candidates[0]["ai_outcome"] == "extracted"
            assert candidates[0]["ai_reservations"][0]["booking_reference"] == "ABC123"
            assert email_review_service.list_pending(other_user_id) == []
            assert email_review_service._repository.get(other_user_id, candidate_id) is None

            imported = email_review_service.import_reservations(
                user_id,
                candidate_id,
                candidates[0]["ai_reservations"],
                trip_id=trip_id,
                attach_parser_sample=True,
            )
            assert len(imported["stay_ids"]) == 1
            assert trip_id in imported["trip_ids"]
            with pytest.raises(CandidateNotFoundError):
                email_review_service.import_reservations(
                    other_user_id, candidate_id, candidates[0]["ai_reservations"]
                )
            with pytest.raises(CandidateClosedError):
                email_review_service.import_reservations(
                    user_id,
                    candidate_id,
                    candidates[0]["ai_reservations"],
                    trip_id=trip_id,
                )

            # A resync sees the terminal review record and must not ask the model again.
            _process_emails([message], user_id, use_llm=True, log_received=lambda _msg: True)
            assert calls.call_count == 1
            assert email_review_service.list_pending(user_id) == []

        with sqlite3.connect(test_db) as conn:
            assert conn.execute("SELECT COUNT(*) FROM trip_stays WHERE trip_id=?", (trip_id,)).fetchone()[0] == 1

        sample_rows = samples.list_samples(user_id)
        assert len(sample_rows) == 1
        sample_id = sample_rows[0]["id"]
        assert samples.list_samples(other_user_id) == []
        assert samples.get_sample(other_user_id, sample_id) is None
        assert samples.sample_zip(user_id, sample_id) is None

        sample = samples.get_sample(user_id, sample_id)
        assert sample is not None
        assert sample["expected"]["reservations"][0]["name"] == "Hotel Example Lisbon"
        assert samples.update_sample(user_id, sample_id, sample["expected"])
        archive_bytes = samples.sample_zip(user_id, sample_id)
        assert archive_bytes is not None

        with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
            assert set(archive.namelist()) == {"confirmation.eml", "expected.json", "metadata.json"}
            archived_eml = archive.read("confirmation.eml")
            expected = json.loads(archive.read("expected.json"))
            assert b"Jane Doe" not in archived_eml
            assert b"ABC123" not in archived_eml
            assert expected["reservations"][0]["booking_reference"] == "SAMPLE-REFERENCE"
            assert expected["reservations"][0]["check_in"] == "2027-04-12"

            # The export runs through the offline parser replay path. The current
            # unsupported hotel template remains an explicit expected gap.
            replay_path = tmp_path / "confirmation.eml"
            replay_path.write_bytes(archived_eml)
            kind, actual = _replay(replay_path)
            issues = _compare(expected, kind, actual)
            assert kind is None
            assert actual == []
            assert any("expected 1 reservation(s), got 0" in issue for issue in issues)
