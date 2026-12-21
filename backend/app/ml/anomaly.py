"""
M4 — load-conditioned anomaly scoring, shared by training and serving.

Why the first M4 failed: it judged each sensor by how far its last reading sat
from the middle of the nominal band. In the simulator (and in a real engine)
every sensor's level moves with how hard the vehicle is working, so a healthy
car on a high-load cycle sat as far from "nominal" as a worn car on a light one.

What this does instead: learn, from healthy vehicles only, what each health
sensor SHOULD read given the operating context — engine load, throttle, air
flow, manifold pressure, intake and ambient temperature, speed. A fault then
shows up as a residual: the reading the context cannot explain. Because the
detector never sees a fault in training, it can flag wear patterns nobody
taught it, which is M4's job next to the supervised M2.

The expected-reading model is pluggable ("linear" or "lstm", see
ml/train/train_m4_anomaly.py for the comparison that picks one). Everything
after the prediction — residual statistics, calibration against healthy
vehicles, the per-sensor explanation — is this module, so training and serving
cannot drift apart: the trainer imports these exact functions.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

# What a fault moves (every degradation in simulator/vehicles.yaml drives one of these).
TARGETS = [
    "engine_rpm", "coolant_temp", "lub_oil_pressure", "lub_oil_temp",
    "fuel_pressure", "battery_voltage", "tyre_pressure", "brake_fluid_pct",
]
# How hard the vehicle is working. No degradation drives these.
CONTEXT = [
    "engine_load", "throttle_position", "maf_rate", "intake_manifold_pressure",
    "intake_air_temp", "ambient_temp", "speed",
]
# Fewer running ticks than this and the window says too little to score. A
# weekend car runs its engine for ~10 of every 180 ticks, so this stays low and
# the statistics below are scaled by how many readings stand behind them.
MIN_RUNNING_TICKS = 8
# Only the most recent running ticks are scored: the length the model was
# calibrated on. A longer window would turn a tiny, harmless model misfit into
# a large z-score just by averaging over more readings.
MAX_RUNNING_TICKS = 180

UNITS = {
    "engine_rpm": "rpm", "coolant_temp": "°C", "lub_oil_pressure": "bar",
    "lub_oil_temp": "°C", "fuel_pressure": "bar", "battery_voltage": "V",
    "tyre_pressure": "psi", "brake_fluid_pct": "%",
}


def running_arrays(df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Context (with a stopped-in-traffic flag) and target readings for the ticks
    with the engine on.

    Engine-off ticks are dropped: every engine sensor collapses toward zero with
    the ignition off, which says nothing about wear. Accepts a live telemetry
    window (`drive_state` column) or a training frame (`ignition_on` column).
    Rows with a missing reading (a sensor dropout) are dropped too.
    """
    if df.empty:
        return np.zeros((0, len(CONTEXT) + 1)), np.zeros((0, len(TARGETS)))
    if "ignition_on" in df.columns:
        running = df["ignition_on"].astype(float) > 0.5
    elif "drive_state" in df.columns:
        running = df["drive_state"].fillna("IGNITION_OFF") != "IGNITION_OFF"
    else:
        running = pd.Series(True, index=df.index)

    missing = [c for c in CONTEXT + TARGETS if c not in df.columns]
    if missing:
        return np.zeros((0, len(CONTEXT) + 1)), np.zeros((0, len(TARGETS)))
    sub = df.loc[running, CONTEXT + TARGETS].apply(pd.to_numeric, errors="coerce").dropna()
    sub = sub.tail(MAX_RUNNING_TICKS)
    ctx = sub[CONTEXT].to_numpy(dtype=float)
    stopped = (ctx[:, CONTEXT.index("speed")] < 1.0).astype(float)[:, None]
    return np.hstack([ctx, stopped]), sub[TARGETS].to_numpy(dtype=float)


# ── expected-reading models ─────────────────────────────────────────────────

def fit_linear(ctx: np.ndarray, tgt: np.ndarray, ridge: float = 1e-3) -> dict:
    """Least squares with a small ridge, one column of coefficients per target."""
    mu, sd = ctx.mean(0), ctx.std(0) + 1e-9
    Z = np.hstack([(ctx - mu) / sd, np.ones((len(ctx), 1))])
    A = Z.T @ Z + ridge * np.eye(Z.shape[1])
    W = np.linalg.solve(A, Z.T @ tgt)
    return {"kind": "linear", "mu": mu, "sd": sd, "W": W}


