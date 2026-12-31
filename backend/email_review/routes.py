"""Email review routes: booking emails nothing could read.

GET  /api/email-review                    — the caller's pending emails (+ ai_available)
GET  /api/email-review/count              — how many are pending (the trips-list line)
POST /api/email-review/{id}/draft         — the LLM's reading of the legs (nothing saved)
POST /api/email-review/{id}/import        — create the confirmed legs as flights
POST /api/email-review/{id}/dismiss       — not a booking
POST /api/email-review/{id}/ignore-sender — dismiss and hide that sender's mail from now on
GET  /api/email-review/ignored-senders    — the senders the caller ignores (Settings)
DELETE /api/email-review/ignored-senders/{domain} — stop ignoring one
"""

import email as stdlib_email
import email.utils
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from ..auth import get_current_user
from ..integrations.llm.parser import LlmUnreachableError
from .dto import (
    CandidateListDTO,
    CountDTO,
    DraftDTO,
    IgnoredSenderDTO,
    IgnoreResultDTO,
    ImportRequestDTO,
    StructuredImportRequestDTO,
    StructuredImportResultDTO,
    StructuredReviewDTO,
)
from .service import CandidateClosedError, CandidateNotFoundError, email_review_service

router = APIRouter(prefix="/api/email-review", tags=["email-review"])


class ManualEmailBody(BaseModel):
    eml: str = Field(min_length=1, max_length=2_000_000)


def _not_found():
    return HTTPException(status_code=404, detail="Email not found")


@router.get("", response_model=CandidateListDTO)
def list_pending(response: Response, user: dict = Depends(get_current_user)):
    import importlib

    from ..integrations.llm.parser import llm_available
    from ..integrations.llm.provider import email_ai_consent, email_ai_mode, email_provider_config

    response.headers["Cache-Control"] = "private, no-store"
    consent = email_ai_consent(user["id"])
    configured = email_provider_config() is not None
    mode = email_ai_mode()
    samples_available = False
    try:
        samples = importlib.import_module("backend.parser_samples.service")
        samples_available = bool(
            samples.settings.PARSER_SAMPLES_ENABLED and samples.preference(user["id"])
        )
    except (ImportError, ModuleNotFoundError):
        samples_available = False
    return {
        "items": email_review_service.list_pending(user["id"]),
        "ai_available": llm_available(),
        "structured_ai_available": configured and consent and mode != "disabled",
        "parser_samples_available": samples_available,
        "ai_consent": consent,
        "ai_mode": mode,
    }


@router.post("/manual", status_code=201)
def submit_manual(body: ManualEmailBody, response: Response, user: dict = Depends(get_current_user)):
    """Submit an .eml for AI review only; never invoke native booking importers."""
    from ..parsers.email_connector import EmailMessage, decode_header_value, get_email_body_and_html

    response.headers["Cache-Control"] = "private, no-store"
    try:
        raw = body.eml.encode("utf-8")
        parsed = stdlib_email.message_from_bytes(raw)
        text, html_body, pdfs, calendars = get_email_body_and_html(parsed)
        date = None
        date_header = parsed.get("Date")
        if date_header:
            try:
                date = email.utils.parsedate_to_datetime(date_header)
            except (TypeError, ValueError):
                pass
        message = EmailMessage(
            message_id=parsed.get("Message-ID") or f"manual-{datetime.now(UTC).timestamp()}",
            sender=decode_header_value(parsed.get("From") or ""),
            subject=decode_header_value(parsed.get("Subject") or ""),
            body=text,
            date=date,
            html_body=html_body,
            pdf_attachments=pdfs,
            raw_eml=raw,
            ics_texts=calendars,
        )
        candidate_id = email_review_service.submit_manual(message, user["id"])
        return {"candidate_id": candidate_id}
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get("/count", response_model=CountDTO)
def count_pending(response: Response, user: dict = Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    return {"count": email_review_service.count_pending(user["id"])}


@router.get("/ignored-senders", response_model=list[IgnoredSenderDTO])
def list_ignored_senders(response: Response, user: dict = Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    return email_review_service.list_ignored_senders(user["id"])


@router.delete("/ignored-senders/{domain:path}", status_code=204)
def stop_ignoring(domain: str, response: Response, user: dict = Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    try:
        email_review_service.stop_ignoring(user["id"], domain)
    except CandidateNotFoundError:
        raise HTTPException(status_code=404, detail="That sender is not ignored")


@router.post("/{candidate_id}/draft", response_model=DraftDTO)
def draft(candidate_id: str, response: Response, user: dict = Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return {"legs": email_review_service.draft(user["id"], candidate_id)}
    except CandidateNotFoundError:
        raise _not_found()
    except LookupError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except LlmUnreachableError:
        raise HTTPException(
            status_code=503,
            detail={
                "error": "ai_unreachable",
                "message": "The AI could not be reached. Check that Ollama is running, "
                "or fill in the form yourself.",
            },
        )


def _extract(candidate_id: str, user: dict, *, retry: bool = False):
    try:
        return email_review_service.extract(user["id"], candidate_id, retry=retry)
    except CandidateNotFoundError:
        raise _not_found()


@router.post("/{candidate_id}/extract", response_model=StructuredReviewDTO)
def extract(candidate_id: str, response: Response, user: dict = Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    return _extract(candidate_id, user)


@router.post("/{candidate_id}/retry", response_model=StructuredReviewDTO)
def retry_extract(candidate_id: str, response: Response, user: dict = Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    return _extract(candidate_id, user, retry=True)


@router.post(
    "/{candidate_id}/reservations/import",
    response_model=StructuredImportResultDTO,
)
def import_reservations(
    candidate_id: str,
    body: StructuredImportRequestDTO,
    user: dict = Depends(get_current_user),
):
    try:
        return email_review_service.import_reservations(
            user["id"],
            candidate_id,
            [reservation.model_dump() for reservation in body.reservations],
            trip_id=body.trip_id,
            attach_parser_sample=body.attach_parser_sample,
        )
    except CandidateNotFoundError:
        raise _not_found()
    except CandidateClosedError:
        raise HTTPException(status_code=409, detail="This email was already handled")
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error))


@router.post("/{candidate_id}/import")
def import_legs(
    candidate_id: str,
    body: ImportRequestDTO | StructuredImportRequestDTO,
    response: Response,
    user: dict = Depends(get_current_user),
):
    response.headers["Cache-Control"] = "private, no-store"
    try:
        if isinstance(body, StructuredImportRequestDTO):
            return email_review_service.import_reservations(
                user["id"],
                candidate_id,
                [reservation.model_dump() for reservation in body.reservations],
                trip_id=body.trip_id,
                attach_parser_sample=body.attach_parser_sample,
            )
        return email_review_service.import_legs(
            user["id"], candidate_id, [leg.model_dump() for leg in body.legs]
        )
    except CandidateNotFoundError:
        raise _not_found()
    except CandidateClosedError:
        raise HTTPException(status_code=409, detail="This email was already handled")
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/{candidate_id}/dismiss", status_code=204)
def dismiss(candidate_id: str, response: Response, user: dict = Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    try:
        email_review_service.dismiss(user["id"], candidate_id)
    except CandidateNotFoundError:
        raise _not_found()


@router.post("/{candidate_id}/ignore-sender", response_model=IgnoreResultDTO)
def ignore_sender(candidate_id: str, response: Response, user: dict = Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    try:
        return {"dismissed": email_review_service.ignore_sender(user["id"], candidate_id)}
    except CandidateNotFoundError:
        raise _not_found()
