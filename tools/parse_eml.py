#!/usr/bin/env python3
"""
Debug tool: parse a .eml file and print which rule matched + extracted flights.

Usage:
    python tools/parse_eml.py path/to/email.eml
    python tools/parse_eml.py path/to/email.eml --generate-test
    python tools/parse_eml.py path/to/email.eml --generate-test --out backend/tests/test_myairline.py

Options:
    --generate-test     Scaffold a ready-to-run pytest test file from the output.
    --out FILE          Where to write the generated test (default: stdout).
"""

import argparse
import email as stdlib_email
import json
import os
import re
import sys
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path

# Make sure the project root is on sys.path so backend is importable.
ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _load_eml(path: Path):
    """Parse a .eml file into a backend EmailMessage."""
    from backend.parsers.email_connector import EmailMessage, decode_header_value

    raw = path.read_bytes()
    msg = stdlib_email.message_from_bytes(raw)

    body = ""
    html_body = ""
    pdf_attachments = []

    for part in msg.walk():
        ct = part.get_content_type()
        payload = part.get_payload(decode=True)
        charset = part.get_content_charset() or "utf-8"
        decoded = payload.decode(charset, errors="replace") if isinstance(payload, bytes) else ""
        if ct == "text/plain" and not body:
            body = decoded
        elif ct == "text/html" and not html_body:
            html_body = decoded
        elif ct == "application/pdf":
            if isinstance(payload, bytes):
                pdf_attachments.append(payload)

    try:
        message_date = parsedate_to_datetime(msg.get("Date")) if msg.get("Date") else None
        if message_date and message_date.tzinfo is None:
            message_date = message_date.replace(tzinfo=UTC)
    except (TypeError, ValueError, OverflowError):
        message_date = None

    return EmailMessage(
        message_id=msg.get("Message-ID") or f"debug-{path.name}",
        sender=decode_header_value(msg.get("From") or ""),
        subject=decode_header_value(msg.get("Subject") or ""),
        body=body,
        date=message_date,
        html_body=html_body,
        pdf_attachments=pdf_attachments,
        raw_eml=raw,
    )


def _serialize_flight(f: dict) -> dict:
    """Return a JSON-serializable copy of a flight dict."""
    out = {}
    for k, v in f.items():
        if isinstance(v, datetime):
            out[k] = v.isoformat()
        else:
            out[k] = v
    return out


def _replay(eml_path: Path) -> tuple[str | None, list[dict]]:
    """Run the deterministic built-in readers without network or AI fallbacks."""
    from backend.parsers.booking_com import extract_booking_com_stays
    from backend.parsers.builtin_rules import get_builtin_rules
    from backend.parsers.engine import extract_flights_from_email, match_rule_to_email, merge_flights
    from backend.parsers.gds_eticket import extract_gds_eticket
    from backend.parsers.marriott import extract_marriott_stays
    from backend.parsers.schema_org import extract_flight_reservations, extract_lodging_reservations
    from backend.parsers.trip_com import extract_trip_com_stays

    email_msg = _load_eml(eml_path)
    rules = sorted(get_builtin_rules(), key=lambda r: r.priority, reverse=True)
    rule = match_rule_to_email(email_msg, rules)
    flights = extract_flights_from_email(email_msg, rule) if rule else []
    flights = merge_flights(flights, extract_gds_eticket(email_msg, rule))
    if not flights:
        flights = extract_flight_reservations(email_msg)
    reservations = [{**flight, "_replay_type": "flight"} for flight in flights]
    stays = (
        extract_lodging_reservations(email_msg)
        or extract_booking_com_stays(email_msg)
        or extract_trip_com_stays(email_msg)
        or extract_marriott_stays(email_msg)
    )
    reservations.extend({**stay, "_replay_type": "stay"} for stay in stays)
    return ("reservations" if reservations else None), reservations


def _actual_value(reservation: dict, key: str):
    key_map = {
        "check_in": "check_in_datetime",
        "check_out": "check_out_datetime",
        "departure_airport": "departure_airport",
        "arrival_airport": "arrival_airport",
        "departure_time": "departure_datetime",
        "arrival_time": "arrival_datetime",
    }
    value = reservation.get(key_map.get(key, key))
    return value.isoformat() if isinstance(value, datetime) else value


