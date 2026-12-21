"""
UEBA Layer B with a trained model: the features, the score mapping, the three
learned checks and what the guard is told. Uses a small model built here, so
it does not depend on ml/artifacts/ueba_baseline.joblib existing.
"""

from __future__ import annotations

import math
import uuid

import numpy as np
import pytest
from sklearn.ensemble import IsolationForest

from app.tools import core  # noqa: F401  — registers the tools
from app.tools.registry import ToolContext, invoke
from app.ueba import baseline as B
from app.ueba import guard, sequence
from app.ueba.policy import engine

AGENT = "data_analysis_agent"


def _event(ts, vin, run, tool="telemetry.read_window", customer=None):
    return {"ts": ts, "tool": tool, "vin": vin, "customer_id": customer,
            "bytes": 40, "decision": "ALLOW", "run_id": run}


def _normal_rows(n=3000, seed=0):
    """Windows like a data-analysis agent's: a few runs a minute, one VIN each."""
    rng = np.random.default_rng(seed)
    rows = []
    for _ in range(n):
        runs = int(rng.integers(0, 4))
        hour = int(rng.integers(0, 24))
        f = B.window_features(
            [_event(100 - k * 10, f"V{k}", f"r{k}") for k in range(runs)], 100.0, hour)
        rows.append([f[k] for k in B.FEATURES])
    return np.array(rows)


@pytest.fixture(scope="module")
def bundle():
    x = _normal_rows()
    forest = IsolationForest(n_estimators=50, random_state=0).fit(x)
    raw = forest.score_samples(x)
    typical, edge = float(np.median(raw)), float(np.quantile(raw, 0.002))
    col = {k: x[:, i] for i, k in enumerate(B.FEATURES)}
    entry = {
        "forest": forest, "typical": typical, "edge": edge, "far": edge - 2 * (typical - edge),
        "high": {k: float(col[k].max()) for k in B.FEATURES if not k.startswith("hour_of_day")},
        "unit": {k: 1.0 for k in B.FEATURES if not k.startswith("hour_of_day")},
        "quiet_hours": [],
    }
    feedback = {**entry, "quiet_hours": [0, 1, 2, 3, 4, 5, 21, 22, 23]}
    return {"version": 2, "features": list(B.FEATURES),
            "agents": {AGENT: entry, "feedback_agent": feedback}, "pooled": entry}


@pytest.fixture
def trained(bundle, monkeypatch):
    monkeypatch.setattr(B, "_model", bundle)
    monkeypatch.setattr(B, "_loaded", True)
    guard.install()
    engine.reload()
    engine.limiter.reset()
    engine.scope.quarantined.clear()
    B.reset()
    sequence.reset()
    yield bundle
    B.reset()


# ── features ──────────────────────────────────────────────────────────────

def test_vins_are_counted_per_run_and_old_calls_drop_out():
    events = [_event(0, "A", "r1"), _event(50, "B", "r2"), _event(55, "C", "r2"),
              _event(58, "C", "r2")]
    f = B.window_features(events, 60.0, 12)
    assert f["distinct_vins_touched"] == 3
    assert f["max_vins_in_one_run"] == 2          # run r2 touched B and C
    assert f["cross_agent_call_count"] == 2
    later = B.window_features(events, 100.0, 12)  # the call at t=0 is out of the window
    assert later["distinct_vins_touched"] == 2


def test_hour_survives_the_round_trip_through_sin_and_cos():
    for hour in range(24):
        assert B._hour_of(B.window_features([], 0.0, hour)) == hour


# ── score mapping ─────────────────────────────────────────────────────────

def test_calibrated_score_maps_typical_edge_and_far():
    typical, edge, far = -0.40, -0.55, -0.85
    assert B.calibrated_score(typical, typical, edge, far) == 0.0
    assert B.calibrated_score(edge, typical, edge, far) == pytest.approx(B.EDGE_OF_NORMAL)
    assert B.calibrated_score(far, typical, edge, far) == pytest.approx(1.0)
    assert B.calibrated_score(-2.0, typical, edge, far) == 1.0
    assert B.calibrated_score(0.0, typical, edge, far) == 0.0
    scores = [B.calibrated_score(r, typical, edge, far) for r in np.linspace(0, -1, 50)]
    assert scores == sorted(scores)


