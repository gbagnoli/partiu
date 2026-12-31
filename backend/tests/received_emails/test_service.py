"""ReceivedEmailService and Outcome: what is stored for a mail."""

from backend.received_emails import Outcome, received_email_service
from backend.received_emails.repository import ReceivedEmailRepository

from .helpers import mail, make_user


class TestOutcomeSummary:
    def test_imported_names_the_legs(self):
        oc = Outcome(flights=["LA4519 FLN→GRU"], stays=1)
        assert oc.summary() == ("imported", None, "LA4519 FLN→GRU, stays:1")

    def test_known_flight_is_imported(self):
        assert Outcome(updates=2).summary() == ("imported", None, "updates:2")

    def test_dropped_legs_say_why(self):
        oc = Outcome(dropped=["LA4519 FLN→ARN: missing departure or arrival time"])
        oc.airline = "LATAM"
        assert oc.summary() == (
            "nothing",
            "incomplete_legs",
            "LA4519 FLN→ARN: missing departure or arrival time",
        )

    def test_airline_without_itinerary(self):
        assert Outcome(airline="LATAM").summary() == ("nothing", "airline_no_itinerary", "LATAM")

    def test_review_keeps_the_reason(self):
        assert Outcome(review=True).summary() == ("review", "no_booking", None)

    def test_error_wins(self):
        assert Outcome(flights=["X"], error=True).summary() == ("error", None, None)


class TestRecord:
    def test_records_subject_and_outcome(self, test_db):
        uid = make_user()
        received_email_service.record(mail(), uid, Outcome(airline="LATAM"))
        [item] = received_email_service.list_recent(uid)
        assert item["subject"] == "Sua viagem"
        assert item["outcome"] == "nothing" and item["reason"] == "airline_no_itinerary"
        assert item["seen"] is False

    def test_processing_details_persist_and_old_rows_are_null(self, test_db):
        uid = make_user()
        received_email_service.record(mail(), uid, Outcome())
        detail = {
            "parser_version": "v9",
            "duration_ms": 142,
            "steps": [
                {"stage": "parse.airline", "status": "matched", "count": 1, "airline": "LATAM"}
            ],
        }
        received_email_service.record(mail("<new@test>"), uid, Outcome(processing_details=detail))
        items = {item["message_id"]: item for item in received_email_service.list_recent(uid)}
        assert items["<m1@test>"]["processing_details"] is None
        assert items["<new@test>"]["processing_details"] == {
            **detail,
            "steps": [{**detail["steps"][0], "reason": None}],
        }

    def test_imported_reread_preserves_original_processing_details(self, test_db):
        uid = make_user()
        initial = {"parser_version": "v9", "duration_ms": 20, "steps": []}
        received_email_service.record(
            mail(), uid, Outcome(flights=["LA1 FLN→GRU"], processing_details=initial)
        )
        received_email_service.record(
            mail(),
            uid,
            Outcome(processing_details={"parser_version": "v10", "duration_ms": 1, "steps": []}),
        )
        [item] = received_email_service.list_recent(uid)
        assert item["processing_details"] == initial

    def test_0053_adds_nullable_details_to_existing_rows(self, test_db):
        import backend.database as db
        from alembic import command

        cfg = db._get_alembic_config()
        uid = make_user()
        command.downgrade(cfg, "0052")
        from backend.utils import now_iso

        timestamp = now_iso()
        with db.db_write() as conn:
            conn.execute(
                "INSERT INTO received_emails (user_id, message_id, received_at, updated_at, outcome)"
                " VALUES (?, '<old@t>', ?, ?, 'nothing')",
                (uid, timestamp, timestamp),
            )
        command.upgrade(cfg, "head")
        [item] = received_email_service.list_recent(uid)
        assert item["message_id"] == "<old@t>"
        assert item["processing_details"] is None

    def test_malformed_processing_details_are_ignored(self, test_db):
        from backend.database import db_write

        uid = make_user()
        received_email_service.record(mail(), uid, Outcome())
        with db_write() as conn:
            conn.execute(
                "UPDATE received_emails SET processing_details = ? WHERE user_id = ?",
                ("not json", uid),
            )
        [item] = received_email_service.list_recent(uid)
        assert item["processing_details"] is None

    def test_already_processed_is_not_recorded(self, test_db):
        uid = make_user()
        received_email_service.record(mail(), uid, Outcome(already=True))
        assert received_email_service.list_recent(uid) == []

    def test_a_reread_updates_and_imported_sticks(self, test_db):
        uid = make_user()
        received_email_service.record(mail(), uid, Outcome())
        received_email_service.record(mail(), uid, Outcome(flights=["LA1 FLN→GRU"]))
        received_email_service.record(mail(), uid, Outcome())
        [item] = received_email_service.list_recent(uid)
        assert item["outcome"] == "imported" and item["detail"] == "LA1 FLN→GRU"

    def test_seen_resets_only_when_the_outcome_changes(self, test_db):
        uid = make_user()
        received_email_service.record(mail(), uid, Outcome())
        assert received_email_service.count_unseen_problems(uid) == 1
        received_email_service.mark_seen(uid, ["<m1@test>"])
        received_email_service.record(mail(), uid, Outcome())
        assert received_email_service.count_unseen_problems(uid) == 0
        received_email_service.record(mail(), uid, Outcome(error=True))
        assert received_email_service.count_unseen_problems(uid) == 1

    def test_review_is_not_a_problem_to_count(self, test_db):
        uid = make_user()
        received_email_service.record(mail(), uid, Outcome(review=True))
        assert received_email_service.count_unseen_problems(uid) == 0

    def test_old_rows_are_hidden_and_pruned_for_everyone(self, test_db):
        from backend.database import db_conn, db_write

        uid, other = make_user(), make_user()
        received_email_service.record(mail("<old@t>"), uid, Outcome())
        with db_write() as conn:
            conn.execute("UPDATE received_emails SET received_at = '2020-01-01T00:00:00+00:00'")
        # Hidden at once, even before anything else is recorded.
        assert received_email_service.list_recent(uid) == []
        assert received_email_service.count_unseen_problems(uid) == 0
        # Removed by the next write, whoever it is for.
        received_email_service.record(mail("<new@t>"), other, Outcome())
        with db_conn() as conn:
            left = conn.execute("SELECT message_id FROM received_emails").fetchall()
        assert [r[0] for r in left] == ["<new@t>"]

    def test_a_later_import_can_add_the_trip_link(self, test_db):
        from backend.database import db_write

        uid = make_user()
        received_email_service.record(mail(), uid, Outcome(flights=["LA1 FLN→GRU"]))
        with db_write() as conn:
            conn.execute(
                "INSERT INTO trips (id, name, user_id, created_at, updated_at)"
                " VALUES ('t1', 'Rio', ?, '2026-12-01', '2026-12-01')",
                (uid,),
            )
            conn.execute(
                "INSERT INTO flights (id, flight_number, departure_airport, arrival_airport,"
                " departure_datetime, arrival_datetime, user_id, trip_id, created_at, updated_at)"
                " VALUES ('f1', 'LA1', 'FLN', 'GRU', '2027-01-01T10:00:00+00:00',"
                " '2027-01-01T11:00:00+00:00', ?, 't1', '2026-12-01', '2026-12-01')",
                (uid,),
            )
        received_email_service.record(mail(), uid, Outcome(new_flight_ids=["f1"], updates=1))
        [item] = received_email_service.list_recent(uid)
        assert (item["outcome"], item["detail"], item["trip_id"]) == (
            "imported",
            "LA1 FLN→GRU",
            "t1",
        )

    def test_seen_only_what_was_shown(self, test_db):
        uid = make_user()
        received_email_service.record(mail("<a@t>"), uid, Outcome())
        received_email_service.record(mail("<b@t>"), uid, Outcome())
        received_email_service.mark_seen(uid, ["<a@t>"])
        assert received_email_service.count_unseen_problems(uid) == 1

    def test_users_see_only_their_own(self, test_db):
        a, b = make_user(), make_user()
        received_email_service.record(mail(), a, Outcome())
        assert received_email_service.list_recent(b) == []

    def test_a_storage_error_does_not_raise(self, test_db):
        from unittest.mock import patch

        uid = make_user()
        with patch.object(ReceivedEmailRepository, "record", side_effect=RuntimeError("db")):
            received_email_service.record(mail(), uid, Outcome())


