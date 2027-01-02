"""Flight membership changes revise the trip calendar and its computed span."""

from datetime import UTC, date, datetime
from unittest.mock import patch

from icalendar import Calendar

from backend.database import db_conn, db_write
from backend.flights.repository import FlightRepository
from backend.tests.segments.conftest import seed_trip, seed_user
from backend.tests.trips.test_ical_service import seed_flight
from backend.trash.service import TrashService
from backend.trips.ical_service import IcalService
from backend.trips.repository import TripRepository
from backend.trips.sharing_repository import ShareRepository


def _overview(trip_id: str):
    trip = TripRepository().get_by_id(trip_id)
    with db_conn() as conn:
        text = IcalService().render_calendar(conn, [trip], "Trip", {"trip_overview"})
    return next(
        (
            event
            for event in Calendar.from_ical(text).walk("VEVENT")
            if str(event["UID"]) == f"{trip_id}-span@partiu"
        ),
        None,
    )


def _set_trip_revision(*trip_ids: str, value: str = "2026-01-01T00:00:00+00:00"):
    with db_write() as conn:
        conn.executemany("UPDATE trips SET updated_at=? WHERE id=?", [(value, x) for x in trip_ids])


class TestFlightMembershipRevision:
    def test_synced_reschedule_revises_manual_trip_overview(self, test_db):
        user = seed_user(test_db)
        trip_id = seed_trip(test_db, user)
        seed_flight(
            test_db,
            trip_id,
            user,
            departure_datetime="2026-04-03T08:00:00+00:00",
            arrival_datetime="2026-04-03T10:00:00+00:00",
        )
        with db_write() as conn:
            conn.execute("UPDATE trips SET is_auto_generated=0 WHERE id=?", (trip_id,))
        _set_trip_revision(trip_id)
        before = _overview(trip_id)
        assert before.decoded("DTSTART") == date(2026, 4, 3)
        assert before.decoded("DTEND") == date(2026, 4, 4)
        with db_conn() as conn:
            fields = dict(
                conn.execute("SELECT * FROM flights WHERE trip_id=?", (trip_id,)).fetchone()
            )
        fields.update(
            departure_datetime="2026-04-04T08:00:00+00:00",
            arrival_datetime="2026-04-04T10:00:00+00:00",
        )

        FlightRepository().update_synced(fields["id"], fields, "2027-01-02T14:00:00+00:00")

        event = _overview(trip_id)
        assert event.decoded("DTSTART") == date(2026, 4, 4)
        assert event.decoded("DTEND") == date(2026, 4, 5)
        assert event.decoded("DTSTAMP") == datetime(2027, 1, 2, 14, 0, tzinfo=UTC)
        assert event.decoded("LAST-MODIFIED") == datetime(2027, 1, 2, 14, 0, tzinfo=UTC)

    def test_shared_trip_flight_owner_revises_on_cancel_but_trip_owner_cannot_write(
        self, test_db
    ):
        trip_owner = seed_user(test_db)
        flight_owner = seed_user(test_db)
        trip_id = seed_trip(test_db, trip_owner)
        ShareRepository().create_share(trip_id, flight_owner, trip_owner, "accepted")
        seed_flight(
            test_db,
            trip_id,
            flight_owner,
            departure_datetime="2026-04-03T08:00:00+00:00",
            arrival_datetime="2026-04-03T10:00:00+00:00",
        )
        seed_flight(
            test_db,
            trip_id,
            flight_owner,
            flight_number="LH723",
            departure_datetime="2026-04-06T08:00:00+00:00",
            arrival_datetime="2026-04-06T10:00:00+00:00",
        )
        later_flight = TripRepository().get_flights_for_trip(trip_id)[1]
        _set_trip_revision(trip_id)
        assert _overview(trip_id).decoded("DTEND") == date(2026, 4, 7)

        # A shared-trip merge can leave the flight owned by its original user.
        FlightRepository().update(
            later_flight["id"],
            trip_owner,
            {"status": "cancelled", "updated_at": "2027-01-02T15:00:00+00:00"},
        )
        assert TripRepository().get_flights_for_trip(trip_id)[1]["status"] == "upcoming"
        assert _overview(trip_id).decoded("LAST-MODIFIED") == datetime(2026, 1, 1, tzinfo=UTC)

        FlightRepository().update(
            later_flight["id"],
            flight_owner,
            {"status": "cancelled", "updated_at": "2027-01-02T15:30:00+00:00"},
        )

        event = _overview(trip_id)
        assert event.decoded("DTEND") == date(2026, 4, 4)
        assert event.decoded("DTSTAMP") == datetime(2027, 1, 2, 15, 30, tzinfo=UTC)
        assert event.decoded("LAST-MODIFIED") == datetime(2027, 1, 2, 15, 30, tzinfo=UTC)
        with db_conn() as conn:
            row = conn.execute("SELECT updated_at FROM trips WHERE id=?", (trip_id,)).fetchone()
        assert row["updated_at"] == "2027-01-02T15:30:00+00:00"

    def test_assign_and_unassign_advance_the_affected_calendar_revisions(self, test_db):
        user = seed_user(test_db)
        source = seed_trip(test_db, user)
        target = seed_trip(test_db, user)
        seed_flight(
            test_db,
            source,
            user,
            departure_datetime="2026-04-03T08:00:00+00:00",
            arrival_datetime="2026-04-03T10:00:00+00:00",
        )
        flight = TripRepository().get_flights_for_trip(source)[0]
        _set_trip_revision(source, target)
        TripRepository().assign_flight(flight["id"], target, user, "2027-01-02T12:00:00+00:00")

        assert _overview(source) is None
        moved = _overview(target)
        assert moved.decoded("DTSTART") == date(2026, 4, 3)
        assert moved.decoded("LAST-MODIFIED") == datetime(2027, 1, 2, 12, 0, tzinfo=UTC)
        with db_conn() as conn:
            source_row = conn.execute("SELECT updated_at FROM trips WHERE id=?", (source,)).fetchone()
        assert source_row["updated_at"] == "2027-01-02T12:00:00+00:00"

        TripRepository().unassign_flight(flight["id"], target, user, "2027-01-02T12:30:00+00:00")
        assert _overview(target) is None
        with db_conn() as conn:
            target_row = conn.execute("SELECT updated_at FROM trips WHERE id=?", (target,)).fetchone()
        assert target_row["updated_at"] == "2027-01-02T12:30:00+00:00"

    def test_flight_repository_trip_id_update_advances_both_trips(self, test_db):
        user = seed_user(test_db)
        source = seed_trip(test_db, user)
        target = seed_trip(test_db, user)
        seed_flight(test_db, source, user)
        flight = TripRepository().get_flights_for_trip(source)[0]
        _set_trip_revision(source, target)

        FlightRepository().update(
            flight["id"],
            user,
            {"trip_id": target, "updated_at": "2027-01-02T13:00:00+00:00"},
        )

        with db_conn() as conn:
            rows = conn.execute(
                "SELECT id, updated_at FROM trips WHERE id IN (?, ?)", (source, target)
            ).fetchall()
        assert {row["id"]: row["updated_at"] for row in rows} == {
            source: "2027-01-02T13:00:00+00:00",
            target: "2027-01-02T13:00:00+00:00",
        }
        moved = _overview(target)
        assert moved.decoded("DTSTART") == date(2026, 10, 1)
        assert moved.decoded("LAST-MODIFIED") == datetime(2027, 1, 2, 13, 0, tzinfo=UTC)

    def test_restore_advances_overview_revision_and_restores_flight_span(self, test_db):
        user = seed_user(test_db)
        trip_id = seed_trip(test_db, user)
        seed_flight(
            test_db,
            trip_id,
            user,
            departure_datetime="2026-04-03T08:00:00+00:00",
            arrival_datetime="2026-04-03T10:00:00+00:00",
        )
        with db_write() as conn:
            conn.execute(
                "UPDATE trips SET planned_start_date='2026-04-01', planned_end_date='2026-04-02' WHERE id=?",
                (trip_id,),
            )
        _set_trip_revision(trip_id)
        service = TrashService()
        initial = _overview(trip_id)
        assert initial.decoded("DTSTAMP") == datetime(2026, 1, 1, tzinfo=UTC)
        assert initial.decoded("DTEND") == date(2026, 4, 4)

        with patch("backend.flights.repository.now_iso", return_value="2027-01-02T12:00:00+00:00"):
            trash_id = service.trash_flight(
                TripRepository().get_flights_for_trip(trip_id)[0]["id"], user
            )
        shortened = _overview(trip_id)
        assert shortened.decoded("DTEND") == date(2026, 4, 3)
        assert shortened.decoded("DTSTAMP") == datetime(2027, 1, 2, 12, 0, tzinfo=UTC)
        assert shortened.decoded("LAST-MODIFIED") == datetime(2027, 1, 2, 12, 0, tzinfo=UTC)

        with patch("backend.trash.repository.now_iso", return_value="2027-01-02T12:34:56+00:00"):
            result = service.restore(trash_id, user)

        assert result.restored["flights"] == 1
        event = _overview(trip_id)
        assert event.decoded("DTSTART") == date(2026, 4, 1)
        assert event.decoded("DTEND") == date(2026, 4, 4)
        assert event.decoded("DTSTAMP") == datetime(2027, 1, 2, 12, 34, 56, tzinfo=UTC)
        assert event.decoded("LAST-MODIFIED") == datetime(2027, 1, 2, 12, 34, 56, tzinfo=UTC)

    def test_skipped_duplicate_does_not_advance_trip_revision(self, test_db):
        user = seed_user(test_db)
        trip_id = seed_trip(test_db, user)
        seed_flight(test_db, trip_id, user)
        service = TrashService()
        flight = TripRepository().get_flights_for_trip(trip_id)[0]
        trash_id = service.trash_flight(flight["id"], user)
        with db_write() as conn:
            conn.execute(
                "UPDATE trips SET updated_at='2026-01-01T00:00:00+00:00' WHERE id=?", (trip_id,)
            )
            conn.execute(
                """INSERT INTO flights (id, trip_id, user_id, flight_number,
                   departure_airport, departure_datetime, arrival_airport, arrival_datetime,
                   created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    flight["id"],
                    trip_id,
                    user,
                    "LH722",
                    "FRA",
                    "2026-10-01T11:40:00+00:00",
                    "PEK",
                    "2026-10-01T22:20:00+00:00",
                    "2026-01-01T00:00:00+00:00",
                    "2026-01-01T00:00:00+00:00",
                ),
            )
        with patch("backend.trash.repository.now_iso", return_value="2027-01-02T12:34:56+00:00"):
            result = service.restore(trash_id, user)
        assert result.skipped["flights"] == 1
        with db_conn() as conn:
            row = conn.execute("SELECT updated_at FROM trips WHERE id=?", (trip_id,)).fetchone()
        assert row["updated_at"] == "2026-01-01T00:00:00+00:00"