def predict_expected(predictor: dict, ctx: np.ndarray) -> np.ndarray:
    if predictor["kind"] == "linear":
        Z = np.hstack([(ctx - predictor["mu"]) / predictor["sd"], np.ones((len(ctx), 1))])
        return Z @ predictor["W"]
    if predictor["kind"] == "lstm":
        from app.ml.seq_nets import lstm_expected  # noqa: PLC0415 — torch only when needed
        return lstm_expected(predictor, ctx)
    raise ValueError(f"unknown expected-reading model {predictor['kind']!r}")


# ── window statistics and calibration ──────────────────────────────────────

def residual_stats(resid: np.ndarray, sigma: np.ndarray) -> np.ndarray:
    """Per target: how far the mean residual and the spread sit from healthy.

    The mean catches a drift (a pump losing pressure); the spread catches a
    sensor that has become erratic (misfire-driven RPM jitter) without moving
    its average. Both are scaled by the number of readings, so on a healthy
    vehicle each is roughly a standard normal whether the window held 10
    running ticks or 180 — a short window is judged as fairly as a long one.
    """
    n = len(resid)
    mean_shift = resid.mean(0) / sigma * np.sqrt(n)
    spread = (resid.std(0) / sigma - 1.0) * np.sqrt(2 * n)
    return np.concatenate([mean_shift, spread])


def feature_names() -> list[str]:
    return [f"{t}_mean_shift" for t in TARGETS] + [f"{t}_spread" for t in TARGETS]


def calibrate(healthy_stats: np.ndarray) -> dict:
    """Robust centre and scale of each statistic over healthy vehicles."""
    med = np.median(healthy_stats, 0)
    mad = 1.4826 * np.median(np.abs(healthy_stats - med), 0) + 1e-6
    return {"median": med, "mad": mad}


def zscores(stats: np.ndarray, calib: dict) -> np.ndarray:
    return (stats - calib["median"]) / calib["mad"]


def window_score(stats: np.ndarray, calib: dict) -> float:
    """The most abnormal statistic, in robust standard deviations."""
    return float(np.max(np.abs(zscores(stats, calib))))


# ── serving ─────────────────────────────────────────────────────────────────

def score_window(df: pd.DataFrame, bundle: dict, top_k: int = 3) -> dict[str, Any]:
    """Score one telemetry window with a trained M4 bundle, and say why.

    Returns the score, whether it crosses the threshold calibrated on healthy
    vehicles, and the sensors that drove it as plain observations ("coolant
    is 2.7 °C above what this load explains").
    """
    ctx, tgt = running_arrays(df)
    if len(ctx) < MIN_RUNNING_TICKS:
        return {"anomaly_score": None,
                "reason": f"only {len(ctx)} readings with the engine running; need {MIN_RUNNING_TICKS}"}

    expected = predict_expected(bundle["predictor"], ctx)
    resid = tgt - expected
    stats = residual_stats(resid, bundle["sigma"])
    z = zscores(stats, bundle["calib"])
    score = float(np.max(np.abs(z)))

    # Explain only a flagged window, and only by the statistics that are
    # themselves past the threshold: a note like "0.06 °C below" on a healthy
    # car would be noise dressed up as a finding.
    names = feature_names()
    threshold = float(bundle["threshold"])
    drivers = []
    for i in np.argsort(-np.abs(z))[:top_k]:
        if score <= threshold or abs(z[i]) <= threshold:
            break
        sensor = TARGETS[i % len(TARGETS)]
        k = TARGETS.index(sensor)
        unit = UNITS[sensor]
        if names[i].endswith("_mean_shift"):
            delta = float(resid[:, k].mean())
            direction = "above" if delta > 0 else "below"
            text = f"{sensor} is {abs(delta):.2f} {unit} {direction} what this load explains"
        else:
            ratio = float(resid[:, k].std() / bundle["sigma"][k])
            text = f"{sensor} is {ratio:.1f}× as unsteady as on a healthy vehicle"
        drivers.append({"sensor": sensor, "statistic": names[i], "z": round(float(z[i]), 1),
                        "observation": text})

    return {
        "anomaly_score": round(score, 3),
        "threshold": round(threshold, 3),
        "above_threshold": bool(score > threshold),
        "drivers": drivers,
        "running_ticks": int(len(ctx)),
    }
