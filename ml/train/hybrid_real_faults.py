"""
Hybrid data: real healthy driving with the simulator's faults added on top.

No public driving log contains a labelled failure of the parts AutoSaarthi predicts, and the
simulator's healthy driving does not look like a real car's (docs/real-driving.md: lower RPM, cold
starts, a lower charging voltage). So this builds a third kind of training data:

  real   every reading comes from a real drive: carOBD's Toyota Etios, 129 drives, one reading a
         second, cut into five-minute windows of the engine running
  fault  the simulator's own fault model (simulator/vehicles.yaml, applied with replay._curve,
         exactly as VehicleSim.tick applies it) is added to those readings, at a known wear level

Only the faults a plain OBD-II reader can see are added: water-pump wear (coolant drifts up, RPM
gets noisier), battery sulphation (voltage drops) and injector fouling (RPM gets noisier). Brake
pads and the oil pump only move signals a reader does not report (brake fluid, oil pressure), and
the fuel-pressure and oil-temperature parts of the other faults are dropped for the same reason.

The script then asks whether that is worth it. Three classifiers with the same features and
settings are tested on the same held-out real drives (never seen in training, faults added):

  simulator-only   trained on simulated windows, the way the app's models are trained now
  hybrid           trained on real windows of other drives, faults added
  combined         trained on both

The faults are still simulated. The results say how well each kind of training separates the
simulator's fault patterns from real driving noise, not how any model does on a real failing car.

    python ml/train/hybrid_real_faults.py        (needs data/raw/carobd, see docs/real-driving.md)
Writes data/hybrid/carobd_hybrid_windows.csv (git-ignored: derived from carOBD),
ml/artifacts/hybrid_metrics.json and ml/artifacts/hybrid_recall.png.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import matplotlib
import numpy as np
import pandas as pd
import yaml
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import balanced_accuracy_score, confusion_matrix
from sklearn.model_selection import GroupKFold

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "simulator"))
sys.path.insert(0, str(HERE))

import generate_dataset as gd  # noqa: E402
import real_logs as rl  # noqa: E402
from common import ARTIFACTS, save_json  # noqa: E402
from replay import VehicleSim, _curve  # noqa: E402

CAROBD = ROOT / "data" / "raw" / "carobd"
OUT_DATA = ROOT / "data" / "hybrid" / "carobd_hybrid_windows.csv"

SEED = 42
WINDOW_S = 300                 # five minutes of the engine running, one reading a second
TRAIN_STRIDE_S = 150           # training windows overlap by half; test windows do not
TEST_STRIDE_S = 300
TRAIN_VARIANTS_PER_FAULT = 2   # per training window: the window as recorded, plus 2 wear levels per fault
EARLY = (gd.ACTIONABLE_PROGRESS, 0.5)
LATE = (0.5, 0.97)
ALARM_BUDGET = 0.05            # share of healthy windows each model may alarm on, set on its training drives
SIM_TEST_WINDOWS = 150         # simulated test windows, to show how the simulator-only model does at home

# What carOBD records, in the app's names. These are the only signals any window has.
SIGNALS = ["engine_rpm", "coolant_temp", "battery_voltage", "engine_load", "throttle_position",
           "intake_manifold_pressure", "intake_air_temp", "speed"]
# The steps an OBD-II reader reports in (checked against carOBD: RPM in quarters, whole degrees,
# millivolts, whole km/h and kPa). A changed reading is rounded back onto its step, so a 0.4 °C
# drift stays invisible to a sensor that reads whole degrees, as it would on a real car.
RESOLUTION = {"engine_rpm": 0.25, "coolant_temp": 1.0, "battery_voltage": 0.001,
              "speed": 1.0, "intake_manifold_pressure": 1.0, "intake_air_temp": 1.0}

MODEL_PARAMS = {"max_iter": 300, "learning_rate": 0.1, "max_leaf_nodes": 31,
                "early_stopping": False, "class_weight": "balanced", "random_state": SEED}


# ── the fault model, read from the simulator ────────────────────────────────
def load_doc() -> dict:
    return yaml.safe_load(gd.SPEC_PATH.read_text(encoding="utf-8"))


def visible_drivers(doc: dict, degradation: str, signals=SIGNALS) -> dict:
    """The fault's drivers on signals a real log has; the rest cannot be added to real data."""
    drivers = doc["degradations"][degradation]["drivers"]
    return {s: d for s, d in drivers.items() if s in signals}


