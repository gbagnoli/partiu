"""Strict schema and source-grounding checks for structured booking review."""

import pytest
from pydantic import ValidationError

from backend.email_review.ai_schema import JSON_SCHEMA, parse_response


def _response(reservations):
    return {
        "classification": "booking",
        "reservations": reservations,
        "warnings": [],
    }


class TestAiSchema:
    def test_wire_schema_uses_supported_any_of_and_forbids_extra_keys(self):
        schema = str(JSON_SCHEMA)
        assert "oneOf" not in schema
        assert "'const':" not in schema
        assert "'additionalProperties': False" in schema
        assert "'anyOf':" in schema

    def test_valid_mixed_reservations_keep_only_source_supported_fields(self):
        source = (
            "Booking reference: PVNQDY\nTP123 Lisbon LIS to New York JFK "
            "2027-05-01 10:00 15:00\nMarriott Lisbon, 22 Example Street, PT "
            "Check-in 2027-05-01 Check-out 2027-05-04"
        )
        data = _response(
            [
                {
                    "type": "flight",
                    "flight_number": "TP123",
                    "departure_airport": "LIS",
                    "arrival_airport": "JFK",
                    "departure_time": "2027-05-01T10:00",
                    "arrival_time": "2027-05-01T15:00",
                    "booking_reference": "PVNQDY",
                    "seat": "12A",
                    "cabin": None,
                    "airline": "TAP Air Portugal",
                },
                {
                    "type": "stay",
                    "name": "Marriott Lisbon",
                    "check_in": "2027-05-01",
                    "check_out": "2027-05-04",
                    "address": "22 Example Street",
                    "country_code": "PT",
                    "booking_reference": "PVNQDY",
                },
            ]
        )

        parsed = parse_response(data, source)

        assert [row["type"] for row in parsed["reservations"]] == ["flight", "stay"]
        assert parsed["reservations"][0]["flight_number"] == "TP123"
        # Unsupported model guesses are cleared before being stored or shown.
        assert parsed["reservations"][0]["seat"] is None
        assert parsed["reservations"][0]["airline"] is None
        assert parsed["reservations"][1]["name"] == "Marriott Lisbon"
        assert parsed["reservations"][1]["check_out"] == "2027-05-04"

    def test_rejects_malformed_and_unexpected_fields(self):
        with pytest.raises(ValidationError):
            parse_response(
                {
                    **_response([]),
                    "operation": "create_trip",
                },
                "",
            )

    def test_unprinted_flight_route_and_times_are_removed(self):
        data = _response(
            [
                {
                    "type": "flight",
                    "flight_number": "TP123",
                    "departure_airport": "LIS",
                    "arrival_airport": "JFK",
                    "departure_time": "2027-05-01T10:00",
                    "arrival_time": "2027-05-01T15:00",
                    "booking_reference": None,
                    "seat": None,
                    "cabin": None,
                    "airline": None,
                }
            ]
        )

        row = parse_response(data, "TP123 LIM to EWR on 2027-05-01 at 12:00")["reservations"][0]

        assert row["departure_airport"] is None
        assert row["arrival_airport"] is None
        assert row["departure_time"] is None
        assert row["arrival_time"] is None
