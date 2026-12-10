"""
UEBA Layer B — behavioural baseline.

Builds a per-agent feature vector over a rolling 60s window and scores it with
an IsolationForest per agent, trained on normal fleet operation. Catches what
static rules cannot: "low and slow" abuse that stays under every rate limit.

Cold start: until a model is trained, falls back to fixed heuristics. Never
fails open silently — returns a score and a human-readable reason either way.

Train with:  python ml/train/train_ueba_baseline.py  (train_all.py runs it)
Artifact:    ml/artifacts/ueba_baseline.joblib
"""

from __future__ import annotations

import math
import statistics
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

ARTIFACT = Path(__file__).resolve().parents[3] / "ml" / "artifacts" / "ueba_baseline.joblib"
WINDOW_S = 60.0
FEATURES = [
    "tool_call_rate", "distinct_tools", "mean_payload_bytes", "error_rate",
    "p95_latency_ms", "off_baseline_sequence_score", "distinct_vins_touched",
    "distinct_customers_touched", "hour_of_day_sin", "hour_of_day_cos",
    "cross_agent_call_count", "retry_count", "max_vins_in_one_run",
]

# A trained bundle's score is mapped so that a typical normal window scores 0,
# the edge of normal (the bundle's calibrated threshold) scores this, and the
# guard names the window as outside baseline only above it.
EDGE_OF_NORMAL = 0.3

_events: dict[str, deque] = defaultdict(lambda: deque(maxlen=600))
_model: Any | None = None
_loaded = False


def _load() -> Any | None:
    global _model, _loaded
    if _loaded:
        return _model
    _loaded = True
    try:
        import joblib  # noqa: PLC0415
        if ARTIFACT.exists():
            _model = joblib.load(ARTIFACT)
    except Exception:  # noqa: BLE001
        _model = None
    return _model


def record(spec, args, ctx, decision: str = "ALLOW") -> None:
    a = args.model_dump() if hasattr(args, "model_dump") else dict(args)
    _events[ctx.agent_id].append({
        "ts": time.time(),
        "tool": spec.name,
        "vin": a.get("vin") or getattr(ctx, "vin", None),
        "customer_id": a.get("customer_id") or getattr(ctx, "customer_id", None),
        "bytes": len(str(a)),
        "decision": decision,
        "run_id": ctx.run_id,
    })


def _ist_hour() -> int:
    from datetime import datetime, timedelta, timezone  # noqa: PLC0415
    return datetime.now(timezone(timedelta(hours=5, minutes=30))).hour


def features(agent_id: str, ctx=None) -> dict[str, float]:
    hour = getattr(ctx, "simulated_hour_ist", None)
    if hour is None:
        hour = _ist_hour()
    return window_features(_events[agent_id], time.time(), hour)


def window_features(events, now: float, hour: int) -> dict[str, float]:
    """The feature vector for one agent at `now`, from its recorded events.

    Pure, so the training script computes exactly what the live guard does."""
    win = [e for e in events if now - e["ts"] <= WINDOW_S]
    n = len(win)
    vins_by_run: dict[Any, set] = defaultdict(set)
    for e in win:
        if e["vin"]:
            vins_by_run[e["run_id"]].add(e["vin"])
    return {
        "tool_call_rate": n / WINDOW_S * 60.0,
        "distinct_tools": float(len({e["tool"] for e in win})),
        "mean_payload_bytes": float(statistics.fmean([e["bytes"] for e in win])) if win else 0.0,
        "error_rate": (sum(1 for e in win if e["decision"] != "ALLOW") / n) if n else 0.0,
        "p95_latency_ms": 0.0,
        "off_baseline_sequence_score": 0.0,
        "distinct_vins_touched": float(len({e["vin"] for e in win if e["vin"]})),
        "distinct_customers_touched": float(len({e["customer_id"] for e in win if e["customer_id"]})),
        "hour_of_day_sin": math.sin(2 * math.pi * hour / 24),
        "hour_of_day_cos": math.cos(2 * math.pi * hour / 24),
        "cross_agent_call_count": float(len({e["run_id"] for e in win})),
        "retry_count": 0.0,
        "max_vins_in_one_run": float(max((len(v) for v in vins_by_run.values()), default=0)),
    }


def calibrated_score(raw: float, typical: float, edge: float, far: float) -> float:
    """Map an IsolationForest `score_samples` value (higher = more normal) to 0..1.

    `typical` (the median normal window) maps to 0, `edge` (the calibrated
    threshold) to EDGE_OF_NORMAL, and `far` to 1; linear in between."""
    if raw >= edge:
        return max(0.0, EDGE_OF_NORMAL * (typical - raw) / max(typical - edge, 1e-9))
    return min(1.0, EDGE_OF_NORMAL + (1 - EDGE_OF_NORMAL) * (edge - raw) / max(edge - far, 1e-9))


