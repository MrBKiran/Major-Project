"""
AutoSaarthi: replay a real logged drive through the telemetry feed.

The simulator (replay.py) publishes made-up drives to MQTT `fleet/{vin}/telemetry`. This
publishes a drive recorded from a real car to the same topic, in the same row format, so the
backend, dashboard and phone app handle it exactly as they handle simulator rows. It is a
replay of a public dataset, not a live car: every row carries `source` ("replay:carOBD/drive12.csv")
and `real_data: true` so nothing downstream can mistake it for live data.

  carOBD  one Toyota Etios, https://github.com/eron93br/carOBD          --source carobd --file drive12
  VED     264 petrol cars, https://github.com/gsoh/VED (Apache-2.0)     --source ved --week VED_180321_week.csv

Signals the log does not carry (oil pressure, brake fluid, tyre pressure and, for carOBD,
air flow) are sent as null, never invented. Gear and the park brake are not in the logs
either, so a stopped car reads as STOPPED_BRIEF, the cautious state, never PARKED.

Usage (data goes in data/raw/, see docs/real-driving.md)
    python simulator/replay_real.py --source carobd --list
    python simulator/replay_real.py --source carobd --file drive12 --no-mqtt --ticks 20
    python simulator/replay_real.py --source carobd --file drive12 --vin REAL-CAROBD-01 --speedup 10
    python simulator/replay_real.py --source ved --week VED_180321_week.csv --list
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
from pathlib import Path
from typing import Callable, Iterator

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import real_logs as rl  # noqa: E402
from replay import derive_drive_state  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATA_RAW = ROOT / "data" / "raw"
VIN_OK = re.compile(r"^[A-Za-z0-9_-]{1,17}$")   # the telemetry table keeps 17 characters; no "/", "+" or "#" in an MQTT topic


def _number(v) -> float | None:
    """A JSON-safe number, or None for a gap (NaN, missing, not a number)."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return round(f, 3) if math.isfinite(f) else None


def make_row(rec: dict, *, vin: str, source: str, ts: float) -> dict:
    """One logged second as a telemetry row in the simulator's format."""
    row = {s: _number(rec.get(s)) for s in rl.APP_SIGNALS}
    running = (row["engine_rpm"] or 0) > 0
    row.update({
        "vin": vin,
        "ts": ts,
        "sim_seconds": _number(rec.get("ts_s")),    # seconds into the logged drive
        "odometer_km": None,        # not in the logs; the backend reads the odometer from the vehicle record
        "gear": None,
        "ignition": "on" if running else "off",
        "park_brake": None,
        "occupant_present": None,
        "seatbelt_driver": None,
        "ambient_lux": None,
        "dtc_codes": [],            # neither dataset records a fault-code list
        "_progress": None,          # the simulator's hidden wear, which a real car does not have
        "_degradation": None,
        "source": source,
        "real_data": True,
    })
    row["drive_state"] = derive_drive_state(row)
    return row


def replay_rows(df: pd.DataFrame, *, vin: str, source: str,
                clock: Callable[[], float] = time.time) -> Iterator[dict]:
    """Rows for a one-hertz log, each stamped with the clock at the moment it is made."""
    for rec in df.to_dict("records"):
        yield make_row(rec, vin=vin, source=source, ts=clock())


def run(rows: Iterator[dict], sink: Callable[[dict], None], *, speedup: float = 1.0,
        ticks: int | None = None, sleep: Callable[[float], None] = time.sleep) -> int:
    """Send rows one at a time, `1/speedup` seconds apart. Returns how many were sent."""
    if not speedup > 0:
        raise ValueError("speedup must be greater than 0")
    interval, sent = 1.0 / speedup, 0
    for row in rows:
        if ticks is not None and sent >= ticks:
            break
        t0 = time.perf_counter()
        sink(row)
        sent += 1
        sleep(max(0.0, interval - (time.perf_counter() - t0)))
    return sent


# ── choosing a drive ─────────────────────────────────────────────────────────

def load_carobd_drive(root: Path, name: str) -> tuple[pd.DataFrame, str]:
    """A carOBD drive by name ("drive12" or "drive12.csv"), at one row per second."""
    files = {f.stem: f for f in rl.carobd_files(root)}
    key = Path(name).stem
    if key not in files:
        raise ValueError(f"no carOBD drive called {name!r}; {len(files)} found under {root} "
                         f"(try --list), for example {', '.join(list(files)[:4])}")
    return rl.resample_1hz(rl.load_carobd(files[key])), f"replay:carOBD/{files[key].name}"


def load_ved_trip(weeks: Path, ved_root: Path, week: str, trip: str | None) -> tuple[pd.DataFrame, str]:
    """A VED trip ("VehId-Trip", for example "10-3"); by default the longest petrol-car trip in that week."""
    path = weeks / Path(week).name
    if not path.is_file():
        raise ValueError(f"no VED week file {week!r} under {weeks}")
    df = rl.load_ved_week(path, rl.ved_ice_ids(ved_root))
    if df.empty:
        raise ValueError(f"{path.name} holds no petrol-car trips")
    if trip is None:
        trip = df.groupby("trip").size().idxmax()
    one = df[df["trip"] == trip]
    if one.empty:
        raise ValueError(f"no trip {trip!r} in {path.name}; for example {', '.join(df['trip'].unique()[:4])}")
    return one.reset_index(drop=True), f"replay:VED/{path.name}/{trip}"