def _compare_time(expected: str, actual, *, reservation: dict, key: str) -> bool:
    """Compare ISO times by their stated semantics, including schema.org UTC.

    Naive flight expectations describe local airport wall time. schema.org
    timestamps carry true UTC and are converted back through the airport's
    timezone before comparison. Explicitly zoned expectations compare instants.
    Stay times remain local wall-clock values.
    """
    if isinstance(actual, datetime):
        got = actual
    elif isinstance(actual, str):
        try:
            got = datetime.fromisoformat(actual.replace("Z", "+00:00"))
        except ValueError:
            return actual.startswith(expected)
    else:
        return False
    try:
        wanted = datetime.fromisoformat(expected.replace("Z", "+00:00"))
    except ValueError:
        return False

    if len(expected) == 10:
        return wanted.date() == got.date()

    flight_key = "departure_airport" if key == "departure_time" else "arrival_airport"
    airport_code = reservation.get(flight_key)
    is_flight_utc = reservation.get("_replay_type") == "flight" and reservation.get(
        "_times_already_utc"
    )
    if wanted.tzinfo is not None and got.tzinfo is not None:
        return wanted.astimezone(UTC) == got.astimezone(UTC)

    # An unzoned expected flight time is local at its airport. Convert it to
    # UTC only for the schema.org reader, whose source stamps are already UTC.
    if wanted.tzinfo is None and got.tzinfo is not None and is_flight_utc:
        try:
            from backend.airports.timezone import get_airport_timezone_name
            from zoneinfo import ZoneInfo

            zone = get_airport_timezone_name(airport_code) if airport_code else None
            if zone:
                wanted = wanted.replace(tzinfo=ZoneInfo(zone)).astimezone(UTC)
                return wanted == got.astimezone(UTC)
        except Exception:
            return False
        # Without airport coordinates the local/UTC relationship is unknown;
        # refusing to compare prevents a timezone error from looking like a pass.
        return False

    if wanted.tzinfo is None and got.tzinfo is not None:
        got = got.replace(tzinfo=None)
    elif wanted.tzinfo is not None and got.tzinfo is None:
        return False

    # Expected strings can intentionally specify only minute precision.
    if len(expected) <= 16:
        return wanted.replace(second=0, microsecond=0) == got.replace(second=0, microsecond=0)
    return wanted == got


def _normalised_text(value: str, key: str) -> str:
    value = " ".join(value.split())
    if key in {"flight_number", "departure_airport", "arrival_airport", "booking_reference"}:
        return value.replace(" ", "").upper()
    if key == "name":
        return value.casefold()
    return value


def _validate_expected(expected: dict) -> list[str]:
    """Reject empty or underspecified archive expectations before replay."""
    if not isinstance(expected, dict):
        return ["expected file must be a JSON object"]
    problems = []
    if expected.get("schema_version") != 1:
        problems.append("expected file must have schema_version: 1")
    reservations = expected.get("reservations")
    if not isinstance(reservations, list) or not reservations:
        problems.append("expected reservations must be a non-empty array")
        return problems
    required = {
        "flight": ("flight_number", "departure_airport", "arrival_airport", "departure_time", "arrival_time"),
        "stay": ("name", "check_in", "check_out"),
    }
    for i, reservation in enumerate(reservations):
        if not isinstance(reservation, dict):
            problems.append(f"reservation {i}: expected an object")
            continue
        kind = reservation.get("type")
        if kind not in required:
            problems.append(f"reservation {i}: unsupported expected type")
            continue
        for field in required[kind]:
            value = reservation.get(field)
            if not isinstance(value, str) or not value.strip():
                problems.append(f"reservation {i}: {field} must be a non-empty string")
        for field in ("departure_airport", "arrival_airport"):
            code = reservation.get(field)
            if kind == "flight" and isinstance(code, str) and not re.fullmatch(r"[A-Za-z]{3}", code):
                problems.append(f"reservation {i}: {field} must be a three-letter airport code")
    return problems


