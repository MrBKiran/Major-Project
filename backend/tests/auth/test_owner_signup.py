"""
Owner self sign-up (app/auth/signup.py) and the owner's own account (app/api_me.py).

With OWNER_SIGNUP=open a new owner makes an account just by signing in with a
phone code or Google; staff accounts are never made that way. The account API
acts only on the caller's own rows, and deleting the account removes what the
owner added while leaving a dealer's records with the dealer.
"""

from __future__ import annotations

import random

import pytest
from sqlalchemy import text

from app.auth.phone import normalize_phone
from app.auth.signup import NEW_OWNER_NAME, own_customer_id
from app.config import settings
from app.db.session import engine

from .helpers import bearer, claims_of, make_customer, make_user, new_phone, token_for, unique_email
from .test_google_signin import google_login
from .test_phone_signin import request_code, sign_in

# Many owners sign up in this file, all from the test client's one address.
pytestmark = pytest.mark.usefixtures("no_otp_throttling")

VIN_ALPHABET = "ABCDEFGHJKLMNPRSTUVWXYZ0123456789"      # no I, O or Q


def new_vin() -> str:
    return "".join(random.choices(VIN_ALPHABET, k=17))


def new_registration() -> str:
    return f"KA{random.randint(10, 99)}Z{random.randint(1000, 9999)}"


def signed_up_owner(client, sms) -> tuple[str, str]:
    """(access token, user id) of a brand-new owner who signed up by phone."""
    r = sign_in(client, sms, new_phone())
    assert r.status_code == 200, r.text
    tok = r.json()["access_token"]
    return tok, claims_of(tok)["sub"]


def _one(sql: str, **params):
    with engine.connect() as c:
        return c.execute(text(sql), params).first()


# ── signing up by phone ────────────────────────────────────────────────────

def test_an_unknown_number_is_texted_a_code_when_sign_up_is_open(client, sms):
    phone = new_phone()
    assert request_code(client, phone).status_code == 202
    assert len(sms.codes_for(normalize_phone(phone))) == 1


def test_the_response_does_not_say_whether_the_number_was_known(client, sms):
    known = request_code(client, make_customer(new_phone())["phone"])
    unknown = request_code(client, new_phone())
    assert (known.status_code, known.json()) == (unknown.status_code, unknown.json())


def test_verifying_a_new_number_makes_an_owner_account_and_their_own_record(client, sms):
    phone = new_phone()
    r = sign_in(client, sms, phone)
    assert r.status_code == 200, r.text
    tok = r.json()["access_token"]
    user_id = claims_of(tok)["sub"]
    assert client.get("/api/auth/me", headers=bearer(tok)).status_code == 200
    row = _one("SELECT id, phone_e164, user_id, consent_push, consent_voice FROM customers "
               "WHERE user_id = :u", u=user_id)
    assert row.id == own_customer_id(user_id)
    assert row.phone_e164 == normalize_phone(phone)
    assert row.consent_push is True and row.consent_voice is False
    roles = {r[0] for r in engine.connect().execute(
        text("SELECT role FROM memberships WHERE user_id = :u"), {"u": user_id})}
    assert roles == {"vehicle_owner"}


def test_signing_in_again_with_the_same_number_reaches_the_same_account(client, sms):
    phone = new_phone()
    first = claims_of(sign_in(client, sms, phone).json()["access_token"])["sub"]
    sms.sent.clear()
    client.cookies.clear()
    second = sign_in(client, sms, phone)
    assert second.status_code == 200, second.text
    assert claims_of(second.json()["access_token"])["sub"] == first


def test_a_dealer_registered_number_links_the_dealers_record_and_makes_no_own_record(client, sms):
    c = make_customer(new_phone(), name="Ravi Kumar")
    tok = sign_in(client, sms, c["phone"]).json()["access_token"]
    user_id = claims_of(tok)["sub"]
    ids = [r[0] for r in engine.connect().execute(
        text("SELECT id FROM customers WHERE user_id = :u"), {"u": user_id})]
    assert ids == [c["id"]]
    assert client.get("/api/me/profile", headers=bearer(tok)).json()["name"] == "Ravi Kumar"


