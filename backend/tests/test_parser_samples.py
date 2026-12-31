"""Privacy, opt-in and ownership checks for parser samples."""

import email
import email.message
import json
import stat
import zipfile
from io import BytesIO

from backend.parser_samples import service


class TestSanitizeEml:
    def test_removes_personal_data_links_headers_and_binary(self):
        raw = b'''From: Jane Doe <jane.doe@private.example>\nTo: Jane Doe <jane.doe@private.example>\nSubject: Booking ABC123 for Jane Doe\nMessage-ID: <secret@private.example>\nX-Original-To: jane.doe@private.example\nMIME-Version: 1.0\nContent-Type: multipart/mixed; boundary="x"\n\n--x\nContent-Type: text/html; charset=utf-8\n\n<p id="jane.doe" style="x" onclick="bad()">Passenger: Jane Doe</p><a href="https://private.example/?enc=secret">ticket</a> jane.doe@private.example +34 600 123 456 2026-12-31\n--x\nContent-Type: application/pdf\nContent-Disposition: attachment; filename="Jane-ABC123.pdf"\n\nSECRET-BINARY\n--x--\n'''
        cleaned, incomplete = service.sanitize_eml(raw, "stable")
        text = cleaned.decode("utf-8", "replace")
        assert incomplete is True
        for secret in ("Jane Doe", "jane.doe@private.example", "ABC123", "private.example/?", "secret@private.example", "SECRET-BINARY", "Jane-ABC123.pdf", "onclick=", "id=", "href="):
            assert secret not in text
        assert "2026-12-31" in text
        assert service.sanitize_eml(raw, "stable")[0] == cleaned

    def test_scrubs_booking_reference_dob_and_preserves_sender_domain_subject(self):
        raw = b"From: Hotel <bookings@hotel.example>\nSubject: Booking confirmation\n\nBooking reference: ABC123\nGuest: Jane Doe\nDOB: 1990-05-04\nCheck-in: 2027-04-12"
        cleaned, _ = service.sanitize_eml(raw, "test")
        text = cleaned.decode()
        assert "Subject: Booking confirmation" in text
        assert "sender@hotel.example" in text
        assert "ABC123" not in text
        assert "Jane Doe" not in text
        assert "1990-05-04" not in text
        assert "1970-01-01" in text


