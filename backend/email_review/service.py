"""EmailReviewService: booking emails nothing could read, and what to do with them.

A mail lands here when the sync produced nothing from it (no flight, stay,
rental, update to a stored flight, KDE leg or booking) but it passes
``booking_signal.looks_like_flight_booking``, does not name a flight already
stored, and its sender is not on the user's ignore list. One booking code is
offered once.

From the review page the traveller can:

* **import** it — the legs they confirm are created as flights through the
  normal path (times as local time at each airport) and grouped into a trip;
* ask the **LLM for a draft** of those legs, on demand, when an email parser is configured.
  Nothing is saved from a draft until the traveller confirms it;
* **dismiss** it, or **ignore its sender** (dismisses that sender's pending
  mail and keeps future mail from it off the list).

Importing or dismissing clears the stored email text: it is kept only while
there is a decision to make.
"""

import logging
import re
import uuid
from datetime import datetime

from ..parsers.booking_signal import looks_like_flight_booking
from . import detect
from .repository import EmailReviewRepository

logger = logging.getLogger(__name__)

# An import left 'importing' this long was cut off (a crash, a restart): no
# import of a handful of legs takes minutes.
STALE_IMPORT_MINUTES = 15

# Enough for the excerpt and the LLM (which reads at most ~8k tokens anyway).
_MAX_BODY = 20_000
_MASK = re.compile(r"\[LOCAL_PRIVATE_(\d+)\]")


def _mask_sensitive(source: str) -> tuple[str, dict[str, str]]:
    """Mask personal data; only explicit booking references can be restored."""
    substitutions: dict[str, str] = {}
    counter = 0

    def store(value: str, *, restore: bool = False) -> str:
        nonlocal counter
        token = f"[LOCAL_PRIVATE_{counter}]"
        counter += 1
        if restore:
            substitutions[token] = value
        return token

    text = re.sub(
        r"(?im)(booking\s*(?:reference|code|number)|reservation\s*(?:reference|number|code)|confirmation\s*(?:reference|number|code)|record\s+locator|pnr|c[oó]digo\s+da\s+reserva)\s*[:#-]?\s*([A-Z0-9-]{5,20})",
        lambda match: match.group(1) + ": " + store(match.group(2), restore=True),
        source,
    )
    text = re.sub(r"https?://\S+", "[URL_REMOVED]", text, flags=re.I)
    text = re.sub(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", lambda m: store(m.group(0)), text, flags=re.I)
    text = re.sub(r"(?im)((?:passenger|traveller|traveler|guest|customer|name)\s*(?:name)?\s*[:#-]\s*)([^\r\n<]{2,80})", lambda m: m.group(1) + store(m.group(2)), text)
    text = re.sub(r"(?im)((?:date\s+of\s+birth|birth\s+date|dob|birthday)\s*[:#-]\s*)([^\r\n]{4,40})", lambda m: m.group(1) + store(m.group(2)), text)
    text = re.sub(r"(?im)((?:card|payment|account)\s*(?:number|no\.?|reference|details)\s*[:#-]\s*)([^\r\n]{4,40})", lambda m: m.group(1) + store(m.group(2)), text)
    text = re.sub(r"(?im)((?:ticket|e-ticket)\s*(?:number|no\.?|id)\s*[:#-]\s*)([^\r\n]{4,40})", lambda m: m.group(1) + store(m.group(2)), text)
    text = re.sub(
        r"(?<!\w)(?!\d{4}-\d{2}-\d{2}\b)(?:\+?\d[\d ()-]{7,}\d)(?!\w)",
        lambda m: store(m.group(0)),
        text,
    )
    return text[:_MAX_BODY], substitutions


class CandidateNotFoundError(Exception):
    pass


class CandidateClosedError(Exception):
    """The email was already imported or dismissed, or another import of it is
    running."""


def _domain(sender: str | None) -> str:
    m = re.search(r"@([\w.-]+)", sender or "")
    return m.group(1).lower() if m else ""


def _parse_local_datetime(value: str | None, field: str) -> datetime:
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?", value
    ):
        raise ValueError(f"{field} must be a local date and time")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{field} must be a valid local date and time") from None
    if parsed.tzinfo is not None:
        raise ValueError(f"{field} must be local time without a timezone")
    return parsed


