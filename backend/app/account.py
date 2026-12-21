"""
An owner's own account: their profile, the cars they add, and deleting it all.

The routes are in app/api_me.py. Everything here acts on the signed-in user's
own rows only; the caller passes `user_id` from the verified session, never
from the request body.

Two kinds of customer row belong to an owner:
  * their own, `CUST-U-…` (app/auth/signup.py), made when they signed up or
    first added a car. Cars they add are owned by it, and they may remove them.
  * a dealer's, linked when they first signed in with the number the dealer
    has on file. The dealer keeps those records; the owner can edit their name,
    language and consents on them, but not remove the dealer's cars.
"""

from __future__ import annotations

import datetime as dt
import re

from sqlalchemy import text

from app.auth.signup import NEW_OWNER_NAME, OWN_CUSTOMER_PREFIX, ensure_own_customer, own_customer_id
from app.db.session import engine

LANGUAGES = ("english", "hindi", "hinglish")

# ISO 3779: 17 characters, digits and capitals without I, O and Q (they read as 1 and 0).
VIN_PATTERN = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")
# An Indian registration mark, e.g. MH12AB1234 or 22BH1234AA, once spaces and dashes are removed.
REGISTRATION_PATTERN = re.compile(r"^(?:[A-Z]{2}[0-9]{1,2}[A-Z]{0,3}[0-9]{1,4}|[0-9]{2}BH[0-9]{4}[A-Z]{1,2})$")

# Rows about a car, removed with it: first what hangs off its appointments and
# chats, then what carries its VIN (the foreign keys last), then the car.
_APPOINTMENT_CHILDREN = ("feedback", "service_jobs")
_VIN_TABLES = ("chat_sessions", "assistant_messages", "assistant_actions", "fleet_roster",
               "agent_jobs", "agent_runs", "telemetry",
               "appointments", "predictions", "maintenance_history")
_ACTIVE = ("held", "booked")      # app/db/scheduling.py: bookings that hold a bay


class AccountError(ValueError):
    """A request about the owner's own account that cannot be done. `status` is the HTTP code."""

    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


def normalize_vin(raw: str) -> str:
    vin = re.sub(r"[\s-]", "", raw or "").upper()
    if not VIN_PATTERN.match(vin):
        raise AccountError("a VIN is 17 letters and digits (never I, O or Q); it is on the "
                           "registration certificate and at the base of the windscreen", 422)
    return vin


def normalize_registration(raw: str | None) -> str | None:
    if raw is None or not raw.strip():
        return None
    reg = re.sub(r"[\s-]", "", raw).upper()
    if not REGISTRATION_PATTERN.match(reg):
        raise AccountError("enter the registration number as on the number plate, e.g. MH12AB1234", 422)
    return reg


def _linked_customer_ids(conn, user_id: str) -> list[str]:
    return [r[0] for r in conn.execute(
        text("SELECT id FROM customers WHERE user_id = :u ORDER BY id"), {"u": user_id})]


# ── profile ──────────────────────────────────────────────────────────────────

def profile(user_id: str) -> dict:
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT c.id, c.name, c.phone, c.email, c.language, c.pref_center_id, "
            "c.consent_push, c.consent_voice, s.name AS centre_name "
            "FROM customers c LEFT JOIN service_centers s ON s.id = c.pref_center_id "
            "WHERE c.user_id = :u ORDER BY (c.id LIKE :own) DESC, c.id"),
            {"u": user_id, "own": OWN_CUSTOMER_PREFIX + "%"}).all()
        user = conn.execute(text("SELECT full_name, email FROM users WHERE id = :u"),
                            {"u": user_id}).first()
    first = rows[0] if rows else None
    return {
        "name": first.name if first else (user.full_name if user else NEW_OWNER_NAME),
        "needs_name": (first.name if first else (user.full_name if user else "")) == NEW_OWNER_NAME,
        "phone": next((r.phone for r in rows if r.phone), None),
        "email": next((r.email for r in rows if r.email), None),
        "language": first.language if first else "english",
        "preferred_centre": ({"id": first.pref_center_id, "name": first.centre_name}
                             if first and first.pref_center_id else None),
        "consent_push": all(r.consent_push for r in rows) if rows else True,
        "consent_voice": all(r.consent_voice for r in rows) if rows else False,
    }


