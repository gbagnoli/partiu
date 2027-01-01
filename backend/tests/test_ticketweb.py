"""Synthetic tests for the TicketWeb concert order reader."""

from datetime import UTC, datetime

from backend.parsers.email_connector import EmailMessage
from backend.parsers.ticketweb import extract_ticketweb_bookings


def _email(
    body: str,
    *,
    sender: str = "orders@ticketweb.com",
    subject: str = "Confirmed - you're going to Example Quartet!",
) -> EmailMessage:
    return EmailMessage("message-1", sender, subject, body, datetime.now(UTC))


_CONFIRMED = """\
---------- Forwarded message ---------
From: TicketWeb Orders <orders@ticketweb.com>
Subject: Confirmed - you're going to Example Quartet!

Thank you for your purchase!
ALL SALES ARE FINAL.
Example Quartet
Thu Nov 20, 2031 - Thu Nov 20, 2031
6:40 PM (Doors @ 6:10 PM)
(Time displayed is local to the venue)
AGE: All Ages
Example Jazz Club
Venue Directions
1 Club $40.00
Subtotal $40.00
Service Fee $3.70
Delivery Fee $0.00
Total Payment $43.70
"""


class TestTicketWeb:
    def test_reads_forwarded_confirmation_and_keeps_doors_as_notes(self):
        got = extract_ticketweb_bookings(
            _email(_CONFIRMED, sender="forwarder@example.net", subject="Fwd: order")
        )
        assert got == [{
            "title": "Example Quartet",
            "date": "2031-11-20",
            "time": "18:40",
            "place_name": "Example Jazz Club",
            "lat": None,
            "lon": None,
            "notes": "Doors: 18:10",
        }]

    def test_reads_direct_confirmation_and_converts_am_time(self):
        body = _CONFIRMED.replace("Thu Nov 20, 2031 - Thu Nov 20, 2031", "Thu Nov 20, 2031")
        body = body.replace("6:40 PM (Doors @ 6:10 PM)", "11:25 AM")
        got = extract_ticketweb_bookings(_email(body))
        assert got[0]["time"] == "11:25"
        assert got[0]["notes"] is None

    def test_ignores_other_sender_and_sender_lookalike(self):
        body = _CONFIRMED.replace("orders@ticketweb.com", "orders@example.com")
        assert extract_ticketweb_bookings(_email(body, sender="orders@example.com")) == []
        body = _CONFIRMED.replace("orders@ticketweb.com", "orders@ticketweb.com.evil")
        assert extract_ticketweb_bookings(
            _email(body, sender="orders@ticketweb.com.evil")
        ) == []

    def test_requires_confirmation_and_rejects_cancellation(self):
        assert extract_ticketweb_bookings(_email(_CONFIRMED.replace("ALL SALES ARE FINAL.", ""))) == []
        assert extract_ticketweb_bookings(
            _email(_CONFIRMED + "Your event order has been cancelled.\n")
        ) == []
        assert extract_ticketweb_bookings(
            _email(_CONFIRMED + "Your event order was canceled.\n")
        ) == []
        assert extract_ticketweb_bookings(
            _email(_CONFIRMED, subject="Canceled order — Confirmed - you're going to Example Quartet!")
        ) == []

    def test_uses_event_date_not_purchase_date_or_fee_amounts(self):
        body = _CONFIRMED.replace(
            "Thank you for your purchase!", "Thank you for your purchase!\nDate of Purchase: Sat Nov 1, 2031"
        )
        body = body.replace("Service Fee $3.70", "Service Fee $3.70\nMar 20, 2031\n8:00 PM")
        got = extract_ticketweb_bookings(_email(body))
        assert len(got) == 1
        assert (got[0]["date"], got[0]["time"]) == ("2031-11-20", "18:40")

    def test_rejects_missing_or_ambiguous_event_date_and_clock(self):
        assert extract_ticketweb_bookings(
            _email(_CONFIRMED.replace("Thu Nov 20, 2031 - Thu Nov 20, 2031", "Nov 20"))
        ) == []
        assert extract_ticketweb_bookings(
            _email(_CONFIRMED.replace("Thu Nov 20, 2031 - Thu Nov 20, 2031", "Thu Nov 20, 2031 - Fri Nov 21, 2031"))
        ) == []
        assert extract_ticketweb_bookings(_email(_CONFIRMED.replace("6:40 PM (Doors @ 6:10 PM)", "6 PM"))) == []
        assert extract_ticketweb_bookings(_email(_CONFIRMED.replace("6:40 PM", "13:15 PM"))) == []

    def test_requires_a_venue_and_rejects_a_yearless_date(self):
        assert extract_ticketweb_bookings(_email(_CONFIRMED.replace("Example Jazz Club\n", ""))) == []
        assert extract_ticketweb_bookings(
            _email(_CONFIRMED.replace("Thu Nov 20, 2031 - Thu Nov 20, 2031", "Nov 20 - Nov 20"))
        ) == []

    def test_does_not_take_date_from_forwarded_preamble(self):
        body = _CONFIRMED.replace("Thu Nov 20, 2031 - Thu Nov 20, 2031\n", "")
        body = body.replace("---------- Forwarded message ---------", "---------- Forwarded message ---------\nThu Nov 20, 2031 - Thu Nov 20, 2031")
        assert extract_ticketweb_bookings(_email(body)) == []
