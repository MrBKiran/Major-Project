"""
M1/M2 inference — loads the joblib artifacts trained by ml/train/*.py and
scores a live telemetry window pulled from Timescale.

Artifacts are loaded lazily and cached at module scope: the backend process
is long-lived, so pay the joblib.load() cost once, not per request.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import joblib
import pandas as pd

from app.ml.features import rolling_features
from app.ml.obd_features import features as obd_window_features
from app.ml.obd_features import health_class as obd_health_class
from app.ml.obd_features import obd_only, running_tail

ARTIFACTS = Path(__file__).resolve().parents[3] / "ml" / "artifacts"

_m1 = None
_m2_clf = None
_m2_reg = None
_m4 = None
_obd: dict[str, dict] = {}     # OBD-only bundles, by file name, once loaded

SAFETY_CRITICAL = {
    "water_pump": True, "oil_pump": True, "brake_pads": True,
    "battery": False, "fuel_injector": False, "none": False,
}

# Fallback only — the real horizons ship inside the regressor artifact, keyed
# to the simulator/vehicles.yaml the model was trained against.
# A component must beat this to be reported at all. A diffuse distribution
# (0.4 spread over three parts) is the model saying it does not know, and
# calling an owner on that basis is the failure mode the control vehicle in
# vehicles.yaml exists to catch.
MIN_COMPONENT_CONFIDENCE = 0.55

HORIZON_DAYS_FALLBACK = {
    "water_pump": 26, "battery": 21, "brake_pads": 14,
    "fuel_injector": 26, "oil_pump": 6,
}


class ModelsNotTrained(RuntimeError):
    pass


# ── OBD-only cars ───────────────────────────────────────────────────────────
# A car seen through a plain OBD-II reader (a replayed public drive, see
# simulator/replay_real.py) sends no oil pressure, oil temperature, fuel
# pressure, tyre pressure or brake fluid. M1/M2 were trained with all 15 sensors
# and cannot score such a window, so it goes to M2-OBD instead: trained on real
# driving with the simulator's faults added (ml/train/train_obd_models.py,
# docs/real-driving.md). M1-OBD, the health class, is M2-OBD's verdict mapped to a
# class. M2-OBD is optional: without it an OBD-only car gets an honest "not
# trained" answer, never a score from a model that cannot read it.
OBD_NOT_TRAINED = (
    "This car reports only OBD-II signals (no oil, fuel or tyre pressure, no brake "
    "fluid), so the full M1/M2 cannot score it, and the OBD-only models are not "
    "trained. Run python ml/train/train_obd_models.py (needs the carOBD download; "
    "see docs/real-driving.md)."
)
M2_OBD_FILE = "m2_obd_component_classifier.joblib"
M4_OBD_REASON = (
    "M4 reads oil pressure, oil temperature and fuel pressure, which a plain OBD-II "
    "reader does not report. docs/real-driving.md section 3 shows the same method "
    "calibrated on one real car."
)


def _load_obd(name: str) -> dict | None:
    """An OBD-only bundle, or None while it has not been trained (checked on every call)."""
    if name not in _obd:
        path = ARTIFACTS / name
        if not path.exists():
            return None
        _obd[name] = joblib.load(path)
    return _obd[name]


def _obd_scores(bundle: dict, window: pd.DataFrame):
    """(features, class → probability, decided class) for an OBD-only window, or None if too short.

    The healthy class wins unless its probability falls below the bundle's threshold, which
    was set so 5% of healthy training windows would alarm; then the likeliest other class.
    """
    tail = running_tail(window, bundle["window_s"])
    if tail is None:
        return None
    X = pd.DataFrame([obd_window_features(tail)])[bundle["features"]]
    model = bundle["model"]
    by_class = {str(c): float(p) for c, p in zip(model.classes_, model.predict_proba(X)[0])}
    healthy = bundle["healthy_class"]
    if by_class[healthy] >= bundle["threshold"]:
        decided = healthy
    else:
        decided = max((c for c in by_class if c != healthy), key=by_class.get)
    return X, by_class, decided


def _too_short(bundle: dict) -> str:
    return (f"needs {bundle['window_s'] // 60} minutes of the engine running with all "
            f"{len(bundle['signals'])} OBD-II signals present; this window has less")


def _classify_health_obd(window: pd.DataFrame) -> dict[str, Any]:
    """M1-OBD: M2-OBD's verdict as a health class (healthy → Excellent, else its wear estimate
    through the training set's cut-offs), so the two never contradict each other."""
    bundle = _load_obd(M2_OBD_FILE)
    if bundle is None:
        return {"health_class": "Unknown", "proba": {}, "model": "M1-OBD", "reason": OBD_NOT_TRAINED}
    scored = _obd_scores(bundle, window)
    if scored is None:
        return {"health_class": "Unknown", "proba": {}, "model": "M1-OBD", "reason": _too_short(bundle)}
    X, by_class, decided = scored
    about = {"proba": {}, "model": "M1-OBD", "not_covered": list(bundle["not_covered"])}
    if decided == "none":
        return {"health_class": "Excellent", "basis": {"p_none": round(by_class["none"], 4)}, **about}
    progress = min(1.0, max(0.0, float(bundle["regressor"].predict(X)[0])))
    return {"health_class": obd_health_class(progress),
            "basis": {"component": decided, "wear_progress": round(progress, 3)}, **about}


