"""
Does M4's low false-alarm rate survive a real car?

M4 (backend/app/ml/anomaly.py) learns what each health sensor should read given how hard the
engine is working, from healthy simulated vehicles, and flags windows its model cannot explain.
It is calibrated so about 2% of healthy windows alarm. That 2% is measured on simulated cars.
This script measures it on real healthy driving, using the exact scoring code the backend runs:

  A. the simulator-trained detector, applied unchanged to real drives
       carOBD  one Toyota Etios, 129 drives         (3 health sensors: RPM, coolant, battery voltage)
       VED     264 petrol cars, 54 weeks            (1 health sensor: RPM)
  B. the same method calibrated on real drives of that one car and tested on drives it never saw,
     with a constant offset added to one sensor to see how large a fault it can notice there

Only the signals a plain OBD-II reader supplies exist in these logs, so the detector is rebuilt on
those: oil pressure, fuel pressure, tyre pressure and brake fluid are not in any real log, which
means the served M4 itself cannot score a real car. No log contains a real fault, so this measures
false alarms, never detection of real wear. The "offset" tests are injected and labelled as such.

Windows: the simulator's are 180 ticks one simulated minute apart (the engine on for 18 to 139 of
them). Real logs are one reading a second, which would make neighbouring readings near-copies, so a
real window takes one reading a minute, at several start offsets, up to 180 per window.

    python ml/train/eval_real_m4.py       (needs data/raw/carobd and data/raw/ved*, see docs/real-driving.md)
Writes ml/artifacts/real_m4_metrics.json and real_m4_alarms.png.
"""

from __future__ import annotations

import contextlib
import sys
from collections import Counter
from pathlib import Path

import matplotlib
import numpy as np
import pandas as pd
import yaml

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "simulator"))
sys.path.insert(0, str(HERE))

import generate_dataset as gd  # noqa: E402
import generate_sequences as gs  # noqa: E402
import real_logs as rl  # noqa: E402
from app.ml import anomaly as A  # noqa: E402
from common import ARTIFACTS, save_json  # noqa: E402

SEED = 42
N_HEALTHY = 2000                       # simulated healthy vehicles; seeds clear of the dataset's and M4's own
SEED0 = 4_000_000
SPLIT = (0.4, 0.2, 0.4)                # train, threshold calibration, test
FALSE_ALARM_TARGET = 0.02
SPACING_S = 60                         # one reading a minute, like the simulator's ticks
WINDOW = A.MAX_RUNNING_TICKS           # 180
OFFSETS = {"carOBD": range(0, 60, 3), "VED": range(0, 60, 20)}
SIGNAL_SETS = {
    "carOBD": {"targets": ["engine_rpm", "coolant_temp", "battery_voltage"],
               "context": ["engine_load", "throttle_position", "intake_manifold_pressure", "intake_air_temp", "speed"]},
    "VED": {"targets": ["engine_rpm"], "context": ["maf_rate", "ambient_temp", "speed"]},
}
OFFSET_TESTS = {"coolant_temp": [2.0, 4.0, 10.0, 20.0], "battery_voltage": [-0.3, -0.6, -1.0]}   # a constant added to every reading


def warm(s: pd.DataFrame) -> pd.Series:
    """The engine is warm. The simulator has no cold start, and a real warm-up moves coolant by 60 C."""
    return s["coolant_temp"] >= 70


READINGS = (("all_running_readings", None), ("warm_engine_only_coolant_70C_or_more", warm))


@contextlib.contextmanager
def signal_set(name: str):
    """Point anomaly.py at the signals a real log has; put it back afterwards, whatever happens."""
    saved = A.TARGETS, A.CONTEXT
    A.TARGETS, A.CONTEXT = list(SIGNAL_SETS[name]["targets"]), list(SIGNAL_SETS[name]["context"])
    try:
        yield
    finally:
        A.TARGETS, A.CONTEXT = saved


# ── building and scoring detectors (the same steps as train_m4_anomaly.residual_detector) ──

def build_detector(train: list[pd.DataFrame], calibration: list[pd.DataFrame]) -> dict:
    pairs = [A.running_arrays(w) for w in train]
    pairs = [(c, t) for c, t in pairs if len(c) >= A.MIN_RUNNING_TICKS]
    predictor = A.fit_linear(np.vstack([c for c, _ in pairs]), np.vstack([t for _, t in pairs]))
    resid = [t - A.predict_expected(predictor, c) for c, t in pairs]
    sigma = np.vstack(resid).std(0) + 1e-9
    bundle = {"predictor": predictor, "sigma": sigma,
              "calib": A.calibrate(np.array([A.residual_stats(r, sigma) for r in resid]))}
    scores, _ = score_windows(bundle, calibration)
    bundle["threshold"] = float(np.nanpercentile(scores, 100 * (1 - FALSE_ALARM_TARGET)))
    return bundle