def _hour_of(f: dict[str, float]) -> int:
    return round(math.degrees(math.atan2(f["hour_of_day_sin"], f["hour_of_day_cos"])) / 15) % 24


def score_parts(entry: dict, f: dict[str, float], raw: float) -> dict[str, tuple[float, str]]:
    """Layer B's three learned checks for one window, each (0..1, why).

    forest:   IsolationForest — an unusual combination of values within the
              ranges normal operation covers.
    envelope: a value beyond anything this agent did in normal operation.
              IsolationForest cannot see these: it only splits inside the range
              it was trained on, so a feature that never varied (one VIN per
              run) carries no signal for it, and far beyond the range scores
              the same as the edge of it.
    hour:     activity in an hour when this agent is normally idle.
    """
    parts: dict[str, tuple[float, str]] = {}
    s = calibrated_score(raw, entry["typical"], entry["edge"], entry["far"])
    parts["forest"] = (s, "unusual combination of values" if s > EDGE_OF_NORMAL else "")

    worst, why = 0.0, ""
    for k, hi in entry["high"].items():
        over = (f[k] - hi) / entry["unit"][k]
        if over > 0:
            e = min(1.0, EDGE_OF_NORMAL + (1 - EDGE_OF_NORMAL) * over)
            if e > worst:
                worst, why = e, f"{k}={f[k]:.3g}, above the normal maximum of {hi:.3g}"
    parts["envelope"] = (worst, why)

    hour = _hour_of(f)
    parts["hour"] = ((1.0, f"active at {hour:02d}:00 IST, an hour it is normally idle")
                     if hour in entry["quiet_hours"] else (0.0, ""))
    return parts


def _score_trained(bundle: dict, agent_id: str, f: dict[str, float]) -> tuple[float, str]:
    import numpy as np  # noqa: PLC0415
    entry = bundle["agents"].get(agent_id) or bundle["pooled"]
    who = agent_id if agent_id in bundle["agents"] else "all agents"
    x = np.array([[f[k] for k in bundle["features"]]])
    parts = score_parts(entry, f, float(entry["forest"].score_samples(x)[0]))
    s = max(p[0] for p in parts.values())
    if s <= EDGE_OF_NORMAL:
        return s, f"within baseline ({who})"
    detail = "; ".join(why for v, why in parts.values() if v > EDGE_OF_NORMAL and why)
    return s, f"outside {who}'s baseline: {detail}"


def score(spec, args, ctx) -> tuple[float, str]:
    """Returns (anomaly_score 0..1, reason). 0 = perfectly normal."""
    f = features(ctx.agent_id, ctx)
    model = _load()

    if isinstance(model, dict) and model.get("version") == 2:
        return _score_trained(model, ctx.agent_id, f)

    if model is not None:
        import numpy as np  # noqa: PLC0415
        x = np.array([[f[k] for k in FEATURES]])
        raw = float(model.decision_function(x)[0])      # >0 normal, <0 anomalous
        s = max(0.0, min(1.0, 0.5 - raw))
        if s > 0.3:
            top = sorted(f.items(), key=lambda kv: -abs(kv[1]))[:3]
            detail = ", ".join(f"{k}={v:.1f}" for k, v in top)
            return s, f"IsolationForest score {raw:+.3f} outside baseline ({detail})"
        return s, "within baseline"

    return cold_start_score(f, getattr(ctx, "simulated_hour_ist", None))


def cold_start_score(f: dict[str, float], hour_raw: int | None) -> tuple[float, str]:
    """Fixed heuristics used until a model is trained (still catch ATTACK-2 and
    ATTACK-4). Read the hour only from a simulated context, never the clock."""
    hits: list[str] = []
    s = 0.0
    if f["distinct_vins_touched"] >= 5:
        s = max(s, 0.9)
        hits.append(f"{int(f['distinct_vins_touched'])} distinct VINs in 60s")
    elif f["distinct_vins_touched"] >= 3:
        s = max(s, 0.55)
        hits.append(f"{int(f['distinct_vins_touched'])} distinct VINs in 60s")
    if f["tool_call_rate"] > 90:
        s = max(s, 0.7)
        hits.append(f"{f['tool_call_rate']:.0f} calls/min")
    if f["error_rate"] > 0.4 and f["tool_call_rate"] > 10:
        s = max(s, 0.6)
        hits.append(f"{f['error_rate']:.0%} denied calls")
    if hour_raw is not None and not (6 <= hour_raw <= 22):
        s = max(s, 0.5)
        hits.append(f"activity at {hour_raw:02d}:00 IST")
    return s, ("; ".join(hits) if hits else "within baseline (cold start)")


def reset() -> None:
    _events.clear()


def reload() -> None:
    """Forget the loaded model, so the next score reads the artifact again."""
    global _model, _loaded
    _model, _loaded = None, False