def visible_faults(doc: dict, signals=SIGNALS) -> list[str]:
    """Faults with at least one visible driver, in the yaml's order."""
    return [name for name in doc["degradations"] if visible_drivers(doc, name, signals)]


def label_for(doc: dict, degradation: str | None, progress: float) -> str:
    """The training set's rule: a fault below the actionable wear level is labelled healthy."""
    if not degradation or progress < gd.ACTIONABLE_PROGRESS:
        return "none"
    return doc["degradations"][degradation]["component"]


def classes(doc: dict) -> list[str]:
    return ["none", *[doc["degradations"][f]["component"] for f in visible_faults(doc)]]


def quantize(values: np.ndarray, signal: str) -> np.ndarray:
    step = RESOLUTION.get(signal)
    return values if step is None else np.round(values / step) * step


def transplant(window: pd.DataFrame, doc: dict, degradation: str, progress: float,
               rng: np.random.Generator) -> pd.DataFrame:
    """Add one fault, at wear level `progress`, to a window of real readings.

    Mirrors VehicleSim.tick: a ramp adds `from + (to - from) * _curve(curve, progress)`; a variance
    driver multiplies the signal's noise by 1 + (factor - 1) * progress. A real reading already
    carries its own noise, so the variance driver adds the difference: independent noise with
    standard deviation noise * sqrt(mult² - 1), which raises the variance exactly as the simulator
    does. Results are clipped to the signal's hard limits and rounded to the reader's step.
    """
    out = window.copy()
    for signal, d in visible_drivers(doc, degradation).items():
        spec = doc["signals"][signal]
        values = out[signal].to_numpy(dtype=float)
        if d.get("mode") == "ramp":
            start = float(d.get("from", 0.0))
            values = values + start + (float(d["to"]) - start) * _curve(d.get("curve", "linear"), progress)
        elif d.get("mode") == "variance":
            mult = 1.0 + (float(d.get("factor", 1.0)) - 1.0) * progress
            sd = float(spec["noise"]) * math.sqrt(max(mult * mult - 1.0, 0.0))
            values = values + rng.normal(0.0, sd, len(values))
        else:
            continue
        lo, hi = spec["hard"]
        out[signal] = quantize(np.clip(values, lo, hi), signal)
    return out


# ── windows ─────────────────────────────────────────────────────────────────
def split_drives(names: list[str]) -> dict[str, str]:
    """Train on 3 drives in 5, test on the other 2 (by position in carobd_files order)."""
    return {n: ("train" if i % 5 in (0, 1, 2) else "test") for i, n in enumerate(names)}


def windows(drive: pd.DataFrame, stride_s: int, length_s: int = WINDOW_S) -> list[pd.DataFrame]:
    """Consecutive running seconds of one drive, cut into windows. A stall starts a new stretch."""
    run = drive.sort_values("ts_s").reset_index(drop=True)
    stretch = (run["ts_s"].diff() != 1).cumsum()
    out = []
    for _, part in run.groupby(stretch):
        for start in range(0, len(part) - length_s + 1, stride_s):
            out.append(part.iloc[start:start + length_s].reset_index(drop=True))
    return out


def features(w: pd.DataFrame) -> dict:
    """What a classifier sees of a window: levels, spread and a few fault-shaped summaries."""
    f = {}
    for s in SIGNALS:
        v = w[s].to_numpy(dtype=float)
        f[f"{s}_mean"] = float(np.mean(v))
        f[f"{s}_std"] = float(np.std(v))
        f[f"{s}_p10"] = float(np.quantile(v, 0.1))
        f[f"{s}_p90"] = float(np.quantile(v, 0.9))
    rpm = w["engine_rpm"].to_numpy(dtype=float)
    idle = w["speed"].to_numpy(dtype=float) < 1
    f["rpm_jitter"] = float(np.std(np.diff(rpm)))
    f["idle_rpm_std"] = float(np.std(rpm[idle])) if idle.sum() >= 20 else float("nan")
    coolant = w["coolant_temp"].to_numpy(dtype=float)
    f["coolant_max"] = float(np.max(coolant))
    f["coolant_slope_per_min"] = float(np.polyfit(np.arange(len(coolant)) / 60.0, coolant, 1)[0])
    f["cold_share"] = float(np.mean(coolant < 70))
    return f