def _predict_component_failure_obd(window: pd.DataFrame) -> dict[str, Any]:
    bundle = _load_obd(M2_OBD_FILE)
    if bundle is None:
        return {"predictions": [], "model": "M2-OBD", "reason": OBD_NOT_TRAINED}
    scored = _obd_scores(bundle, window)
    if scored is None:
        return {"predictions": [], "model": "M2-OBD", "reason": _too_short(bundle)}
    X, by_class, decided = scored
    about = {"model": "M2-OBD", "not_covered": list(bundle["not_covered"])}
    ranked = sorted(((c, p) for c, p in by_class.items() if c != "none"), key=lambda t: -t[1])
    if decided == "none":
        return {"predictions": [], "healthy": True, "p_none": round(by_class.get("none", 0.0), 4),
                "top_component": ranked[0][0] if ranked else None,
                "top_component_prob": round(ranked[0][1], 4) if ranked else 0.0, **about}

    progress = min(1.0, max(0.0, float(bundle["regressor"].predict(X)[0])))
    predictions = []
    for component, prob in ranked:
        if component != decided and prob < 0.15:
            continue
        horizon = bundle["horizon_days"].get(component, HORIZON_DAYS_FALLBACK.get(component, 14))
        days = horizon * (1.0 - progress)
        predictions.append({
            "component": component,
            "failure_prob": round(prob, 4),
            "days_to_failure": round(days, 1),
            "severity": _severity(prob, days, component),
            "wear_progress": round(progress, 3),
        })
    return {"predictions": predictions, **about}


# The first M4 (an IsolationForest on deviation-from-nominal) caught ~10% of worn
# vehicles, because sensor levels move with drive-cycle load as much as with
# wear. A model file from that version still loads, and its score still comes
# back WITH this caveat — a consumer holding the number should also be holding
# the reason not to act on it. Retraining (ml/train/train_m4_anomaly.py)
# replaces it with the load-conditioned detector, which carries its own
# measured reliability in the bundle.
M4_CAVEAT = (
    "Not reliable for decisions. Healthy and faulty score distributions overlap "
    "almost entirely (recall ~10% at a 2% false-alarm threshold) because "
    "deviation-from-nominal tracks drive-cycle load as strongly as it tracks wear. "
    "M2 is the detector this system acts on. Retrain M4 to replace this model."
)


def _load_m1():
    global _m1
    if _m1 is None:
        path = ARTIFACTS / "m1_health_classifier.joblib"
        if not path.exists():
            raise ModelsNotTrained(f"{path} missing — run ml/train/train_m1_health.py")
        _m1 = joblib.load(path)
    return _m1


def _load_m2():
    global _m2_clf, _m2_reg
    if _m2_clf is None or _m2_reg is None:
        clf_path = ARTIFACTS / "m2_component_classifier.joblib"
        reg_path = ARTIFACTS / "m2_progress_regressor.joblib"
        if not clf_path.exists() or not reg_path.exists():
            raise ModelsNotTrained(f"{clf_path} / {reg_path} missing — run ml/train/train_m2_failure.py")
        _m2_clf = joblib.load(clf_path)
        _m2_reg = joblib.load(reg_path)
    return _m2_clf, _m2_reg


def _feature_row(window: pd.DataFrame, feats: list[str], odometer_km: float = 0.0) -> pd.DataFrame:
    raw = rolling_features(window)
    raw["odometer_km"] = float(odometer_km)
    row = {f: raw.get(f, 0.0) for f in feats}
    return pd.DataFrame([row])


def classify_health(window: pd.DataFrame, odometer_km: float = 0.0) -> dict[str, Any]:
    if obd_only(window):
        return _classify_health_obd(window)
    bundle = _load_m1()
    model, feats = bundle["model"], bundle["features"]
    # Always trust the fitted estimator's own class order over anything stored
    # alongside it — predict_proba columns follow model.classes_, and a stale or
    # severity-ordered list here would silently relabel every prediction.
    classes = list(getattr(model, "classes_", bundle["classes"]))
    if window.empty:
        return {"health_class": "Unknown", "proba": {}, "reason": "no telemetry in window"}

    X = _feature_row(window, feats, odometer_km)
    proba = model.predict_proba(X)[0]
    pred = classes[int(proba.argmax())]
    return {
        "health_class": pred,
        "proba": {c: round(float(p), 4) for c, p in zip(classes, proba)},
    }


