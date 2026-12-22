"""
Do the simulator's healthy signals look like a real car's?

The app's models are trained on simulator output (generate_dataset.py), so how closely
that output resembles real driving bounds how far their numbers can be trusted. This
script puts the simulator next to two public real-driving datasets (see
docs/real-driving.md) for the signals they share. It reports; it changes nothing: the
simulator's settings in vehicles.yaml stay as they are, because editing them would change
the training data and every committed metrics file.

  carOBD  one Toyota Etios, 129 drives, ~2 rows/s     (RPM, speed, throttle, load, coolant, MAP, intake air, voltage)
  VED     264 petrol cars, 54 weeks, irregular rows   (RPM, speed, air flow, outside temperature)

Real rows are binned to 1 Hz and only rows with the engine turning are used. For VED, every
10th second is kept (a fixed stride, not a random sample) to bound the work; per-trip
statistics use every second. Simulator rows come from healthy runs of each drive cycle in
vehicles.yaml with the engine on.

    python ml/train/compare_real_sim.py
Writes ml/artifacts/real_vs_sim_metrics.json.
"""

from __future__ import annotations

import subprocess
import sys

import pandas as pd
import yaml

from common import ARTIFACTS, ROOT, save_json

sys.path.insert(0, str(ROOT / "simulator"))
import real_logs as rl  # noqa: E402
from replay import VehicleSim  # noqa: E402

SPEC = ROOT / "simulator" / "vehicles.yaml"
CAROBD = ROOT / "data" / "raw" / "carobd"
VED = ROOT / "data" / "raw" / "ved"
VED_WEEKS = ROOT / "data" / "raw" / "ved_extracted"
SEED = 42
SIM_TICKS = 20000          # simulated seconds per drive cycle
QUANTILES = (0.05, 0.5, 0.95)
CAROBD_SIGNALS = ["engine_rpm", "speed", "throttle_position", "engine_load", "coolant_temp",
                  "intake_manifold_pressure", "intake_air_temp", "battery_voltage"]
VED_SIGNALS = ["engine_rpm", "speed", "maf_rate", "ambient_temp"]
PAIRS = [("speed", "engine_rpm"), ("speed", "engine_load"), ("engine_rpm", "throttle_position"),
         ("speed", "maf_rate"), ("engine_rpm", "maf_rate")]