FEATURES = list(features(pd.DataFrame({s: np.zeros(WINDOW_S) for s in SIGNALS})).keys())


def wear_levels(rng: np.random.Generator, split: str) -> list[tuple[str, float]]:
    """(variant, progress) pairs per fault: two random levels to train on, one early and one late to test."""
    if split == "train":
        return [("train", float(rng.uniform(0.0, LATE[1]))) for _ in range(TRAIN_VARIANTS_PER_FAULT)]
    return [("early", float(rng.uniform(*EARLY))), ("late", float(rng.uniform(*LATE)))]


def variants(window: pd.DataFrame, doc: dict, split: str, rng: np.random.Generator):
    """The window as recorded, then each visible fault at its wear levels."""
    yield "healthy", None, 0.0, window
    for fault in visible_faults(doc):
        for variant, progress in wear_levels(rng, split):
            yield variant, fault, progress, transplant(window, doc, fault, progress, rng)


def hybrid_rows(drives: dict[str, pd.DataFrame], doc: dict) -> pd.DataFrame:
    split = split_drives(list(drives))
    rows = []
    for d_idx, (name, drive) in enumerate(drives.items()):
        stride = TRAIN_STRIDE_S if split[name] == "train" else TEST_STRIDE_S
        for w_idx, w in enumerate(windows(drive, stride)):
            rng = np.random.default_rng([SEED, d_idx, w_idx])
            for variant, fault, progress, data in variants(w, doc, split[name], rng):
                rows.append({"source": "carOBD+simulated fault" if fault else "carOBD",
                             "split": split[name], "drive": name, "kind": str(w["kind"].iloc[0]),
                             "start_s": int(w["ts_s"].iloc[0]), "variant": variant,
                             "degradation": fault or "none", "progress": round(progress, 4),
                             "label": label_for(doc, fault, progress), **features(data)})
    return pd.DataFrame(rows)


# ── simulated windows, for the simulator-only model ─────────────────────────
def sim_window(doc: dict, degradation: str | None, progress: float, cycle: str, seed: int) -> pd.DataFrame:
    """The first WINDOW_S consecutive seconds with the engine on, at one tick a second.

    Wear moves by under 0.01 over a window (horizons are weeks), so `progress` holds throughout.
    Readings are rounded to the reader's steps, like the real ones.
    """
    spec = {"vin": f"HYB-{seed}", "drive_cycle": cycle}
    if degradation:
        spec["arc"] = {"degradation": degradation, "progress_at_t0": progress}
    sim = VehicleSim.build(spec, doc, seed=seed)
    run = []
    for _ in range(20_000):
        r = sim.tick(1.0)
        if r["ignition"] == "on":
            run.append(r)
        else:
            run.clear()
        if len(run) == WINDOW_S:
            df = pd.DataFrame(run)[SIGNALS].astype(float)
            for s in SIGNALS:
                df[s] = quantize(df[s].to_numpy(), s)
            return df
    raise RuntimeError(f"{cycle}: engine never ran {WINDOW_S} s in a row")


def sim_rows(doc: dict, n_windows: int, split: str, seed0: int) -> pd.DataFrame:
    cycles = list(doc["drive_cycles"])
    rows = []
    for i in range(n_windows):
        rng = np.random.default_rng([SEED, seed0, i])
        cycle = cycles[i % len(cycles)]
        plan = [("healthy", None, 0.0)] + [(v, f, p) for f in visible_faults(doc) for v, p in wear_levels(rng, split)]
        for j, (variant, fault, progress) in enumerate(plan):
            w = sim_window(doc, fault, progress, cycle, seed0 + i * 16 + j)
            rows.append({"source": "simulator", "split": split, "drive": f"sim-{seed0 + i}", "kind": cycle,
                         "start_s": 0, "variant": variant, "degradation": fault or "none",
                         "progress": round(progress, 4), "label": label_for(doc, fault, progress), **features(w)})
    return pd.DataFrame(rows)


# ── evaluation ──────────────────────────────────────────────────────────────
def fit(train: pd.DataFrame, labels=None) -> HistGradientBoostingClassifier:
    model = HistGradientBoostingClassifier(**MODEL_PARAMS)
    return model.fit(train[FEATURES], train["label"] if labels is None else labels)


