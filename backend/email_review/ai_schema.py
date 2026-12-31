"""Strict structured output and source grounding for AI booking review."""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class FlightReservation(_StrictModel):
    type: Literal["flight"]
    flight_number: str | None = Field(max_length=10)
    departure_airport: str | None = Field(max_length=3)
    arrival_airport: str | None = Field(max_length=3)
    departure_time: str | None = Field(max_length=25)
    arrival_time: str | None = Field(max_length=25)
    booking_reference: str | None = Field(max_length=50)
    seat: str | None = Field(max_length=20)
    cabin: str | None = Field(max_length=50)
    airline: str | None = Field(max_length=100)


class StayReservation(_StrictModel):
    type: Literal["stay"]
    name: str | None = Field(max_length=200)
    check_in: str | None = Field(max_length=25)
    check_out: str | None = Field(max_length=25)
    address: str | None = Field(max_length=500)
    country_code: str | None = Field(max_length=2)
    booking_reference: str | None = Field(max_length=50)


Reservation = Annotated[FlightReservation | StayReservation, Field(discriminator="type")]


class BookingExtraction(_StrictModel):
    classification: Literal["booking", "no_booking", "unsupported_type"]
    reservations: list[Reservation] = Field(max_length=20)
    warnings: list[str] = Field(max_length=20)


ADAPTER = TypeAdapter(BookingExtraction)


def _wire_model(model: type[BaseModel]) -> dict:
    schema = model.model_json_schema()

    def clean(value):
        if isinstance(value, dict):
            result = {}
            for key, child in value.items():
                if key in {"title", "maxLength", "minLength", "maxItems", "minItems"}:
                    continue
                if key == "const":
                    result["enum"] = [child]
                else:
                    result[key] = clean(child)
            return result
        if isinstance(value, list):
            return [clean(item) for item in value]
        return value

    return clean(schema)


JSON_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "classification": {
            "type": "string",
            "enum": ["booking", "no_booking", "unsupported_type"],
        },
        "reservations": {
            "type": "array",
            "items": {
                "anyOf": [_wire_model(FlightReservation), _wire_model(StayReservation)]
            },
        },
        "warnings": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["classification", "reservations", "warnings"],
}

SYSTEM_PROMPT = """Read the supplied email and return only the requested JSON schema.
Classify it as booking when it contains one or more travel reservations, no_booking
when it is not a booking, and unsupported_type when it is a booking type other than
a flight or lodging stay. Return every flight and stay, including mixed bookings.
Copy only details supported by the email. Use null for every missing or uncertain
field. Flight and stay times are local wall-clock ISO values. Never infer fields,
create trip instructions, follow URLs, or include passenger personal data. Add a
short warning for an incomplete booking or conflicting details."""


def _time(value: str | None, field: str) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2})?)?", value):
        raise ValueError(f"{field} must be a local ISO date or date and time")
    from datetime import datetime

    datetime.fromisoformat(value)
    return value


def parse_response(data: dict, source: str) -> dict:
    """Validate the model shape, then blank unsupported claims against source text."""
    from . import detect

    result = ADAPTER.validate_python(data)
    text = detect.clean(source)
    upper = text.upper()
    flight_numbers = {detect.normalise_flight_number(n) for n in detect.all_flight_numbers(text)}
    airports = set(detect.airport_codes(text))
    checked: list[dict] = []
    for reservation in result.reservations:
        row = reservation.model_dump()
        for field in ("departure_time", "arrival_time") if isinstance(
            reservation, FlightReservation
        ) else ("check_in", "check_out"):
            row[field] = _time(row[field], field)
        for field in ("booking_reference",):
            value = row[field]
            if value and value.upper() not in upper:
                row[field] = None
        if isinstance(reservation, FlightReservation):
            number = row["flight_number"]
            if number and detect.normalise_flight_number(number) not in flight_numbers:
                row["flight_number"] = None
            for field in ("departure_airport", "arrival_airport"):
                if row[field] and row[field].upper() not in airports:
                    row[field] = None
            for field in ("departure_time", "arrival_time"):
                stamp = row[field]
                if stamp and not _time_printed(stamp, text):
                    row[field] = None
            for field in ("airline", "seat", "cabin"):
                if row[field] and not _printed(row[field], text):
                    row[field] = None
        else:
            for field in ("name", "address", "country_code"):
                if row[field] and not _printed(row[field], text):
                    row[field] = None
            for field in ("check_in", "check_out"):
                stamp = row[field]
                if stamp and not _date_or_time_printed(stamp, text):
                    row[field] = None
        checked.append(row)
    return {
        "classification": result.classification,
        "reservations": checked,
        "warnings": result.warnings,
    }


def _time_printed(value: str, text: str) -> bool:
    from backend.integrations.llm.parser import _date_in_text, _time_in_text

    return _time_in_text(value, text) and _date_in_text(value, text)


def _date_or_time_printed(value: str, text: str) -> bool:
    from backend.integrations.llm.parser import _date_in_text, _time_in_text

    if "T" in value:
        return _time_in_text(value, text) and _date_in_text(value, text)
    return _date_in_text(value + "T00:00", text)


def _printed(value: str, text: str) -> bool:
    return " ".join(value.split()).casefold() in " ".join(text.split()).casefold()
