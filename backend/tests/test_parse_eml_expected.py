"""Tests for the offline expected-data parser replay helpers."""

import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from tools.parse_eml import _compare, _generate_expected_test, _load_eml, _replay

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).parent / "fixtures"


class TestExpectedReplay:
    def test_marriott_confirmations_replay_as_stays(self):
        for filename, reference in (
            ("marriott_anonymized.eml", "70001234"),
            ("marriott2_anonymized.eml", "70005678"),
        ):
            kind, rows = _replay(FIXTURES / filename)
            assert kind == "reservations"
            (stay,) = rows
            assert stay["_replay_type"] == "stay"
            assert stay["booking_reference"] == reference

    def test_loads_declared_charset_message_date_and_raw_mime(self, tmp_path):
        fixture = tmp_path / "charset.eml"
        fixture.write_bytes(
            b"From: sender@example.invalid\n"
            b"Date: Tue, 06 Apr 2027 09:00:00 +0000\n"
            b"Content-Type: text/plain; charset=iso-8859-1\n"
            b"Content-Transfer-Encoding: 8bit\n\n"
            b"Caf\xe9\n"
        )

        message = _load_eml(fixture)

        assert "Café" in message.body
        assert message.date == datetime(2027, 4, 6, 9, 0, tzinfo=UTC)
        assert message.raw_eml == fixture.read_bytes()

    def test_reports_unsupported_email_and_count(self):
        expected = {
            "schema_version": 1,
            "reservations": [
                {"type": "stay", "name": "Example Hotel", "check_in": "2027-04-12", "check_out": "2027-04-15"}
            ],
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
                    "arrival_time": "2027-05-01T18:00:00",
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
                "arrival_datetime": datetime(2027, 5, 1, 18, 0, tzinfo=UTC),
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

    def test_rejects_empty_or_meaningless_expectations(self):
        assert "expected reservations must be a non-empty array" in _compare(
            {"schema_version": 1, "reservations": []}, "reservations", []
        )
        problems = _compare(
            {"schema_version": 1, "reservations": [{"type": "stay"}]},
            "reservations",
            [{"_replay_type": "stay"}],
        )
        assert any("name must be a non-empty string" in issue for issue in problems)

    def test_external_generated_test_resolves_fixture_relative_to_output(self, tmp_path):
        fixture_dir = tmp_path / "source"
        out_dir = tmp_path / "generated" / "nested"
        fixture_dir.mkdir()
        out_dir.mkdir(parents=True)
        fixture = fixture_dir / "confirmation.eml"
        fixture.write_text((FIXTURES / "parser_replay_schema_org_stay.eml").read_text())
        test_file = out_dir / "test_generated.py"
        expected = json.loads((FIXTURES / "parser_replay_schema_org_stay.expected.json").read_text())
        source = _generate_expected_test(fixture, expected, test_file)
        assert "../../source/confirmation.eml" in source

    def test_expected_cli_and_generated_pytest_run_outside_repository(self, tmp_path):
        fixture = tmp_path / "confirmation.eml"
        expected_path = tmp_path / "expected.json"
        output = tmp_path / "generated" / "test_external_replay.py"
        fixture.write_text((FIXTURES / "parser_replay_schema_org_stay.eml").read_text())
        expected_path.write_text((FIXTURES / "parser_replay_schema_org_stay.expected.json").read_text())
        command = subprocess.run(
            [sys.executable, "tools/parse_eml.py", str(fixture), "--expected", str(expected_path),
             "--generate-test", "--out", str(output)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert command.returncode == 0, command.stdout + command.stderr
        assert output.exists()
        generated = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", str(output)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert generated.returncode == 0, generated.stdout + generated.stderr

    def test_trial_unsupported_stay_replay_does_not_pass_vacuously(self):
        fixture = FIXTURES / "parser_replay_unsupported_stay.eml"
        expected = json.loads((FIXTURES / "parser_replay_unsupported_stay.expected.json").read_text())
        kind, actual = _replay(fixture)
        problems = _compare(expected, kind, actual)
        assert kind is None
        assert actual == []
        assert any("expected 1 reservation(s), got 0" in issue for issue in problems)

    def test_synthetic_forwarded_booking_replays_original_headers(self):
        fixture = FIXTURES / "parser_replay_forwarded_booking.eml"
        expected = json.loads((FIXTURES / "parser_replay_forwarded_booking.expected.json").read_text())
        kind, actual = _replay(fixture)
        assert not _compare(expected, kind, actual)