def score_windows(bundle: dict, windows: list[pd.DataFrame]) -> tuple[np.ndarray, np.ndarray]:
    """Score per window, and the index of the statistic behind it. NaN / -1 when too few readings to judge."""
    scores, driver = np.full(len(windows), np.nan), np.full(len(windows), -1)
    for i, w in enumerate(windows):
        ctx, tgt = A.running_arrays(w)
        if len(ctx) < A.MIN_RUNNING_TICKS:
            continue
        z = A.zscores(A.residual_stats(tgt - A.predict_expected(bundle["predictor"], ctx), bundle["sigma"]), bundle["calib"])
        scores[i], driver[i] = float(np.max(np.abs(z))), int(np.argmax(np.abs(z)))
    return scores, driver


def alarm_rate(scores: np.ndarray, threshold: float) -> dict:
    ok = ~np.isnan(scores)
    return {"windows": int(len(scores)), "scored": int(ok.sum()),
            "alarm_rate": round(float((scores[ok] > threshold).mean()), 4) if ok.any() else None}


def with_offset(windows: list[pd.DataFrame], signal: str, delta: float) -> list[pd.DataFrame]:
    out = []
    for w in windows:
        w = w.copy()
        w[signal] = w[signal] + delta
        out.append(w)
    return out


# ── windows ─────────────────────────────────────────────────────────────────

def sim_windows() -> list[pd.DataFrame]:
    doc = yaml.safe_load(gd.SPEC_PATH.read_text(encoding="utf-8"))
    cycles = list(doc["drive_cycles"])
    return [pd.DataFrame(gs.run_sequence(doc, None, 0.0, cycles[i % len(cycles)], SEED0 + i)[0], columns=gs.CHANNELS)
            for i in range(N_HEALTHY)]


def real_windows(df: pd.DataFrame, offsets, keep=None) -> list[pd.DataFrame]:
    """Windows of one drive: readings a minute apart, `offsets` seconds into the minute, up to 180 per window."""
    out = []
    for o in offsets:
        s = df[(df["ts_s"] % SPACING_S) == o].copy()
        s["ignition_on"] = (s["engine_rpm"] > 0).astype(float)
        if keep is not None:
            s = s[keep(s)]
        out += [s.iloc[i:i + WINDOW] for i in range(0, len(s), WINDOW)]
    return out


def carobd_drives() -> dict[str, pd.DataFrame]:
    root = ROOT / "data" / "raw" / "carobd"
    return {f.stem: rl.resample_1hz(rl.load_carobd(f)) for f in rl.carobd_files(root)}


# ── the three measurements ──────────────────────────────────────────────────

def names_of(drivers: np.ndarray, scores: np.ndarray, threshold: float, top: int = 4) -> dict:
    """Which statistic drove the alarms ("coolant_temp_mean_shift": the average reading is off what load explains)."""
    names = A.feature_names()
    hit = drivers[(scores > threshold) & (drivers >= 0)]
    n = max(len(hit), 1)
    return {names[k]: round(c / n, 3) for k, c in Counter(hit.tolist()).most_common(top)}


def simulator_trained(sets_data: dict) -> tuple[dict, dict]:
    sim = sim_windows()
    perm = np.random.default_rng(SEED).permutation(N_HEALTHY)
    a, b = int(SPLIT[0] * N_HEALTHY), int((SPLIT[0] + SPLIT[1]) * N_HEALTHY)
    train, cal, test = ([sim[i] for i in perm[lo:hi]] for lo, hi in ((0, a), (a, b), (b, N_HEALTHY)))
    result, bundles = {"healthy_vehicles": {"train": len(train), "calibration": len(cal), "test": len(test)}}, {}
    for name, real in sets_data.items():
        with signal_set(name):
            bundle = build_detector(train, cal)
            bundles[name] = bundle
            s_test, _ = score_windows(bundle, test)
            entry = {"threshold": round(bundle["threshold"], 3),
                     "simulator_test": alarm_rate(s_test, bundle["threshold"]),
                     "real": real(bundle)}
            entry["sensitivity_in_simulator"] = {sig: {str(d): alarm_rate(score_windows(bundle, with_offset(test, sig, d))[0],
                                                                       bundle["threshold"])["alarm_rate"] for d in ds}
                                                  for sig, ds in OFFSET_TESTS.items() if sig in SIGNAL_SETS[name]["targets"]}
            result[name] = entry
    return result, bundles