class TestParserSamples:
    def test_attach_expected_uses_wrapper_message_id_and_stops_after_opt_out(
        self, test_db, monkeypatch, tmp_path
    ):
        monkeypatch.setattr(service.settings, "PARSER_SAMPLES_ENABLED", True)
        monkeypatch.setattr(service, "_sample_dir", lambda: tmp_path / "private")
        from backend.parsers.email_connector import EmailMessage
        from backend.tests.email_review.helpers import make_user

        user_id = make_user(test_db)
        service.set_enabled(user_id, True)
        message = EmailMessage(
            "<wrapper-id@example.invalid>",
            "sender@example.invalid",
            "Hotel booking confirmation",
            "Hotel Example\nCheck-in: 2027-04-12\nCheck-out: 2027-04-15",
            None,
            raw_eml=(
                b"From: sender@example.invalid\n"
                b"Message-ID: <mime-id@example.invalid>\n"
                b"Subject: Hotel booking confirmation\n\n"
                b"Hotel Example\nCheck-in: 2027-04-12\nCheck-out: 2027-04-15"
            ),
        )
        assert service.capture_unsupported_booking(message, user_id, source="submitted")
        captured = service.list_samples(user_id)
        assert len(captured) == 1
        sample_id = captured[0]["id"]
        reservation = {
            "type": "stay",
            "name": "Hotel Example",
            "check_in": "2027-04-12",
            "check_out": "2027-04-15",
        }
        assert service.attach_expected(user_id, message.message_id, [reservation])
        before_opt_out = service.get_sample(user_id, sample_id)
        assert before_opt_out
        assert before_opt_out["expected"]["reservations"][0]["name"] == "Hotel Example"

        service.set_enabled(user_id, False)
        replacement = {**reservation, "name": "Different Hotel"}
        assert not service.attach_expected(user_id, message.message_id, [replacement])
        after_opt_out = service.get_sample(user_id, sample_id)
        assert after_opt_out
        assert after_opt_out["expected"]["reservations"][0]["name"] == "Hotel Example"

    def test_opt_in_owner_scope_download_and_delete(self, test_db, monkeypatch, tmp_path):
        monkeypatch.setattr(service.settings, "PARSER_SAMPLES_ENABLED", True)
        monkeypatch.setattr(service.settings, "DB_PATH", test_db)
        monkeypatch.setattr(service.settings, "PARSER_SAMPLES_RETENTION_DAYS", 90)
        monkeypatch.setattr(service, "_sample_dir", lambda: tmp_path / "private")
        from backend.database import db_write

        with db_write() as conn:
            conn.execute("INSERT INTO users (id, username, password_hash, is_admin, created_at) VALUES (41, 'sample_a', 'x', 0, '2026-01-01')")
            conn.execute("INSERT INTO users (id, username, password_hash, is_admin, created_at) VALUES (42, 'sample_b', 'x', 0, '2026-01-01')")
        assert service.capture_reviewed_booking(41, b"From: test@airline.example\nMessage-ID: <sample-1@airline.example>\nSubject: Flight booking\n\nConfirmation", {"reservations": []}) is None
        service.set_enabled(41, True)
        sample_id = service.capture_reviewed_booking(41, b"From: test@airline.example\nMessage-ID: <sample-1@airline.example>\nSubject: Flight booking\n\nConfirmation", {"reservations": [{"type": "flight", "booking_reference": "ABC123", "flight_number": "AB123"}]})
        assert sample_id
        assert service.get_sample(42, sample_id) is None
        sample = service.get_sample(41, sample_id)
        assert sample and sample["status"] == "pending"
        assert sample["expected"]["reservations"][0]["booking_reference"] == "SAMPLE-REFERENCE"
        folder = tmp_path / "private" / "41" / sample_id
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700
        assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in folder.iterdir())
        assert service.sample_zip(41, sample_id) is None
        assert service.update_sample(41, sample_id, {"schema_version": 1, "reservations": []}, ["Confirmation"])
        approved = service.get_sample(41, sample_id)
        assert approved and approved["status"] == "approved"
        archive = service.sample_zip(41, sample_id)
        assert archive
        with zipfile.ZipFile(BytesIO(archive)) as zf:
            assert set(zf.namelist()) == {"confirmation.eml", "expected.json", "metadata.json"}
            assert json.loads(zf.read("expected.json"))["schema_version"] == 1
        assert service.delete_sample(41, sample_id)
        assert service.get_sample(41, sample_id) is None

    def test_pipeline_message_wrapper_uses_retained_raw_and_reviews_attach_by_id(self, test_db, monkeypatch, tmp_path):
        monkeypatch.setattr(service.settings, "PARSER_SAMPLES_ENABLED", True)
        monkeypatch.setattr(service, "_sample_dir", lambda: tmp_path / "private")
        from backend.database import db_write
        from backend.parsers.email_connector import EmailMessage

        with db_write() as conn:
            conn.execute("INSERT INTO users (id, username, password_hash, is_admin, created_at) VALUES (51, 'sample_pipeline', 'x', 0, '2026-01-01')")
        service.set_enabled(51, True)
        raw = b"From: Passenger <passenger@example.com>\nMessage-ID: <template-51@airline.example>\nSubject: Fwd: Booking confirmation AB123\n\nBooking reference: ABC123\nFlight AB123\n"
        wrapped = EmailMessage("<template-51@airline.example>", "passenger@example.com", "Fwd: Booking confirmation AB123", "Booking reference: ABC123\nFlight AB123", None, raw_eml=raw)
        assert service.capture_unsupported_booking(wrapped, 51)
        assert service.attach_expected(51, "<template-51@airline.example>", [{"type": "flight", "flight_number": "AB123", "departure_airport": "MAD", "arrival_airport": "LHR", "departure_time": "2026-01-02T10:00", "arrival_time": "2026-01-02T11:00", "booking_reference": "ABC123"}])
        sample = service.list_samples(51)[0]
        assert sample["expected"]["reservations"][0]["booking_reference"] == "SAMPLE-REFERENCE"
        captured = service.get_sample(51, sample["id"])
        assert captured and captured["status"] == "pending"

    def test_date_shift_is_idempotent_and_expiry_prunes_artifact(self, test_db, monkeypatch, tmp_path):
        monkeypatch.setattr(service.settings, "PARSER_SAMPLES_ENABLED", True)
        monkeypatch.setattr(service, "_sample_dir", lambda: tmp_path / "private")
        from backend.database import db_write

        with db_write() as conn:
            conn.execute("INSERT INTO users (id, username, password_hash, is_admin, created_at) VALUES (61, 'sample_dates', 'x', 0, '2026-01-01')")
        service.set_enabled(61, True)
        sample_id = service.capture_reviewed_booking(61, b"From: airline@example.com\nMessage-ID: <dates@airline.example>\nSubject: Booking\n\nTravel 2026-01-02", {"reservations": []})
        assert sample_id
        expected = {"schema_version": 1, "reservations": [{"type": "flight", "departure_time": "2026-01-02T10:00"}]}
        assert service.update_sample(61, sample_id, expected, date_shift_days=10)
        shifted = service.get_sample(61, sample_id)
        assert shifted
        assert service.update_sample(61, sample_id, shifted["expected"], date_shift_days=10)
        sample = service.get_sample(61, sample_id)
        assert sample
        assert "2026-01-12" in sample["preview"]
        assert sample["expected"]["reservations"][0]["departure_time"] == "2026-01-12T10:00"
        with db_write() as conn:
            conn.execute("UPDATE parser_samples SET expires_at='2000-01-01T00:00:00+00:00' WHERE id=?", (sample_id,))
        assert service.get_sample(61, sample_id) is None
        assert service.list_samples(61) == []
        assert not (tmp_path / "private" / "61" / sample_id).exists()
        orphan_id = "12345678-1234-5678-1234-567812345678"
        orphan = tmp_path / "private" / "61" / orphan_id
        orphan.mkdir(parents=True)
        (orphan / "confirmation.eml").write_text("orphan")
        import os
        os.utime(orphan, (1, 1))
        service.prune_samples()
        assert not orphan.exists()

    def test_per_user_count_quota_keeps_newest_only(self, test_db, monkeypatch, tmp_path):
        monkeypatch.setattr(service.settings, "PARSER_SAMPLES_ENABLED", True)
        monkeypatch.setattr(service.settings, "PARSER_SAMPLES_MAX_PER_USER", 1)
        monkeypatch.setattr(service.settings, "PARSER_SAMPLES_MAX_STORAGE_MB", 250)
        monkeypatch.setattr(service, "_sample_dir", lambda: tmp_path / "private")
        from backend.database import db_write

        with db_write() as conn:
            conn.execute("INSERT INTO users (id, username, password_hash, is_admin, created_at) VALUES (71, 'sample_quota', 'x', 0, '2026-01-01')")
        service.set_enabled(71, True)
        first = service.capture_reviewed_booking(71, b"From: a@example.com\nMessage-ID: <q1@airline.example>\nSubject: First booking\n\nbody 1", {"reservations": []})
        second = service.capture_reviewed_booking(71, b"From: a@example.com\nMessage-ID: <q2@airline.example>\nSubject: Second booking\n\nbody 2", {"reservations": []})
        assert first and second and first != second
        items = service.list_samples(71)
        assert len(items) == 1
        assert items[0]["id"] == second
        assert not (tmp_path / "private" / "71" / first).exists()

    def test_capture_is_off_until_user_and_server_opt_in(self, test_db, monkeypatch):
        monkeypatch.setattr(service.settings, "PARSER_SAMPLES_ENABLED", False)
        assert service.capture_reviewed_booking(2, "Subject: confirmation\n\nbody", {"reservations": []}) is None

    def test_forward_gate_metadata_and_mime_boundary_dedup(self, test_db, monkeypatch, tmp_path):
        monkeypatch.setattr(service.settings, "PARSER_SAMPLES_ENABLED", True)
        monkeypatch.setattr(service, "_sample_dir", lambda: tmp_path / "private")
        from backend.database import db_write
        from backend.parsers.email_connector import EmailMessage
        with db_write() as conn:
            conn.execute("INSERT INTO users (id, username, password_hash, is_admin, created_at) VALUES (81, 'sample_meta', 'x', 0, '2026-01-01')")
        service.set_enabled(81, True)
        raw1 = b'From: airline@booking.example\nMessage-ID: <meta1@example>\nSubject: Fwd: Booking AB123\nContent-Type: multipart/alternative; boundary="random-one"\n\n--random-one\nContent-Type: text/plain\n\nBooking reference: ABC123\nFlight AB123\n--random-one--\n'
        raw2 = raw1.replace(b"random-one", b"random-two").replace(b"meta1", b"meta2")
        a = EmailMessage("<meta1@example>", "airline@booking.example", "Fwd: Booking AB123", "Booking reference: ABC123\nFlight AB123", None, raw_eml=raw1)
        b = EmailMessage("<meta2@example>", "airline@booking.example", "Fwd: Booking AB123", "Booking reference: ABC123\nFlight AB123", None, raw_eml=raw2)
        assert service.capture_unsupported_booking(a, 81)
        assert service.capture_unsupported_booking(b, 81)
        items = service.list_samples(81)
        assert len(items) == 1
        meta = items[0]["metadata"]
        assert meta["parser_version"] and meta["anonymization_version"] == "1"
        assert meta["booking_type"] == "flight" and meta["native_outcome"] == "unsupported"
        assert meta["sender_domain"] == "booking.example" and meta["language"] == "en"
        marketing = EmailMessage("<x>", "airline@booking.example", "Fwd: Newsletter offer", "Booking reference: ABC123 Flight AB123", None)
        ordinary = EmailMessage("<y>", "airline@booking.example", "Booking confirmation", "Booking reference: ABC123 Flight AB123", None)
        assert not service.capture_unsupported_booking(marketing, 81)
        assert not service.capture_unsupported_booking(ordinary, 81)

    def test_samples_with_removed_attachments_cannot_be_approved(self, test_db, monkeypatch, tmp_path):
        monkeypatch.setattr(service.settings, "PARSER_SAMPLES_ENABLED", True)
        monkeypatch.setattr(service, "_sample_dir", lambda: tmp_path / "private")
        from email.message import EmailMessage

        from backend.database import db_write
        with db_write() as conn:
            conn.execute("INSERT INTO users (id, username, password_hash, is_admin, created_at) VALUES (82, 'sample_incomplete', 'x', 0, '2026-01-01')")
        service.set_enabled(82, True)
        msg = EmailMessage()
        msg["From"] = "airline@example.com"
        msg["Message-ID"] = "<attachment@example>"
        msg["Subject"] = "Booking confirmation"
        msg.set_content("Flight AB123")
        msg.add_attachment(b"pdf", maintype="application", subtype="pdf", filename="ticket.pdf")
        sample_id = service.capture_reviewed_booking(82, msg, {"reservations": []})
        assert sample_id and service.attach_expected(82, "<attachment@example>", [])
        incomplete = service.get_sample(82, sample_id)
        assert incomplete and incomplete["status"] == "incomplete"
        import pytest
        with pytest.raises(ValueError, match="attachments"):
            service.update_sample(82, sample_id, {"schema_version": 1, "reservations": []})


