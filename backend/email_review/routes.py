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

from fastapi import APIRouter, Depends, HTTPException, Response

from ..auth import get_current_user
from ..integrations.llm.parser import LlmUnreachableError
from .dto import (
    CandidateListDTO,
    CountDTO,
    DraftDTO,
    IgnoredSenderDTO,
    IgnoreResultDTO,
    ImportRequestDTO,
    ImportResultDTO,
    StructuredImportRequestDTO,
    StructuredImportResultDTO,
    StructuredReviewDTO,
)
from .service import CandidateClosedError, CandidateNotFoundError, email_review_service

router = APIRouter(prefix="/api/email-review", tags=["email-review"])


def _not_found():
    return HTTPException(status_code=404, detail="Email not found")


@router.get("", response_model=CandidateListDTO)
def list_pending(response: Response, user: dict = Depends(get_current_user)):
    from ..integrations.llm.parser import llm_available
    from ..integrations.llm.provider import email_ai_consent, email_ai_mode, email_provider_config
    from ..parser_samples.service import _enabled

    response.headers["Cache-Control"] = "private, no-store"
    consent = email_ai_consent(user["id"])
    configured = email_provider_config() is not None
    samples_available = _enabled(user["id"])
    return {
        "items": email_review_service.list_pending(user["id"]),
        "ai_available": llm_available(),
        "structured_ai_available": configured and consent,
        "parser_samples_available": samples_available,
        "ai_consent": consent,
        "ai_mode": email_ai_mode(),
    }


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
                "message": "The configured email AI could not be reached. Check the email "
                "parser provider configuration, or fill in the form yourself.",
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


@router.post("/{candidate_id}/import", response_model=ImportResultDTO)
def import_legs(
    candidate_id: str, body: ImportRequestDTO, response: Response, user: dict = Depends(get_current_user)
):
    response.headers["Cache-Control"] = "private, no-store"
    try:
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
