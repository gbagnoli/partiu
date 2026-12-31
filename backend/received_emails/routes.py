"""Received emails routes: what happened to the mail a person sent in.

GET  /api/received-emails        — the caller's latest mails and their address
GET  /api/received-emails/count  — mails that produced nothing, not yet seen
POST /api/received-emails/seen    — these mails were on screen
POST /api/received-emails/dismiss — remove these mails from the list
"""

from fastapi import APIRouter, Depends, HTTPException, Response

from ..auth import get_current_user
from .dto import CountDTO, MessageIdsDTO, ReceivedEmailListDTO, ReportIncompleteDTO
from .service import received_email_service

router = APIRouter(prefix="/api/received-emails", tags=["received-emails"])


@router.get("", response_model=ReceivedEmailListDTO)
def list_received(response: Response, user: dict = Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    return {
        "items": received_email_service.list_recent(user["id"]),
        "forward_address": received_email_service.forward_address(user),
    }


@router.get("/count", response_model=CountDTO)
def count_problems(response: Response, user: dict = Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    return {"count": received_email_service.count_unseen_problems(user["id"])}


@router.post("/seen", status_code=204)
def mark_seen(body: MessageIdsDTO, response: Response, user: dict = Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    received_email_service.mark_seen(user["id"], body.message_ids)


@router.post("/dismiss", status_code=204)
def dismiss(body: MessageIdsDTO, response: Response, user: dict = Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    if not received_email_service.dismiss(user["id"], body.message_ids):
        raise HTTPException(status_code=404, detail="Email not found")


@router.post("/report-incomplete", status_code=204)
def report_incomplete(body: ReportIncompleteDTO, response: Response, user: dict = Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    if not received_email_service.report_incomplete(
        user["id"], body.message_ids, body.detail
    ):
        raise HTTPException(status_code=404, detail="Email not found")
