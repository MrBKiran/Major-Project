"""
Tests for ml/train/hybrid_real_faults.py: real healthy windows with the simulator's faults
added (docs/real-driving.md, "Hybrid data").

The fault added to a real window must be the simulator's own (same drivers, same curves, same
noise increase), only on signals a real log has, rounded to what a reader reports. Labels must
follow the training set's rule, and no drive may sit on both sides of the train/test split.
These tests use small made-up drives, so no download is needed.
"""

from __future__ import annotations

import copy
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ml" / "train"))
import hybrid_real_faults as H  # noqa: E402

from replay import _curve  # noqa: E402  (hybrid_real_faults puts simulator/ on the path)

DOC = H.load_doc()


def fake_drive(n: int = 700, seed: int = 0, name: str = "drive1") -> pd.DataFrame:
    """A drive on the steps a real reader reports: RPM in quarters, whole degrees, millivolts."""
    rng = np.random.default_rng(seed)
    speed = np.clip(np.round(rng.normal(30, 20, n)), 0, None)
    load = rng.uniform(15, 60, n)
    return pd.DataFrame({
        "ts_s": np.arange(n),
        "engine_rpm": np.round((800 + 30 * speed + rng.normal(0, 60, n)) * 4) / 4,
        "coolant_temp": np.round(rng.normal(87, 1, n)),
        "battery_voltage": np.round(rng.normal(13.75, 0.03, n), 3),
        "engine_load": load,
        "throttle_position": 10 + 0.3 * load,
        "intake_manifold_pressure": np.round(25 + 0.6 * load),
        "intake_air_temp": np.round(rng.normal(30, 2, n)),
        "speed": speed,
        "kind": "drive",
        "trip": name,
    })


def constant_window(n: int = 300, **values) -> pd.DataFrame:
    base = {"engine_rpm": 1500.0, "coolant_temp": 85.0, "battery_voltage": 13.8, "engine_load": 30.0,
            "throttle_position": 15.0, "intake_manifold_pressure": 40.0, "intake_air_temp": 30.0, "speed": 40.0}
    base.update(values)
    return pd.DataFrame({k: np.full(n, float(v)) for k, v in base.items()})


# ── which faults can be added ───────────────────────────────────────────────
def test_only_faults_a_reader_can_see_are_added():
    assert H.visible_faults(DOC) == ["water_pump_impeller_wear", "battery_sulphation", "injector_fouling"]
    assert set(H.visible_drivers(DOC, "water_pump_impeller_wear")) == {"coolant_temp", "engine_rpm"}
    assert set(H.visible_drivers(DOC, "injector_fouling")) == {"engine_rpm"}        # fuel pressure dropped
    assert H.visible_drivers(DOC, "brake_pad_wear") == {}
    assert H.visible_drivers(DOC, "oil_pump_pressure_loss") == {}
    assert H.classes(DOC) == ["none", "water_pump", "battery", "fuel_injector"]


# ── the fault itself ────────────────────────────────────────────────────────
def test_battery_ramp_is_the_simulators():
    w = constant_window(battery_voltage=13.8)
    out = H.transplant(w, DOC, "battery_sulphation", 0.5, np.random.default_rng(0))
    d = DOC["degradations"]["battery_sulphation"]["drivers"]["battery_voltage"]
    expected = 13.8 + float(d.get("from", 0.0)) + (float(d["to"]) - float(d.get("from", 0.0))) * 0.5   # linear
    assert out["battery_voltage"].to_numpy() == pytest.approx(np.full(len(w), round(expected, 3)), abs=1e-9)


def test_coolant_ramp_follows_the_curve_and_whole_degrees():
    w = constant_window(coolant_temp=85.0)
    for p in (0.15, 0.5, 0.9):
        out = H.transplant(w, DOC, "water_pump_impeller_wear", p, np.random.default_rng(0))
        shift = 14.0 * _curve("exponential", p)
        assert set(out["coolant_temp"]) == {float(np.round(85.0 + shift))}


def test_ramp_is_read_from_the_yaml():
    doc = copy.deepcopy(DOC)
    doc["degradations"]["battery_sulphation"]["drivers"]["battery_voltage"]["to"] = -2.0
    out = H.transplant(constant_window(battery_voltage=13.8), doc, "battery_sulphation", 0.5, np.random.default_rng(0))
    assert out["battery_voltage"].iloc[0] == pytest.approx(12.8)


def test_variance_adds_the_simulators_extra_noise():
    w = constant_window(n=200_000, engine_rpm=1500.0)
    p = 0.97
    out = H.transplant(w, DOC, "injector_fouling", p, np.random.default_rng(1))
    factor = DOC["degradations"]["injector_fouling"]["drivers"]["engine_rpm"]["factor"]
    mult = 1 + (factor - 1) * p
    expected_sd = DOC["signals"]["engine_rpm"]["noise"] * math.sqrt(mult ** 2 - 1)
    assert out["engine_rpm"].std() == pytest.approx(expected_sd, rel=0.02)
    assert out["engine_rpm"].mean() == pytest.approx(1500.0, abs=0.5)


def test_no_wear_changes_nothing():
    w = fake_drive(300)
    for fault in H.visible_faults(DOC):
        out = H.transplant(w, DOC, fault, 0.0, np.random.default_rng(0))
        pd.testing.assert_frame_equal(out, w)


def test_other_signals_are_left_as_recorded():
    w = fake_drive(300)
    out = H.transplant(w, DOC, "water_pump_impeller_wear", 0.8, np.random.default_rng(0))
    untouched = [c for c in w.columns if c not in ("coolant_temp", "engine_rpm")]
    pd.testing.assert_frame_equal(out[untouched], w[untouched])
    assert not out["coolant_temp"].equals(w["coolant_temp"])


