"""
AutoSaarthi — put a replayed real car on the fleet dashboard.

The dashboard lists rows in `vehicles`, so a car replayed from a public log by
simulator/replay_real.py is invisible there, however much telemetry it sends,
until it has one. This adds that row, with a placeholder owner whose preferred
centre decides which dealer group sees the car (the platform admin sees it
anyway). docs/real-driving.md walks through the whole demo.

It is opt-in and separate from seed(): the demo's ten vehicles, and everything
that counts them, stay as they are until someone runs this.

Run:  cd backend && python -m app.db.real_cars                   # REAL-CAROBD-01
      cd backend && python -m app.db.real_cars --source ved      # REAL-VED-01
      cd backend && python -m app.db.real_cars --remove          # take it off again
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys

from sqlalchemy import text

from app.db.models import Customer, ServiceCenter, Vehicle
from app.db.session import SessionLocal

# What is known about each source's car. carOBD is one 2014 Toyota Etios; VED's
# cars are anonymised, so only the fuel type is known.
SOURCES = {
    "carobd": {"vin": "REAL-CAROBD-01", "model": "Etios", "oem": "Toyota",
               "variant": "Real drive replayed (carOBD)"},
    "ved": {"vin": "REAL-VED-01", "model": "Petrol car", "oem": None,
            "variant": "Real drive replayed (VED)"},
}
DEFAULT_CENTRE = "SC-PUN-01"
OWNER_NAME = "Public dataset (no owner)"

# The same rule simulator/replay_real.py applies to --vin, so any car it can
# publish as can be registered here.
VIN_OK = re.compile(r"^[A-Za-z0-9_-]{1,17}$")

# Tables that point at a vehicle by VIN, cleared before the vehicle itself.
_VIN_TABLES = ("appointments", "predictions", "maintenance_history")


def owner_id(vin: str) -> str:
    """The placeholder owner's id: stable per VIN, and short enough for customers.id (16)."""
    return "CUST-RC-" + hashlib.sha1(vin.encode()).hexdigest()[:8]


def is_replayed(vin: str, owner: str | None) -> bool:
    """Whether a vehicle row is a replayed real car registered here: its owner is the placeholder."""
    return owner is not None and owner == owner_id(vin)


def register(session, *, source: str = "carobd", vin: str | None = None,
             centre: str = DEFAULT_CENTRE) -> dict:
    """Add (or refresh) a replayed real car and its placeholder owner. Safe to run twice."""
    if source not in SOURCES:
        raise ValueError(f"source must be one of {sorted(SOURCES)}, not {source!r}")
    car = SOURCES[source]
    vin = vin or car["vin"]
    if not VIN_OK.match(vin):
        raise ValueError(f"vin {vin!r} must be 1 to 17 letters, digits, '-' or '_'")
    if session.get(ServiceCenter, centre) is None:
        raise ValueError(f"no service centre {centre!r}; run `python -m app.db.seed` first")
    existing = session.get(Vehicle, vin)
    if existing is not None and not is_replayed(vin, existing.owner_id):
        # Never repurpose a demo vehicle (or anyone's car) as a replayed one.
        raise ValueError(f"{vin} is already a different vehicle; choose another --vin")

    cust = owner_id(vin)
    session.merge(Customer(
        id=cust, name=OWNER_NAME, phone=None, email=None, language="english",
        pref_center_id=centre,
        # Nobody to call or notify: the logs come from a public dataset.
        consent_voice=False, consent_push=False,
    ))
    session.merge(Vehicle(
        vin=vin, model=car["model"], variant=car["variant"], oem=car["oem"],
        mfg_date=None, batch_id=None, plant=None,   # no batch: RCA cohorts skip it
        owner_id=cust, odometer=0, city=None,       # not in the logs
        drive_cycle=None,
    ))
    session.commit()
    return {"vin": vin, "source": source, "owner_id": cust, "centre": centre}


def remove(session, vin: str) -> bool:
    """Take a replayed car off again: its vehicle, owner, predictions and bookings.

    Its telemetry stays (replaying again recreates it anyway). Refuses any vehicle
    this module did not register.
    """
    v = session.get(Vehicle, vin)
    if v is None:
        return False
    if not is_replayed(vin, v.owner_id):
        raise ValueError(f"{vin} was not registered by app.db.real_cars; refusing to remove it")
    for table in _VIN_TABLES:
        session.execute(text(f"DELETE FROM {table} WHERE vin = :v"), {"v": vin})
    session.delete(v)
    session.flush()
    c = session.get(Customer, owner_id(vin))
    if c is not None:
        session.delete(c)
    session.commit()
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Put a replayed real car on the fleet dashboard.")
    ap.add_argument("--source", choices=sorted(SOURCES), default="carobd")
    ap.add_argument("--vin", default=None,
                    help="the VIN given to simulator/replay_real.py (default: the source's own)")
    ap.add_argument("--centre", default=DEFAULT_CENTRE,
                    help="the placeholder owner's preferred centre, which decides the dealer group "
                         f"that sees the car (default {DEFAULT_CENTRE}, Western Auto)")
    ap.add_argument("--remove", action="store_true", help="take the car off the dashboard again")
    args = ap.parse_args(argv)
    vin = args.vin or SOURCES[args.source]["vin"]

    try:
        with SessionLocal() as session:
            if args.remove:
                gone = remove(session, vin)
                print(f"[real-cars] {vin} removed" if gone else f"[real-cars] {vin} was not registered")
                return 0
            r = register(session, source=args.source, vin=vin, centre=args.centre)
    except ValueError as e:
        print(f"[real-cars] {e}", file=sys.stderr)
        return 2
    print(f"[real-cars] {r['vin']} registered ({r['source']}), visible to {r['centre']}'s dealer "
          f"group and the platform admin. Replay it with:\n"
          f"  python simulator/replay_real.py --source {r['source']} --vin {r['vin']} ...")
    return 0


if __name__ == "__main__":
    sys.exit(main())