def predict_component_failure(window: pd.DataFrame, odometer_km: float = 0.0) -> dict[str, Any]:
    if obd_only(window):
        return _predict_component_failure_obd(window)
    clf_bundle, reg_bundle = _load_m2()
    clf, label_map, feats, _components = (
        clf_bundle["model"], clf_bundle["label_map"], clf_bundle["features"], clf_bundle["components"],
    )
    reg = reg_bundle["model"]
    if window.empty:
        return {"predictions": [], "reason": "no telemetry in window"}

    X = _feature_row(window, feats, odometer_km)
    proba = clf.predict_proba(X)[0]
    inv_label = {i: c for c, i in label_map.items()}
    # Index through clf.classes_ rather than assuming predict_proba column i
    # means encoded label i — they only coincide when every class was present
    # in training.
    encoded = list(getattr(clf, "classes_", range(len(proba))))
    by_class = {inv_label[int(encoded[i])]: float(p) for i, p in enumerate(proba)}

    # "none" is a real prediction, not a class to discard before ranking.
    # Dropping it first meant a healthy vehicle always surfaced whichever
    # component happened to rank highest among the leftovers — the model would
    # never once say "this car is fine". Healthy wins outright when it is the
    # argmax, or whenever no component clears the confidence floor.
    p_none = by_class.get("none", 0.0)
    scored = sorted(((c, p) for c, p in by_class.items() if c != "none"),
                     key=lambda t: -t[1])
    if not scored or p_none >= scored[0][1] or scored[0][1] < MIN_COMPONENT_CONFIDENCE:
        return {"predictions": [], "healthy": True,
                "p_none": round(p_none, 4),
                "top_component": scored[0][0] if scored else None,
                "top_component_prob": round(scored[0][1], 4) if scored else 0.0}

    # The regressor predicts normalized wear progress; days-to-failure is
    # recovered per component from its known horizon (see train_m2_failure.py).
    progress = min(1.0, max(0.0, float(reg.predict(X)[0])))
    horizons = reg_bundle.get("horizon_days") or HORIZON_DAYS_FALLBACK

    predictions = []
    for component, prob in scored:
        if prob < 0.15:
            continue
        days = horizons.get(component, 14) * (1.0 - progress)
        predictions.append({
            "component": component,
            "failure_prob": round(prob, 4),
            "days_to_failure": round(days, 1),
            "severity": _severity(prob, days, component),
            "wear_progress": round(progress, 3),
        })
    return {"predictions": predictions}


def _load_m4():
    global _m4
    if _m4 is None:
        path = ARTIFACTS / "m4_anomaly_detector.joblib"
        if not path.exists():
            raise ModelsNotTrained(f"{path} missing — run ml/train/train_m4_anomaly.py")
        _m4 = joblib.load(path)
    return _m4


def detect_anomaly(window: pd.DataFrame, odometer_km: float = 0.0) -> dict[str, Any]:
    """Score a window against M4, the unsupervised detector.

    Returns the model's ACTUAL output rather than a placeholder — a fabricated
    score is worse than no score, because a caller cannot tell it apart from a
    real one. `reliable` reports what the model's own test evaluation measured;
    when it is False, `caveat` carries the reason, so anything consuming this
    cannot pick up the number without the warning attached.
    """
    if obd_only(window):
        return {"anomaly_score": None, "reliable": False, "reason": M4_OBD_REASON}
    bundle = _load_m4()
    if bundle.get("version") == 2:
        from app.ml.anomaly import score_window  # noqa: PLC0415

        result = score_window(window, bundle)
        result["model"] = bundle.get("model_name", "load-conditioned residuals")
        result["reliable"] = bool(bundle.get("reliable"))
        if not result["reliable"]:
            result["caveat"] = ("This model's test evaluation did not meet the bar "
                                "(≥80% of worn vehicles at ≤5% false alarms); see "
                                "ml/artifacts/m4_metrics.json.")
        return result

    model, scaler, feats = bundle["model"], bundle["scaler"], bundle["features"]
    threshold = float(bundle["threshold"])
    if window.empty:
        return {"anomaly_score": None, "reason": "no telemetry in window",
                "reliable": False, "caveat": M4_CAVEAT}

    raw = rolling_features(window)
    raw["odometer_km"] = float(odometer_km)
    X = pd.DataFrame([{f: raw.get(f, 0.0) for f in feats}])
    # score_samples is "higher = more normal"; flipped so higher = more anomalous,
    # which is the direction the stored threshold was calibrated in.
    score = float(-model.score_samples(scaler.transform(X))[0])
    return {
        "anomaly_score": round(score, 4),
        "threshold": round(threshold, 4),
        "above_threshold": bool(score > threshold),
        "reliable": False,
        "caveat": M4_CAVEAT,
    }


def _severity(failure_prob: float, days_to_failure: float, component: str) -> str | None:
    if failure_prob < 0.4:
        return None
    critical = SAFETY_CRITICAL.get(component, False)
    if failure_prob > 0.8 and days_to_failure < 7 and critical:
        return "P1"
    if failure_prob > 0.6 and days_to_failure < 21:
        return "P2"
    return "P3"
