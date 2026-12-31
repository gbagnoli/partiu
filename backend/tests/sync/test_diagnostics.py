"""Per-email diagnostics stay attached to received-email outcomes."""

from datetime import UTC, datetime
from unittest.mock import patch


class TestPipelineDiagnostics:
    def test_finish_attaches_safe_steps_before_received_email_recording(self, test_db):
        from backend.database import db_write
        from backend.parsers.email_connector import EmailMessage
        from backend.sync.pipeline import _process_emails

        with db_write() as conn:
            user_id = conn.execute(
                "INSERT INTO users (username, password_hash, is_admin) VALUES (?, 'h', 1)",
                ("diagnostics_user",),
            ).lastrowid

        message = EmailMessage(
            message_id="<diagnostics@test.invalid>",
            sender="Carrier <bookings@airline.invalid>",
            subject="Booking confirmation",
            body="safe test content",
            date=datetime.now(UTC),
            html_body=None,
            pdf_attachments=[],
        )
        recorded = []

        with (
            patch("backend.sync.pipeline.import_lodging_from_email", return_value=[]),
            patch("backend.sync.pipeline.import_car_rentals_from_email", return_value=[]),
            patch("backend.sync.pipeline._process_bcbp_email", return_value=(0, 0)),
            patch("backend.sync.pipeline.match_rule_to_email", return_value=None),
            patch("backend.sync.pipeline.extract_gds_eticket", return_value=[]),
            patch("backend.sync.pipeline.extract_flight_reservations", return_value=[]),
            patch("backend.sync.pipeline.extract_kitinerary_flights", return_value=[]),
            patch("backend.sync.pipeline.auto_group_flights", return_value={}),
            patch("backend.sync.pipeline.consider_for_review", return_value=False),
            patch("backend.sync.pipeline.is_pending_review", return_value=False),
            patch(
                "backend.sync.pipeline.received_email_service.record",
                side_effect=lambda _m, _u, oc: recorded.append(oc),
            ),
        ):
            _process_emails([message], user_id, log_received=lambda _msg: True)

        details = recorded[0].processing_details
        assert details["parser_version"]
        assert details["duration_ms"] >= 0
        assert any(
            step["stage"] == "parse.airline" and step["reason"] == "no_rule"
            for step in details["steps"]
        )
        assert all("subject" not in step and "sender" not in step for step in details["steps"])