def update_profile(user_id: str, changes: dict) -> dict:
    """Apply `changes` (only the keys given) to every customer row the owner has.

    The phone number is not here on purpose: it is how the owner signs in, and
    changing it is an authentication change (docs/authentication.md).
    """
    columns = {}
    if "name" in changes:
        name = (changes["name"] or "").strip()
        if not 1 <= len(name) <= 80:
            raise AccountError("a name is 1 to 80 characters", 422)
        columns["name"] = name
    if "email" in changes:
        columns["email"] = (changes["email"] or "").strip().lower() or None
    if "language" in changes:
        if changes["language"] not in LANGUAGES:
            raise AccountError(f"language must be one of {', '.join(LANGUAGES)}", 422)
        columns["language"] = changes["language"]
    if "consent_push" in changes:
        columns["consent_push"] = bool(changes["consent_push"])
    if "consent_voice" in changes:
        columns["consent_voice"] = bool(changes["consent_voice"])

    with engine.begin() as conn:
        if "preferred_centre_id" in changes:
            centre = changes["preferred_centre_id"]
            if centre is not None and conn.execute(
                    text("SELECT 1 FROM service_centers WHERE id = :c"), {"c": centre}).first() is None:
                raise AccountError("no such service centre", 422)
            columns["pref_center_id"] = centre
        if not _linked_customer_ids(conn, user_id):
            ensure_own_customer(conn, user_id, name=columns.get("name", NEW_OWNER_NAME))
        if columns:
            sets = ", ".join(f"{k} = :{k}" for k in columns)
            conn.execute(text(f"UPDATE customers SET {sets} WHERE user_id = :u"),
                         {**columns, "u": user_id})
        if "name" in columns:
            conn.execute(text("UPDATE users SET full_name = :n WHERE id = :u"),
                         {"n": columns["name"], "u": user_id})
    return profile(user_id)


# ── cars ─────────────────────────────────────────────────────────────────────

def cars(user_id: str) -> list[dict]:
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT v.vin, v.registration_no, v.oem, v.model, v.variant, v.mfg_date, v.odometer, "
            "v.city, v.owner_id FROM vehicles v JOIN customers c ON c.id = v.owner_id "
            "WHERE c.user_id = :u ORDER BY v.vin"), {"u": user_id}).all()
    return [{
        "vin": r.vin, "registration_no": r.registration_no, "make": r.oem, "model": r.model,
        "variant": r.variant, "year": r.mfg_date.year if r.mfg_date else None,
        "odometer_km": r.odometer, "city": r.city,
        # Cars the owner added may be removed by them; a dealer's may not.
        "added_by_you": r.owner_id == own_customer_id(user_id),
    } for r in rows]


def add_car(user_id: str, car: dict) -> dict:
    vin = normalize_vin(car.get("vin", ""))
    registration = normalize_registration(car.get("registration_no"))
    make = (car.get("make") or "").strip()
    model = (car.get("model") or "").strip()
    if not (1 <= len(make) <= 32 and 1 <= len(model) <= 64):
        raise AccountError("say the car's make (up to 32 characters) and model (up to 64)", 422)
    year = car.get("year")
    this_year = dt.date.today().year
    if year is not None and not (1980 <= int(year) <= this_year + 1):
        raise AccountError(f"the year is between 1980 and {this_year + 1}", 422)
    odometer = int(car.get("odometer_km") or 0)
    if not 0 <= odometer <= 2_000_000:
        raise AccountError("the odometer reading is 0 to 2,000,000 km", 422)

    with engine.begin() as conn:
        mine = set(_linked_customer_ids(conn, user_id))
        existing = conn.execute(text("SELECT owner_id FROM vehicles WHERE vin = :v"), {"v": vin}).first()
        if existing is not None:
            if existing.owner_id in mine:
                raise AccountError("this car is already in your garage")
            # Not saying whose: only that it is taken, and how to fix it if it is theirs.
            raise AccountError("this car is registered to another owner. If it is yours, "
                               "ask your service centre to transfer it to you")
        if registration and conn.execute(
                text("SELECT 1 FROM vehicles WHERE registration_no = :r"), {"r": registration}).first():
            raise AccountError("another car already has this registration number. If it is "
                               "yours, ask your service centre to correct it")

        cid = ensure_own_customer(conn, user_id, name=NEW_OWNER_NAME)
        conn.execute(text(
            "INSERT INTO vehicles (vin, registration_no, model, variant, oem, mfg_date, batch_id, "
            "plant, owner_id, odometer, city, drive_cycle) VALUES (:vin, :reg, :model, :variant, "
            ":oem, :mfg, NULL, NULL, :owner, :odo, :city, NULL)"),
            {"vin": vin, "reg": registration, "model": model,
             "variant": (car.get("variant") or "").strip()[:64] or None, "oem": make,
             "mfg": dt.date(int(year), 1, 1) if year else None, "owner": cid, "odo": odometer,
             "city": (car.get("city") or "").strip()[:64] or None})
    return next(c for c in cars(user_id) if c["vin"] == vin)


