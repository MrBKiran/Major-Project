"""
A replayed real car on the fleet dashboard (app/db/real_cars.py, docs/real-driving.md).

The fleet page lists rows in `vehicles`, so a car replayed from a public log shows
only once it is registered. These check that registering it is safe to repeat,
never takes over an existing vehicle, makes it visible to the right people only,
and flags it so the page can say its data is a recorded drive.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from app.db import real_cars
from app.db.models import Customer, Vehicle
from app.db.session import SessionLocal, engine
from tests.auth.helpers import bearer, token_for

VIN = "REAL-TEST-01"


def _count(sql: str, **params) -> int:
    with engine.connect() as c:
        return c.execute(text(sql), params).scalar()


@pytest.fixture
def car():
    with SessionLocal() as s:
        info = real_cars.register(s, vin=VIN)
    yield info
    with SessionLocal() as s:
        real_cars.remove(s, VIN)


def _fleet_vins(client, email: str) -> dict[str, dict]:
    r = client.get("/api/fleet?limit=200", headers=bearer(token_for(client, email)))
    assert r.status_code == 200, r.text
    return {v["vin"]: v for v in r.json()["vehicles"]}


def test_registering_adds_the_car_and_an_owner_nobody_can_contact(car):
    with SessionLocal() as s:
        v = s.get(Vehicle, VIN)
        c = s.get(Customer, v.owner_id)
    assert (v.model, v.oem, v.batch_id, v.plant) == ("Etios", "Toyota", None, None)
    assert c.name == real_cars.OWNER_NAME
    assert (c.phone, c.email, c.consent_voice, c.consent_push) == (None, None, False, False)
    assert c.pref_center_id == real_cars.DEFAULT_CENTRE


def test_registering_twice_leaves_one_car_and_one_owner(car):
    with SessionLocal() as s:
        real_cars.register(s, vin=VIN)
    assert _count("SELECT COUNT(*) FROM vehicles WHERE vin = :v", v=VIN) == 1
    assert _count("SELECT COUNT(*) FROM customers WHERE id = :c", c=real_cars.owner_id(VIN)) == 1


def test_the_owner_id_fits_the_customers_column():
    assert len(real_cars.owner_id("A" * 17)) <= Customer.__table__.c.id.type.length


@pytest.mark.parametrize("kwargs, message", [
    ({"vin": "MH12AB1001"}, "already a different vehicle"),
    ({"vin": "bad vin!"}, "letters, digits"),
    ({"vin": VIN, "centre": "SC-NOWHERE"}, "no service centre"),
    ({"vin": VIN, "source": "kaggle"}, "source must be one of"),
])
def test_it_refuses_what_it_should_not_register(kwargs, message):
    with SessionLocal() as s:
        before = s.get(Vehicle, "MH12AB1001").owner_id
        with pytest.raises(ValueError, match=message):
            real_cars.register(s, **kwargs)
    with SessionLocal() as s:
        assert s.get(Vehicle, "MH12AB1001").owner_id == before    # the demo car is untouched
        assert s.get(Vehicle, VIN) is None


def test_the_admin_and_the_centres_dealer_see_it_flagged_as_a_real_drive(client, car):
    for email in ("admin@autosaarthi.io", "advisor@westernauto.example"):
        rows = _fleet_vins(client, email)
        assert rows[VIN]["replayed"] is True, email
        assert "owner_id" not in rows[VIN]
        assert rows["MH12AB1001"]["replayed"] is False


@pytest.mark.parametrize("email", ["quality@mahindra.example", "advisor@southernmotors.example"])
def test_nobody_else_sees_it(client, car, email):
    assert VIN not in _fleet_vins(client, email)
    r = client.get(f"/api/vehicle/{VIN}", headers=bearer(token_for(client, email)))
    assert r.status_code == 404


def test_its_detail_page_says_where_the_data_came_from(client, car):
    r = client.get(f"/api/vehicle/{VIN}", headers=bearer(token_for(client, "admin@autosaarthi.io")))
    assert r.status_code == 200, r.text
    v = r.json()["vehicle"]
    assert v["replayed"] is True
    assert v["variant"] == real_cars.SOURCES["carobd"]["variant"]
    assert (v["plant"], v["batch_id"], v["city"]) == (None, None, None)

    demo = client.get("/api/vehicle/MH12AB1001",
                      headers=bearer(token_for(client, "admin@autosaarthi.io"))).json()["vehicle"]
    assert demo["replayed"] is False


def test_removing_takes_off_the_car_its_owner_and_its_predictions(car):
    with engine.begin() as c:
        c.execute(text("INSERT INTO predictions (id, vin, component, failure_prob, days_to_failure, "
                       "severity, model_version, ts) "
                       "VALUES ('PRED-REAL-TEST', :v, 'battery', 0.9, 5, 'P2', 'test', now())"),
                  {"v": VIN})
    with SessionLocal() as s:
        assert real_cars.remove(s, VIN) is True
        assert s.get(Vehicle, VIN) is None
        assert s.get(Customer, real_cars.owner_id(VIN)) is None
    assert _count("SELECT COUNT(*) FROM predictions WHERE vin = :v", v=VIN) == 0
    with SessionLocal() as s:
        assert real_cars.remove(s, VIN) is False


def test_removing_refuses_a_car_it_did_not_register():
    with SessionLocal() as s, pytest.raises(ValueError, match="not registered by"):
        real_cars.remove(s, "MH12AB1001")
    with SessionLocal() as s:
        assert s.get(Vehicle, "MH12AB1001") is not None


def test_it_stays_out_of_root_cause_cohorts(car):
    # RCA groups vehicles by build batch; a replayed car has none, so it cannot
    # dilute or inflate a batch's failure rate.
    from app.rca.cluster import _COHORT_SQL
    with engine.connect() as c:
        cohorts = c.execute(_COHORT_SQL).all()
    assert all(batch is not None for batch, _plant, _n in cohorts)
    assert sum(n for *_, n in cohorts) == _count(
        "SELECT COUNT(*) FROM vehicles WHERE batch_id IS NOT NULL")