def carobd_against(drives: dict[str, pd.DataFrame]):
    def run(bundle: dict) -> dict:
        out = {}
        for label, keep in READINGS:
            scores, drivers, kinds = [], [], []
            for stem, df in drives.items():
                w = real_windows(df, OFFSETS["carOBD"], keep)
                s, d = score_windows(bundle, w)
                scores += list(s)
                drivers += list(d)
                kinds += [rl_kind(stem)] * len(w)
            sc, dr, ki = np.array(scores), np.array(drivers), np.array(kinds)
            out[label] = {**alarm_rate(sc, bundle["threshold"]),
                          "by_kind": {k: alarm_rate(sc[ki == k], bundle["threshold"]) for k in rl.CAROBD_KINDS},
                          "statistics_behind_the_alarms": names_of(dr, sc, bundle["threshold"])}
        return out
    return run


def rl_kind(stem: str) -> str:
    return stem.rstrip("0123456789")


def ved_against(log=print):
    def run(bundle: dict) -> dict:
        ice = rl.ved_ice_ids(ROOT / "data" / "raw" / "ved")
        weeks = sorted((ROOT / "data" / "raw" / "ved_extracted").glob("VED_*_week.csv"))
        per_car: dict[int, list[float]] = {}
        all_scores, all_drivers = [], []
        for i, f in enumerate(weeks, 1):
            df = rl.load_ved_week(f, ice)
            for trip, g in df.groupby("trip"):
                w = real_windows(g.reset_index(drop=True), OFFSETS["VED"])
                s, d = score_windows(bundle, w)
                all_scores += list(s)
                all_drivers += list(d)
                per_car.setdefault(int(g["veh_id"].iloc[0]), []).extend(s.tolist())
            if i % 9 == 0:
                log(f"    VED weeks scored: {i}")
        sc, dr = np.array(all_scores), np.array(all_drivers)
        car_rates = np.array([float((np.array(v)[~np.isnan(v)] > bundle["threshold"]).mean())
                              for v in per_car.values() if (~np.isnan(v)).any()])
        return {**alarm_rate(sc, bundle["threshold"]),
                "why_most_windows_are_not_scored": "fewer than 8 one-a-minute readings with RPM, speed, air flow and "
                                                   "outside temperature all present (short trips, sparse logging)",
                "cars_scored": int(len(car_rates)),
                "per_car_alarm_rate": {"median": round(float(np.median(car_rates)), 3),
                                       "p10": round(float(np.quantile(car_rates, 0.1)), 3),
                                       "p90": round(float(np.quantile(car_rates, 0.9)), 3)},
                "statistics_behind_the_alarms": names_of(dr, sc, bundle["threshold"])}
    return run


def real_calibrated(drives: dict[str, pd.DataFrame]) -> dict:
    """Fit, calibrate and test on carOBD alone, split by whole drive so no drive is in two parts."""
    stems = list(drives)
    part = {"train": [s for i, s in enumerate(stems) if i % 5 in (0, 1, 2)],
            "calibration": [s for i, s in enumerate(stems) if i % 5 == 3],
            "test": [s for i, s in enumerate(stems) if i % 5 == 4]}
    out = {"drives": {k: len(v) for k, v in part.items()}}
    for label, keep in READINGS:
        win = {k: [w for s in v for w in real_windows(drives[s], OFFSETS["carOBD"], keep)] for k, v in part.items()}
        with signal_set("carOBD"):
            bundle = build_detector(win["train"], win["calibration"])
            s_test, d_test = score_windows(bundle, win["test"])
            out[label] = {
                "windows": {k: len(v) for k, v in win.items()},
                "threshold": round(bundle["threshold"], 3),
                "healthy_residual_spread": {t: round(float(v), 3) for t, v in zip(A.TARGETS, bundle["sigma"])},
                "held_out_drives": alarm_rate(s_test, bundle["threshold"]),
                "statistics_behind_the_alarms": names_of(d_test, s_test, bundle["threshold"]),
                "constant_offset_detection": {sig: {str(d): alarm_rate(score_windows(bundle, with_offset(win["test"], sig, d))[0],
                                                                    bundle["threshold"])["alarm_rate"] for d in ds}
                                               for sig, ds in OFFSET_TESTS.items()}}
    return out


