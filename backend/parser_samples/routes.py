"""Owner-scoped API for the private parser sample archive."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from ..auth import get_current_user
from . import service

router = APIRouter(prefix="/api/parser-samples", tags=["parser-samples"])


class PreferenceBody(BaseModel):
    enabled: bool


class UpdateBody(BaseModel):
    expected: dict[str, Any]
    redactions: list[str] = Field(default_factory=list)
    date_shift_days: int = Field(default=0, ge=-3650, le=3650)


class SubmitBody(BaseModel):
    eml: str = Field(min_length=1, max_length=2_000_000)


def _missing() -> HTTPException:
    return HTTPException(status_code=404, detail="Parser sample not found")


@router.get("")
def list_samples(response: Response, status: str | None = None, user: dict = Depends(get_current_user)):
    response.headers["Cache-Control"] = "no-store, private"
    return {"enabled": service.preference(user["id"]), "available": service.settings.PARSER_SAMPLES_ENABLED, "items": service.list_samples(user["id"], status)}


@router.put("/preference")
def set_preference(body: PreferenceBody, response: Response, user: dict = Depends(get_current_user)):
    response.headers["Cache-Control"] = "no-store, private"
    if body.enabled and not service.settings.PARSER_SAMPLES_ENABLED:
        raise HTTPException(status_code=503, detail="Parser sample collection is disabled by the server")
    service.set_enabled(user["id"], body.enabled)
    return {"enabled": service.preference(user["id"]), "available": service.settings.PARSER_SAMPLES_ENABLED}


@router.post("")
def submit_sample(body: SubmitBody, response: Response, user: dict = Depends(get_current_user)):
    response.headers["Cache-Control"] = "no-store, private"
    sample_id = service.capture_submitted_eml(user["id"], body.eml)
    if not sample_id:
        raise HTTPException(status_code=403, detail="Enable parser sample collection first")
    return {"id": sample_id}


@router.get("/{sample_id}")
def get_sample(sample_id: str, response: Response, user: dict = Depends(get_current_user)):
    item = service.get_sample(user["id"], sample_id)
    if not item:
        raise _missing()
    response.headers["Cache-Control"] = "no-store, private"
    return item


@router.put("/{sample_id}")
@router.patch("/{sample_id}")
def update_sample(sample_id: str, body: UpdateBody, response: Response, user: dict = Depends(get_current_user)):
    response.headers["Cache-Control"] = "no-store, private"
    try:
        if not service.update_sample(user["id"], sample_id, body.expected, body.redactions, body.date_shift_days):
            raise _missing()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"ok": True}


@router.get("/{sample_id}/download")
@router.get("/{sample_id}/export")
def download_sample(sample_id: str, user: dict = Depends(get_current_user)):
    data = service.sample_zip(user["id"], sample_id)
    if data is None:
        raise _missing()
    return Response(content=data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="parser-sample-{sample_id}.zip"', "Cache-Control": "no-store, private"})


@router.delete("/{sample_id}", status_code=204)
def delete_sample(sample_id: str, response: Response, user: dict = Depends(get_current_user)):
    response.headers["Cache-Control"] = "no-store, private"
    if not service.delete_sample(user["id"], sample_id):
        raise _missing()

