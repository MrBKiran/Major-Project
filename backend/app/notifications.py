"""
What an owner is told, and how it reaches them.

Every notification goes to the owner's in-app inbox (the `notifications` table,
read through /api/me/notifications), and to their phones as a push when they
have said yes to notifications (customers.consent_push) and the app is
installed (app/push.py). The inbox is written either way: an owner with push
turned off, or on the web, still sees what they were told.

What an owner hears about, and where tapping it opens:

  risk                a part is predicted to fail soon         evidence screen
  booking_confirmed   a service booking was made               booking screen
  booking_moved       it was moved to another time or centre   booking screen
  booking_cancelled   it was cancelled                         booking screen
  reminder            it is tomorrow                           booking screen

Nothing here raises into the caller: a notification is never the reason a
booking or an agent run fails.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.db.session import engine

log = logging.getLogger("autosaarthi.notifications")

DEEPLINKS = {
    "risk": "autosaarthi://evidence",
    "booking_confirmed": "autosaarthi://book",
    "booking_moved": "autosaarthi://book",
    "booking_cancelled": "autosaarthi://book",
    "reminder": "autosaarthi://book",
}
KINDS = (*DEEPLINKS, "message")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
INBOX_LIMIT = 100
# How often the reminder sweep runs, and how far ahead "tomorrow" reaches.
REMINDER_EVERY_S = 15 * 60


def _clip(s: str, n: int) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def describe_slot(center: str | None, slot_start: str | dt.datetime | None) -> str:
    """'Western Auto, Pune · Tue 23 Dec, 10:00' — what a person reads, not an id and an ISO time."""
    when = ""
    if slot_start:
        t = slot_start if isinstance(slot_start, dt.datetime) else dt.datetime.fromisoformat(str(slot_start))
        if t.tzinfo is None:
            t = t.replace(tzinfo=dt.timezone.utc)
        t = t.astimezone(IST)
        when = f"{t:%a} {t.day} {t:%b}, {t:%H:%M}"
    return " · ".join(p for p in (center, when) if p)


def _centre_label(conn: Connection, center_id: str | None) -> str | None:
    if not center_id:
        return None
    row = conn.execute(text("SELECT name, city FROM service_centers WHERE id = :c"),
                       {"c": center_id}).first()
    if row is None:
        return center_id
    return f"{row.name}, {row.city}" if row.city and row.city not in row.name else row.name


def owner_of_vin(conn: Connection, vin: str):
    """(customer id, user id) of the car's owner, or None when it has no owner."""
    return conn.execute(text(
        "SELECT c.id AS customer_id, c.user_id FROM vehicles v JOIN customers c ON c.id = v.owner_id "
        "WHERE v.vin = :v"), {"v": vin}).first()


def record(conn: Connection, user_id: str, kind: str, title: str, body: str, *,
           vin: str | None = None, deeplink: str | None = None,
           dedupe_key: str | None = None) -> int | None:
    """Put a notification in the inbox. None when this dedupe key was already used."""
    return conn.execute(text(
        "INSERT INTO notifications (user_id, kind, title, body, vin, deeplink, dedupe_key, created_at) "
        "VALUES (:u, :k, :t, :b, :v, :d, :key, now()) "
        "ON CONFLICT ON CONSTRAINT uq_notifications_dedupe DO NOTHING RETURNING id"),
        {"u": user_id, "k": kind if kind in KINDS else "message", "t": _clip(title, 120),
         "b": _clip(body, 500), "v": vin, "d": deeplink or DEEPLINKS.get(kind),
         "key": dedupe_key}).scalar_one_or_none()


def notify_vin(vin: str, kind: str, title: str, body: str, *, dedupe_key: str | None = None) -> dict:
    """Tell the owner of `vin`: inbox, then push. Reports, never raises."""
    from app import push

    try:
        with engine.begin() as conn:
            owner = owner_of_vin(conn, vin)
            if owner is None:
                return {"recorded": False, "sent": False, "reason": "no owner"}
            nid = None
            if owner.user_id:
                nid = record(conn, owner.user_id, kind, title, body, vin=vin, dedupe_key=dedupe_key)
                if nid is None:
                    return {"recorded": False, "sent": False, "reason": "already sent"}
        sent = push.notify_customer(owner.customer_id, title, body, {
            "kind": kind, "vin": vin, "deeplink": DEEPLINKS.get(kind),
            # Already in the inbox: notify_customer must not write it a second time.
            "notification_id": nid, "inbox": False,
        })
        return {"recorded": nid is not None, **sent}
    except Exception:            # noqa: BLE001 — a notification never breaks its caller
        log.exception("notification for %s (%s) failed", vin, kind)
        return {"recorded": False, "sent": False, "reason": "error"}