class TestForwardAddress:
    def test_none_without_routing_or_smtp(self, test_db):
        assert received_email_service.forward_address({"smtp_recipient_address": "a@x.io"}) is None

    def test_on_the_routing_domain(self, test_db):
        from backend.database import set_global_setting

        collector = make_user("trips@teda.work")
        set_global_setting("mail_collector_user_id", str(collector))
        user = {"smtp_recipient_address": " Ana@Teda.work "}
        assert received_email_service.forward_address(user) == "ana@teda.work"
        assert received_email_service.forward_address({"smtp_recipient_address": "a@x.io"}) is None

    def test_with_the_smtp_server(self, test_db):
        from backend.database import set_global_setting

        set_global_setting("smtp_server_enabled", "true")
        assert received_email_service.forward_address({"smtp_recipient_address": "a@x.io"}) == (
            "a@x.io"
        )

    def test_none_without_an_address(self, test_db):
        assert received_email_service.forward_address({"smtp_recipient_address": None}) is None


class TestDismiss:
    def test_one_stays_away_after_a_reread(self, test_db):
        uid = make_user()
        received_email_service.record(mail("<a@t>"), uid, Outcome())
        received_email_service.record(mail("<b@t>"), uid, Outcome())
        assert received_email_service.dismiss(uid, ["<a@t>"]) == 1
        received_email_service.record(mail("<a@t>"), uid, Outcome(error=True))
        assert [i["message_id"] for i in received_email_service.list_recent(uid)] == ["<b@t>"]
        assert received_email_service.count_unseen_problems(uid) == 1

    def test_only_the_given_ones(self, test_db):
        uid = make_user()
        for mid in ("<a@t>", "<b@t>", "<c@t>"):
            received_email_service.record(mail(mid), uid, Outcome())
        assert received_email_service.dismiss(uid, ["<a@t>", "<b@t>"]) == 2
        assert [i["message_id"] for i in received_email_service.list_recent(uid)] == ["<c@t>"]
        assert received_email_service.count_unseen_problems(uid) == 1


class TestReportIncomplete:
    def test_updates_only_existing_unimported_user_metadata(self, test_db):
        uid, other = make_user(), make_user()
        received_email_service.record(mail("<a@t>"), uid, Outcome())
        received_email_service.record(mail("<b@t>"), uid, Outcome(flights=["LA1 FLN→GRU"]))

        assert received_email_service.report_incomplete(uid, ["<a@t>", "<b@t>", "<missing@t>"], "Arrival time missing") == 1
        [item] = [row for row in received_email_service.list_recent(uid) if row["message_id"] == "<a@t>"]
        assert (item["outcome"], item["reason"], item["detail"]) == (
            "review",
            "incomplete_legs",
            "Arrival time missing",
        )
        assert received_email_service.report_incomplete(other, ["<a@t>"], None) == 0