def test_results_stay_on_reader_steps_and_hard_limits():
    w = fake_drive(300)
    out = H.transplant(w, DOC, "water_pump_impeller_wear", 0.6, np.random.default_rng(0))
    assert np.allclose(out["engine_rpm"] * 4, np.round(out["engine_rpm"] * 4))
    assert np.allclose(out["coolant_temp"], np.round(out["coolant_temp"]))
    low = H.transplant(constant_window(battery_voltage=9.0), DOC, "battery_sulphation", 0.97, np.random.default_rng(0))
    assert low["battery_voltage"].min() == pytest.approx(DOC["signals"]["battery_voltage"]["hard"][0])


# ── labels, windows and the split ───────────────────────────────────────────
def test_labels_follow_the_training_sets_rule():
    assert H.label_for(DOC, None, 0.0) == "none"
    assert H.label_for(DOC, "battery_sulphation", H.gd.ACTIONABLE_PROGRESS - 0.001) == "none"
    assert H.label_for(DOC, "battery_sulphation", H.gd.ACTIONABLE_PROGRESS) == "battery"
    assert H.label_for(DOC, "injector_fouling", 0.9) == "fuel_injector"


def test_windows_never_span_a_stall():
    drive = pd.concat([fake_drive(400), fake_drive(400).assign(ts_s=lambda d: d["ts_s"] + 500)], ignore_index=True)
    ws = H.windows(drive, stride_s=300)
    assert len(ws) == 2
    assert all(len(w) == H.WINDOW_S and (np.diff(w["ts_s"]) == 1).all() for w in ws)


def test_split_and_rows():
    drives = {f"drive{i}": fake_drive(700, seed=i, name=f"drive{i}") for i in range(5)}
    rows = H.hybrid_rows(drives, DOC)
    train, test = rows[rows["split"] == "train"], rows[rows["split"] == "test"]
    assert set(train["drive"]) == {"drive0", "drive1", "drive2"}
    assert set(test["drive"]) == {"drive3", "drive4"}
    # 700 s: training windows start at 0, 150, 300; test windows at 0, 300
    assert (train["variant"] == "healthy").sum() == 3 * 3 and (test["variant"] == "healthy").sum() == 2 * 2
    n_faults = len(H.visible_faults(DOC))
    assert len(train) == 9 * (1 + n_faults * H.TRAIN_VARIANTS_PER_FAULT)
    assert len(test) == 4 * (1 + n_faults * 2)
    early, late = test[test["variant"] == "early"], test[test["variant"] == "late"]
    assert early["progress"].between(*H.EARLY).all() and late["progress"].between(*H.LATE).all()
    assert (test.loc[test["variant"] != "healthy", "label"] != "none").all()     # every test fault is actionable
    assert (rows.loc[rows["variant"] == "healthy", "label"] == "none").all()
    first = H.windows(drives["drive0"], H.TRAIN_STRIDE_S)[0]
    got = rows[(rows["drive"] == "drive0") & (rows["start_s"] == 0) & (rows["variant"] == "healthy")].iloc[0]
    assert got[H.FEATURES].astype(float).to_dict() == pytest.approx(H.features(first), nan_ok=True)


def test_same_seed_same_rows():
    drives = {f"drive{i}": fake_drive(700, seed=i, name=f"drive{i}") for i in range(5)}
    pd.testing.assert_frame_equal(H.hybrid_rows(drives, DOC), H.hybrid_rows(drives, DOC))


# ── features and decisions ──────────────────────────────────────────────────
def test_features_on_known_readings():
    n = H.WINDOW_S
    w = constant_window(n, speed=50.0)
    w["engine_rpm"] = np.where(np.arange(n) % 2 == 0, 1000.0, 1100.0)
    w["coolant_temp"] = 60 + np.arange(n) / 60.0          # one degree a minute, cold for the first 10 min
    f = H.features(w)
    assert f["rpm_jitter"] == pytest.approx(100.0, rel=1e-3)   # every step is +100 or -100
    assert f["engine_rpm_std"] == pytest.approx(50.0)
    assert math.isnan(f["idle_rpm_std"])                   # never stationary
    assert f["coolant_slope_per_min"] == pytest.approx(1.0)
    assert f["cold_share"] == pytest.approx(1.0)
    assert list(f) == H.FEATURES


class _FakeModel:
    classes_ = np.array(["battery", "fuel_injector", "none", "water_pump"])

    def __init__(self, proba):
        self._p = np.asarray(proba, dtype=float)

    def predict_proba(self, X):
        return self._p

    def predict(self, X):
        return self.classes_[self._p.argmax(axis=1)]


def test_alarm_threshold_rule():
    rows = pd.DataFrame({f: [0.0, 0.0] for f in H.FEATURES})
    model = _FakeModel([[0.30, 0.10, 0.40, 0.20],     # healthy likeliest, but below the threshold
                        [0.05, 0.40, 0.50, 0.05]])    # fuel injector likeliest of the faults, healthy above
    assert list(H.predict(model, rows)) == ["none", "none"]
    assert list(H.predict(model, rows, threshold=0.45)) == ["battery", "none"]
    assert list(H.predict(model, rows, threshold=0.55)) == ["battery", "fuel_injector"]


def test_simulated_window_holds_its_wear():
    healthy = H.sim_window(DOC, None, 0.0, "highway_taxi", 3)
    worn = H.sim_window(DOC, "battery_sulphation", 0.5, "highway_taxi", 3)
    assert len(worn) == H.WINDOW_S and list(worn.columns) == H.SIGNALS
    assert np.allclose(worn["engine_rpm"] * 4, np.round(worn["engine_rpm"] * 4))
    assert healthy["battery_voltage"].mean() - worn["battery_voltage"].mean() == pytest.approx(0.7, abs=0.05)