def _compare(expected: dict, kind: str | None, actual: list[dict]) -> list[str]:
    problems = _validate_expected(expected)
    if problems:
        return problems
    reservations = expected.get("reservations", [])
    if kind is None:
        problems.append("no built-in parser extracted a reservation")
    if len(actual) != len(reservations):
        problems.append(f"expected {len(reservations)} reservation(s), got {len(actual)}")
    for i, wanted in enumerate(reservations[: len(actual)]):
        actual_type = actual[i].get("_replay_type")
        if actual_type != wanted["type"]:
            problems.append(f"reservation {i}: expected type {wanted['type']!r}, got {actual_type!r}")
            continue
        for key, value in wanted.items():
            if key == "type" or value is None:
                continue
            got = _actual_value(actual[i], key)
            if key in {"departure_time", "arrival_time", "check_in", "check_out"}:
                matches = _compare_time(value, got, reservation=actual[i], key=key)
            elif isinstance(value, str) and isinstance(got, str):
                matches = _normalised_text(got, key) == _normalised_text(value, key)
            else:
                matches = got == value
            if not matches:
                problems.append(f"reservation {i} {key}: expected value did not match extracted value")
    return problems


def _generate_expected_test(
    eml_path: Path, expected: dict, output_path: Path | None = None
) -> str:
    # Generated tests resolve the fixture from their own file so outputs can be
    # run wherever they were written. No absolute host paths or extra copies.
    generated_in = output_path.resolve().parent if output_path else (ROOT / "backend/tests")
    fixture_path = Path(os.path.relpath(eml_path.resolve(), generated_in)).as_posix()
    encoded = json.dumps(expected, ensure_ascii=False, indent=2)
    return f'''"""Offline archived email replay regression."""
import json
from pathlib import Path

from tools.parse_eml import _compare, _replay

FIXTURE = Path(__file__).parent / {fixture_path!r}
EXPECTED = json.loads({encoded!r})


def test_archived_email_matches_expected_reservations():
    kind, actual = _replay(FIXTURE)
    problems = _compare(EXPECTED, kind, actual)
    assert not problems, "\\n".join(problems)
'''


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def run(eml_path: Path):
    from backend.parsers.builtin_rules import get_builtin_rules
    from backend.parsers.engine import extract_flights_from_email, match_rule_to_email

    print(f"\n{'=' * 60}")
    print(f"  File   : {eml_path}")
    print(f"{'=' * 60}\n")

    email_msg = _load_eml(eml_path)

    print(f"  From   : {email_msg.sender}")
    print(f"  Subject: {email_msg.subject}")
    print(f"  Has HTML  : {'yes' if email_msg.html_body else 'no'}")
    print(f"  PDFs      : {len(email_msg.pdf_attachments)}")
    print()

    rules = sorted(get_builtin_rules(), key=lambda r: r.priority, reverse=True)
    rule = match_rule_to_email(email_msg, rules)

    if rule is None:
        print("  ❌  No rule matched.\n")
        print("  → Trying the GDS e-ticket parser (airline-independent) …\n")

        from backend.parsers.gds_eticket import extract_gds_eticket

        flights = extract_gds_eticket(email_msg, None)

        if not flights:
            print("  ❌  Not a GDS e-ticket receipt either.\n")
            print("  → Next steps:")
            print("    1. Add a rule to backend/parsers/builtin_rules.py")
            print("    2. Add an extractor in backend/parsers/airlines/")
            print("    3. Register it in backend/parsers/airlines/__init__.py\n")
            return None, []

        print(f"  ✓  GDS e-ticket parser extracted {len(flights)} flight(s) (no rule):\n")
        for i, f in enumerate(flights):
            print(
                f"  [{i}] {f.get('flight_number', '?'):8}  "
                f"{f.get('departure_airport', '?')} → {f.get('arrival_airport', '?')}  "
                f"{str(f.get('departure_datetime', '?'))[:16]}  "
                f"{f.get('airline_name', '?')}"
            )
        print()
        print("  Full output (JSON):")
        print(
            "  "
            + json.dumps([_serialize_flight(f) for f in flights], indent=2).replace("\n", "\n  ")
        )
        print()
        print("  → To get a proper parser, add a rule to backend/parsers/builtin_rules.py")
        print("    and an extractor in backend/parsers/airlines/\n")
        return None, flights

    print(f"  ✅  Rule matched: {rule.airline_name!r} (extractor: {rule.custom_extractor!r})\n")

    flights = extract_flights_from_email(email_msg, rule)

    if not flights:
        print("  ⚠️  Rule matched but 0 flights extracted.\n")
        print("  → The extractor ran but returned nothing.")
        print("    Check backend/parsers/airlines/<extractor>.py\n")
        return rule, []

    print(f"  ✅  {len(flights)} flight(s) extracted:\n")
    for i, f in enumerate(flights):
        print(
            f"  [{i}] {f.get('flight_number', '?'):8}  "
            f"{f.get('departure_airport', '?')} → {f.get('arrival_airport', '?')}  "
            f"{str(f.get('departure_datetime', '?'))[:16]}  "
            f"{f.get('airline_name', '?')}"
        )

    print()
    print("  Full output (JSON):")
    print(
        "  " + json.dumps([_serialize_flight(f) for f in flights], indent=2).replace("\n", "\n  ")
    )
    print()

    return rule, flights