def _stay_local_datetime(value: str | None, field: str) -> str:
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            datetime.fromisoformat(value)
        except ValueError:
            raise ValueError(f"{field} must be a valid local date") from None
        return value + "T00:00"
    _parse_local_datetime(value, field)
    if value is None:
        raise ValueError(f"{field} is required")
    return value


def _email_text(email_msg) -> str:
    body = getattr(email_msg, "body", "") or ""
    html = getattr(email_msg, "html_body", "") or ""
    if not body.strip() and html:
        from ..parsers.email_connector import html_to_text

        body = html_to_text(html)
    chunks = [body]
    get_pdf_text = getattr(email_msg, "get_pdf_text", None)
    if callable(get_pdf_text):
        try:
            pdf_text = get_pdf_text()
        except Exception:
            pdf_text = ""
        if pdf_text:
            chunks.append("PDF attachment text:\n" + pdf_text)
    for calendar in getattr(email_msg, "ics_texts", None) or []:
        # The connector's calendar summary may include a free-form DESCRIPTION.
        # Keep only useful, structured event fields and drop that description.
        allowed = [line for line in str(calendar).splitlines() if line.startswith(("Flight:", "Departure (UTC):", "Arrival (UTC):"))]
        if allowed:
            chunks.append("Calendar itinerary:\n" + "\n".join(allowed))
    return "\n\n".join(chunks)


