"""Read confirmed TicketWeb event orders from their email template."""

import re
from email.utils import getaddresses

from .engine import candidate_senders, candidate_subjects, parse_flight_date

TICKETWEB_SENDER_PATTERN = r"@ticketweb\.com(?:>|$)"

_SUBJECT_RE = re.compile(r"^confirmed\s*-\s*you're going to\s+(.+?)!\s*$", re.IGNORECASE)
_DATE_RE = re.compile(r"^\s*(.+?)(?:\s+-\s+(.+))?\s*$")
_TIME_RE = re.compile(
    r"^\s*(\d{1,2}):(\d{2})\s*(AM|PM)"
    r"(?:\s*\(\s*Doors\s*@\s*(\d{1,2}):(\d{2})\s*(AM|PM)\s*\))?\s*$",
    re.IGNORECASE,
)


def _clock(hour: str, minute: str, meridiem: str) -> str | None:
    h, m = int(hour), int(minute)
    if not 1 <= h <= 12 or m > 59:
        return None
    h = h % 12 + (12 if meridiem.upper() == "PM" else 0)
    return f"{h:02d}:{m:02d}"


def _clean_line(line: str) -> str:
    return line.strip().strip("\ufeff\u200b").strip("*_").strip()


def extract_ticketweb_bookings(email_msg) -> list[dict]:
    """Return confirmed TicketWeb events in the planner-item shape."""
    sender_addresses = {
        address.casefold()
        for sender in candidate_senders(email_msg)
        for _name, address in getaddresses([sender])
    }
    if not any(re.search(r"@ticketweb\.com$", address) for address in sender_addresses):
        return []

    subjects = candidate_subjects(email_msg)
    title = next(
        (match.group(1).strip() for subject in subjects if (match := _SUBJECT_RE.match(subject.strip()))),
        None,
    )
    if not title:
        return []

    body = getattr(email_msg, "body", "") or ""
    lowered = body.casefold()
    if "thank you for your purchase" not in lowered or "all sales are final" not in lowered:
        return []
    cancellation = re.compile(
        r"\b(?:order|event|ticket)s?\s+(?:(?:was|has been|is)\s+)?cancel(?:led|ed)\b",
        re.IGNORECASE,
    )
    if cancellation.search(body) or any(
        cancellation.search(subject) or re.search(r"\bcancel(?:led|ed)\b", subject, re.IGNORECASE)
        for subject in subjects
    ):
        return []

    lines = [_clean_line(line) for line in body.splitlines()]
    lines = [line for line in lines if line]
    title_index = next((i for i, line in enumerate(lines) if line.casefold() == title.casefold()), None)
    if title_index is None or title_index + 2 >= len(lines):
        return []

    date_match = _DATE_RE.fullmatch(lines[title_index + 1])
    time_match = _TIME_RE.fullmatch(lines[title_index + 2])
    if not date_match or not time_match:
        return []
    start_date, end_date = date_match.groups()
    parsed_start = parse_flight_date(start_date)
    parsed_end = parse_flight_date(end_date) if end_date else parsed_start
    if parsed_start is None or parsed_end != parsed_start:
        return []
    event_date = parsed_start.isoformat()

    hour, minute, meridiem, doors_hour, doors_minute, doors_meridiem = time_match.groups()
    event_time = _clock(hour, minute, meridiem)
    if event_time is None:
        return []
    doors_time = _clock(doors_hour, doors_minute, doors_meridiem) if doors_hour else None
    if doors_hour and doors_time is None:
        return []
    notes = f"Doors: {doors_time}" if doors_time and doors_time != event_time else None

    venue = None
    for line in lines[title_index + 3 :]:
        if line.casefold() == "venue directions":
            break
        if line.casefold() in {"age: all ages", "age: 21+", "age: 18+"}:
            continue
        if re.fullmatch(r"\(?time displayed is local to the venue\)?|age:.*", line, re.IGNORECASE):
            continue
        if re.match(r"^https?://", line, re.IGNORECASE) or line.startswith("<"):
            continue
        if re.fullmatch(r"[\d. $,*]+", line):
            continue
        venue = line
        break
    if not venue:
        return []

    return [{
        "title": title,
        "date": event_date,
        "time": event_time,
        "place_name": venue,
        "lat": None,
        "lon": None,
        "notes": notes,
    }]