def generate_test(eml_path: Path, rule, flights: list) -> str:
    """Scaffold a pytest test file for this .eml fixture."""
    fixture_name = eml_path.name
    airline_slug = rule.airline_name.lower().replace(".", "").replace(" ", "_").replace("-", "_")
    class_prefix = rule.airline_name.replace(".", "").replace(" ", "").replace("-", "")

    legs = []
    for i, f in enumerate(flights):
        dep = f.get("departure_datetime")
        arr = f.get("arrival_datetime")
        dep_str = (
            f"dt({dep.year}, {dep.month}, {dep.day}, {dep.hour}, {dep.minute})"
            if isinstance(dep, datetime)
            else "None"
        )
        arr_str = (
            f"dt({arr.year}, {arr.month}, {arr.day}, {arr.hour}, {arr.minute})"
            if isinstance(arr, datetime)
            else "None"
        )

        leg_label = f"{f.get('departure_airport', '?')} → {f.get('arrival_airport', '?')}  {f.get('flight_number', '?')}"
        legs.append((i, f, dep_str, arr_str, leg_label))

    lines = [
        '"""',
        f"Test: {rule.airline_name} parser.",
        "",
        f"Fixture: tests/fixtures/{fixture_name}",
        "  "
        + "  |  ".join(
            f"{f.get('departure_airport', '?')}→{f.get('arrival_airport', '?')} {f.get('flight_number', '?')}"
            for _, f, _, _, _ in legs
        ),
        "",
        "# TODO: describe the fixture briefly (forwarded? direct? PDF?)",
        '"""',
        "from datetime import UTC, datetime",
        "",
        "import pytest",
        "from conftest import load_eml_as_email_message",
        "",
        "",
        "def dt(year, month, day, hour, minute) -> datetime:",
        '    """UTC-aware datetime helper."""',
        "    return datetime(year, month, day, hour, minute, tzinfo=UTC)",
        "",
        "",
        '@pytest.fixture(scope="module")',
        f"def {airline_slug}_email():",
        f'    return load_eml_as_email_message("{fixture_name}")',
        "",
        "",
        '@pytest.fixture(scope="module")',
        f"def {airline_slug}_rule({airline_slug}_email):",
        "    from backend.parsers.builtin_rules import get_builtin_rules",
        "    from backend.parsers.engine import match_rule_to_email",
        "",
        "    rules = sorted(get_builtin_rules(), key=lambda r: r.priority, reverse=True)",
        f"    return match_rule_to_email({airline_slug}_email, rules)",
        "",
        "",
        '@pytest.fixture(scope="module")',
        f"def {airline_slug}_flights({airline_slug}_email, {airline_slug}_rule):",
        "    from backend.parsers.engine import extract_flights_from_email",
        "",
        f'    assert {airline_slug}_rule is not None, "No parsing rule matched the {rule.airline_name} fixture"',
        f"    return extract_flights_from_email({airline_slug}_email, {airline_slug}_rule)",
        "",
        "",
        "# ---------------------------------------------------------------------------",
        "# Rule matching",
        "# ---------------------------------------------------------------------------",
        "",
        f"class Test{class_prefix}RuleMatching:",
        f"    def test_rule_is_found(self, {airline_slug}_rule):",
        f"        assert {airline_slug}_rule is not None",
        "",
        f"    def test_rule_name(self, {airline_slug}_rule):",
        f'        assert {airline_slug}_rule.airline_name == "{rule.airline_name}"',
        "",
        "",
        "# ---------------------------------------------------------------------------",
        "# Flight count",
        "# ---------------------------------------------------------------------------",
        "",
        f"class Test{class_prefix}FlightCount:",
        f"    def test_flight_count(self, {airline_slug}_flights):",
        f"        assert len({airline_slug}_flights) == {len(flights)}",
        "",
    ]

    for i, f, dep_str, arr_str, label in legs:
        ordinal = (
            ["One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight"][i]
            if i < 8
            else str(i + 1)
        )
        lines += [
            "",
            "# ---------------------------------------------------------------------------",
            f"# Leg {i + 1}: {label}",
            "# ---------------------------------------------------------------------------",
            "",
            f"class Test{class_prefix}Leg{ordinal}:",
            f"    def test_flight_number(self, {airline_slug}_flights):",
            f'        assert {airline_slug}_flights[{i}]["flight_number"] == "{f.get("flight_number", "")}"',
            "",
            f"    def test_departure_airport(self, {airline_slug}_flights):",
            f'        assert {airline_slug}_flights[{i}]["departure_airport"] == "{f.get("departure_airport", "")}"',
            "",
            f"    def test_arrival_airport(self, {airline_slug}_flights):",
            f'        assert {airline_slug}_flights[{i}]["arrival_airport"] == "{f.get("arrival_airport", "")}"',
            "",
            f"    def test_airline_code(self, {airline_slug}_flights):",
            f'        assert {airline_slug}_flights[{i}]["airline_code"] == "{f.get("airline_code", "")}"',
            "",
            f"    def test_departure_datetime(self, {airline_slug}_flights):",
            f'        assert {airline_slug}_flights[{i}]["departure_datetime"] == {dep_str}',
            "",
            f"    def test_arrival_datetime(self, {airline_slug}_flights):",
            f'        assert {airline_slug}_flights[{i}]["arrival_datetime"] == {arr_str}',
            "",
        ]

    if flights and flights[0].get("booking_reference"):
        ref = (flights[0]["booking_reference"] or "").strip()
        lines += [
            "",
            "# ---------------------------------------------------------------------------",
            "# Booking reference",
            "# ---------------------------------------------------------------------------",
            "",
            f"class Test{class_prefix}BookingReference:",
            f"    def test_booking_reference(self, {airline_slug}_flights):",
            f"        for f in {airline_slug}_flights:",
            '            assert (f.get("booking_reference") or "").strip() != ""',
            "",
            f"    def test_booking_reference_value(self, {airline_slug}_flights):",
            f"        for f in {airline_slug}_flights:",
            f'            assert (f.get("booking_reference") or "").strip() == "{ref}"',
            "",
        ]

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Parse a .eml file and inspect extracted flights.")
    parser.add_argument("eml", type=Path, help="Path to the .eml file")
    parser.add_argument("--generate-test", action="store_true", help="Scaffold a pytest test file")
    parser.add_argument(
        "--expected", type=Path, help="Archived expected.json with schema_version and reservations"
    )
    parser.add_argument("--out", type=Path, default=None, help="Write generated test to this file")
    args = parser.parse_args()

    if not args.eml.exists():
        print(f"Error: file not found: {args.eml}", file=sys.stderr)
        sys.exit(1)

    if args.expected:
        expected = json.loads(args.expected.read_text())
        expected_problems = _validate_expected(expected)
        if expected_problems:
            parser.error("invalid expected file: " + "; ".join(expected_problems))
        replay_kind, actual = _replay(args.eml)
        problems = _compare(expected, replay_kind, actual)
        print("Offline expected-data replay:")
        if problems:
            for problem in problems:
                print(f"  FAIL  {problem}")
        else:
            print(f"  PASS  {len(actual)} {replay_kind} reservation(s) match expected.json")
        if args.generate_test:
            test_src = _generate_expected_test(args.eml, expected, args.out)
            if args.out:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(test_src)
                print(f"  Test written to {args.out}")
            else:
                print("\n" + test_src)
        if problems:
            sys.exit(1)
        return

    rule, flights = run(args.eml)

    if args.generate_test:
        if rule is None or not flights:
            print("Cannot generate legacy test: no rule matched or no flights extracted. Use --expected to generate a regression before support exists.", file=sys.stderr)
            sys.exit(1)
        test_src = generate_test(args.eml, rule, flights)
        if args.out:
            args.out.write_text(test_src)
            print(f"  ✅  Test written to {args.out}\n")
        else:
            print("\n" + "=" * 60 + "  GENERATED TEST  " + "=" * 60)
            print(test_src)


if __name__ == "__main__":
    main()
