"""Marriott reservation confirmation parser tests use fictional mail fixtures."""

from email.message import EmailMessage
from types import SimpleNamespace

import pytest
from conftest import load_eml_as_email_message

from backend.parsers.email_connector import get_email_body_and_html
from backend.parsers.marriott import extract_marriott_stays

_VALID_BODY = """\
ReplyCode: MC|CNF|en_US
Sample Hotel
8 Sample Street, Testville
+1 555 0199
Check-In
Sun, Feb 14, 2027
03:00 PM
Check-Out
Mon, Feb 15, 2027
12:00 PM
Room 1
Confirmation Number: 87654321
Queen Room
Guests per room:
1 Adult
Total for Stay
123.00 CHF
"""


def _email(subject, sender="reservations@res-marriott.com"):
    return SimpleNamespace(sender=sender, subject=subject, body=_VALID_BODY, html_body=None)


@pytest.fixture(scope="module")
def confirmation_one():
    return load_eml_as_email_message("marriott_anonymized.eml")


@pytest.fixture(scope="module")
def confirmation_two():
    return load_eml_as_email_message("marriott2_anonymized.eml")


class TestMarriottFixtures:
    @pytest.mark.parametrize(
        ("fixture_name", "name", "address", "check_in", "check_out", "reference", "room", "price"),
        [
            (
                "marriott_anonymized.eml",
                "Harborlight Meridian Hotel",
                "18 Example Lane, Northport 12345, Exampleland",
                "2028-05-11T15:00",
                "2028-05-12T12:00",
                "70001234",
                "Deluxe, Guest room, 1 King",
                (200.0, "CAD"),
            ),
            (
                "marriott2_anonymized.eml",
                "Cypress Lane Courtyard Hotel",
                "42 Sample Road, Fairhaven 54321, Exampleland",
                "2028-06-06T15:00",
                "2028-06-07T12:00",
                "70005678",
                "Standard Twin, Guest room, 2 Twin",
                (140.0, "EUR"),
            ),
        ],
    )
    def test_reads_confirmation_fields(
        self, fixture_name, name, address, check_in, check_out, reference, room, price
    ):
        (stay,) = extract_marriott_stays(load_eml_as_email_message(fixture_name))
        assert stay["name"] == name
        assert stay["address"] == address
        assert stay["check_in_datetime"] == check_in
        assert stay["check_out_datetime"] == check_out
        assert stay["booking_reference"] == reference
        assert stay["room_type"] == room
        assert stay["guests"] == 1
        assert stay["price"] == price

    def test_html_and_plain_alternative_yield_one_stay(self, confirmation_one):
        # The fetched email carries both alternatives; the HTML rendering is
        # authoritative and must not cause a duplicate import.
        assert len(extract_marriott_stays(confirmation_one)) == 1