class EmailReviewService:
    def __init__(self, repository: EmailReviewRepository | None = None) -> None:
        self._repository = repository or EmailReviewRepository()

    # --- During sync ---------------------------------------------------------

    def consider(self, email_msg, user_id: int) -> bool:
        """Put the email on the review list if it qualifies. Returns whether it
        was added."""
        message_id = getattr(email_msg, "message_id", None)
        subject = getattr(email_msg, "subject", "") or ""
        body = getattr(email_msg, "body", "") or ""
        self._repository.expire_pending()
        if not message_id or not looks_like_flight_booking(subject, body):
            return False
        if self._repository.exists(user_id, message_id):
            return False
        sender = getattr(email_msg, "sender", "") or ""
        if self._repository.is_ignored(user_id, _domain(sender)):
            return False
        found = detect.hints(subject, body)
        # A flight number and a real airport code, or there is nothing to
        # import: a reminder about a tax-office visit has a reference that
        # looks like a flight number and no airport anywhere.
        if not found["flight_numbers"] or not found["airports"]:
            return False
        known = {
            detect.normalise_flight_number(fn)
            for fn in self._repository.known_flight_numbers(user_id)
        }
        every = detect.all_flight_numbers(detect.clean(f"{subject}\n{body}"))
        if any(detect.normalise_flight_number(fn) in known for fn in every):
            # About a flight already stored: a reminder, an upgrade offer, a
            # receipt for a bag — not a missing booking.
            return False
        reference = found.get("booking_reference")
        if reference and self._repository.pending_with_reference(user_id, reference):
            return False
        if self._repository.pending_restatement(
            user_id, found["flight_numbers"], reference, found["dates"]
        ):
            # The same booking restated (a confirmation and its receipt).
            return False
        date = getattr(email_msg, "date", None)
        self._repository.create(
            user_id,
            {
                "message_id": message_id,
                "sender": sender,
                "subject": subject,
                "email_date": date.isoformat() if date else None,
                "body_text": (subject + "\n" + _email_text(email_msg))[:_MAX_BODY],
                "hints": found,
                "booking_reference": reference,
            },
        )
        logger.info("User %d: offered %r for review", user_id, subject[:60])
        return True

    def consider_manual(self, email_msg, user_id: int) -> bool:
        """Keep an intentionally submitted partial or historical booking for review."""
        from ..integrations.llm.provider import email_ai_mode, email_provider_config

        message_id = getattr(email_msg, "message_id", None)
        self._repository.expire_pending()
        if email_ai_mode() == "disabled" or email_provider_config() is None or not self.consent(user_id):
            return False
        if not message_id or self._repository.exists(user_id, message_id):
            return False
        subject = getattr(email_msg, "subject", "") or ""
        body = _email_text(email_msg)
        if not (subject.strip() or body.strip()):
            return False
        found = detect.hints(subject, body)
        sent = getattr(email_msg, "date", None)
        self._repository.create(
            user_id,
            {
                "message_id": message_id,
                "sender": getattr(email_msg, "sender", "") or "",
                "subject": subject,
                "email_date": sent.isoformat() if sent else None,
                "body_text": (subject + "\n" + body)[:_MAX_BODY],
                "hints": found,
                "booking_reference": found.get("booking_reference"),
                "manual_only": True,
            },
        )
        return True

    def consent(self, user_id: int) -> bool:
        from ..integrations.llm.provider import email_ai_consent

        return email_ai_consent(user_id)

    def extract(
        self, user_id: int, candidate_id: str, *, automatic: bool = False, retry: bool = False
    ) -> dict:
        """Extract structured reservations, storing only validated output."""
        from ..integrations.llm.provider import (
            email_ai_json,
            email_ai_mode,
            mark_email_ai_result_failed,
        )
        from .ai_schema import JSON_SCHEMA, SYSTEM_PROMPT, parse_response

        candidate = self._get(user_id, candidate_id)
        if not self.consent(user_id):
            return {"outcome": "consent_required", "reservations": [], "warnings": []}
        mode = email_ai_mode()
        if mode == "disabled" or (automatic and mode != "review"):
            self._repository.set_ai_result(user_id, candidate_id, "disabled")
            return {"outcome": "disabled", "reservations": [], "warnings": []}
        date = candidate.get("email_date") or ""
        # Bound the entire user payload, including subject/body/attachments and
        # date header, instead of truncating the email then appending metadata.
        source_budget = max(0, _MAX_BODY - len(date) - 32)
        source = (candidate.get("body_text") or "")[:source_budget]
        masked, substitutions = _mask_sensitive(source)
        user_prompt = f"Email date: {date}\nEmail subject and body:\n{masked}"
        result = email_ai_json(
            user_id,
            candidate["message_id"],
            system=SYSTEM_PROMPT,
            user=user_prompt,
            schema=JSON_SCHEMA,
            manual_retry=retry,
        )
        reservations = None
        warnings: list[str] = []
        outcome = result.outcome
        if result.outcome == "extracted" and result.data is not None:
            try:
                parsed = parse_response(result.data, masked)
                reservations = []
                for reservation in parsed["reservations"]:
                    reference = reservation.get("booking_reference")
                    if reference in substitutions:
                        reservation["booking_reference"] = substitutions[reference]
                    reservations.append(reservation)
                warnings = parsed["warnings"]
                outcome = parsed["classification"]
            except Exception:
                logger.info("Email AI response failed schema or grounding checks")
                outcome = "invalid_response"
                mark_email_ai_result_failed(user_id, candidate["message_id"], outcome)
            if outcome == "booking":
                required = {
                    "flight": ("flight_number", "departure_airport", "arrival_airport", "departure_time", "arrival_time"),
                    "stay": ("name", "check_in", "check_out"),
                }
                if not reservations or any(
                    any(not reservation.get(field) for field in required.get(reservation["type"], ()))
                    for reservation in reservations
                ):
                    outcome = "incomplete"
                else:
                    outcome = "extracted"
        if result.outcome != "duplicate":
            self._repository.set_ai_result(user_id, candidate_id, outcome, reservations, warnings)
        elif candidate.get("ai_outcome"):
            outcome = candidate["ai_outcome"]
            reservations = candidate.get("ai_reservations") or []
            warnings = candidate.get("ai_warnings") or []
        return {
            "outcome": outcome,
            "reservations": reservations or [],
            "warnings": warnings,
            "retryable": result.retryable,
        }

    def submit_manual(self, email_msg, user_id: int) -> str:
        """Save a deliberately submitted message and return its review id."""
        from ..integrations.llm.provider import email_ai_mode, email_provider_config

        if email_ai_mode() == "disabled" or email_provider_config() is None or not self.consent(user_id):
            raise ValueError("Configure the email AI provider and enable consent before manual review")
        if not self.consider_manual(email_msg, user_id):
            message_id = getattr(email_msg, "message_id", None)
            candidate = self._repository.get_by_message_id(user_id, message_id) if message_id else None
            if candidate:
                return candidate["id"]
            raise ValueError("Email has no text to review")
        message_id = email_msg.message_id
        candidate = self._repository.get_by_message_id(user_id, message_id)
        if candidate is None:
            raise CandidateNotFoundError(message_id)
        return candidate["id"]

    def process_after_native_readers(
        self, email_msg, user_id: int, *, automatic: bool, deliberate: bool = False
    ) -> dict | None:
        """Offer an eligible unread email, optionally running automatic review AI."""
        message_id = getattr(email_msg, "message_id", None)
        if deliberate:
            self.consider_manual(email_msg, user_id)
        else:
            self.consider(email_msg, user_id)
        candidate = self._repository.get_by_message_id(user_id, message_id) if message_id else None
        if candidate is None:
            return None
        if automatic and candidate.get("ai_outcome") in {
            "extracted", "incomplete", "no_booking", "unsupported_type"
        }:
            return {
                "outcome": candidate["ai_outcome"],
                "reservations": candidate.get("ai_reservations") or [],
                "warnings": candidate.get("ai_warnings") or [],
            }
        if automatic:
            return self.extract(user_id, candidate["id"], automatic=True)
        return {"outcome": candidate.get("ai_outcome"), "candidate_id": candidate["id"]}

    def retry_due_ai(self, limit: int = 50) -> int:
        """Retry only consented, automatic-mode transient failures and prune aged AI rows."""
        from datetime import UTC, timedelta

        from ..integrations.llm.provider import email_ai_mode

        expired = self._repository.expire_pending()
        if email_ai_mode() != "review":
            return 0
        cutoff = (datetime.now(UTC) - timedelta(minutes=11)).isoformat()
        due = self._repository.list_due_ai_retries(cutoff, limit)
        retried = 0
        for item in due:
            try:
                result = self.extract(item["user_id"], item["id"], automatic=True)
                retried += int(result.get("outcome") != "duplicate")
            except CandidateNotFoundError:
                continue
            except Exception:
                logger.exception("Could not retry email AI review candidate")
        if expired:
            logger.info("Expired %d aged AI email review candidate(s)", expired)
        return retried

    # --- The review page -----------------------------------------------------

    def _recover(self, user_id: int) -> None:
        """Undo imports cut off part-way (a crash, a restart): left 'importing'
        for longer than any import takes, their recorded flights are deleted
        and the emails are offered again."""
        from datetime import UTC, timedelta

        cutoff = (datetime.now(UTC) - timedelta(minutes=STALE_IMPORT_MINUTES)).isoformat()
        if n := self._repository.recover_stale_imports(user_id, cutoff):
            logger.warning("User %d: recovered %d interrupted email import(s)", user_id, n)

    def list_pending(self, user_id: int) -> list[dict]:
        self._repository.expire_pending()
        self._recover(user_id)
        return self._repository.list_pending(user_id)

    def count_pending(self, user_id: int) -> int:
        self._repository.expire_pending()
        self._recover(user_id)
        return self._repository.count_pending(user_id)

    def _get(self, user_id: int, candidate_id: str) -> dict:
        candidate = self._repository.get(user_id, candidate_id)
        if candidate is None:
            raise CandidateNotFoundError(candidate_id)
        return candidate

    def dismiss(self, user_id: int, candidate_id: str) -> None:
        self._get(user_id, candidate_id)
        self._repository.close(user_id, candidate_id, "dismissed")

    def ignore_sender(self, user_id: int, candidate_id: str) -> int:
        candidate = self._get(user_id, candidate_id)
        domain = _domain(candidate.get("sender"))
        if not domain:
            self._repository.close(user_id, candidate_id, "dismissed")
            return 1
        return self._repository.ignore_domain(user_id, domain)

    def list_ignored_senders(self, user_id: int) -> list[dict]:
        return self._repository.list_ignored(user_id)

    def stop_ignoring(self, user_id: int, domain: str) -> None:
        """Undo "Ignore this sender". Raises CandidateNotFoundError when the
        domain was not ignored."""
        if not self._repository.unignore_domain(user_id, domain.strip().lower()):
            raise CandidateNotFoundError(domain)

    def draft(self, user_id: int, candidate_id: str) -> list[dict]:
        """The LLM's reading of the email's legs, for the traveller to confirm.

        Every leg the model read is returned; a field the email does not
        support (flight number not printed, airport not named, time not
        printed) is left empty with the guess under ``doubts``. Times are wall
        clock at each airport ("2026-03-10T07:05"), the form's format. Raises
        LookupError when no LLM is configured.
        """
        from datetime import datetime

        from ..integrations.llm.parser import llm_available, llm_draft_flights
        from ..parsers.email_connector import EmailMessage

        candidate = self._get(user_id, candidate_id)
        if not llm_available():
            raise LookupError("No LLM is configured")
        sent = candidate.get("email_date")
        email_msg = EmailMessage(
            message_id=candidate["message_id"],
            sender=candidate.get("sender") or "",
            subject=candidate.get("subject") or "",
            body=candidate.get("body_text") or "",
            # The model resolves a year-less date ("16 NOV") against this.
            date=datetime.fromisoformat(sent) if sent else None,
        )
        # Fields the email does not support come back empty, with the model's
        # guess under "doubts" for the page to show beside the field.
        return llm_draft_flights(email_msg)

    def import_legs(self, user_id: int, candidate_id: str, legs: list[dict]) -> dict:
        """Create the confirmed legs as flights, group them, close the candidate.

        Returns the new flight ids and the trips they landed in.
        """
        from ..database import db_conn
        from ..flights.service import flight_service
        from ..sync.grouping import auto_group_flights
        from ..utils.dates import validate_flight_number

        candidate = self._get(user_id, candidate_id)
        if not legs:
            raise ValueError("Add at least one flight")
        # Every leg is checked before any is created, so a typo in the second
        # leg cannot leave the first one saved on its own.
        for i, leg in enumerate(legs, 1):
            number = (leg.get("flight_number") or "").replace(" ", "").upper()
            if not validate_flight_number(number):
                raise ValueError(f"Flight {i}: '{leg.get('flight_number')}' is not a flight number")
            for field in ("departure_airport", "arrival_airport"):
                if not re.fullmatch(r"[A-Za-z]{3}", leg.get(field) or ""):
                    raise ValueError(f"Flight {i}: an airport needs its three-letter code")
            for field in ("departure_datetime", "arrival_datetime"):
                value = leg.get(field) or ""
                # A real date and time, not just the shape: "2026-13-10T07:05"
                # would otherwise be stored as text with no zone or duration.
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?", value):
                    raise ValueError(f"Flight {i}: both times are needed")
                try:
                    datetime.fromisoformat(value)
                except ValueError:
                    raise ValueError(f"Flight {i}: both times are needed") from None
        # Claimed before any flight is created, so a retry after a lost
        # response, a second tab or a double click cannot import it twice.
        if not self._repository.claim_for_import(user_id, candidate_id):
            raise CandidateClosedError(candidate_id)
        flight_ids: list[str] = []
        try:
            for leg in legs:
                number = leg["flight_number"].replace(" ", "").upper()
                # The id is chosen and recorded on the candidate *before* the
                # flight is written: whenever the process stops, recovery knows
                # every flight this import may have created (deleting one that
                # never got written is a no-op).
                flight_id = str(uuid.uuid4())
                self._repository.record_imported_flight(user_id, candidate_id, flight_id)
                flight_service.create_flight(
                    user_id,
                    {
                        "flight_number": number,
                        "airline_name": leg.get("airline_name") or number[:2],
                        "airline_code": number[:2],
                        "departure_airport": leg["departure_airport"].upper(),
                        "departure_datetime": leg["departure_datetime"],
                        "arrival_airport": leg["arrival_airport"].upper(),
                        "arrival_datetime": leg["arrival_datetime"],
                        "booking_reference": leg.get("booking_reference") or "",
                        "passenger_name": "",
                        "seat": "",
                        "cabin_class": "",
                        "departure_terminal": "",
                        "departure_gate": "",
                        "arrival_terminal": "",
                        "arrival_gate": "",
                        "notes": "",
                        "trip_id": None,
                    },
                    flight_id=flight_id,
                )
                flight_ids.append(flight_id)
            auto_group_flights(user_id=user_id)
        except Exception:
            if len(flight_ids) == len(legs):
                # Every leg was saved and only grouping failed: close it, or a
                # retry would create them a second time. Grouping runs again on
                # the next sync.
                self._repository.close(user_id, candidate_id, "imported")
            else:
                # A leg failed part-way: undo this attempt's flights (nothing
                # refers to them yet — grouping has not run) and hand the email
                # back, so a retry imports every leg once rather than half.
                self._repository.delete_flights(user_id, flight_ids)
                self._repository.release(user_id, candidate_id)
            raise
        self._repository.close(user_id, candidate_id, "imported")
        # If this unsupported confirmation was captured in the opt-in parser
        # archive, attach the user's reviewed output. The archive stores only
        # the sanitized MIME copy; the email review row itself has no raw mail.
        try:
            from ..parser_samples import attach_expected

            attach_expected(
                user_id,
                candidate["message_id"],
                [
                    {
                        "type": "flight",
                        "flight_number": leg.get("flight_number"),
                        "departure_airport": leg.get("departure_airport"),
                        "arrival_airport": leg.get("arrival_airport"),
                        "departure_time": leg.get("departure_datetime"),
                        "arrival_time": leg.get("arrival_datetime"),
                        "booking_reference": leg.get("booking_reference"),
                    }
                    for leg in legs
                ],
            )
        except Exception:  # noqa: BLE001 - archive never changes import outcome
            pass
        with db_conn() as conn:
            placeholders = ",".join("?" * len(flight_ids))
            rows = conn.execute(
                f"SELECT DISTINCT trip_id FROM flights WHERE id IN ({placeholders})",
                flight_ids,
            ).fetchall()
        return {
            "flight_ids": flight_ids,
            "trip_ids": [r["trip_id"] for r in rows if r["trip_id"]],
        }

    def import_reservations(
        self,
        user_id: int,
        candidate_id: str,
        reservations: list[dict],
        *,
        trip_id: str | None = None,
        attach_parser_sample: bool = False,
    ) -> dict:
        """Validate then atomically claim and import user-confirmed mixed bookings."""
        from ..database import db_conn
        from ..flights.service import flight_service
        from ..stays.domain import MAX_NIGHTS
        from ..stays.service import stay_service
        from ..sync.grouping import auto_group_flights
        from ..utils.dates import validate_flight_number

        candidate = self._get(user_id, candidate_id)
        if candidate.get("status") != "pending":
            raise CandidateClosedError(candidate_id)
        if not reservations:
            raise ValueError("Select at least one reservation")
        airport_codes: set[str] = set()
        for i, reservation in enumerate(reservations, 1):
            if reservation.get("type") == "flight":
                number = (reservation.get("flight_number") or "").replace(" ", "").upper()
                if not validate_flight_number(number):
                    raise ValueError(f"Reservation {i}: flight number is invalid")
                codes = [
                    (reservation.get(field) or "").strip().upper()
                    for field in ("departure_airport", "arrival_airport")
                ]
                if any(not re.fullmatch(r"[A-Z]{3}", code) for code in codes):
                    raise ValueError(f"Reservation {i}: both airport codes are required")
                if codes[0] == codes[1]:
                    raise ValueError(f"Reservation {i}: departure and arrival airports must differ")
                airport_codes.update(codes)
                for field in ("departure_time", "arrival_time"):
                    _parse_local_datetime(reservation.get(field), f"Reservation {i}: {field}")
            elif reservation.get("type") == "stay":
                if not trip_id:
                    raise ValueError("Choose a trip for this stay before importing")
                stay_trip_id = trip_id
                stay_service.list_stays(trip_id, user_id)  # checks access before any writes
                if not (reservation.get("name") or "").strip():
                    raise ValueError(f"Reservation {i}: stay name is required")
                check_in_str = _stay_local_datetime(reservation.get("check_in"), f"Reservation {i}: check-in")
                check_out_str = _stay_local_datetime(reservation.get("check_out"), f"Reservation {i}: check-out")
                check_in = datetime.fromisoformat(check_in_str)
                check_out = datetime.fromisoformat(check_out_str)
                if check_out <= check_in:
                    raise ValueError(f"Reservation {i}: check-out must follow check-in")
                if (check_out.date() - check_in.date()).days > MAX_NIGHTS:
                    raise ValueError(f"Reservation {i}: a stay cannot be longer than {MAX_NIGHTS} nights")
                country_code = reservation.get("country_code")
                if country_code and not re.fullmatch(r"[A-Za-z]{2}", country_code):
                    raise ValueError(f"Reservation {i}: country code must have two letters")
            else:
                raise ValueError(f"Reservation {i}: unsupported reservation type")
        if airport_codes:
            with db_conn() as conn:
                existing = {
                    row[0]
                    for row in conn.execute(
                        f"SELECT iata_code FROM airports WHERE iata_code IN ({','.join('?' for _ in airport_codes)})",
                        sorted(airport_codes),
                    )
                }
            if existing != airport_codes:
                raise ValueError("One or more airport codes are not in the airport database")
        if trip_id:
            stay_reservations = [r for r in reservations if r["type"] == "stay"]
            if stay_reservations:
                selected_stays: set[tuple[str, str, str, str]] = set()
                with db_conn() as conn:
                    existing_stays = conn.execute(
                        "SELECT name,check_in_date,check_out_date,booking_reference FROM trip_stays WHERE trip_id=?",
                        (trip_id,),
                    ).fetchall()
                for reservation in stay_reservations:
                    name = " ".join(reservation["name"].split()).casefold()
                    check_in = _stay_local_datetime(reservation["check_in"], "check-in")[:10]
                    check_out = _stay_local_datetime(reservation["check_out"], "check-out")[:10]
                    reference = (reservation.get("booking_reference") or "").upper()
                    signature = (name, check_in, check_out, reference)
                    if signature in selected_stays:
                        raise ValueError("The selected reservations contain a duplicate stay")
                    selected_stays.add(signature)
                    if any(
                        " ".join(row["name"].split()).casefold() == name
                        and row["check_in_date"] == check_in
                        and row["check_out_date"] == check_out
                        and (not reference or (row["booking_reference"] or "").upper() == reference)
                        for row in existing_stays
                    ):
                        raise ValueError("A selected stay is already on that trip")

        from ..airports.timezone import apply_airport_timezones
        from ..parsers.validation import validate_flights

        flights_to_validate = []
        flight_signatures: set[tuple[str, str, str, str]] = set()
        for reservation in reservations:
            if reservation["type"] != "flight":
                continue
            validated_flight = apply_airport_timezones({
                        "flight_number": reservation["flight_number"],
                        "departure_airport": reservation["departure_airport"].upper(),
                        "arrival_airport": reservation["arrival_airport"].upper(),
                        "departure_datetime": datetime.fromisoformat(reservation["departure_time"]),
                        "arrival_datetime": datetime.fromisoformat(reservation["arrival_time"]),
                        "booking_reference": reservation.get("booking_reference") or "",
                    })
            signature = (
                reservation["flight_number"].replace(" ", "").upper(),
                reservation["departure_airport"].upper(),
                reservation["arrival_airport"].upper(),
                validated_flight["departure_datetime"].replace(second=0, microsecond=0).isoformat(),
            )
            if signature in flight_signatures:
                raise ValueError("The selected reservations contain a duplicate flight")
            flight_signatures.add(signature)
            flights_to_validate.append(validated_flight)
        if len(validate_flights(flights_to_validate, source="confirmed email review")) != len(
            flights_to_validate
        ):
            raise ValueError("One or more flights fail time or plausibility validation")
        if flight_signatures:
            with db_conn() as conn:
                rows = conn.execute(
                    "SELECT flight_number,departure_airport,arrival_airport,departure_datetime FROM flights WHERE user_id=?",
                    (user_id,),
                ).fetchall()
            for row in rows:
                stamp = datetime.fromisoformat(row["departure_datetime"])
                signature = (
                    row["flight_number"].replace(" ", "").upper(),
                    row["departure_airport"].upper(),
                    row["arrival_airport"].upper(),
                    stamp.replace(second=0, microsecond=0).isoformat(),
                )
                if signature in flight_signatures:
                    raise ValueError("A selected flight is already in your trips")

        if not self._repository.claim_for_import(user_id, candidate_id):
            raise CandidateClosedError(candidate_id)
        flight_ids: list[str] = []
        stay_ids: list[str] = []
        attempted_stay_ids: list[str] = []
        try:
            for reservation in reservations:
                if reservation["type"] == "flight":
                    flight_id = str(uuid.uuid4())
                    self._repository.record_imported_flight(user_id, candidate_id, flight_id)
                    number = reservation["flight_number"].replace(" ", "").upper()
                    flight_service.create_flight(
                        user_id,
                        {
                            "flight_number": number,
                            "airline_name": reservation.get("airline") or number[:2],
                            "airline_code": number[:2],
                            "departure_airport": reservation["departure_airport"].upper(),
                            "departure_datetime": reservation["departure_time"],
                            "arrival_airport": reservation["arrival_airport"].upper(),
                            "arrival_datetime": reservation["arrival_time"],
                            "booking_reference": reservation.get("booking_reference") or "",
                            "passenger_name": "",
                            "seat": reservation.get("seat") or "",
                            "cabin_class": reservation.get("cabin") or "",
                            "departure_terminal": "",
                            "departure_gate": "",
                            "arrival_terminal": "",
                            "arrival_gate": "",
                            "notes": "",
                            "trip_id": None,
                        },
                        flight_id=flight_id,
                    )
                    flight_ids.append(flight_id)
                else:
                    stay_id = str(uuid.uuid4())
                    attempted_stay_ids.append(stay_id)
                    self._repository.record_imported_stay(user_id, candidate_id, stay_id)
                    stay_service.create_stay(
                        stay_trip_id,
                        user_id,
                        {
                            "kind": "hotel",
                            "place": {
                                "name": reservation["name"],
                                "address": reservation.get("address"),
                                "country_code": reservation.get("country_code"),
                                "lat": None,
                                "lon": None,
                            },
                            "check_in_datetime": _stay_local_datetime(reservation["check_in"], "check-in"),
                            "check_out_datetime": _stay_local_datetime(reservation["check_out"], "check-out"),
                            "booking_reference": reservation.get("booking_reference") or "",
                        },
                        stay_id=stay_id,
                    )
                    stay_ids.append(stay_id)
        except Exception:
            self._repository.delete_flights(user_id, flight_ids)
            self._repository.delete_stays(user_id, attempted_stay_ids)
            self._repository.release(user_id, candidate_id)
            raise

        if flight_ids:
            try:
                auto_group_flights(user_id=user_id)
            except Exception:
                self._repository.close(user_id, candidate_id, "imported")
                raise

        self._repository.close(user_id, candidate_id, "imported")
        with db_conn() as conn:
            rows = conn.execute(
                f"SELECT DISTINCT trip_id FROM flights WHERE id IN ({','.join('?' for _ in flight_ids) or 'NULL'})",
                flight_ids,
            ).fetchall()
        trip_ids = {row[0] for row in rows if row[0]}
        if trip_id and stay_ids:
            trip_ids.add(trip_id)
        if attach_parser_sample:
            try:
                from importlib import import_module

                attach_expected = getattr(import_module("backend.parser_samples.service"), "attach_expected")
                attach_expected(user_id, candidate["message_id"], reservations)
            except ImportError:
                logger.info("Parser sample opt-in was requested but parser samples are unavailable")
            except Exception:
                logger.exception("Could not attach the confirmed booking as a parser sample")
        return {"flight_ids": flight_ids, "stay_ids": stay_ids, "trip_ids": sorted(trip_ids)}

    def close_if_imported(self, email_msg, user_id: int) -> None:
        """The sync read this email after all (a later sync, the LLM): if it was
        on the review list, take it off."""
        message_id = getattr(email_msg, "message_id", None)
        if message_id:
            self._repository.close_pending_message(user_id, message_id)


email_review_service = EmailReviewService()


def consider_for_review(email_msg, user_id: int) -> bool:
    """The pipeline's entry point (see ``sync/pipeline._process_emails``)."""
    return email_review_service.consider(email_msg, user_id)


def is_pending_review(email_msg, user_id: int) -> bool:
    """Whether the email waits on the review list (offered by this sync or an
    earlier one)."""
    message_id = getattr(email_msg, "message_id", None)
    return bool(message_id) and email_review_service._repository.is_pending(user_id, message_id)


def close_review_if_imported(email_msg, user_id: int) -> None:
    """The pipeline's call for an email that produced something."""
    email_review_service.close_if_imported(email_msg, user_id)
