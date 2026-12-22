"""
The staff-console chat: what counts as agreeing to book, and whose conversation a reply joins.

No language model is called: both providers are switched off, so routing falls back to
the keyword rules and the spoken lines come from the saved templates.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text

from app.db.session import engine
from app.llm.consent import is_agreement
from app.llm import intent, router
from app.llm.dialogue import ACCEPT_LINE, DECLINE_LINE
from app.ueba.audit import AuditLog
from app.ueba import baseline, sequence
from app.ueba.policy import engine as policy

from .auth.helpers import bearer, token_for

VIN = "MH12AB1001"          # Ramesh's Bolero, Pune
SECOND_VIN = "MH12AB1002"
OWNER = "ramesh.pawar@example.in"
ADMIN = "admin@autosaarthi.io"   # may see every car, so only the run_id stands between them

NOT_AGREEMENT = [
    "why is the oil pressure low?", "i am not sure", "not sure", "are you sure?",
    "yes but what does it cost", "no, not yet", "don't book it", "can you book it?",
    "i'm not ready to go ahead", "ok thanks", "theek hai", "हाँ नहीं", DECLINE_LINE,
]
AGREEMENT = [
    "yes", "Yes, please book it.", "sure", "go ahead", "book it", "ok book it",
    "haan", "book kar do", ACCEPT_LINE,
]


@pytest.mark.parametrize("message", NOT_AGREEMENT)
def test_a_question_refusal_or_doubt_is_not_agreement(message):
    assert not is_agreement(message)
    assert intent._fallback(message) != "ACCEPT"


@pytest.mark.parametrize("message", AGREEMENT)
def test_a_plain_yes_is_agreement(message):
    assert is_agreement(message)
    assert intent._fallback(message) == "ACCEPT"


# ── over HTTP ───────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _chat_world(monkeypatch, tmp_path):
    monkeypatch.setattr(router, "_get_groq", lambda: None)
    monkeypatch.setattr(router, "_get_gemini", lambda: None)
    # keep test tool calls out of the demo's audit log
    monkeypatch.setattr("app.ueba.guard.audit", AuditLog(tmp_path / "audit.jsonl"))
    policy.limiter.reset()
    policy.scope.quarantined.clear()
    baseline.reset()
    sequence.reset()
    with engine.begin() as c:
        for v in (VIN, SECOND_VIN):
            c.execute(text("INSERT INTO predictions (id, vin, ts, component, failure_prob, days_to_failure, "
                           "severity, model_version) VALUES (:id, :v, now(), 'battery', 0.9, 6, 'P2', 'test')"),
                      {"id": f"PRD-chat-{v[-4:]}", "v": v})
    yield
    policy.scope.quarantined.clear()
    with engine.begin() as c:
        c.execute(text("DELETE FROM chat_messages"))
        c.execute(text("DELETE FROM chat_sessions"))
        for v in (VIN, SECOND_VIN):
            c.execute(text("UPDATE capacity_slots SET status = 'open' WHERE (center_id, slot_start) IN "
                           "(SELECT center_id, slot_start FROM appointments WHERE vin = :v)"), {"v": v})
            c.execute(text("DELETE FROM appointments WHERE vin = :v"), {"v": v})
            c.execute(text("DELETE FROM predictions WHERE vin = :v"), {"v": v})


def start(client, tok, vin=VIN) -> dict:
    r = client.post("/api/chat/start", headers=bearer(tok), json={"vin": vin})
    assert r.status_code == 200, r.text
    return r.json()


def reply(client, tok, chat, message, vin=VIN, **claims):
    """What the console posts; `claims` overrides what it says about the conversation."""
    body = {"vin": vin, "run_id": chat["run_id"], "message": message, "plan": chat["plan"],
            "offered_slots": chat["offered_slots"], "objections_handled": chat["objections_handled"], **claims}
    return client.post("/api/chat/reply", headers=bearer(tok), json=body)


def bookings() -> list:
    with engine.connect() as c:
        return c.execute(text("SELECT center_id, slot_start FROM appointments WHERE vin = :v "
                              "AND status IN ('held','booked')"), {"v": VIN}).all()


def messages(run_id) -> int:
    with engine.connect() as c:
        return c.execute(text("SELECT count(*) FROM chat_messages WHERE run_id = :r"), {"r": run_id}).scalar_one()


@pytest.fixture
def owner(client):
    return token_for(client, OWNER)


@pytest.fixture
def admin(client):
    return token_for(client, ADMIN)


def test_a_question_does_not_book(client, owner):
    chat = start(client, owner)
    out = reply(client, owner, chat, "why is the oil pressure low?").json()
    assert out["intent"] == "QUESTION" and not out["booking"] and not bookings()


def test_the_model_alone_cannot_book(client, owner, monkeypatch):
    async def says_accept(message, history=None):
        return "ACCEPT", "llm"

    monkeypatch.setattr("app.api_chat.classify_intent", says_accept)
    chat = start(client, owner)
    r = reply(client, owner, chat, "i am not sure")
    assert r.status_code == 200, r.text
    out = r.json()
    assert not out["booking"] and not out["done"] and not bookings()
    assert "yes" in out["turns"][-1]["text"].lower()   # it asks instead of assuming


def test_a_plain_yes_books_the_offered_slot(client, owner):
    chat = start(client, owner)
    out = reply(client, owner, chat, "yes please book it").json()
    assert out["booking"]["booked"] and len(bookings()) == 1


def test_the_slot_and_plan_come_from_the_server(client, owner):
    chat = start(client, owner)
    forged = {**chat["offered_slots"][0], "slot_start": "2031-01-01T03:00:00"}
    out = reply(client, owner, chat, "yes", offered_slots=[forged], plan=["made.up"]).json()
    assert out["booking"]["booked"]
    assert "made.up" not in out["plan"]
    assert bookings()[0].slot_start.year != 2031


def test_someone_else_cannot_reply_into_my_conversation(client, owner, admin):
    chat = start(client, owner)
    before = messages(chat["run_id"])
    assert reply(client, admin, chat, "yes").status_code == 404
    assert messages(chat["run_id"]) == before and not bookings()


def test_a_conversation_cannot_be_moved_to_another_car(client, admin):
    chat = start(client, admin)
    assert reply(client, admin, chat, "yes", vin=SECOND_VIN).status_code == 404


def test_an_unknown_conversation_is_refused(client, owner):
    chat = {**start(client, owner), "run_id": "chat-nothere0"}
    assert reply(client, owner, chat, "yes").status_code == 404
    assert not bookings()


def test_a_closed_conversation_cannot_book(client, owner):
    chat = start(client, owner)
    assert reply(client, owner, chat, "not interested").json()["done"]
    assert reply(client, owner, chat, "yes").status_code == 409
    assert not bookings()
