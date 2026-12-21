"""
Tests for the OBD-only path in app/ml/predict.py (M1-OBD / M2-OBD, docs/real-driving.md).

A window in which every sensor a plain OBD-II reader cannot see is missing must go to
M2-OBD, never to the full M1/M2/M4; a full-sensor window must go where it always went. Without
a trained M2-OBD, or with too little driving, the answer must say so instead of guessing. The
models are replaced with small stand-ins, so no download or training is needed.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ml" / "train"))
import generate_dataset as gd  # noqa: E402

from app.ml import obd_features as O  # noqa: E402
from app.ml import predict as P  # noqa: E402
from app.ml.features import SIGNAL_NAMES  # noqa: E402


def telemetry(n: int = 400, reader_only: bool = True, seed: int = 0) -> pd.DataFrame:
    """Rows as telemetry_window returns them: all 15 sensors, the reader-blind ones null."""
    rng = np.random.default_rng(seed)
    speed = np.clip(np.round(rng.normal(30, 20, n)), 0, None)
    df = pd.DataFrame({name: np.full(n, np.nan) for name in SIGNAL_NAMES})
    df["engine_rpm"] = np.round((800 + 30 * speed + rng.normal(0, 60, n)) * 4) / 4
    df["coolant_temp"] = np.round(rng.normal(87, 1, n))
    df["battery_voltage"] = np.round(rng.normal(13.75, 0.03, n), 3)
    df["engine_load"] = rng.uniform(15, 60, n)
    df["throttle_position"] = rng.uniform(5, 40, n)
    df["intake_manifold_pressure"] = np.round(rng.uniform(25, 60, n))
    df["intake_air_temp"] = np.round(rng.normal(30, 2, n))
    df["speed"] = speed
    if not reader_only:
        for name in O.READER_CANNOT_SEE + ["maf_rate", "ambient_temp"]:
            df[name] = rng.normal(10, 1, n)
    df["drive_state"] = "DRIVING"
    df["dtc_codes"] = [[] for _ in range(n)]
    return df


class _Model:
    classes_ = np.array(["battery", "fuel_injector", "none", "water_pump"])

    def __init__(self, proba):
        self.proba = np.asarray([proba], dtype=float)

    def predict_proba(self, X):
        assert list(X.columns) == O.FEATURES
        return self.proba


class _Regressor:
    def __init__(self, progress):
        self.progress = progress

    def predict(self, X):
        return np.array([self.progress])


def bundle(proba, progress=0.6, threshold=0.3) -> dict:
    return {"version": 1, "model": _Model(proba), "regressor": _Regressor(progress),
            "healthy_class": "none", "threshold": threshold, "features": O.FEATURES,
            "signals": O.SIGNALS, "window_s": O.WINDOW_S, "horizon_days": {"battery": 21.0, "water_pump": 26.0,
                                                                         "fuel_injector": 26.0},
            "not_covered": ["brake_pads", "oil_pump"]}


@pytest.fixture
def full_models_untouchable(monkeypatch):
    """Fail loudly if the OBD path ever reaches for the full models."""
    def boom():
        raise AssertionError("an OBD-only window reached the full models")
    monkeypatch.setattr(P, "_load_m1", boom)
    monkeypatch.setattr(P, "_load_m2", boom)
    monkeypatch.setattr(P, "_load_m4", boom)


# ── telling a reader-only window apart ──────────────────────────────────────
def test_reader_only_windows_are_recognised():
    assert O.obd_only(telemetry())
    assert not O.obd_only(telemetry(reader_only=False))
    assert not O.obd_only(pd.DataFrame())
    one_reading = telemetry()
    one_reading.loc[5, "lub_oil_pressure"] = 3.1        # a single dealer-sensor reading: not a reader
    assert not O.obd_only(one_reading)


def test_running_tail_keeps_the_last_running_complete_readings():
    w = telemetry(400)
    w.loc[390:, "engine_rpm"] = 0.0                      # engine off at the end
    w.loc[10, "coolant_temp"] = np.nan                   # one dropout
    tail = O.running_tail(w)
    assert len(tail) == O.WINDOW_S and list(tail.columns) == O.SIGNALS
    assert (tail["engine_rpm"] > 0).all() and tail.notna().all().all()
    assert O.running_tail(telemetry(200)) is None


def test_health_cutoffs_match_the_training_set():
    for p in np.linspace(0, 1, 401):
        assert O.health_class(float(p)) == gd.health_class(float(p))


def test_hybrid_script_uses_the_same_features():
    import hybrid_real_faults as H
    assert H.features is O.features and H.FEATURES == O.FEATURES and H.SIGNALS == O.SIGNALS


# ── routing and answers ─────────────────────────────────────────────────────
def test_healthy_reader_only_car(monkeypatch, full_models_untouchable):
    monkeypatch.setattr(P, "_load_obd", lambda name: bundle([0.1, 0.05, 0.8, 0.05]))
    out = P.predict_component_failure(telemetry())
    assert out["predictions"] == [] and out["healthy"] is True and out["model"] == "M2-OBD"
    assert out["p_none"] == 0.8 and out["top_component"] == "battery"
    assert out["not_covered"] == ["brake_pads", "oil_pump"]
    h = P.classify_health(telemetry())
    assert h["health_class"] == "Excellent" and h["model"] == "M1-OBD"


def test_worn_reader_only_car(monkeypatch, full_models_untouchable):
    # P(healthy) 0.2 is under the 0.3 threshold, so the likeliest part is reported
    monkeypatch.setattr(P, "_load_obd", lambda name: bundle([0.7, 0.05, 0.2, 0.05], progress=0.6))
    out = P.predict_component_failure(telemetry())
    top = out["predictions"][0]
    assert top["component"] == "battery" and top["failure_prob"] == 0.7
    assert top["wear_progress"] == 0.6 and top["days_to_failure"] == pytest.approx(21 * 0.4, abs=0.05)
    assert "severity" in top
    assert [p["component"] for p in out["predictions"]] == ["battery"]      # others are under 0.15
    h = P.classify_health(telemetry())
    assert h["health_class"] == "Needs Service"                             # 0.6 wear, same cut-offs as training
    assert h["basis"] == {"component": "battery", "wear_progress": 0.6}


def test_healthy_probability_above_threshold_wins_even_if_not_largest(monkeypatch, full_models_untouchable):
    monkeypatch.setattr(P, "_load_obd", lambda name: bundle([0.55, 0.05, 0.35, 0.05], threshold=0.3))
    assert P.predict_component_failure(telemetry())["healthy"] is True
    assert P.classify_health(telemetry())["health_class"] == "Excellent"


def test_too_little_driving_says_so(monkeypatch, full_models_untouchable):
    monkeypatch.setattr(P, "_load_obd", lambda name: bundle([0.7, 0.05, 0.2, 0.05]))
    out = P.predict_component_failure(telemetry(120))
    assert out["predictions"] == [] and "5 minutes" in out["reason"]
    assert P.classify_health(telemetry(120))["health_class"] == "Unknown"


def test_untrained_obd_model_says_so(monkeypatch, tmp_path, full_models_untouchable):
    monkeypatch.setattr(P, "ARTIFACTS", tmp_path)
    monkeypatch.setattr(P, "_obd", {})
    assert P._load_obd(P.M2_OBD_FILE) is None
    out = P.predict_component_failure(telemetry())
    assert out["predictions"] == [] and out["reason"] == P.OBD_NOT_TRAINED
    h = P.classify_health(telemetry())
    assert h["health_class"] == "Unknown" and h["reason"] == P.OBD_NOT_TRAINED


def test_m4_explains_instead_of_scoring(full_models_untouchable):
    out = P.detect_anomaly(telemetry())
    assert out["anomaly_score"] is None and out["reason"] == P.M4_OBD_REASON and out["reliable"] is False


def test_full_sensor_cars_still_use_the_full_models(monkeypatch):
    class Reached(Exception):
        pass

    def reached():
        raise Reached

    def no_obd(name):
        raise AssertionError("a full-sensor window reached the OBD-only model")

    monkeypatch.setattr(P, "_load_obd", no_obd)
    for fn, loader in ((P.classify_health, "_load_m1"), (P.predict_component_failure, "_load_m2"),
                       (P.detect_anomaly, "_load_m4")):
        monkeypatch.setattr(P, loader, reached)
        with pytest.raises(Reached):
            fn(telemetry(reader_only=False))
