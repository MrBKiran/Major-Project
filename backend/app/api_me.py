"""The signed-in owner's own account: profile, the cars they add, their notifications, deleting it.

Every route acts on the caller's own rows, found from the session's user id;
nothing in a request names whose account it is. The logic is in app/account.py.
"""

from __future__ import annotations

import asyncio
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, EmailStr, Field

from app import account, notifications
from app.auth.audit import record_principal
from app.auth.deps import requires
from app.auth.principal import Principal
from app.auth.signup import OWNER_ROLE

router = APIRouter(prefix="/api/me", tags=["account"])

DELETE_PHRASE = "delete my account"


def owner(principal: Principal = Depends(requires("account:self"))) -> Principal:
    """The caller, if they are signed in as a vehicle owner.

    The permission alone is not enough: platform_admin holds every permission
    ("*"), and an administrator must never be able to delete or rewrite their
    own account through the owner app's routes.
    """
    if principal.role != OWNER_ROLE:
        raise HTTPException(403, "only a vehicle owner's account is managed here")
    return principal


def _http(e: account.AccountError) -> HTTPException:
    return HTTPException(e.status, str(e))


class ProfileChanges(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    email: EmailStr | Literal[""] | None = None
    language: Literal["english", "hindi", "hinglish"] | None = None
    preferred_centre_id: str | None = Field(default=None, max_length=16)
    consent_push: bool | None = None
    consent_voice: bool | None = None


class NewCar(BaseModel):
    vin: str = Field(max_length=24)
    registration_no: str | None = Field(default=None, max_length=16)
    make: str = Field(max_length=32)
    model: str = Field(max_length=64)
    variant: str | None = Field(default=None, max_length=64)
    year: int | None = None
    odometer_km: int = 0
    city: str | None = Field(default=None, max_length=64)


class DeleteRequest(BaseModel):
    confirm: str = Field(max_length=40)


@router.get("/profile")
async def get_profile(principal: Principal = Depends(owner)) -> dict:
    return await asyncio.to_thread(account.profile, principal.user_id)


@router.patch("/profile")
async def patch_profile(req: ProfileChanges,
                        principal: Principal = Depends(owner)) -> dict:
    changes = req.model_dump(exclude_unset=True)
    try:
        result = await asyncio.to_thread(account.update_profile, principal.user_id, changes)
    except account.AccountError as e:
        raise _http(e) from None
    record_principal(principal, "account.profile_updated", subject=principal.user_id,
                     fields=sorted(changes))
    return result


@router.get("/cars")
async def list_cars(principal: Principal = Depends(owner)) -> dict:
    return {"cars": await asyncio.to_thread(account.cars, principal.user_id)}


@router.post("/cars", status_code=201)
async def add_car(req: NewCar, principal: Principal = Depends(owner)) -> dict:
    try:
        car = await asyncio.to_thread(account.add_car, principal.user_id, req.model_dump())
    except account.AccountError as e:
        record_principal(principal, "account.car_add_refused", subject=req.vin.upper()[:17],
                         outcome="denied", reason=str(e)[:80])
        raise _http(e) from None
    record_principal(principal, "account.car_added", subject=car["vin"])
    return car


@router.delete("/cars/{vin}", status_code=204)
async def remove_car(vin: str, principal: Principal = Depends(owner)) -> Response:
    try:
        await asyncio.to_thread(account.remove_car, principal.user_id, vin.upper())
    except account.AccountError as e:
        raise _http(e) from None
    record_principal(principal, "account.car_removed", subject=vin.upper())
    return Response(status_code=204)


@router.post("/delete")
async def delete_account(req: DeleteRequest,
                         principal: Principal = Depends(owner)) -> dict:
    """Delete the caller's account. They type the phrase, so a stray tap cannot."""
    if req.confirm.strip().lower() != DELETE_PHRASE:
        raise HTTPException(422, f'type "{DELETE_PHRASE}" to confirm')
    # Recorded first: once the account is gone, the principal no longer resolves.
    record_principal(principal, "account.deleted", subject=principal.user_id)
    result = await asyncio.to_thread(account.delete_account, principal.user_id)
    return {"deleted": True, **result}


# ── notifications ────────────────────────────────────────────────────────────

class MarkRead(BaseModel):
    # The ids to mark read; leave out to mark everything read.
    ids: list[int] | None = Field(default=None, max_length=200)


@router.get("/notifications")
async def list_notifications(limit: int = 50, principal: Principal = Depends(owner)) -> dict:
    """The owner's inbox, newest first, and how many are unread."""
    return await asyncio.to_thread(notifications.inbox, principal.user_id, limit)


@router.post("/notifications/read")
async def read_notifications(req: MarkRead, principal: Principal = Depends(owner)) -> dict:
    marked = await asyncio.to_thread(notifications.mark_read, principal.user_id, req.ids)
    return {"marked": marked}