class TestMarriottGates:
    def test_original_and_forwarded_fixture_headers_are_supported(self, confirmation_one, confirmation_two):
        assert extract_marriott_stays(confirmation_one)[0]["booking_reference"] == "70001234"
        assert extract_marriott_stays(confirmation_two)[0]["booking_reference"] == "70005678"

    def test_plain_quoted_mail_strips_tracking_links(self):
        email = SimpleNamespace(
            sender="reservations@res-marriott.com",
            subject="Reservation Confirmation #87654321 for Quoted Test Hotel",
            body=(
                "> > ReplyCode: MC|CNF|en_US\n"
                "> [Quoted Test Hotel](https://tracking.example/hotel)\n"
                "> [Address] [8 Sample Street, Testville](https://tracking.example/address)\n"
                "> +1 555 0199\n"
                "> Check-In\n> Sun, Feb 14, 2027\n> 03:00 PM\n"
                "> Check-Out\n> Mon, Feb 15, 2027\n> 12:00 PM\n"
                "> Room 1\n> Confirmation Number: 87654321\n> Queen Room\n"
                "> Guests per room:\n> 1 Adult\n> Total for Stay\n> 123.00 CHF\n"
            ),
            html_body=None,
        )
        (stay,) = extract_marriott_stays(email)
        assert stay["name"] == "Quoted Test Hotel"
        assert stay["address"] == "8 Sample Street, Testville"
        assert stay["check_in_datetime"] == "2027-02-14T15:00"
        assert stay["check_out_datetime"] == "2027-02-15T12:00"
        assert stay["price"] == (123.0, "CHF")

    def test_non_marriott_sender_is_ignored_even_if_display_name_spoofs_domain(self):
        email = _email(
            "Reservation Confirmation #87654321 for Sample Hotel",
            sender="res-marriott.com <attacker@example.com>",
        )
        assert extract_marriott_stays(email) == []

    def test_direct_confirmation_is_accepted(self):
        (stay,) = extract_marriott_stays(_email("Reservation Confirmation #87654321 for Sample Hotel"))
        assert stay["booking_reference"] == "87654321"
        assert stay["name"] == "Sample Hotel"

    @pytest.mark.parametrize(
        "subject",
        [
            "Reservation Cancellation #70001234 for Harborlight Meridian Hotel",
            "Reservation Confirmation #70001234 cancelled",
        ],
    )
    def test_cancellation_subjects_are_not_imported(self, subject):
        assert extract_marriott_stays(_email(subject)) == []

    def test_unrelated_confirmation_subject_is_ignored(self):
        assert extract_marriott_stays(_email("Your Marriott account statement")) == []

    def test_inline_dates_and_nonbreaking_label_hyphen(self):
        email = _email("Reservation Confirmation #87654321 for Sample Hotel")
        email.body = _VALID_BODY.replace(
            "Check-In\nSun, Feb 14, 2027\n03:00 PM",
            "Check‑In: Sun, Feb 14, 2027 03:00 PM",
        ).replace("Check-Out\nMon, Feb 15, 2027\n12:00 PM", "Check-Out: Feb 15, 2027 12:00 PM")
        (stay,) = extract_marriott_stays(email)
        assert stay["check_in_datetime"] == "2027-02-14T15:00"
        assert stay["check_out_datetime"] == "2027-02-15T12:00"

    def test_multipart_plain_complete_details_are_used_once(self):
        msg = EmailMessage()
        msg["From"] = "reservations@res-marriott.com"
        msg["Subject"] = "Reservation Confirmation #87654321 for Multipart Test Hotel"
        plain = _VALID_BODY.replace("Sun, Feb 14, 2027", "Feb 14, 2027")
        msg.set_content(plain)
        msg.add_alternative("<html><body>Your reservation details are loading.</body></html>", subtype="html")
        decoded_body, decoded_html, _, _ = get_email_body_and_html(msg)
        parsed = SimpleNamespace(
            sender="reservations@res-marriott.com",
            subject="Reservation Confirmation #87654321 for Multipart Test Hotel",
            body=decoded_body,
            html_body=decoded_html,
            raw_eml=msg.as_bytes(),
        )
        stays = extract_marriott_stays(parsed)
        assert len(stays) == 1
        assert stays[0]["check_in_datetime"] == "2027-02-14T15:00"
        assert stays[0]["check_out_datetime"] == "2027-02-15T12:00"

    @pytest.mark.parametrize(
        "body",
        [
            _VALID_BODY.replace("Sun, Feb 14, 2027", "Sun, Feb 30, 2027"),
            _VALID_BODY.replace("Check-In\nSun, Feb 14, 2027\n03:00 PM\n", "Check-In\n"),
        ],
    )
    def test_invalid_or_missing_check_in_is_not_imported(self, body):
        email = _email("Reservation Confirmation #87654321 for Sample Hotel")
        email.body = body
        assert extract_marriott_stays(email) == []

    def test_check_in_does_not_borrow_check_out_clock(self):
        email = _email("Reservation Confirmation #87654321 for Sample Hotel")
        email.body = _VALID_BODY.replace("Sun, Feb 14, 2027\n03:00 PM", "Sun, Feb 14, 2027")
        (stay,) = extract_marriott_stays(email)
        assert stay["check_in_datetime"] == "2027-02-14T14:00"
        assert stay["check_out_datetime"] == "2027-02-15T12:00"
