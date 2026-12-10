"""
M4 — the load-conditioned anomaly detector (app/ml/anomaly.py).

Self-contained: each test builds a small detector from synthetic readings in
which every health sensor follows the engine load, the way the simulator's do.
No trained model file and no database are needed, so these run before
train_all.py has ever been run.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.ml import anomaly as A
from app.ml import predict as P

RNG = np.random.default_rng(7)


def window(n: int = 120, load: float = 0.5, shift: dict | None = None,
           jitter: dict | None = None, engine_off_every: int = 0) -> pd.DataFrame:
    """Readings where each health sensor tracks load, plus optional faults."""
    shift, jitter = shift or {}, jitter or {}
    rows = []
    for i in range(n):
        lo = load + RNG.normal(0, 0.05)
        row = {c: 20 + 40 * lo + RNG.normal(0, 1.0) for c in A.CONTEXT}
        row["speed"] = 30 + 40 * lo + RNG.normal(0, 2.0)
        for k, t in enumerate(A.TARGETS):
            base = 10 * (k + 1) + 8 * lo
            row[t] = base + shift.get(t, 0.0) + RNG.normal(0, 0.2 * jitter.get(t, 1.0))
        off = engine_off_every and i % engine_off_every == 0
        row["drive_state"] = "IGNITION_OFF" if off else "DRIVING"
        if off:   # engine sensors collapse with the ignition off
            row.update({t: 0.0 for t in A.TARGETS})
        rows.append(row)
    return pd.DataFrame(rows)


@pytest.fixture(scope="module")
def bundle() -> dict:
    """A detector trained on healthy windows across light and heavy loads."""
    train = [window(load=ld) for ld in np.linspace(0.2, 0.85, 24)]
    pairs = [A.running_arrays(w) for w in train]
    predictor = A.fit_linear(np.vstack([c for c, _ in pairs]), np.vstack([t for _, t in pairs]))
    resid = np.vstack([t - A.predict_expected(predictor, c) for c, t in pairs])
    sigma = resid.std(0)
    calib = A.calibrate(np.array([
        A.residual_stats(t - A.predict_expected(predictor, c), sigma) for c, t in pairs]))
    cal_scores = [A.window_score(A.residual_stats(
        t - A.predict_expected(predictor, c), sigma), calib)
        for c, t in (A.running_arrays(window(load=ld)) for ld in np.linspace(0.2, 0.85, 40))]
    return {"version": 2, "predictor": predictor, "sigma": sigma, "calib": calib,
            "threshold": float(np.percentile(cal_scores, 98)) * 1.2,
            "reliable": True, "model_name": "test linear"}


def test_engine_off_and_dropout_rows_are_not_scored():
    w = window(n=60, engine_off_every=3)
    w.loc[5, "coolant_temp"] = None          # a sensor dropout
    ctx, tgt = A.running_arrays(w)
    assert len(ctx) == len(tgt) == 60 - 20 - 1
    assert (tgt > 0).all()                   # no collapsed engine-off readings


def test_too_few_running_readings_returns_no_score(bundle):
    w = window(n=30, engine_off_every=1)     # parked the whole time
    out = A.score_window(w, bundle)
    assert out["anomaly_score"] is None
    assert "engine running" in out["reason"]


def test_missing_context_columns_returns_no_score(bundle):
    w = window().drop(columns=["engine_load"])
    assert A.score_window(w, bundle)["anomaly_score"] is None


@pytest.mark.parametrize("load", [0.2, 0.5, 0.85])
def test_healthy_vehicle_is_quiet_at_any_load(bundle, load):
    """The failure the first M4 had: a hard-working healthy engine looked worn."""
    out = A.score_window(window(load=load), bundle)
    assert out["above_threshold"] is False
    assert out["drivers"] == []


def test_drift_is_flagged_and_named(bundle):
    out = A.score_window(window(shift={"battery_voltage": -1.0}), bundle)
    assert out["above_threshold"] is True
    top = out["drivers"][0]
    assert top["sensor"] == "battery_voltage"
    assert "below what this load explains" in top["observation"]


def test_erratic_sensor_is_flagged_without_a_drift(bundle):
    out = A.score_window(window(jitter={"engine_rpm": 3.0}), bundle)
    assert out["above_threshold"] is True
    assert out["drivers"][0]["sensor"] == "engine_rpm"
    assert "unsteady" in out["drivers"][0]["observation"]


def test_statistics_do_not_grow_with_window_length_on_a_healthy_vehicle(bundle):
    """Scaled by the number of readings, a long healthy window is not judged
    more harshly than a short one."""
    short = [A.score_window(window(n=25), bundle)["anomaly_score"] for _ in range(20)]
    long_ = [A.score_window(window(n=180), bundle)["anomaly_score"] for _ in range(20)]
    assert np.median(long_) < 2 * np.median(short)


def test_predict_serves_a_v2_bundle_with_its_measured_reliability(bundle, monkeypatch):
    monkeypatch.setattr(P, "_m4", bundle)
    out = P.detect_anomaly(window(shift={"coolant_temp": 3.0}))
    assert out["reliable"] is True and "caveat" not in out
    assert out["above_threshold"] is True
    assert out["model"] == "test linear"

    monkeypatch.setattr(P, "_m4", {**bundle, "reliable": False})
    out = P.detect_anomaly(window())
    assert out["reliable"] is False and "caveat" in out