def chart(result: dict) -> None:
    sim, rc = result["simulator_trained"], result["real_calibrated_carOBD"]
    rows = [("Simulator-trained, on held-out simulated cars\n(where M4's 2% is measured)", sim["carOBD"]["simulator_test"]["alarm_rate"], "#4a6fa5"),
            ("Simulator-trained, on the real Etios", sim["carOBD"]["real"]["all_running_readings"]["alarm_rate"], "#c0392b"),
            ("Simulator-trained, on the real Etios,\nwarm engine only", sim["carOBD"]["real"]["warm_engine_only_coolant_70C_or_more"]["alarm_rate"], "#c0392b"),
            ("Simulator-trained, on 84 real VED cars\n(RPM only)", sim["VED"]["real"]["alarm_rate"], "#c0392b"),
            ("Calibrated on the Etios, on its\n25 unseen drives", rc["all_running_readings"]["held_out_drives"]["alarm_rate"], "#4a6fa5"),
            ("Calibrated on the Etios, on its\nunseen drives, warm engine only", rc["warm_engine_only_coolant_70C_or_more"]["held_out_drives"]["alarm_rate"], "#4a6fa5")]
    fig, ax = plt.subplots(figsize=(8.5, 4.6))
    y = np.arange(len(rows))[::-1]
    ax.barh(y, [r[1] * 100 for r in rows], color=[r[2] for r in rows], height=0.6)
    for yi, (_, v, _) in zip(y, rows):
        ax.text(v * 100 + 1.2, yi, f"{v:.1%}", va="center", fontsize=9.5)
    ax.axvline(100 * FALSE_ALARM_TARGET, color="#555", lw=1, ls="--")
    ax.set_yticks(y, [r[0] for r in rows], fontsize=9)
    ax.set_xlim(0, 115)
    ax.set_xlabel("healthy windows flagged as anomalous (%)    dashed line: the 2% target")
    ax.set_title("False alarms on healthy driving: simulated cars versus real ones", fontsize=10.5)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    fig.tight_layout()
    fig.savefig(ARTIFACTS / "real_m4_alarms.png", dpi=140)
    plt.close(fig)


def main() -> int:
    print("carOBD: loading 129 drives")
    drives = carobd_drives()
    print("simulator-trained detectors, applied to real drives (VED takes a few minutes)")
    sim_part, _ = simulator_trained({"carOBD": carobd_against(drives), "VED": ved_against()})
    print("calibrating on the Etios alone")
    result = {
        "what": "False alarms of an M4-style detector on real healthy driving; no real fault exists in these logs",
        "method": {"window_ticks": WINDOW, "reading_spacing_s": SPACING_S, "false_alarm_target": FALSE_ALARM_TARGET,
                   "expected_reading_model": "linear (the model M4 serves)", "scoring": "backend/app/ml/anomaly.py, unchanged",
                   "offsets_s": {k: list(v) for k, v in OFFSETS.items()}, "signal_sets": SIGNAL_SETS},
        "simulator_trained": sim_part,
        "real_calibrated_carOBD": real_calibrated(drives),
        "not_in_any_real_log": ["lub_oil_pressure", "lub_oil_temp", "fuel_pressure", "tyre_pressure", "brake_fluid_pct"],
    }
    save_json(result, ARTIFACTS / "real_m4_metrics.json")
    chart(result)
    sim = result["simulator_trained"]
    print(f"\nsimulator-trained, simulator test : {sim['carOBD']['simulator_test']['alarm_rate']:.1%} alarm")
    for k, v in sim["carOBD"]["real"].items():
        print(f"  real Etios, {k}: {v['alarm_rate']:.1%} of {v['scored']} windows")
    print(f"  real VED (RPM only): {sim['VED']['real']['alarm_rate']:.1%} of {sim['VED']['real']['scored']} windows")
    for k, v in result["real_calibrated_carOBD"].items():
        if k != "drives":
            print(f"calibrated on the Etios ({k}), held-out drives: {v['held_out_drives']['alarm_rate']:.1%} "
                  f"of {v['held_out_drives']['scored']} windows; offsets caught: {v['constant_offset_detection']}")
    print("wrote ml/artifacts/real_m4_metrics.json and real_m4_alarms.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
