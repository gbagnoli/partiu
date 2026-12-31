"""
Settings routes — read/write Gmail credentials and app configuration.
Per-user settings stored in users table. Global settings stored in global_settings table.
"""

from fastapi import APIRouter, Depends, HTTPException, Request

from ..auth import get_current_user, refuse_on_demo, require_admin
from ..limiter import limiter
from . import settings_service
from .dto import (
    AirportCountDTO,
    AirportReloadDTO,
    EmailAiPreferenceDTO,
    EmailAiPreferenceUpdateDTO,
    EmailAiTestRequestDTO,
    EmailAiTestResultDTO,
    IntegrationStatusDTO,
    OkMessageDTO,
    SettingsDTO,
    SettingsUpdateDTO,
    TestImapRequestDTO,
)
from .errors import AdminRequiredError, SmtpConflictError, ValidationError
from .integrations import integration_statuses
from .mappers import settings_to_dto

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("", response_model=SettingsDTO)
def get_settings(user: dict = Depends(get_current_user)):
    """Return current settings (password masked). Per-user IMAP + global config for admins."""
    return settings_to_dto(settings_service.get_settings(user))


@router.post("", response_model=OkMessageDTO)
@limiter.limit("20/minute")
def update_settings(
    request: Request, body: SettingsUpdateDTO, user: dict = Depends(get_current_user)
):
    """
    Update settings.
    Per-user settings are stored in the users table.
    Global settings are stored in the global_settings table (admin only).
    """
    if body.oidc_auto_signup:
        # A demo is one shared account: letting the provider mint more is
        # exactly what it must never do, whatever the UI shows.
        refuse_on_demo("Creating accounts at sign-in")
    if body.mail_route_by_recipient:
        refuse_on_demo("Routing mail by recipient")
    try:
        settings_service.update_settings(user, body.model_dump(exclude_none=True))
    except SmtpConflictError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except AdminRequiredError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except ValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return OkMessageDTO(ok=True, message="Settings saved")


@router.post("/test-imap", response_model=OkMessageDTO)
@limiter.limit("5/minute")
def test_imap(request: Request, body: TestImapRequestDTO, user: dict = Depends(get_current_user)):
    """Try connecting and authenticating to the IMAP server with the given (or stored) credentials."""
    try:
        message = settings_service.test_imap(
            user, body.imap_host, body.imap_port, body.gmail_address, body.gmail_app_password
        )
    except ValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return OkMessageDTO(ok=True, message=message)


@router.post("/test-immich", response_model=OkMessageDTO)
@limiter.limit("5/minute")
async def test_immich(request: Request, user: dict = Depends(get_current_user)):
    """Test the configured Immich connection."""
    try:
        message = await settings_service.test_immich(user)
    except ValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return OkMessageDTO(ok=True, message=message)


@router.get("/airports/count", response_model=AirportCountDTO)
def get_airport_count(user: dict = Depends(get_current_user)):
    """Return the number of airports loaded, and how many are ranked."""
    return AirportCountDTO(
        count=settings_service.get_airport_count(),
        ranked=settings_service.get_ranked_airport_count(),
    )


@router.get("/admin/integrations", response_model=list[IntegrationStatusDTO])
def list_integrations(user: dict = Depends(require_admin)):
    """Configuration status of the optional third-party integrations.

    Admin-only because every one of these is a server-level setting: telling a
    regular user that AviationStack is unset is noise they cannot act on.
    Returns whether each is configured and the env var that configures it —
    never a key's value.
    """
    return [
        IntegrationStatusDTO(key=s.key, configured=s.configured, state=s.state, env_var=s.env_var)
        for s in integration_statuses()
    ]


@router.get("/email-ai", response_model=EmailAiPreferenceDTO)
def get_email_ai_preference(user: dict = Depends(get_current_user)):
    from ..integrations.llm.provider import email_ai_settings_summary

    return EmailAiPreferenceDTO(**email_ai_settings_summary(user["id"]))


@router.put("/email-ai", response_model=EmailAiPreferenceDTO)
def update_email_ai_preference(
    body: EmailAiPreferenceUpdateDTO, user: dict = Depends(get_current_user)
):
    from ..integrations.llm.provider import email_ai_settings_summary, set_email_ai_consent

    set_email_ai_consent(user["id"], body.consent)
    return EmailAiPreferenceDTO(**email_ai_settings_summary(user["id"]))


@router.post("/email-ai/test", response_model=EmailAiTestResultDTO)
def test_email_ai_provider(body: EmailAiTestRequestDTO, user: dict = Depends(get_current_user)):
    from uuid import uuid4

    from ..integrations.llm.provider import (
        email_ai_json,
        email_ai_settings_summary,
        mark_email_ai_result_failed,
    )

    if not body.confirm_cost:
        raise HTTPException(status_code=400, detail="Confirm the provider may charge for this test")
    summary = email_ai_settings_summary(user["id"])
    if not summary["consent"]:
        raise HTTPException(status_code=403, detail="Enable email AI consent in Settings first")
    if not summary["available"]:
        raise HTTPException(status_code=503, detail="Email AI provider is not available")
    message_id = f"settings-test-{uuid4()}"
    expected = {
        "hotel_name": "Saffron Lantern Inn",
        "check_in": "2030-04-12",
        "check_out": "2030-04-15",
    }
    result = email_ai_json(
        user["id"],
        message_id,
        system=("Extract the hotel name, check-in date and check-out date from this fictional "
                "booking. Return the exact values from the booking, without adding anything."),
        user=("Synthetic provider test only: fictional booking for Saffron Lantern Inn. "
              "Check-in is 2030-04-12 and check-out is 2030-04-15. No traveller data is present."),
        schema={
            "type": "object",
            "properties": {
                "hotel_name": {"type": "string"},
                "check_in": {"type": "string"},
                "check_out": {"type": "string"},
            },
            "required": ["hotel_name", "check_in", "check_out"],
            "additionalProperties": False,
        },
        manual_retry=True,
    )
    outcome = result.outcome
    if outcome == "extracted" and result.data != expected:
        mark_email_ai_result_failed(user["id"], message_id, "invalid_response")
        outcome = "invalid_response"
    updated = email_ai_settings_summary(user["id"])
    return EmailAiTestResultDTO(
        outcome=outcome,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        calls_today=updated["calls_today"],
        daily_limit=updated["daily_limit"],
    )


@router.post("/airports/reload", response_model=AirportReloadDTO)
def reload_airports(user: dict = Depends(require_admin)):
    """Re-load airports from data/airports.csv. Admin only."""
    count = settings_service.reload_airports()
    return AirportReloadDTO(ok=True, count=count)
