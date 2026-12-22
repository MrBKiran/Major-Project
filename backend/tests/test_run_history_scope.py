"""GET /api/runs shows a caller only the runs for cars they may see."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from app.config import settings
from app.db.session import engine

from .auth.helpers import bearer, make_user, token_for

RUNS = ("gap-mine", "gap-theirs", "gap-nocar")


def _sign_in_as(client, org_id: str, role: str) -> str:
    return token_for(client, make_user(memberships=((org_id, role),))["email"])


def _visible(client, tok) -> set[str]:
    r = client.get("/api/fleet", params={"limit": 200}, headers=bearer(tok))
    assert r.status_code == 200, r.text
    return {v["vin"] for v in r.json()["vehicles"]}


def _seen(client, tok) -> set[str]:
    r = client.get("/api/runs", params={"limit": 200}, headers=bearer(tok))
    assert r.status_code == 200, r.text
    return {row["run_id"] for row in r.json()["runs"]} & set(RUNS)


@pytest.fixture
def people(client, monkeypatch):
    monkeypatch.setattr(settings, "mfa_enforcement", False)
    admin = token_for(client, "admin@autosaarthi.io")
    advisor = _sign_in_as(client, "ORG-SOUTHERN", "service_advisor")
    mine, everyones = _visible(client, advisor), _visible(client, admin)
    assert mine and everyones - mine, "the seed no longer splits cars between dealers"
    rows = zip(RUNS, (min(mine), min(everyones - mine), None))
    with engine.begin() as c:
        for run_id, vin in rows:
            c.execute(text("INSERT INTO agent_runs (run_id, vin, trigger, started_at) "
                           "VALUES (:r, :v, 'manual', now())"), {"r": run_id, "v": vin})
    yield {"admin": admin, "advisor": advisor}
    with engine.begin() as c:
        c.execute(text("DELETE FROM agent_runs WHERE run_id LIKE 'gap-%'"))


def test_a_dealer_sees_only_runs_for_its_own_cars(client, people):
    assert _seen(client, people["advisor"]) == {"gap-mine"}


def test_the_platform_sees_every_run(client, people):
    assert _seen(client, people["admin"]) == set(RUNS)