class TestParserSamplesAPI:
    def test_owner_api_requires_opt_in_and_explicit_approval(self, auth_client, monkeypatch):
        monkeypatch.setattr(service.settings, "PARSER_SAMPLES_ENABLED", True)
        opted = auth_client.put("/api/parser-samples/preference", json={"enabled": True})
        assert opted.status_code == 200
        created = auth_client.post(
            "/api/parser-samples",
            json={"eml": "From: airline@example.com\nSubject: Booking\n\nConfirmation"},
        )
        assert created.status_code == 200
        sample_id = created.json()["id"]
        detail = auth_client.get(f"/api/parser-samples/{sample_id}")
        assert detail.status_code == 200
        assert detail.headers["cache-control"] == "no-store, private"
        expected = {"schema_version": 1, "reservations": []}
        updated = auth_client.patch(f"/api/parser-samples/{sample_id}", json={"expected": expected, "date_shift_days": 2})
        assert updated.status_code == 200
        export = auth_client.get(f"/api/parser-samples/{sample_id}/export")
        assert export.status_code == 200
        assert export.headers["cache-control"] == "no-store, private"
        deleted = auth_client.delete(f"/api/parser-samples/{sample_id}")
        assert deleted.status_code == 204


class TestParserSamplesPipelineHook:
    def test_unparsed_mail_is_captured_by_sync_hook_without_llm(self, test_db, monkeypatch, tmp_path):
        monkeypatch.setattr(service.settings, "PARSER_SAMPLES_ENABLED", True)
        monkeypatch.setattr(service, "_sample_dir", lambda: tmp_path / "private")
        from unittest.mock import patch

        from backend.database import db_write
        from backend.parsers.email_connector import EmailMessage
        from backend.sync.pipeline import _process_emails

        with db_write() as conn:
            user_id = conn.execute("INSERT INTO users (username, password_hash, is_admin) VALUES ('pipeline_sample', 'h', 0)").lastrowid
        service.set_enabled(user_id, True)
        raw = b"From: booker@example.invalid\nMessage-ID: <pipeline@airline.example>\nSubject: Fwd: Booking confirmation\n\nBooking reference: ABC123\nFlight AB123"
        message = EmailMessage("<pipeline@airline.example>", "booker@example.invalid", "Fwd: Booking confirmation", "Booking reference: ABC123\nFlight AB123", None, raw_eml=raw)
        with (
            patch("backend.sync.pipeline.import_lodging_from_email", return_value=[]),
            patch("backend.sync.pipeline.import_car_rentals_from_email", return_value=[]),
            patch("backend.sync.pipeline._process_bcbp_email", return_value=(0, 0)),
            patch("backend.sync.pipeline.match_rule_to_email", return_value=None),
            patch("backend.sync.pipeline.extract_gds_eticket", return_value=[]),
            patch("backend.sync.pipeline.extract_flight_reservations", return_value=[]),
            patch("backend.sync.pipeline.extract_kitinerary_flights", return_value=[]),
            patch("backend.sync.pipeline.import_kitinerary_ground_legs", return_value=[]),
            patch("backend.sync.pipeline.import_kitinerary_bookings", return_value=[]),
            patch("backend.integrations.llm.parser.llm_available", return_value=False),
        ):
            _process_emails([message], user_id)
        samples = service.list_samples(user_id)
        assert len(samples) == 1
        assert samples[0]["metadata"]["reason"] == "unsupported_booking"