def test_a_number_outside_the_allowed_regions_is_texted_nothing(client, sms, monkeypatch):
    monkeypatch.setattr(settings, "owner_signup_regions", "US")
    phone = new_phone()                                 # an Indian number
    assert request_code(client, phone).status_code == 202
    assert sms.sent == []


def test_sign_up_closed_texts_nothing_to_an_unknown_number(client, sms, closed_signup):
    assert request_code(client, new_phone()).status_code == 202
    assert sms.sent == []


# ── signing up with Google ─────────────────────────────────────────────────

def test_a_new_google_account_becomes_an_owner_when_sign_up_is_open(client, google):
    email = unique_email("newowner")
    r = google_login(client, google.add("c", sub="g-" + email, email=email, name="Meera Iyer"))
    assert r.status_code == 200, r.text
    tok = r.json()["access_token"]
    user_id = claims_of(tok)["sub"]
    assert _one("SELECT email FROM users WHERE id = :u", u=user_id).email == email
    roles = {r[0] for r in engine.connect().execute(
        text("SELECT role FROM memberships WHERE user_id = :u"), {"u": user_id})}
    assert roles == {"vehicle_owner"}
    prof = client.get("/api/me/profile", headers=bearer(tok)).json()
    assert prof["name"] == "Meera Iyer" and prof["email"] == email and prof["phone"] is None


def test_a_google_account_with_a_staff_email_signs_in_as_that_staff_member(client, google):
    u = make_user(memberships=[("ORG-HERO", "oem_quality_engineer")])
    r = google_login(client, google.add("c", sub="g-" + u["email"], email=u["email"]))
    assert r.status_code in (200, 202), r.text      # staff may still need their second factor
    roles = {r[0] for r in engine.connect().execute(
        text("SELECT role FROM memberships WHERE user_id = :u"), {"u": u["id"]})}
    assert roles == {"oem_quality_engineer"}         # sign-up never adds an owner role to staff


# ── the profile ────────────────────────────────────────────────────────────

def test_a_new_owner_is_asked_for_their_name(client, sms):
    tok, _ = signed_up_owner(client, sms)
    prof = client.get("/api/me/profile", headers=bearer(tok)).json()
    assert prof["needs_name"] is True and prof["name"] == NEW_OWNER_NAME
    assert prof["phone"] and prof["language"] == "english"


def test_the_owner_can_change_name_language_centre_and_consents(client, sms):
    tok, user_id = signed_up_owner(client, sms)
    r = client.patch("/api/me/profile", headers=bearer(tok), json={
        "name": "Asha Verma", "language": "hindi", "preferred_centre_id": "SC-PUN-01",
        "consent_push": False, "consent_voice": True, "email": "Asha@Example.com"})
    assert r.status_code == 200, r.text
    prof = r.json()
    assert prof["name"] == "Asha Verma" and prof["needs_name"] is False
    assert prof["language"] == "hindi" and prof["preferred_centre"]["id"] == "SC-PUN-01"
    assert prof["consent_push"] is False and prof["consent_voice"] is True
    assert prof["email"] == "asha@example.com"
    assert _one("SELECT full_name FROM users WHERE id = :u", u=user_id).full_name == "Asha Verma"


@pytest.mark.parametrize("change", [{"name": ""}, {"name": "x" * 81}, {"language": "klingon"},
                                    {"preferred_centre_id": "SC-NOPE-99"}, {"email": "not-an-email"}])
def test_a_bad_profile_change_is_a_422_and_changes_nothing(client, sms, change):
    tok, _ = signed_up_owner(client, sms)
    before = client.get("/api/me/profile", headers=bearer(tok)).json()
    assert client.patch("/api/me/profile", headers=bearer(tok), json=change).status_code == 422
    assert client.get("/api/me/profile", headers=bearer(tok)).json() == before


def test_the_phone_number_cannot_be_changed_through_the_profile(client, sms):
    tok, _ = signed_up_owner(client, sms)
    before = client.get("/api/me/profile", headers=bearer(tok)).json()["phone"]
    client.patch("/api/me/profile", headers=bearer(tok), json={"phone": "+919999999999"})
    assert client.get("/api/me/profile", headers=bearer(tok)).json()["phone"] == before


# ── cars ───────────────────────────────────────────────────────────────────

