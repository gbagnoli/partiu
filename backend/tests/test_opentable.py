"""Synthetic tests for the OpenTable restaurant-confirmation reader."""

from datetime import UTC, datetime

from backend.parsers.email_connector import EmailMessage
from backend.parsers.opentable import extract_opentable_bookings


def _email(
    body: str,
    *,
    sender: str = "reservations@opentable.com",
    subject: str = "Your reservation confirmation for Example Restaurant",
) -> EmailMessage:
    return EmailMessage("message-1", sender, subject, body, datetime.now(UTC))


_CONFIRMED = """\
---------- Forwarded message ---------
From: OpenTable <reservations@opentable.com>
Subject: Your reservation confirmation for Example Restaurant

Reservation confirmed
Example Restaurant
Table for 4 on Friday, January 15, 2027 at 7:30 pm
Cancel
"""


class TestOpenTable:
    def test_reads_forwarded_confirmation_with_party_size_and_local_time(self):
        assert extract_opentable_bookings(
            _email(_CONFIRMED, sender="forwarder@example.net", subject="Fwd: restaurant")
        ) == [{
            "title": "Example Restaurant",
            "date": "2027-01-15",
            "time": "19:30",
            "place_name": "Example Restaurant",
            "lat": None,
            "lon": None,
            "notes": "Party of 4",
        }]

    def test_reads_direct_confirmation_and_converts_am_time(self):
        body = _CONFIRMED.replace("7:30 pm", "9:05 AM")
        got = extract_opentable_bookings(_email(body))
        assert (got[0]["date"], got[0]["time"]) == ("2027-01-15", "09:05")

    def test_ignores_unrelated_sender_even_when_content_matches(self):
        assert extract_opentable_bookings(
            _email(
                "Reservation confirmed\nExample Restaurant\n"
                "Table for 4 on Friday, January 15, 2027 at 7:30 pm\n",
                sender="reservations@example.org",
            )
        ) == []

    def test_requires_exact_sender_domain(self):
        assert extract_opentable_bookings(
            _email(
                "Reservation confirmed\nExample Restaurant\n"
                "Table for 4 on Friday, January 15, 2027 at 7:30 pm\n",
                sender="reservations@opentable.com.evil",
            )
        ) == []

    def test_ignores_unconfirmed_mail(self):
        assert extract_opentable_bookings(
            _email(_CONFIRMED.replace("Reservation confirmed", "Reservation requested"))
        ) == []

    def test_ignores_cancellation_notice(self):
        assert extract_opentable_bookings(
            _email(_CONFIRMED + "Your reservation was cancelled.\n")
        ) == []
        assert extract_opentable_bookings(
            _email(_CONFIRMED, subject="Reservation cancelled")
        ) == []

    def test_requires_one_full_date_and_time(self):
        assert extract_opentable_bookings(
            _email(_CONFIRMED.replace("January 15, 2027", "January 15"))
        ) == []
        assert extract_opentable_bookings(
            _email(_CONFIRMED.replace("7:30 pm", "7 pm"))
        ) == []
        assert extract_opentable_bookings(
            _email(_CONFIRMED + "Table for 2 on Friday, January 16, 2027 at 8:00 pm\n")
        ) == []

    def test_rejects_invalid_party_or_clock_values(self):
        assert extract_opentable_bookings(
            _email(_CONFIRMED.replace("Table for 4", "Table for 0"))
        ) == []
        assert extract_opentable_bookings(
            _email(_CONFIRMED.replace("7:30 pm", "13:30 pm"))
        ) == []

    def test_requires_restaurant_title_in_confirmation_body(self):
        body = _CONFIRMED.replace(
            "Reservation confirmed\nExample Restaurant",
            "Reservation confirmed\nAnother Restaurant",
        )
        assert extract_opentable_bookings(
            _email(body, subject="Your reservation confirmation for Example Restaurant")
        ) == []

    def test_cancel_button_does_not_count_as_cancellation(self):
        assert len(extract_opentable_bookings(_email(_CONFIRMED))) == 1
