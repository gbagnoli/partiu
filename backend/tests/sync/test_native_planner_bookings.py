"""Exercise native planner booking providers through the sync pipeline."""

from datetime import UTC, datetime
from unittest.mock import patch

import pytest

from backend.parsers.email_connector import EmailMessage
from backend.tests.sync.test_kitinerary_import import _rows, _trip, _user

_MAILS = [
    pytest.param(
        EmailMessage(
            "<opentable@example.test>",
            "reservations@opentable.com",
            "Your reservation confirmation for Example Restaurant",
            "Reservation confirmed\nExample Restaurant\n"
            "Table for 4 on Friday, January 15, 2027 at 7:30 pm\n",
            datetime(2026, 12, 1, tzinfo=UTC),
        ),
        "Example Restaurant",
        "2027-01-15",
        "19:30",
        id="opentable",
    ),
    pytest.param(
        EmailMessage(
            "<ticketweb@example.test>",
            "orders@ticketweb.com",
            "Confirmed - you're going to Example Quartet!",
            "Thank you for your purchase!\nALL SALES ARE FINAL.\n"
            "Example Quartet\nThu Nov 20, 2031 - Thu Nov 20, 2031\n"
            "6:40 PM (Doors @ 6:10 PM)\n(Time displayed is local to the venue)\n"
            "AGE: All Ages\nExample Jazz Club\nVenue Directions\n",
            datetime(2031, 10, 1, tzinfo=UTC),
        ),
        "Example Quartet",
        "2031-11-20",
        "18:40",
        id="ticketweb",
    ),
]


class TestNativePlannerBookings:
    @pytest.mark.parametrize("message,title,day,time", _MAILS)
    def test_native_booking_imports_once_without_kde_ai_or_review(
        self, test_db, message, title, day, time
    ):
        from backend.sync.pipeline import _process_emails

        user_id = _user(test_db)
        trip_id = _trip(test_db, user_id, start=day, end=day)
        with (
            patch("backend.integrations.llm.parser.llm_available", return_value=True),
            patch("backend.integrations.llm.parser.llm_extract_flights") as flight_ai,
            patch("backend.sync.pipeline.consider_for_review") as review_candidate,
            patch("backend.sync.kitinerary_import.extract_kitinerary_bookings") as kde_bookings,
        ):
            result = _process_emails([message], user_id, use_llm=True, llm_needs_flight_signal=False)
            repeated = _process_emails([message], user_id, use_llm=True, llm_needs_flight_signal=False)

        items = _rows(test_db, "SELECT * FROM trip_plan_items WHERE trip_id = ?", trip_id)
        assert len(items) == 1
        assert (items[0]["title"], items[0]["date"], items[0]["time"], items[0]["status"]) == (
            title,
            day,
            time,
            "booked",
        )
        assert result["plan_items_created"] == 1
        assert result["emails_processed"] == 1
        assert repeated["plan_items_created"] == 0
        assert repeated["emails_processed"] == 0
        flight_ai.assert_not_called()
        kde_bookings.assert_not_called()
        review_candidate.assert_not_called()

    @pytest.mark.parametrize("message,_title,_day,_time", _MAILS)
    def test_native_booking_without_trip_is_not_imported_or_reviewed(
        self, test_db, message, _title, _day, _time
    ):
        from backend.sync.pipeline import _process_emails

        user_id = _user(test_db)
        with (
            patch("backend.integrations.llm.parser.llm_available", return_value=True),
            patch("backend.integrations.llm.parser.llm_extract_flights") as flight_ai,
            patch("backend.sync.pipeline.consider_for_review") as review_candidate,
        ):
            result = _process_emails([message], user_id, use_llm=True, llm_needs_flight_signal=False)

        assert result["plan_items_created"] == 0
        assert result["emails_processed"] == 0
        assert _rows(test_db, "SELECT id FROM trip_plan_items") == []
        flight_ai.assert_not_called()
        review_candidate.assert_not_called()