def git_commit(path) -> str | None:
    try:
        return subprocess.check_output(["git", "-C", str(path), "rev-parse", "HEAD"], text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def simulator_rows() -> pd.DataFrame:
    """Healthy runs (no degradation) of every drive cycle, engine on, one row per simulated second."""
    doc = yaml.safe_load(SPEC.read_text())
    frames = []
    for cycle in doc["drive_cycles"]:
        sim = VehicleSim.build({"vin": f"SIM-{cycle}", "drive_cycle": cycle}, doc, SEED)
        rows = [sim.tick(1.0) for _ in range(SIM_TICKS)]
        df = pd.DataFrame(rows)
        df["trip"] = cycle
        frames.append(df[df["ignition"] == "on"])
    return pd.concat(frames, ignore_index=True)


def real_carobd() -> pd.DataFrame:
    frames = []
    for f in rl.carobd_files(CAROBD):
        d = rl.resample_1hz(rl.load_carobd(f))
        frames.append(rl.running_rows(d))
    return pd.concat(frames, ignore_index=True)


def real_ved(log=print) -> tuple[pd.DataFrame, dict]:
    ice = rl.ved_ice_ids(VED)
    kept, n_rows, n_trips, cars = [], 0, 0, set()
    for i, f in enumerate(sorted(VED_WEEKS.glob("VED_*_week.csv")), 1):
        w = rl.load_ved_week(f, ice)
        run = rl.running_rows(w)
        n_rows += len(run)
        n_trips += run["trip"].nunique()
        cars |= set(run["veh_id"])
        kept.append(run[run["ts_s"] % 10 == 0])
        if i % 9 == 0:
            log(f"    VED weeks read: {i}")
    return pd.concat(kept, ignore_index=True), {"weeks": i, "running_seconds": n_rows, "trips": n_trips, "cars": len(cars)}


def band(real: pd.Series, lo: float, hi: float) -> float:
    return float(((real >= lo) & (real <= hi)).mean())


def compare(real: pd.DataFrame, sim: pd.DataFrame, signals: list[str], nominal: dict) -> dict:
    out = {}
    for s in signals:
        r = real[s].dropna()
        if r.empty:
            continue
        lo, hi = nominal[s]["nominal"]
        sm = sim[s].dropna()
        out[s] = {
            "unit": nominal[s]["unit"],
            "real": {f"p{int(q * 100):02d}": round(float(r.quantile(q)), 2) for q in QUANTILES},
            "sim": {f"p{int(q * 100):02d}": round(float(sm.quantile(q)), 2) for q in QUANTILES},
            "sim_nominal": [lo, hi],
            "real_share_inside_sim_nominal": round(band(r, lo, hi), 3),
            "real_rows": int(len(r)),
        }
    return out


def correlations(df: pd.DataFrame) -> dict:
    out = {}
    for a, b in PAIRS:
        if a in df and b in df:
            x = df[[a, b]].dropna()
            if len(x) > 100 and x[a].std() > 0 and x[b].std() > 0:
                out[f"{a} vs {b}"] = round(float(x[a].corr(x[b])), 3)
    return out


def main() -> int:
    doc = yaml.safe_load(SPEC.read_text())
    nominal = doc["signals"]
    print("simulator: healthy runs of each drive cycle")
    sim = simulator_rows()
    print(f"  {len(sim)} rows with the engine on")
    print("carOBD: 129 drives")
    co = real_carobd()
    print(f"  {len(co)} running seconds")
    print("VED: petrol cars, 54 weeks (a few minutes)")
    ved, ved_meta = real_ved()
    print(f"  {ved_meta['running_seconds']} running seconds, {ved_meta['cars']} cars, {ved_meta['trips']} trips")

    cold = float((co["coolant_temp"] < 70).mean())
    result = {
        "what": "Real driving signals beside the simulator's healthy signals; a report only, nothing is changed",
        "sources": {
            "carOBD": {"repo": "https://github.com/eron93br/carOBD", "commit": git_commit(CAROBD), "drives": len(rl.carobd_files(CAROBD)),
                       "running_seconds": int(len(co)), "vehicles": "1 (2014 Toyota Etios)"},
            "VED": {"repo": "https://github.com/gsoh/VED", "commit": git_commit(VED), "licence": "Apache-2.0", **ved_meta,
                    "note": "petrol (ICE) cars only; every 10th second kept for the quantiles"},
            "simulator": {"vehicles_yaml_seed": SEED, "ticks_per_cycle": SIM_TICKS, "cycles": list(doc["drive_cycles"]),
                          "running_seconds": int(len(sim))},
        },
        "carOBD_vs_simulator": compare(co, sim, CAROBD_SIGNALS, nominal),
        "VED_vs_simulator": compare(ved, sim, VED_SIGNALS, nominal),
        "structure": {
            "correlation_real_carOBD": correlations(co),
            "correlation_real_VED": correlations(ved),
            "correlation_simulator": correlations(sim),
            "carOBD_running_seconds_with_coolant_below_70C": round(cold, 3),
            "simulator_running_seconds_with_coolant_below_70C": round(float((sim["coolant_temp"] < 70).mean()), 3),
        },
        "not_in_real_logs": ["lub_oil_pressure", "lub_oil_temp", "fuel_pressure", "tyre_pressure", "brake_fluid_pct"],
    }
    save_json(result, ARTIFACTS / "real_vs_sim_metrics.json")

    print("\nreal p5 / p50 / p95   |  simulator p5 / p50 / p95  | real inside the simulator's nominal band")
    for name, block in (("carOBD", result["carOBD_vs_simulator"]), ("VED", result["VED_vs_simulator"])):
        for s, v in block.items():
            r, m = v["real"], v["sim"]
            print(f"  {name:6s} {s:26s} {r['p05']:8} {r['p50']:8} {r['p95']:8}  | {m['p05']:8} {m['p50']:8} {m['p95']:8}"
                  f"  | {v['real_share_inside_sim_nominal']:.0%}")
    print("structure:", result["structure"])
    print("wrote ml/artifacts/real_vs_sim_metrics.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