def test_an_owner_adds_a_car_and_then_sees_it_in_their_fleet(client, sms):
    tok, _ = signed_up_owner(client, sms)
    vin, reg = new_vin(), new_registration()
    r = client.post("/api/me/cars", headers=bearer(tok), json={
        "vin": vin.lower(), "registration_no": reg[:4] + " " + reg[4:], "make": "Maruti Suzuki",
        "model": "Swift", "variant": "VXi", "year": 2021, "odometer_km": 23000, "city": "Pune"})
    assert r.status_code == 201, r.text
    car = r.json()
    assert car["vin"] == vin and car["registration_no"] == reg and car["added_by_you"] is True
    listed = client.get("/api/me/cars", headers=bearer(tok)).json()["cars"]
    assert [c["vin"] for c in listed] == [vin]
    fleet = client.get("/api/fleet", headers=bearer(tok)).json()
    vins = {v["vin"] for v in (fleet["vehicles"] if isinstance(fleet, dict) else fleet)}
    assert vin in vins


def test_a_car_another_owner_has_cannot_be_added_and_the_answer_does_not_say_whose(client, sms):
    tok_a, _ = signed_up_owner(client, sms)
    vin = new_vin()
    assert client.post("/api/me/cars", headers=bearer(tok_a),
                       json={"vin": vin, "make": "Tata", "model": "Nexon"}).status_code == 201
    tok_b, _ = signed_up_owner(client, sms)
    r = client.post("/api/me/cars", headers=bearer(tok_b), json={"vin": vin, "make": "Tata", "model": "Nexon"})
    assert r.status_code == 409
    assert "another owner" in r.json()["detail"]
    assert client.get("/api/me/cars", headers=bearer(tok_b)).json()["cars"] == []


def test_a_registration_number_already_in_use_is_refused(client, sms):
    tok, _ = signed_up_owner(client, sms)
    reg = new_registration()
    assert client.post("/api/me/cars", headers=bearer(tok), json={
        "vin": new_vin(), "registration_no": reg, "make": "Tata", "model": "Punch"}).status_code == 201
    r = client.post("/api/me/cars", headers=bearer(tok), json={
        "vin": new_vin(), "registration_no": reg, "make": "Tata", "model": "Punch"})
    assert r.status_code == 409


@pytest.mark.parametrize("car", [
    {"vin": "TOO-SHORT", "make": "Tata", "model": "Nexon"},
    {"vin": "1HGCM82633A00435O", "make": "Tata", "model": "Nexon"},        # an O
    {"vin": None, "make": "Tata", "model": "Nexon", "_fresh": True, "registration_no": "NOT A PLATE"},
    {"vin": None, "make": "", "model": "Nexon", "_fresh": True},
    {"vin": None, "make": "Tata", "model": "Nexon", "_fresh": True, "year": 1950},
    {"vin": None, "make": "Tata", "model": "Nexon", "_fresh": True, "odometer_km": -5},
])
def test_a_car_with_bad_details_is_a_422(client, sms, car):
    tok, _ = signed_up_owner(client, sms)
    car = dict(car)
    if car.pop("_fresh", False):
        car["vin"] = new_vin()
    assert client.post("/api/me/cars", headers=bearer(tok), json=car).status_code == 422
    assert client.get("/api/me/cars", headers=bearer(tok)).json()["cars"] == []


def test_an_owner_removes_a_car_they_added(client, sms):
    tok, _ = signed_up_owner(client, sms)
    vin = new_vin()
    client.post("/api/me/cars", headers=bearer(tok), json={"vin": vin, "make": "Kia", "model": "Seltos"})
    assert client.delete(f"/api/me/cars/{vin}", headers=bearer(tok)).status_code == 204
    assert _one("SELECT 1 FROM vehicles WHERE vin = :v", v=vin) is None


def test_an_owner_cannot_remove_someone_elses_car(client, sms):
    tok_a, _ = signed_up_owner(client, sms)
    vin = new_vin()
    client.post("/api/me/cars", headers=bearer(tok_a), json={"vin": vin, "make": "Kia", "model": "Sonet"})
    tok_b, _ = signed_up_owner(client, sms)
    assert client.delete(f"/api/me/cars/{vin}", headers=bearer(tok_b)).status_code == 404
    assert _one("SELECT 1 FROM vehicles WHERE vin = :v", v=vin) is not None