# ── the three checks ──────────────────────────────────────────────────────

def _parts(bundle, agent, events, hour, now=100.0):
    entry = bundle["agents"][agent]
    f = B.window_features(events, now, hour)
    raw = float(entry["forest"].score_samples(np.array([[f[k] for k in B.FEATURES]]))[0])
    return B.score_parts(entry, f, raw)


def test_busy_minute_of_separate_runs_is_normal(bundle):
    events = [_event(70 + k * 9, f"V{k}", f"r{k}") for k in range(3)]
    parts = _parts(bundle, AGENT, events, 14)
    assert max(v for v, _ in parts.values()) <= B.EDGE_OF_NORMAL


def test_one_run_touching_several_vins_is_outside_the_envelope(bundle):
    events = [_event(90 + k, f"V{k}", "r1") for k in range(3)]
    score, why = _parts(bundle, AGENT, events, 14)["envelope"]
    assert score == 1.0
    assert "max_vins_in_one_run=3" in why


def test_activity_in_a_quiet_hour_is_named(bundle):
    score, why = _parts(bundle, "feedback_agent", [], 3)["hour"]
    assert score == 1.0 and "03:00 IST" in why
    assert _parts(bundle, "feedback_agent", [], 14)["hour"][0] == 0.0


# ── through the live guard ────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_legitimate_runs_stay_allowed_with_the_model(trained):
    for vin in ("MH12AB1001", "MH12AB1002", "DL8CA1003"):
        c = ToolContext(run_id=str(uuid.uuid4())[:8], agent_id=AGENT, vin=vin,
                        simulated_hour_ist=11)
        r = await invoke(AGENT, "telemetry.read_window", {"vin": vin, "minutes": 60}, c)
        assert r.ok and r.decision == "ALLOW"


@pytest.mark.asyncio
async def test_guard_reports_layer_b_reason_for_off_hours_write(trained):
    c = ToolContext(run_id="r1", agent_id="feedback_agent", vin="MH12AB1001",
                    simulated_hour_ist=3)
    f = B.features("feedback_agent", c)
    score, why = B._score_trained(trained, "feedback_agent", f)
    assert score == 1.0
    assert "outside feedback_agent's baseline" in why and "03:00 IST" in why


def test_unknown_agent_falls_back_to_the_pooled_model(trained):
    c = ToolContext(run_id="r1", agent_id="mfg_quality_agent", vin="MH12AB1001",
                    simulated_hour_ist=11)
    score, why = B._score_trained(trained, "mfg_quality_agent", B.features("mfg_quality_agent", c))
    assert "all agents" in why and score <= B.EDGE_OF_NORMAL


def test_without_an_artifact_the_cold_start_rules_apply(monkeypatch, tmp_path):
    monkeypatch.setattr(B, "ARTIFACT", tmp_path / "missing.joblib")
    B.reload()
    try:
        B.reset()

        class Spec:
            name = "telemetry.read_window"
        for k in range(5):
            c = ToolContext(run_id="r1", agent_id=AGENT, vin=f"V{k}")
            B.record(Spec, {"vin": f"V{k}"}, c)
        score, why = B.score(Spec, {"vin": "V9"}, ToolContext(run_id="r1", agent_id=AGENT))
        assert score == 0.9 and "5 distinct VINs" in why
    finally:
        B.reload()
        B.reset()


def test_hour_feature_is_cyclic():
    a = B.window_features([], 0.0, 23)
    b = B.window_features([], 0.0, 0)
    assert math.hypot(a["hour_of_day_sin"] - b["hour_of_day_sin"],
                      a["hour_of_day_cos"] - b["hour_of_day_cos"]) < 0.3