def none_proba(model, rows: pd.DataFrame) -> np.ndarray:
    return model.predict_proba(rows[FEATURES])[:, list(model.classes_).index("none")]


def alarm_threshold(train: pd.DataFrame, labels: np.ndarray) -> float:
    """P(healthy) below which a window alarms, so ALARM_BUDGET of healthy training windows would.

    Set from out-of-fold predictions, five folds grouped by drive, on the model's own training
    data only: the held-out test drives play no part.
    """
    oof = np.empty(len(train))
    for tr, va in GroupKFold(n_splits=5).split(train, labels, train["drive"]):
        oof[va] = none_proba(fit(train.iloc[tr], labels[tr]), train.iloc[va])
    healthy = (train["variant"] == "healthy").to_numpy()
    return float(np.quantile(oof[healthy], ALARM_BUDGET))


def predict(model, rows: pd.DataFrame, threshold: float | None = None) -> np.ndarray:
    """The likeliest class, or, with a threshold, healthy unless P(healthy) falls below it
    (then the likeliest fault)."""
    if threshold is None:
        return model.predict(rows[FEATURES])
    proba = model.predict_proba(rows[FEATURES])
    cls = np.array(model.classes_, dtype=object)
    i_none = list(cls).index("none")
    faults_only = proba.copy()
    faults_only[:, i_none] = -1.0
    pred = cls[faults_only.argmax(axis=1)]
    pred[proba[:, i_none] >= threshold] = "none"
    return pred


def evaluate(pred: np.ndarray, test: pd.DataFrame, doc: dict) -> dict:
    truth = test["label"].to_numpy()
    cls = classes(doc)
    healthy = (test["variant"] == "healthy").to_numpy()
    out = {
        "windows": int(len(test)),
        "balanced_accuracy": round(float(balanced_accuracy_score(truth, pred)), 3),
        "healthy_false_alarm": round(float(np.mean(pred[healthy] != "none")), 3),
        "healthy_windows": int(healthy.sum()),
        "by_fault": {},
        "confusion": {"labels": cls,
                      "rows_true_cols_predicted": confusion_matrix(truth, pred, labels=cls).tolist()},
    }
    for fault in visible_faults(doc):
        comp = doc["degradations"][fault]["component"]
        for band in ("early", "late"):
            m = ((test["degradation"] == fault) & (test["variant"] == band)).to_numpy()
            out["by_fault"].setdefault(comp, {})[band] = {
                "windows": int(m.sum()),
                "recall": round(float(np.mean(pred[m] == comp)), 3),            # named the right part
                "flagged": round(float(np.mean(pred[m] != "none")), 3),        # called it faulty at all
            }
    return out


def both_settings(model, threshold: float, test: pd.DataFrame, doc: dict) -> dict:
    return {"likeliest_class": evaluate(predict(model, test), test, doc),
            "at_alarm_budget": {"threshold_p_healthy": round(threshold, 4),
                                **evaluate(predict(model, test, threshold), test, doc)}}


