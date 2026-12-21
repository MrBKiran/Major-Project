"""
AutoSaarthi — loaders for public real-driving OBD-II logs.

Turns two public datasets into the app's signal names and units, so the same
tables can be replayed through the telemetry pipeline (simulator/replay_real.py)
and compared with the simulator (ml/train/compare_real_sim.py):

  carOBD  github.com/eron93br/carOBD — one 2014 Toyota Etios, 129 drives
          (idle / city / campus / highway / long trips), 27 standard PIDs.
  VED     github.com/gsoh/VED (Apache-2.0) — 383 cars in Ann Arbor over a year;
          only the 264 petrol (ICE) cars are used, hybrids switch their engine
          off while moving.

Neither dataset has labelled failures, and neither has oil pressure, brake fluid,
tyre pressure or (carOBD) air flow. Signals a log does not carry stay NaN here and
become `null` in a telemetry row; nothing is invented to fill the gap.

This file reads data only. It has no dependency on the rest of the repo, so tests
and ml/train scripts can import it directly. VED archives and spreadsheets need
`pip install py7zr openpyxl` (not in requirements.txt: only these loaders use them).
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd

# The 15 predictive signals in simulator/vehicles.yaml and the `telemetry` table.
APP_SIGNALS = [
    "engine_rpm", "coolant_temp", "lub_oil_pressure", "lub_oil_temp", "fuel_pressure",
    "battery_voltage", "tyre_pressure", "brake_fluid_pct", "speed", "ambient_temp",
    "throttle_position", "intake_air_temp", "maf_rate", "engine_load", "intake_manifold_pressure",
]

# Physical limits (the simulator's `hard` bounds, widened for real sensors). A column
# that breaks them for more than 1% of rows has been misread, so loading stops.
PLAUSIBLE = {
    "engine_rpm": (0, 10000), "coolant_temp": (-40, 215), "battery_voltage": (0, 20),
    "speed": (0, 300), "ambient_temp": (-60, 70), "throttle_position": (0, 100),
    "intake_air_temp": (-40, 150), "maf_rate": (0, 700), "engine_load": (0, 100),
    "intake_manifold_pressure": (5, 300),
}

# ── carOBD ──────────────────────────────────────────────────────────────────
CAROBD_COLUMNS = {
    "ENGINE_RPM": "engine_rpm",
    "VEHICLE_SPEED": "speed",
    "THROTTLE": "throttle_position",
    "ENGINE_LOAD": "engine_load",
    "COOLANT_TEMPERATURE": "coolant_temp",
    "INTAKE_MANIFOLD_PRESSURE": "intake_manifold_pressure",
    "INTAKE_AIR_TEMP": "intake_air_temp",
    "CONTROL_MODULE_VOLTAGE": "battery_voltage",   # the ECU's supply voltage: battery off-engine, alternator on-engine
}
CAROBD_HEADER_FIELDS = 27
# The README says 1 Hz. The engine run-time counter (whole seconds) advances 0.489 to 0.548
# seconds per row in all 129 files (median 0.492), so rows are about 0.5 s apart.
CAROBD_SECONDS_PER_ROW = 0.492
CAROBD_KINDS = ("idle", "ufpe", "live", "drive", "long")   # idle; campus; commute; highway; long trips


def _check_plausible(df: pd.DataFrame, where: str) -> None:
    for sig, (lo, hi) in PLAUSIBLE.items():
        if sig in df:
            s = df[sig].dropna()
            if len(s) and ((s < lo) | (s > hi)).mean() > 0.01:
                raise ValueError(f"{where}: more than 1% of {sig} is outside {lo} to {hi}; "
                                 "the columns have probably been misread")


def load_carobd(path: Path | str) -> pd.DataFrame:
    """One carOBD drive → rows of app signals, about 2 per second.

    Every data row in these files ends with a comma, so it has one more field than the
    header. pandas then takes the first column as an index and shifts every value one
    column to the left (coolant would read as fuel trim and so on). `index_col=False`
    prevents that, and the header width is checked.
    """
    path = Path(path)
    raw = pd.read_csv(path, index_col=False, skipinitialspace=True)
    raw.columns = [re.sub(r"\s*\(.*\)$", "", str(c)).strip() for c in raw.columns]
    if len(raw.columns) != CAROBD_HEADER_FIELDS:
        raise ValueError(f"{path.name}: expected {CAROBD_HEADER_FIELDS} columns, found {len(raw.columns)}")
    missing = [c for c in CAROBD_COLUMNS if c not in raw.columns]
    if missing:
        raise ValueError(f"{path.name}: missing columns {missing}")
    raw = raw.dropna(how="all").reset_index(drop=True)
    out = pd.DataFrame({app: pd.to_numeric(raw[col], errors="coerce") for col, app in CAROBD_COLUMNS.items()})
    _check_plausible(out, path.name)
    out.insert(0, "ts_s", np.arange(len(out)) * CAROBD_SECONDS_PER_ROW)
    out["ignition"] = np.where(out["engine_rpm"] > 0, "on", "off")
    out["trip"] = path.stem
    out["kind"] = re.sub(r"\d+$", "", path.stem)
    out["source"] = "carOBD"
    return out


def carobd_files(root: Path | str, kinds: tuple[str, ...] = CAROBD_KINDS) -> list[Path]:
    """The drive files under `root/obdiidata` (or `root`), grouped by kind then number."""
    root = Path(root)
    base = root / "obdiidata" if (root / "obdiidata").is_dir() else root
    files = [p for p in base.glob("*.csv") if re.sub(r"\d+$", "", p.stem) in kinds]
    return sorted(files, key=lambda p: (kinds.index(re.sub(r"\d+$", "", p.stem)), int(re.search(r"\d+$", p.stem).group())))


# ── VED ─────────────────────────────────────────────────────────────────────
VED_COLUMNS = {
    "Vehicle Speed[km/h]": "speed",
    "Engine RPM[RPM]": "engine_rpm",
    "MAF[g/sec]": "maf_rate",
    "OAT[DegC]": "ambient_temp",
}
# Real signals with no app counterpart. Absolute load (PID 0x43) is not the calculated
# load (PID 0x04) the app uses, so it is kept apart rather than renamed.
VED_EXTRA = {
    "Absolute Load[%]": "absolute_load",
    "Short Term Fuel Trim Bank 1[%]": "short_fuel_trim",
    "Long Term Fuel Trim Bank 1[%]": "long_fuel_trim",
}


def load_ved_static(root: Path | str) -> pd.DataFrame:
    """Vehicle table for all 383 cars: VehId, type (ICE / HEV / PHEV / EV), class, engine."""
    data = Path(root) / "Data" if (Path(root) / "Data").is_dir() else Path(root)
    frames = []
    for name in ("VED_Static_Data_ICE&HEV.xlsx", "VED_Static_Data_PHEV&EV.xlsx"):
        df = pd.read_excel(data / name)
        # The two spreadsheets call the type column different things.
        df = df.rename(columns={"EngineType": "vehicle_type", "Vehicle Type": "vehicle_type",
                                "Vehicle Class": "vehicle_class",
                                "Engine Configuration & Displacement": "engine"})
        frames.append(df[["VehId", "vehicle_type", "vehicle_class", "engine"]])
    return pd.concat(frames, ignore_index=True)


def ved_ice_ids(root: Path | str) -> set[int]:
    st = load_ved_static(root)
    return set(st.loc[st["vehicle_type"] == "ICE", "VehId"].astype(int))


def load_ved_week(path: Path | str, veh_ids: set[int] | None = None, hold_s: int = 5) -> pd.DataFrame:
    """One VED week → 1 Hz rows of app signals, one trip at a time.

    Readings arrive irregularly (median 0.6 s apart) and each PID is read at its own
    pace, so most rows have gaps. Rows are binned to whole seconds (last reading wins)
    and a value is held for at most `hold_s` seconds, after which it is NaN again.
    """
    path = Path(path)
    cols = ["VehId", "Trip", "Timestamp(ms)", *VED_COLUMNS, *VED_EXTRA]
    raw = pd.read_csv(path, usecols=lambda c: c in cols)
    if veh_ids is not None:
        raw = raw[raw["VehId"].isin(veh_ids)]
    raw = raw.rename(columns={**VED_COLUMNS, **VED_EXTRA})
    raw["ts_s"] = (raw["Timestamp(ms)"] // 1000).astype(int)
    keep = [*VED_COLUMNS.values(), *VED_EXTRA.values()]
    for col in keep:                       # a layout without some optional signal: those readings are simply absent
        if col not in raw:
            raw[col] = np.nan
    parts = []
    for (veh, trip), g in raw.groupby(["VehId", "Trip"], sort=True):
        sec = g.groupby("ts_s")[keep].last()
        grid = sec.reindex(np.arange(sec.index.min(), sec.index.max() + 1)).ffill(limit=hold_s)
        grid.index.name = "ts_s"
        grid = grid.reset_index()
        grid["ts_s"] = grid["ts_s"] - grid["ts_s"].iloc[0]
        grid["trip"] = f"{int(veh)}-{int(trip)}"
        grid["veh_id"] = int(veh)
        parts.append(grid)
    if not parts:
        return pd.DataFrame(columns=["ts_s", *keep, "trip", "veh_id", "ignition", "source"])
    out = pd.concat(parts, ignore_index=True)
    _check_plausible(out, path.name)
    out["ignition"] = np.where(out["engine_rpm"].fillna(1) > 0, "on", "off")
    out["source"] = "VED"
    return out


# ── shared ──────────────────────────────────────────────────────────────────
def resample_1hz(df: pd.DataFrame, hold_s: int = 5) -> pd.DataFrame:
    """Bin a log to one row per second (last reading wins), holding gaps for at most `hold_s`.

    carOBD rows are about 0.5 s apart, so this keeps every second row; VED is already 1 Hz.
    """
    out = df.copy()
    out["_sec"] = np.floor(out["ts_s"]).astype(int)
    sig = [c for c in out.columns if c in APP_SIGNALS]
    meta = [c for c in out.columns if c not in sig and c not in ("ts_s", "_sec")]
    last = out.groupby("_sec").agg({**{c: "last" for c in sig}, **{c: "last" for c in meta}})
    last = last.reindex(np.arange(last.index.min(), last.index.max() + 1))
    last[sig] = last[sig].ffill(limit=hold_s)
    last[meta] = last[meta].ffill()
    last.index.name = "ts_s"
    return last.reset_index()


def running_rows(df: pd.DataFrame) -> pd.DataFrame:
    """Rows with the engine turning (RPM above zero)."""
    return df[df["engine_rpm"] > 0]