def _delete_vehicle(conn, vin: str) -> None:
    """Every row about a car, then the car. Bays its upcoming bookings held reopen."""
    for appt in conn.execute(text(
            "SELECT center_id, slot_start, status FROM appointments "
            "WHERE vin = :v AND status = ANY(:active)"), {"v": vin, "active": list(_ACTIVE)}).all():
        # As scheduling._release_bay: one bay at that time in that status, never an open one.
        conn.execute(text(
            "UPDATE capacity_slots SET status = 'open' WHERE id = ("
            "SELECT id FROM capacity_slots WHERE center_id = :c AND slot_start = :s "
            "AND status = :st LIMIT 1)"),
            {"c": appt.center_id, "s": appt.slot_start, "st": appt.status})
    appointments = [r[0] for r in conn.execute(
        text("SELECT id FROM appointments WHERE vin = :v"), {"v": vin})]
    if appointments:
        for table in _APPOINTMENT_CHILDREN:
            conn.execute(text(f"DELETE FROM {table} WHERE appointment_id = ANY(:a)"), {"a": appointments})
    conn.execute(text("DELETE FROM chat_messages WHERE run_id IN "
                      "(SELECT run_id FROM chat_sessions WHERE vin = :v)"), {"v": vin})
    for table in _VIN_TABLES:
        conn.execute(text(f"DELETE FROM {table} WHERE vin = :v"), {"v": vin})
    conn.execute(text("DELETE FROM vehicles WHERE vin = :v"), {"v": vin})


def remove_car(user_id: str, vin: str) -> None:
    with engine.begin() as conn:
        row = conn.execute(text("SELECT owner_id FROM vehicles WHERE vin = :v"), {"v": vin}).first()
        mine = set(_linked_customer_ids(conn, user_id))
        if row is None or row.owner_id not in mine:
            raise AccountError("no such car in your garage", 404)
        if row.owner_id != own_customer_id(user_id):
            raise AccountError("your service centre registered this car, so only they can "
                               "remove it", 403)
        _delete_vehicle(conn, vin)


# ── deleting the account ─────────────────────────────────────────────────────

def delete_account(user_id: str) -> dict:
    """Delete the owner's account and what it holds. Returns what was removed.

    Removed: the cars they added and everything about them, their own customer row,
    assistant history, devices, second factor, sign-in identities and sessions.
    A dealer's records stay with the dealer, unlinked from the account and with
    calls and notifications turned off. The access audit stays: it is the security
    record, and phone numbers in it are already masked.
    """
    from app import notifications, push
    own = own_customer_id(user_id)
    with engine.begin() as conn:
        own_cars = [r[0] for r in conn.execute(
            text("SELECT vin FROM vehicles WHERE owner_id = :c"), {"c": own})]
        for vin in own_cars:
            _delete_vehicle(conn, vin)
        conn.execute(text("DELETE FROM customers WHERE id = :c"), {"c": own})
        dealer_rows = conn.execute(text(
            "UPDATE customers SET user_id = NULL, consent_push = false, consent_voice = false "
            "WHERE user_id = :u RETURNING id"), {"u": user_id}).all()

        for table, column in (("assistant_messages", "principal_id"), ("assistant_actions", "principal_id"),
                              ("assistant_memory", "principal_id"), ("user_identities", "user_id"),
                              ("mfa_recovery_codes", "user_id"), ("user_mfa", "user_id"),
                              ("refresh_tokens", "user_id"), ("memberships", "user_id"),
                              ("retired_memberships", "user_id")):
            conn.execute(text(f"DELETE FROM {table} WHERE {column} = :u"), {"u": user_id})
        push.forget_all_for_user(conn, user_id)
        notifications.forget_all_for_user(conn, user_id)
        # The row stays so audit lines and foreign keys still resolve, but nothing
        # identifies the person and nothing can sign in as it: no membership, no
        # identity, no password, and every token it issued is now stale.
        conn.execute(text(
            "UPDATE users SET email = :e, full_name = 'Deleted user', password_hash = '!', "
            "is_active = false, token_version = token_version + 1 WHERE id = :u"),
            {"e": f"deleted-{user_id.lower()}@deleted.invalid", "u": user_id})
    return {"cars_removed": own_cars, "dealer_records_unlinked": len(dealer_rows)}