def list_choices(args, data_raw: Path) -> None:
    if args.source == "carobd":
        files = rl.carobd_files(data_raw / "carobd")
        print(f"{len(files)} carOBD drives; use --file NAME")
        for f in files:
            print("  ", f.stem)
    else:
        weeks = data_raw / "ved_extracted"
        if not args.week:
            names = sorted(p.name for p in weeks.glob("VED_*_week.csv"))
            print(f"{len(names)} VED week files; use --week NAME, for example:")
            for n in names[:5]:
                print("  ", n)
            return
        df = rl.load_ved_week(weeks / Path(args.week).name, rl.ved_ice_ids(data_raw / "ved"))
        longest = df.groupby("trip").size().sort_values(ascending=False).head(10)
        print(f"longest petrol-car trips in {args.week}; use --trip ID")
        for trip, n in longest.items():
            print(f"   {trip:>10}  {n} s")


# ── sinks ────────────────────────────────────────────────────────────────────

def _cell(v, width: int, places: int = 1) -> str:
    return f"{v:>{width}.{places}f}" if v is not None else f"{'-':>{width}}"


def stdout_sink(as_json: bool = False) -> Callable[[dict], None]:
    """Print rows. The simulator's own printer formats every signal as a number, so it
    would fail on the gaps a real log has; this one shows a gap as a dash."""
    def send(row: dict) -> None:
        if as_json:
            print(json.dumps(row))
            return
        print(f"{row['vin']:<17} {row['drive_state']:<13} t={_cell(row['sim_seconds'], 6, 0)}s "
              f"speed {_cell(row['speed'], 5)}  rpm {_cell(row['engine_rpm'], 6, 0)}  "
              f"coolant {_cell(row['coolant_temp'], 5)}  volts {_cell(row['battery_voltage'], 5)}  "
              f"[{row['source']}]")
    return send


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Replay a real logged drive as AutoSaarthi telemetry")
    ap.add_argument("--source", choices=["carobd", "ved"], required=True)
    ap.add_argument("--file", help="carOBD drive, for example drive12")
    ap.add_argument("--week", help="VED weekly file, for example VED_180321_week.csv")
    ap.add_argument("--trip", help="VED trip as VehId-Trip (default: the week's longest petrol-car trip)")
    ap.add_argument("--vin", help="ID the rows are published under (default REAL-CAROBD-01 or REAL-VED-01)")
    ap.add_argument("--speedup", type=float, default=1.0, help="1 = real time; 10 = ten logged seconds per second")
    ap.add_argument("--ticks", type=int, default=None, help="stop after N rows")
    ap.add_argument("--no-mqtt", action="store_true", help="print rows instead of publishing")
    ap.add_argument("--json", action="store_true", help="with --no-mqtt, print raw JSON")
    ap.add_argument("--list", action="store_true", help="list the drives (or trips) to choose from, then exit")
    ap.add_argument("--data-root", type=Path, default=DATA_RAW, help="folder holding carobd/, ved/, ved_extracted/")
    ap.add_argument("--host", default=None)
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--prefix", default=None)
    args = ap.parse_args(argv)

    try:
        if args.list:
            list_choices(args, args.data_root)
            return 0
        vin = args.vin if args.vin is not None else ("REAL-CAROBD-01" if args.source == "carobd" else "REAL-VED-01")
        if not VIN_OK.match(vin):
            raise ValueError(f"--vin {vin!r} must be 1 to 17 letters, digits, '-' or '_'")
        if args.speedup <= 0:
            raise ValueError("--speedup must be greater than 0")
        if args.source == "carobd":
            if not args.file:
                raise ValueError("--source carobd needs --file (see --list)")
            df, source = load_carobd_drive(args.data_root / "carobd", args.file)
        else:
            if not args.week:
                raise ValueError("--source ved needs --week (see --list)")
            df, source = load_ved_trip(args.data_root / "ved_extracted", args.data_root / "ved", args.week, args.trip)
    except (ValueError, OSError) as e:
        print(f"[replay-real] {e}", file=sys.stderr)
        return 2

    if args.no_mqtt:
        sink = stdout_sink(args.json)
    else:
        from replay import _env, mqtt_sink  # needs paho-mqtt; imported only when publishing
        # _env also reads the project's .env, so this publishes to the broker ingest listens on.
        sink = mqtt_sink(args.host or _env("MQTT_HOST", "localhost"),
                          args.port or int(_env("MQTT_PORT", "1883")),
                          args.prefix or _env("MQTT_TOPIC_PREFIX", "fleet"))
    print(f"[replay-real] {source}: {len(df)} s of a real drive, published as {vin}, x{args.speedup:g}")
    try:
        sent = run(replay_rows(df, vin=vin, source=source), sink, speedup=args.speedup, ticks=args.ticks)
    except KeyboardInterrupt:
        sent = -1
    print(f"[replay-real] stopped after {sent if sent >= 0 else 'an interrupt'} rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
