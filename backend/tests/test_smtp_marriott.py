"""SMTP regression for forwarded Marriott mail with split MIME alternatives."""

import asyncio
from email.message import EmailMessage
from email.policy import SMTP
from types import SimpleNamespace

from backend import smtp_server
from backend.parsers.marriott import extract_marriott_stays


def _forwarded_marriott_eml() -> bytes:
    message = EmailMessage(policy=SMTP)
    message["From"] = "Forwarder <forwarder@example.invalid>"
    message["To"] = "trips@example.invalid"
    message["Subject"] = "Fwd: Your reservation details"
    message.set_content(
        "From: Marriott Reservations <reservations@res-marriott.com>\n"
        "Subject: Reservation Confirmation #87654321 for Sample Hotel\n\n"
        "Forwarded booking details are shown in the HTML alternative.\n"
    )
    message.add_alternative(
        """<!doctype html><html><body>
        <div>ReplyCode: MC|CNF|en_US</div>
        <div>Sample Hotel</div><div>8 Sample Street, Testville</div><div>+1 555 0199</div>
        <div>Check-In</div><div>Sun, Feb 14, 2027</div><div>03:00 PM</div>
        <div>Check-Out</div><div>Mon, Feb 15, 2027</div><div>12:00 PM</div>
        <div>Room 1</div><div>Confirmation Number: 87654321</div><div>Queen Room</div>
        <div>Guests per room:</div><div>1 Adult</div>
        <div>Total for Stay</div><div>123.00 CHF</div>
        </body></html>""",
        subtype="html",
    )
    return message.as_bytes()


class TestSMTPMarriott:
    def test_data_handler_preserves_original_eml_for_marriott_extractor(self, monkeypatch):
        monkeypatch.setattr(
            smtp_server,
            "_find_user_by_recipient",
            lambda address: {
                "id": 17,
                "smtp_recipient_address": address,
                "smtp_allowed_senders": "forwarder@example.invalid",
            },
        )
        captured = []

        def pipeline(email_msg, user_id=None):
            captured.append((email_msg, user_id))

        monkeypatch.setattr("backend.sync.pipeline.process_inbound_email", pipeline)
        envelope = SimpleNamespace(
            rcpt_tos=[],
            mail_from="forwarder@example.invalid",
            content=_forwarded_marriott_eml(),
        )
        handler = smtp_server._FlightEmailHandler()

        assert asyncio.run(
            handler.handle_RCPT(None, None, envelope, "trips@example.invalid", [])
        ) == "250 OK"
        assert asyncio.run(handler.handle_DATA(None, None, envelope)) == "250 Message accepted for delivery"

        assert len(captured) == 1
        email_msg, user_id = captured[0]
        assert user_id == 17
        assert email_msg.sender == "Forwarder <forwarder@example.invalid>"
        assert email_msg.raw_eml == envelope.content
        (stay,) = extract_marriott_stays(email_msg)
        assert stay["name"] == "Sample Hotel"
        assert stay["check_in_datetime"] == "2027-02-14T15:00"
        assert stay["check_out_datetime"] == "2027-02-15T12:00"
        assert stay["booking_reference"] == "87654321"

    def test_data_handler_rejects_sender_outside_allowlist(self, monkeypatch):
        monkeypatch.setattr(
            smtp_server,
            "_find_user_by_recipient",
            lambda _address: {"id": 17, "smtp_allowed_senders": "friend@example.invalid"},
        )
        called = False

        def pipeline(_email_msg, user_id=None):
            nonlocal called
            called = True

        monkeypatch.setattr("backend.sync.pipeline.process_inbound_email", pipeline)
        envelope = SimpleNamespace(
            rcpt_tos=[],
            mail_from="attacker@example.invalid",
            content=_forwarded_marriott_eml(),
        )
        handler = smtp_server._FlightEmailHandler()

        assert asyncio.run(
            handler.handle_RCPT(None, None, envelope, "trips@example.invalid", [])
        ) == "250 OK"
        assert asyncio.run(handler.handle_DATA(None, None, envelope)) == "550 5.7.1 Sender not authorized"
        assert not called