def test_a_car_the_dealer_registered_can_only_be_removed_by_the_dealer(client, sms):
    c = make_customer(new_phone())
    vin = new_vin()
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO vehicles (vin, model, oem, owner_id, odometer) "
                          "VALUES (:v, 'Creta', 'Hyundai', :o, 1000)"), {"v": vin, "o": c["id"]})
    tok = sign_in(client, sms, c["phone"]).json()["access_token"]
    cars = client.get("/api/me/cars", headers=bearer(tok)).json()["cars"]
    assert [(x["vin"], x["added_by_you"]) for x in cars] == [(vin, False)]
    assert client.delete(f"/api/me/cars/{vin}", headers=bearer(tok)).status_code == 403


# ── who may use the account API ────────────────────────────────────────────

@pytest.mark.parametrize("email", ["admin@autosaarthi.io", "soc@autosaarthi.io"])
def test_staff_have_no_owner_account_api(client, email):
    tok = token_for(client, email)
    assert client.get("/api/me/profile", headers=bearer(tok)).status_code == 403
    assert client.post("/api/me/delete", headers=bearer(tok),
                       json={"confirm": "delete my account"}).status_code == 403


def test_the_account_api_needs_a_session(client):
    assert client.get("/api/me/profile").status_code == 401


# ── deleting the account ───────────────────────────────────────────────────

def test_deleting_needs_the_exact_phrase(client, sms):
    tok, user_id = signed_up_owner(client, sms)
    assert client.post("/api/me/delete", headers=bearer(tok), json={"confirm": "yes"}).status_code == 422
    assert _one("SELECT is_active FROM users WHERE id = :u", u=user_id).is_active is True


def test_deleting_the_account_removes_the_owners_data_and_ends_every_session(client, sms):
    phone = new_phone()
    r = sign_in(client, sms, phone)
    tok = r.json()["access_token"]
    user_id = claims_of(tok)["sub"]
    vin = new_vin()
    client.post("/api/me/cars", headers=bearer(tok), json={"vin": vin, "make": "Honda", "model": "City"})

    r = client.post("/api/me/delete", headers=bearer(tok), json={"confirm": "Delete my account"})
    assert r.status_code == 200, r.text
    assert r.json()["cars_removed"] == [vin]

    assert client.get("/api/auth/me", headers=bearer(tok)).status_code in (401, 403)
    assert _one("SELECT 1 FROM vehicles WHERE vin = :v", v=vin) is None
    assert _one("SELECT 1 FROM customers WHERE user_id = :u OR id = :c",
                u=user_id, c=own_customer_id(user_id)) is None
    assert _one("SELECT 1 FROM memberships WHERE user_id = :u", u=user_id) is None
    user = _one("SELECT email, full_name, is_active FROM users WHERE id = :u", u=user_id)
    assert user.is_active is False and user.full_name == "Deleted user"
    assert normalize_phone(phone)[3:] not in user.email


def test_deleting_leaves_the_dealers_record_but_unlinks_it_and_stops_contact(client, sms):
    c = make_customer(new_phone(), name="Dealer Kept")
    tok = sign_in(client, sms, c["phone"]).json()["access_token"]
    r = client.post("/api/me/delete", headers=bearer(tok), json={"confirm": "delete my account"})
    assert r.json()["dealer_records_unlinked"] == 1
    row = _one("SELECT user_id, consent_push, consent_voice, name FROM customers WHERE id = :c", c=c["id"])
    assert row.user_id is None and row.consent_push is False and row.consent_voice is False
    assert row.name == "Dealer Kept"


def test_after_deleting_the_same_number_can_sign_up_again_as_a_new_account(client, sms):
    phone = new_phone()
    tok = sign_in(client, sms, phone).json()["access_token"]
    old = claims_of(tok)["sub"]
    client.post("/api/me/delete", headers=bearer(tok), json={"confirm": "delete my account"})
    sms.sent.clear()
    r = sign_in(client, sms, phone)
    assert r.status_code == 200, r.text
    assert claims_of(r.json()["access_token"])["sub"] != old
