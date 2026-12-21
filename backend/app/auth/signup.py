"""
Owner sign-up: who may create an account just by signing in, and the one place
such an account is made.

Staff accounts are never created here. An administrator provisions those
(`python -m app.auth.manage`). An account made here is a `vehicle_owner`
membership in the customer organisation, plus the person's own customers row,
`CUST-U-…`, which holds their name, contact details and preferences and owns
the cars they add (app/api_me.py). An owner a dealer registered keeps the
dealer's rows; signing in links those as before (app/auth/otp.py).

Whether sign-up is open is configuration: OWNER_SIGNUP and OWNER_SIGNUP_REGIONS
(app/config.py).
"""

from __future__ import annotations

import hashlib
import secrets

import phonenumbers
from sqlalchemy import text

from app.auth.phone import normalize_phone
from app.config import settings

OWNER_ORG_KIND = "customer"
OWNER_ROLE = "vehicle_owner"
OWN_CUSTOMER_PREFIX = "CUST-U-"
NEW_OWNER_NAME = "New owner"            # until they say what to call them
PHONE_EMAIL_DOMAIN = "phone.autosaarthi.invalid"   # RFC 2606: can never be a real mailbox


def signup_open() -> bool:
    return settings.owner_signup == "open"


def signup_regions() -> set[str]:
    return {r.strip().upper() for r in settings.owner_signup_regions.split(",") if r.strip()}


def phone_may_sign_up(phone_e164: str) -> bool:
    """Whether a number nobody registered may create an owner account."""
    if not signup_open():
        return False
    try:
        region = phonenumbers.region_code_for_number(phonenumbers.parse(phone_e164))
    except phonenumbers.NumberParseException:
        return False
    return region in signup_regions()


def new_user_id(kind: str) -> str:
    """A fresh id: random, so a number or Google account that comes back after its
    account was deleted gets a new account rather than colliding with the old one."""
    return f"USR-{kind}" + secrets.token_hex(8)


def phone_login_email(phone_e164: str) -> str:
    return f"p{phone_e164.lstrip('+')}@{PHONE_EMAIL_DOMAIN}"


def own_customer_id(user_id: str) -> str:
    """The owner's own customers row. 16 characters, the column's width."""
    return OWN_CUSTOMER_PREFIX + hashlib.sha1(user_id.encode()).hexdigest()[:9]


def owner_org_id(conn) -> str | None:
    return conn.execute(text("SELECT id FROM organizations WHERE kind = :k ORDER BY id LIMIT 1"),
                        {"k": OWNER_ORG_KIND}).scalar()


def create_owner(conn, *, user_id: str, login_email: str, name: str,
                 phone: str | None = None, email: str | None = None, own_customer: bool = True):
    """Create an owner account, in `conn`'s transaction, with its own customers row
    unless `own_customer` is False (an owner a dealer registered, whose rows exist).

    Returns the users row (id, email, full_name, is_active, token_version), or None
    when it cannot be made: no customer organisation, or the id or email is taken.
    """
    org_id = owner_org_id(conn)
    if org_id is None:
        return None
    user = conn.execute(
        text("INSERT INTO users (id, email, password_hash, full_name, is_active, token_version, "
             "created_at) VALUES (:id, :email, '!', :name, true, 0, now()) "
             "ON CONFLICT DO NOTHING "
             "RETURNING id, email, full_name, is_active, token_version"),
        {"id": user_id, "email": login_email.strip().lower(), "name": name[:128]},
    ).first()
    if user is None:
        return None
    conn.execute(text("INSERT INTO memberships (user_id, org_id, role) VALUES (:u, :o, :r)"),
                 {"u": user.id, "o": org_id, "r": OWNER_ROLE})
    if own_customer:
        ensure_own_customer(conn, user.id, name=name, phone=phone, email=email)
    return user


def ensure_own_customer(conn, user_id: str, *, name: str, phone: str | None = None,
                        email: str | None = None) -> str:
    """The owner's own customers row, created if missing. Returns its id.

    Voice calls are off until the owner turns them on. Notifications start on:
    the phone asks the owner for permission before any can arrive.
    """
    cid = own_customer_id(user_id)
    conn.execute(
        text("INSERT INTO customers (id, user_id, name, phone, phone_e164, email, language, "
             "consent_voice, consent_push) "
             "VALUES (:id, :u, :name, :phone, :e164, :email, 'english', false, true) "
             "ON CONFLICT (id) DO NOTHING"),
        {"id": cid, "u": user_id, "name": name[:128], "phone": phone,
         "e164": normalize_phone(phone) if phone else None, "email": email},
    )
    return cid
