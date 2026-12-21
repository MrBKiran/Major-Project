"""
Tests for ml/train/eval_real_m4.py: M4's false alarms on real healthy driving
(docs/real-driving.md).

The evaluation narrows backend/app/ml/anomaly.py to the signals a plain OBD-II
reader supplies and builds real windows one reading a minute. These tests make
sure the narrowing never leaks into the served detector, the windows are built
as described, and the detector built from them behaves on readings whose answer
is known. They use small made-up readings, so no download is needed.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ml" / "train"))
import eval_real_m4 as E  # noqa: E402

from app.ml import anomaly as A  # noqa: E402

RNG = np.random.default_rng(11)


def healthy_window(n: int = 60, offset: dict | None = None) -> pd.DataFrame:
    """Readings in which each health sensor follows the engine load, as a working engine's do."""
    offset = offset or {}
    load = RNG.uniform(20, 70, n)
    df = pd.DataFrame({
        "engine_load": load,
        "throttle_position": 10 + 0.3 * load + RNG.normal(0, 1, n),
        "intake_manifold_pressure": 20 + 0.8 * load + RNG.normal(0, 2, n),
        "intake_air_temp": 35 + RNG.normal(0, 2, n),
        "speed": np.clip(load - 15 + RNG.normal(0, 5, n), 0, None),
        "engine_rpm": 700 + 25 * load + RNG.normal(0, 60, n),
        "coolant_temp": 85 + 0.05 * load + RNG.normal(0, 0.8, n),
        "battery_voltage": 14.0 - 0.004 * load + RNG.normal(0, 0.05, n),
        "ignition_on": 1.0,
    })
    for k, v in offset.items():
        df[k] = df[k] + v
    return df


# ── narrowing the served detector, safely ────────────────────────────────────

def test_signal_set_narrows_the_detector_and_puts_it_back():
    before = list(A.TARGETS), list(A.CONTEXT)
    with E.signal_set("carOBD"):
        assert A.TARGETS == ["engine_rpm", "coolant_temp", "battery_voltage"]
        assert "lub_oil_pressure" not in A.TARGETS and "maf_rate" not in A.CONTEXT
        assert A.feature_names()[0] == "engine_rpm_mean_shift" and len(A.feature_names()) == 6
    assert (list(A.TARGETS), list(A.CONTEXT)) == before


def test_signal_set_puts_the_detector_back_even_after_an_error():
    before = list(A.TARGETS), list(A.CONTEXT)
    with pytest.raises(RuntimeError), E.signal_set("VED"):
        assert A.TARGETS == ["engine_rpm"]
        raise RuntimeError("boom")
    assert (list(A.TARGETS), list(A.CONTEXT)) == before


def test_every_signal_set_keeps_speed_which_the_scoring_needs_for_its_stopped_flag():
    for name, sig in E.SIGNAL_SETS.items():
        assert "speed" in sig["context"], name
        assert set(sig["targets"]) <= set(A.TARGETS) and set(sig["context"]) <= set(A.CONTEXT), name


# ── real windows ─────────────────────────────────────────────────────────────

def drive(seconds: int) -> pd.DataFrame:
    t = np.arange(seconds)
    return pd.DataFrame({"ts_s": t, "engine_rpm": np.where(t < 120, 0.0, 900.0),
                         "coolant_temp": np.linspace(25, 90, seconds), "speed": 10.0})


def test_real_windows_take_one_reading_a_minute_at_each_offset():
    w = E.real_windows(drive(600), offsets=[0, 30])
    assert len(w) == 2
    assert list(w[0]["ts_s"]) == list(range(0, 600, 60)) and list(w[1]["ts_s"]) == list(range(30, 600, 60))
    assert list(w[0]["ignition_on"]) == [0.0, 0.0] + [1.0] * 8          # engine starts at 120 s


def test_a_long_drive_is_cut_into_windows_of_at_most_180_readings():
    w = E.real_windows(drive(60 * 400), offsets=[0])
    assert [len(x) for x in w] == [180, 180, 40]


def test_the_keep_filter_drops_readings_after_the_minute_sampling():
    w = E.real_windows(drive(600), offsets=[0], keep=E.warm)
    assert (w[0]["coolant_temp"] >= 70).all() and (w[0]["ts_s"] % 60 == 0).all()


def test_an_offset_is_added_to_copies_not_to_the_windows_given():
    w = [healthy_window(10)]
    before = w[0]["coolant_temp"].copy()
    shifted = E.with_offset(w, "coolant_temp", 5.0)
    assert np.allclose(shifted[0]["coolant_temp"], before + 5.0)
    assert np.allclose(w[0]["coolant_temp"], before)


# ── a detector built the evaluation's way ────────────────────────────────────

@pytest.fixture(scope="module")
def detector():
    with E.signal_set("carOBD"):     # narrowed only while building; the served detector is restored at once
        return E.build_detector([healthy_window() for _ in range(300)], [healthy_window() for _ in range(300)])


def test_healthy_windows_alarm_about_as_often_as_calibrated(detector):
    with E.signal_set("carOBD"):
        s, _ = E.score_windows(detector, [healthy_window() for _ in range(400)])
    assert E.alarm_rate(s, detector["threshold"])["alarm_rate"] < 0.06


@pytest.mark.parametrize("offset,sensor", [({"battery_voltage": -0.5}, "battery_voltage"), ({"coolant_temp": 4.0}, "coolant_temp")])
def test_a_clear_offset_is_caught_and_blamed_on_the_right_sensor(detector, offset, sensor):
    with E.signal_set("carOBD"):
        s, d = E.score_windows(detector, [healthy_window(offset=offset) for _ in range(50)])
        names = A.feature_names()
    assert (s > detector["threshold"]).mean() > 0.95
    assert all(names[k] == f"{sensor}_mean_shift" for k in d)


def test_a_window_with_too_few_running_readings_is_not_scored(detector):
    short = healthy_window(A.MIN_RUNNING_TICKS - 1)
    off = healthy_window(30)
    off["ignition_on"] = 0.0
    with E.signal_set("carOBD"):
        s, d = E.score_windows(detector, [short, off, healthy_window(30)])
    assert np.isnan(s[:2]).all() and list(d[:2]) == [-1, -1] and not np.isnan(s[2])


def test_alarm_rate_counts_only_scored_windows():
    assert E.alarm_rate(np.array([np.nan, 1.0, 9.0, 2.0]), 5.0) == {"windows": 4, "scored": 3, "alarm_rate": 0.3333}
    assert E.alarm_rate(np.array([np.nan]), 5.0)["alarm_rate"] is None