# ── the events ─────────────────────────────────────────────────────────────

def booking_words(appointment: dict) -> str:
    with engine.connect() as conn:
        centre = _centre_label(conn, appointment.get("center_id"))
    return describe_slot(centre or appointment.get("center_name"), appointment.get("slot_start"))


def booking_confirmed(vin: str, appointment: dict) -> dict:
    return notify_vin(vin, "booking_confirmed", "Service booked", booking_words(appointment),
                      dedupe_key=f"booked:{appointment.get('appointment_id')}"
                      if appointment.get("appointment_id") else None)


def booking_moved(vin: str, appointment: dict) -> dict:
    return notify_vin(vin, "booking_moved", "Service moved", f"Now {booking_words(appointment)}",
                      dedupe_key=f"moved:{appointment.get('appointment_id')}"
                      if appointment.get("appointment_id") else None)


def booking_cancelled(vin: str, appointment: dict | None = None) -> dict:
    words = booking_words(appointment) if appointment else ""
    return notify_vin(vin, "booking_cancelled", "Service cancelled",
                      f"Your booking for {words} is cancelled." if words else "Your service booking is cancelled.",
                      dedupe_key=f"cancelled:{appointment.get('appointment_id')}"
                      if appointment and appointment.get("appointment_id") else None)


# ── reminders ──────────────────────────────────────────────────────────────

def send_due_reminders(now: dt.datetime | None = None) -> int:
    """Remind owners of a booking that is tomorrow (India time). Idempotent: the
    sweep can run as often as it likes and each booking is reminded once."""
    now = (now or dt.datetime.now(dt.timezone.utc)).astimezone(IST)
    tomorrow = now.date() + dt.timedelta(days=1)
    start = dt.datetime.combine(tomorrow, dt.time(0), IST)
    end = start + dt.timedelta(days=1)
    with engine.connect() as conn:
        due = conn.execute(text(
            "SELECT a.id, a.vin, a.center_id, a.slot_start FROM appointments a "
            "WHERE a.status = 'booked' AND a.slot_start >= :s AND a.slot_start < :e"),
            {"s": start, "e": end}).all()
        labels = {r.center_id: _centre_label(conn, r.center_id) for r in due}
    sent = 0
    for r in due:
        out = notify_vin(r.vin, "reminder", "Service tomorrow",
                         f"{describe_slot(labels[r.center_id], r.slot_start)}. Reply in the app if you need to move it.",
                         dedupe_key=f"reminder:{r.id}")
        sent += bool(out.get("recorded") or out.get("sent"))
    return sent


async def reminder_loop() -> None:
    """Runs for the life of the server (app/main.py)."""
    while True:
        try:
            n = await asyncio.to_thread(send_due_reminders)
            if n:
                log.info("sent %d service reminders", n)
        except Exception:        # noqa: BLE001 — try again next time round
            log.exception("reminder sweep failed")
        await asyncio.sleep(REMINDER_EVERY_S)


# ── the inbox ──────────────────────────────────────────────────────────────

def inbox(user_id: str, limit: int = 50) -> dict:
    limit = max(1, min(limit, INBOX_LIMIT))
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT id, kind, title, body, vin, deeplink, created_at, read_at FROM notifications "
            "WHERE user_id = :u ORDER BY created_at DESC, id DESC LIMIT :n"),
            {"u": user_id, "n": limit}).all()
        unread = conn.execute(text(
            "SELECT count(*) FROM notifications WHERE user_id = :u AND read_at IS NULL"),
            {"u": user_id}).scalar_one()
    return {"unread": unread, "notifications": [{
        "id": r.id, "kind": r.kind, "title": r.title, "body": r.body, "vin": r.vin,
        "deeplink": r.deeplink, "created_at": r.created_at.isoformat(),
        "read": r.read_at is not None,
    } for r in rows]}


def mark_read(user_id: str, ids: list[int] | None) -> int:
    """Mark the given notifications (or all, when ids is None) read. Only the caller's own."""
    with engine.begin() as conn:
        if ids is None:
            q, p = "user_id = :u", {"u": user_id}
        else:
            q, p = "user_id = :u AND id = ANY(:ids)", {"u": user_id, "ids": ids}
        return conn.execute(text(f"UPDATE notifications SET read_at = now() WHERE {q} AND read_at IS NULL"),
                            p).rowcount


def forget_all_for_user(conn: Connection, user_id: str) -> None:
    conn.execute(text("DELETE FROM notifications WHERE user_id = :u"), {"u": user_id})
