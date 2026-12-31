"""Tests for the offline expected-data parser replay helpers."""

from datetime import UTC, datetime

from tools.parse_eml import _compare, _generate_expected_test


class TestExpectedReplay:
    def test_reports_unsupported_email_and_count(self):
        expected = {
            "schema_version": 1,
            "reservations": [{"type": "stay", "name": "Example Hotel"}],
        }

        problems = _compare(expected, None, [])

        assert "no built-in parser extracted a reservation" in problems
        assert "expected 1 reservation(s), got 0" in problems

    def test_checks_significant_fields_and_datetime_prefix(self):
        expected = {
            "schema_version": 1,
            "reservations": [
                {
                    "type": "flight",
                    "flight_number": "TP123",
                    "departure_airport": "LIS",
                    "arrival_airport": "JFK",
                    "departure_time": "2027-05-01T10:00:00",
                    "booking_reference": "ABC123",
                }
            ],
        }
        actual = [
            {
                "flight_number": "TP123",
                "_replay_type": "flight",
                "departure_airport": "LIS",
                "arrival_airport": "JFK",
                "departure_datetime": datetime(2027, 5, 1, 10, 0, tzinfo=UTC),
                "booking_reference": "ABC123",
            }
        ]

        assert _compare(expected, "flight", actual) == []

    def test_generated_test_can_be_created_before_parser_support(self, tmp_path):
        expected = {
            "schema_version": 1,
            "reservations": [{"type": "stay", "name": "Example Hotel"}],
        }

        source = _generate_expected_test(tmp_path / "confirmation.eml", expected)

        assert "test_archived_email_matches_expected_reservations" in source
        assert "Example Hotel" in source