def chart(results: dict, doc: dict, path: Path) -> None:
    faults = [doc["degradations"][f]["component"] for f in visible_faults(doc)]
    cats = ["healthy left alone"] + [f"{c.replace('_', ' ')}\n{b}" for c in faults for b in ("early", "late")]
    models = [("simulator_only", "Simulator only", "#9aa1ab"), ("hybrid", "Hybrid (real + simulated faults)", "#e07a00"),
              ("combined", "Both", "#2563eb")]
    fig, ax = plt.subplots(figsize=(10, 4.6))
    width = 0.27
    for k, (key, name, colour) in enumerate(models):
        r = results[key]["at_alarm_budget"]
        vals = [1 - r["healthy_false_alarm"]] + [r["by_fault"][c][b]["recall"] for c in faults for b in ("early", "late")]
        ax.bar(np.arange(len(cats)) + (k - 1) * width, vals, width, label=name, color=colour)
    ax.set_xticks(np.arange(len(cats)), cats, fontsize=8)
    ax.set_ylim(0, 1)
    ax.set_ylabel("share right")
    ax.set_title(f"Held-out real Etios drives with simulated faults; each model allowed "
                 f"{ALARM_BUDGET:.0%} false alarms on its own training data", fontsize=9.5)
    ax.legend(fontsize=8, frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.14), ncol=3)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def main() -> None:
    doc = load_doc()
    drives = {f.stem: rl.running_rows(rl.resample_1hz(rl.load_carobd(f))) for f in rl.carobd_files(CAROBD)}
    hybrid = hybrid_rows(drives, doc)
    OUT_DATA.parent.mkdir(parents=True, exist_ok=True)
    hybrid.to_csv(OUT_DATA, index=False, float_format="%.6g")

    h_train, h_test = hybrid[hybrid["split"] == "train"], hybrid[hybrid["split"] == "test"]
    n_train_windows = int((h_train["variant"] == "healthy").sum())
    s_train = sim_rows(doc, n_train_windows, "train", 5_000_000)
    s_test = sim_rows(doc, SIM_TEST_WINDOWS, "test", 6_000_000)
    both = pd.concat([s_train, h_train], ignore_index=True)

    results, models = {}, {}
    for key, train in (("simulator_only", s_train), ("hybrid", h_train), ("combined", both)):
        models[key] = (fit(train), alarm_threshold(train, train["label"].to_numpy()))
        results[key] = both_settings(*models[key], h_test, doc)
    shuffled = np.random.default_rng(SEED).permutation(h_train["label"].to_numpy())
    results["shuffled_label_control"] = {
        "likeliest_class": evaluate(predict(fit(h_train, shuffled), h_test), h_test, doc)}
    at_home = both_settings(*models["simulator_only"], s_test, doc)
    chart(results, doc, ARTIFACTS / "hybrid_recall.png")

    faults = visible_faults(doc)
    save_json({
        "what": "Real healthy carOBD windows with the simulator's OBD-visible faults added; three classifiers "
                "tested on held-out real drives with faults added",
        "caveat": "The faults are simulated (simulator/vehicles.yaml), and all real data is one car. This measures "
                  "separating the simulator's fault patterns from real driving noise, not detection of real wear.",
        "data": {
            "real": {"dataset": "carOBD", "repo": "https://github.com/eron93br/carOBD",
                     "drives": len(drives), "train_drives": int(h_train["drive"].nunique()),
                     "test_drives": int(h_test["drive"].nunique()),
                     "train_windows": n_train_windows, "test_windows": int((h_test["variant"] == "healthy").sum())},
            "window_seconds": WINDOW_S, "train_stride_s": TRAIN_STRIDE_S, "test_stride_s": TEST_STRIDE_S,
            "faults_added": {f: {"component": doc["degradations"][f]["component"],
                                 "drivers_used": visible_drivers(doc, f),
                                 "drivers_dropped": sorted(set(doc["degradations"][f]["drivers"]) - set(visible_drivers(doc, f)))}
                             for f in faults},
            "faults_not_possible": [f for f in doc["degradations"] if f not in faults],
            "wear_levels": {"train": f"{TRAIN_VARIANTS_PER_FAULT} per fault, uniform 0 to {LATE[1]}",
                            "test_early": list(EARLY), "test_late": list(LATE),
                            "labelled_healthy_below": gd.ACTIONABLE_PROGRESS},
            "rows": {"hybrid_train": int(len(h_train)), "hybrid_test": int(len(h_test)),
                     "simulator_train": int(len(s_train)), "simulator_test": int(len(s_test))},
            "label_counts_hybrid_train": {k: int(v) for k, v in h_train["label"].value_counts().sort_index().items()},
        },
        "model": {"type": "HistGradientBoostingClassifier", **MODEL_PARAMS, "features": FEATURES,
                  "alarm_budget": ALARM_BUDGET,
                  "alarm_budget_rule": "threshold on P(healthy) from 5-fold out-of-fold predictions grouped by drive, "
                                       "on each model's own training data"},
        "results_on_held_out_real_drives": results,
        "simulator_only_on_simulated_test": at_home,
    }, ARTIFACTS / "hybrid_metrics.json")
    print(f"{len(hybrid)} hybrid rows → {OUT_DATA.relative_to(ROOT)}")
    for key, r in {**results, "simulator_only (simulated test)": at_home}.items():
        for setting, m in r.items():
            late = {c: v["late"]["recall"] for c, v in m["by_fault"].items()}
            early = {c: v["early"]["recall"] for c, v in m["by_fault"].items()}
            print(f"{key:32s} {setting:16s} bal.acc {m['balanced_accuracy']:.3f}  false alarm {m['healthy_false_alarm']:.3f}  "
                  f"early {early}  late {late}")


if __name__ == "__main__":
    main()
