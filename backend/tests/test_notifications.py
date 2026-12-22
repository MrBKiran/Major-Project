"""
App notifications (app/notifications.py): what an owner is told about their car
and their bookings, in the in-app inbox and as a push to their phone.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import random
import uuid

import pytest
from sqlalchemy import text

from app import notifications, push
from app.db.scheduling import cancel_appointment
from app.db.session import engine
from app.tools.core import PushArgs
from app.tools.core import push as notify_push
from app.tools.registry import ToolContext

from .auth.helpers import bearer, make_user, token_for

IST = notifications.IST
TOKEN = "ExponentPushToken[notiftest0123456789]"


class FakeSender:
    def __init__(self) -> None:
        self.sent: list[push.PushMessage] = []

    def send(self, messages):
        self.sent.extend(messages)
        return set()


@pytest.fixture
def sender(monkeypatch):
    fake = FakeSender()
    monkeypatch.setattr(push, "get_push_sender", lambda: fake)
    return fake


def _slot(days: int, hour: int) -> dt.datetime:
    day = dt.datetime.now(IST).date() + dt.timedelta(days=days)
    return dt.datetime.combine(day, dt.time(hour), IST)


@pytest.fixture
def owner(client):
    """An owner with a car in Pune, a registered phone, and open bays to book."""
    user = make_user()
    cid = "CUST-N" + uuid.uuid4().hex[:9]
    vin = "NOTIF" + uuid.uuid4().hex[:12].upper()
    slots = [_slot(3, h) for h in (10, 11)] + [_slot(1, 15)]
    slot_ids = []
    with engine.begin() as c:
        c.execute(text("INSERT INTO customers (id, user_id, name, language, consent_push, consent_voice) "
                       "VALUES (:c, :u, 'Notif Owner', 'en', true, false)"), {"c": cid, "u": user["id"]})
        c.execute(text("INSERT INTO vehicles (vin, model, oem, owner_id, odometer, city) "
                       "VALUES (:v, 'Swift', 'Maruti Suzuki', :c, 1000, 'Pune')"), {"v": vin, "c": cid})
        for s in slots:
            sid = "SLN" + uuid.uuid4().hex[:12]
            c.execute(text("INSERT INTO capacity_slots (id, center_id, slot_start, slot_end, status) "
                           "VALUES (:i, 'SC-PUN-01', :s, :e, 'open')"),
                      {"i": sid, "s": s, "e": s + dt.timedelta(hours=1)})
            slot_ids.append(sid)
        c.execute(text("INSERT INTO push_devices (user_id, token, platform, created_at, last_seen_at) "
                       "VALUES (:u, :t, 'android', now(), now()) ON CONFLICT (token) DO UPDATE "
                       "SET user_id = EXCLUDED.user_id"), {"u": user["id"], "t": TOKEN})
    access = token_for(client, user["email"])
    yield {**user, "customer_id": cid, "vin": vin, "slots": slots, "access": access}
    with engine.begin() as c:
        c.execute(text("DELETE FROM notifications WHERE user_id = :u"), {"u": user["id"]})
        c.execute(text("DELETE FROM push_devices WHERE user_id = :u"), {"u": user["id"]})
        c.execute(text("DELETE FROM appointments WHERE vin = :v"), {"v": vin})
        c.execute(text("DELETE FROM capacity_slots WHERE id = ANY(:i)"), {"i": slot_ids})
        c.execute(text("DELETE FROM vehicles WHERE vin = :v"), {"v": vin})
        c.execute(text("DELETE FROM customers WHERE id = :c"), {"c": cid})


def inbox(client, who) -> dict:
    r = client.get("/api/me/notifications", headers=bearer(who["access"]))
    assert r.status_code == 200, r.text
    return r.json()


def book(client, who, slot):
    r = client.post(f"/api/vehicles/{who['vin']}/service/book", headers=bearer(who["access"]),
                    json={"center_id": "SC-PUN-01", "slot_start": slot.isoformat()})
    assert r.status_code == 200, r.text
    return r.json()["booking"]


# ── bookings ───────────────────────────────────────────────────────────────

def test_a_booking_is_confirmed_in_words_in_the_inbox_and_on_the_phone(client, owner, sender):
    book(client, owner, owner["slots"][0])
    [n] = inbox(client, owner)["notifications"]
    assert n["kind"] == "booking_confirmed" and n["title"] == "Service booked"
    assert n["deeplink"] == "autosaarthi://book" and n["read"] is False
    assert "Pune" in n["body"] and "10:00" in n["body"] and "T10" not in n["body"]
    [m] = sender.sent
    assert m.to == TOKEN and m.title == "Service booked" and m.body == n["body"]
    assert m.data["deeplink"] == "autosaarthi://book" and m.data["notification_id"] == n["id"]
    assert "inbox" not in m.data and "dedupe_key" not in m.data


def test_moving_a_booking_says_where_it_went_and_a_no_op_move_says_nothing(client, owner, sender):
    book(client, owner, owner["slots"][0])
    r = client.post(f"/api/vehicles/{owner['vin']}/service/reschedule", headers=bearer(owner["access"]),
                    json={"center_id": "SC-PUN-01", "slot_start": owner["slots"][1].isoformat()})
    assert r.status_code == 200, r.text
    kinds = [n["kind"] for n in inbox(client, owner)["notifications"]]
    assert kinds == ["booking_moved", "booking_confirmed"]
    assert "11:00" in inbox(client, owner)["notifications"][0]["body"]
    client.post(f"/api/vehicles/{owner['vin']}/service/reschedule", headers=bearer(owner["access"]),
                json={"center_id": "SC-PUN-01", "slot_start": owner["slots"][1].isoformat()})
    assert len(inbox(client, owner)["notifications"]) == 2


def test_cancelling_tells_the_owner(client, owner, sender):
    book(client, owner, owner["slots"][0])
    r = client.post(f"/api/vehicles/{owner['vin']}/service/cancel", headers=bearer(owner["access"]))
    assert r.status_code == 200, r.text
    n = inbox(client, owner)["notifications"][0]
    assert n["kind"] == "booking_cancelled" and "cancelled" in n["body"]


def test_a_cancellation_by_the_centre_reaches_the_owner_too(client, owner, sender):
    appt = book(client, owner, owner["slots"][0])
    assert cancel_appointment(appt["appointment_id"], "bay closed")["cancelled"] is True
    assert inbox(client, owner)["notifications"][0]["kind"] == "booking_cancelled"
    assert sender.sent[-1].title == "Service cancelled"


def test_an_owner_who_said_no_to_notifications_gets_the_inbox_but_no_push(client, owner, sender):
    with engine.begin() as c:
        c.execute(text("UPDATE customers SET consent_push = false WHERE id = :c"), {"c": owner["customer_id"]})
    book(client, owner, owner["slots"][0])
    assert len(inbox(client, owner)["notifications"]) == 1
    assert sender.sent == []


# ── reminders ──────────────────────────────────────────────────────────────

def test_a_booking_tomorrow_is_reminded_once_however_often_the_sweep_runs(client, owner, sender):
    book(client, owner, owner["slots"][2])                      # tomorrow, 15:00
    notifications.send_due_reminders()
    notifications.send_due_reminders()
    reminders = [n for n in inbox(client, owner)["notifications"] if n["kind"] == "reminder"]
    assert len(reminders) == 1
    assert reminders[0]["title"] == "Service tomorrow" and "15:00" in reminders[0]["body"]


def test_a_booking_later_than_tomorrow_is_not_reminded_yet(client, owner, sender):
    book(client, owner, owner["slots"][0])                      # three days out
    notifications.send_due_reminders()
    assert [n["kind"] for n in inbox(client, owner)["notifications"]] == ["booking_confirmed"]


# ── the agents' push ───────────────────────────────────────────────────────

def _agent_push(customer_id, vin, **extra):
    ctx = ToolContext(run_id="notif-test", agent_id="customer_engagement_agent", vin=vin)
    args = PushArgs(customer_id=customer_id, title="Water pump needs attention", body="Tap to see why.",
                    deeplink="autosaarthi://evidence", kind="risk", **extra)
    return asyncio.run(notify_push(args, ctx))


def test_a_risk_alert_from_the_agent_lands_in_the_inbox_and_is_not_repeated(client, owner, sender):
    key = f"risk:{owner['vin']}:water_pump:today"
    assert _agent_push(owner["customer_id"], owner["vin"], dedupe_key=key)["sent"] is True
    again = _agent_push(owner["customer_id"], owner["vin"], dedupe_key=key)
    assert again["sent"] is False and again["reason"] == "already sent"
    [n] = inbox(client, owner)["notifications"]
    assert n["kind"] == "risk" and n["vin"] == owner["vin"] and n["deeplink"] == "autosaarthi://evidence"
    assert len(sender.sent) == 1


# ── the inbox ──────────────────────────────────────────────────────────────

def test_the_owner_marks_notifications_read(client, owner, sender):
    for i in range(3):
        _agent_push(owner["customer_id"], owner["vin"], dedupe_key=f"t{i}-{random.random()}")
    box = inbox(client, owner)
    assert box["unread"] == 3
    first = box["notifications"][0]["id"]
    r = client.post("/api/me/notifications/read", headers=bearer(owner["access"]), json={"ids": [first]})
    assert r.json() == {"marked": 1}
    assert inbox(client, owner)["unread"] == 2
    client.post("/api/me/notifications/read", headers=bearer(owner["access"]), json={})
    assert inbox(client, owner)["unread"] == 0


def test_an_owner_cannot_read_or_mark_someone_elses(client, owner, sender):
    _agent_push(owner["customer_id"], owner["vin"])
    theirs = inbox(client, owner)["notifications"][0]["id"]
    stranger = make_user()
    tok = token_for(client, stranger["email"])
    assert client.get("/api/me/notifications", headers=bearer(tok)).json()["notifications"] == []
    assert client.post("/api/me/notifications/read", headers=bearer(tok),
                       json={"ids": [theirs]}).json() == {"marked": 0}
    assert inbox(client, owner)["unread"] == 1


def test_staff_have_no_inbox_here(client):
    tok = token_for(client, "admin@autosaarthi.io")
    assert client.get("/api/me/notifications", headers=bearer(tok)).status_code == 403


def test_deleting_the_account_deletes_its_notifications(client, owner, sender):
    _agent_push(owner["customer_id"], owner["vin"])
    r = client.post("/api/me/delete", headers=bearer(owner["access"]), json={"confirm": "delete my account"})
    assert r.status_code == 200, r.text
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM notifications WHERE user_id = :u"),
                         {"u": owner["id"]}).scalar_one() == 0


def test_a_slot_reads_as_a_centre_and_a_local_time():
    t = dt.datetime(2026, 12, 22, 4, 30, tzinfo=dt.timezone.utc)      # 10:00 in India
    assert notifications.describe_slot("Western Auto, Pune", t) == "Western Auto, Pune · Tue 22 Dec, 10:00"
