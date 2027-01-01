"""Synthetic tests for the TableCheck restaurant-confirmation reader."""

from datetime import UTC, datetime
from email import policy
from email.parser import BytesParser

from backend.parsers.email_connector import EmailMessage, get_email_body_and_html
from backend.parsers.tablecheck import extract_tablecheck_bookings


def _email(
    body: str,
    *,
    sender: str = "no-reply@tablecheck.com",
    subject: str = "Reservation booked at Example Restaurant",
) -> EmailMessage:
    return EmailMessage("message-1", sender, subject, body, datetime.now(UTC))


_CONFIRMED = """\
---------- Forwarded message ---------
From: Restaurant Reservations | TableCheck <no-reply@tablecheck.com>
Subject: Reservation booked at Example Restaurant

Reservation Accepted
We've successfully booked your reservation.
Example Restaurant
March 12, 2027 (Fri)
6:30 PM
2 People
"""


class TestTableCheck:
    def test_reads_forwarded_confirmation_with_full_date_and_local_time(self):
        assert extract_tablecheck_bookings(_email(_CONFIRMED, sender="forwarder@example.com", subject="Fwd: reservation")) == [
            {
                "title": "Example Restaurant",
                "date": "2027-03-12",
                "time": "18:30",
                "place_name": "Example Restaurant",
                "lat": None,
                "lon": None,
                "notes": None,
            }
        ]

    def test_reads_direct_confirmation_and_converts_am_time(self):
        body = _CONFIRMED.replace("6:30 PM", "9:05 AM").replace("March 12, 2027 (Fri)", "12 March 2027")
        got = extract_tablecheck_bookings(_email(body))
        assert got[0]["date"] == "2027-03-12"
        assert got[0]["time"] == "09:05"

    def test_reads_multipart_html_and_text_without_double_counting(self):
        from email.message import EmailMessage as MimeMessage

        mime = MimeMessage()
        mime["From"] = "no-reply@tablecheck.com"
        mime["To"] = "traveler@example.com"
        mime["Subject"] = "Reservation booked at Example Restaurant"
        mime.set_content(_CONFIRMED)
        mime.add_alternative(
            "<html><body>"
            "<p>Reservation Accepted</p>"
            "<p>We've successfully booked your reservation.</p>"
            "<p>Example Restaurant</p><p>March 12, 2027 (Fri)</p>"
            "<p>6:30 PM</p><p>2 People</p>"
            "</body></html>",
            subtype="html",
        )
        raw = mime.as_bytes()
        parsed_mime = BytesParser(policy=policy.default).parsebytes(raw)
        body, html, pdfs, ics = get_email_body_and_html(parsed_mime)
        parsed = EmailMessage(
            "message-2",
            str(parsed_mime["From"]),
            str(parsed_mime["Subject"]),
            body,
            datetime.now(UTC),
            html_body=html,
            pdf_attachments=pdfs,
            raw_eml=raw,
            ics_texts=ics,
        )
        got = extract_tablecheck_bookings(parsed)
        assert len(got) == 1
        assert (got[0]["date"], got[0]["time"]) == ("2027-03-12", "18:30")

    def test_ignores_other_sender(self):
        body = _CONFIRMED.replace("no-reply@tablecheck.com", "reservations@example.org")
        assert extract_tablecheck_bookings(_email(body, sender="reservations@example.org")) == []

    def test_requires_exact_sender_mailbox(self):
        body = _CONFIRMED.replace("no-reply@tablecheck.com", "no-reply@tablecheck.com.evil")
        assert extract_tablecheck_bookings(_email(body, sender="no-reply@tablecheck.com.evil")) == []

    def test_ignores_unconfirmed_mail(self):
        assert extract_tablecheck_bookings(_email(_CONFIRMED.replace("Reservation Accepted", "Reservation Pending"))) == []

    def test_ignores_cancellation(self):
        assert extract_tablecheck_bookings(_email(_CONFIRMED + "Your reservation was cancelled.\n")) == []

    def test_requires_full_unambiguous_date_and_clock(self):
        assert extract_tablecheck_bookings(_email(_CONFIRMED.replace("March 12, 2027", "March 12"))) == []
        assert extract_tablecheck_bookings(_email(_CONFIRMED.replace("6:30 PM", "6:30"))) == []
        assert extract_tablecheck_bookings(_email(_CONFIRMED + "March 13, 2027\n")) == []
        assert extract_tablecheck_bookings(_email(_CONFIRMED.replace("6:30 PM", "6:30 PM\n7:00 PM"))) == []

    def test_does_not_use_forwarded_preamble_date_for_confirmation(self):
        body = _CONFIRMED.replace("March 12, 2027 (Fri)\n", "")
        body = body.replace("---------- Forwarded message ---------", "---------- Forwarded message ---------\nMarch 12, 2027 (Fri)")
        assert extract_tablecheck_bookings(_email(body)) == []

    def test_rejects_invalid_clock(self):
        assert extract_tablecheck_bookings(_email(_CONFIRMED.replace("6:30 PM", "13:30 PM"))) == []
