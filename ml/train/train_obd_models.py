"""
Train the OBD-only models on the hybrid data: M2-OBD (which part is wearing, and how far), and the
M1-OBD health class derived from it.

The app's M1 and M2 read 15 sensors. Five of them (oil pressure, oil temperature, fuel pressure,
tyre pressure, brake fluid) are not reported by a plain OBD-II reader, so a real car seen through
one, such as a replayed public drive, cannot be scored by them. These models read only the eight
signals carOBD records, over five minutes of the engine running, and are trained on:

  hybrid     real Etios windows from the training drives, as recorded and with the simulator's
             faults added (ml/train/hybrid_real_faults.py)
  simulated  the same number of simulated windows, built the same way

That is the "Both" recipe, which did best in docs/real-driving.md section 4. They cover water
pump, battery and fuel injector; brake pads and the oil pump only move sensors a reader cannot
see. The app's own M1/M2 are not changed: the backend uses these only for cars whose telemetry
has none of the five reader-blind sensors (app/ml/predict.py).

M2-OBD is tested on the held-out real drives with faults added, and held to the same 5% false-alarm
budget as the experiment, set on its own training data (grouped folds). M1-OBD is not a separate
model: the health class is M2-OBD's verdict (healthy → Excellent) or its wear estimate mapped
through the training set's cut-offs. A separately trained health classifier is evaluated too, for
comparison: it rated fewer healthy drives Excellent and disagreed with M2-OBD on 13% of windows,
so it is not served.

    python ml/train/train_obd_models.py   (needs data/raw/carobd, see docs/real-driving.md; ~5 min)
Writes ml/artifacts/m2_obd_component_classifier.joblib (not in git, like the other models) and
obd_models_metrics.json.
"""

from __future__ import annotations

import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
from sklearn.metrics import balanced_accuracy_score, confusion_matrix, mean_absolute_error
from sklearn.model_selection import GroupKFold

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

import hybrid_real_faults as H  # noqa: E402  (puts backend/ and simulator/ on the path)
from app.ml.obd_features import FEATURES, READER_CANNOT_SEE, SIGNALS, WINDOW_S, health_class  # noqa: E402
from common import ARTIFACTS, save_json  # noqa: E402

HEALTH_CLASSES = ["Excellent", "Good", "Needs Service", "Critical"]
REGRESSOR_PARAMS = {"max_iter": 300, "learning_rate": 0.1, "max_leaf_nodes": 31,
                    "early_stopping": False, "random_state": H.SEED}


def health_label(progress: float) -> str:
    return health_class(progress)          # the same cut-offs as generate_dataset.health_class (tested)


def healthy_proba(model, rows: pd.DataFrame, healthy: str) -> np.ndarray:
    return model.predict_proba(rows[FEATURES])[:, list(model.classes_).index(healthy)]


def fit_classifier(rows: pd.DataFrame, labels: np.ndarray) -> HistGradientBoostingClassifier:
    return HistGradientBoostingClassifier(**H.MODEL_PARAMS).fit(rows[FEATURES], labels)


def budget_threshold(rows: pd.DataFrame, labels: np.ndarray, healthy: str) -> float:
    """P(healthy class) below which a window alarms, so 5% of healthy training windows would.
    Out-of-fold, five folds grouped by drive (as in hybrid_real_faults.alarm_threshold)."""
    oof = np.empty(len(rows))
    for tr, va in GroupKFold(n_splits=5).split(rows, labels, rows["drive"]):
        oof[va] = healthy_proba(fit_classifier(rows.iloc[tr], labels[tr]), rows.iloc[va], healthy)
    as_recorded = (rows["variant"] == "healthy").to_numpy()
    return float(np.quantile(oof[as_recorded], H.ALARM_BUDGET))


def decide(model, rows: pd.DataFrame, healthy: str, threshold: float) -> np.ndarray:
    """The healthy class unless its probability falls below the threshold, else the likeliest other."""
    proba = model.predict_proba(rows[FEATURES])
    cls = np.array(model.classes_, dtype=object)
    i = list(cls).index(healthy)
    others = proba.copy()
    others[:, i] = -1.0
    pred = cls[others.argmax(axis=1)]
    pred[proba[:, i] >= threshold] = healthy
    return pred


def evaluate_health(pred: np.ndarray, test: pd.DataFrame) -> dict:
    truth = test["progress"].map(health_label).to_numpy()
    as_recorded = (test["variant"] == "healthy").to_numpy()
    out = {
        "windows": int(len(test)),
        "balanced_accuracy": round(float(balanced_accuracy_score(truth, pred)), 3),
        "healthy_rated_excellent": round(float(np.mean(pred[as_recorded] == "Excellent")), 3),
        "healthy_rated_needs_service_or_worse": round(float(np.mean(np.isin(pred[as_recorded], ["Needs Service", "Critical"]))), 3),
        "worn_rated_needs_service_or_worse": {},
        "confusion": {"labels": HEALTH_CLASSES,
                      "rows_true_cols_predicted": confusion_matrix(truth, pred, labels=HEALTH_CLASSES).tolist()},
    }
    for fault in H.visible_faults(H.load_doc()):
        m = ((test["degradation"] == fault) & (test["progress"] >= 0.5)).to_numpy()
        out["worn_rated_needs_service_or_worse"][fault] = round(float(np.mean(np.isin(pred[m], ["Needs Service", "Critical"]))), 3)
    return out


def main() -> None:
    doc = H.load_doc()
    drives = {f.stem: H.rl.running_rows(H.rl.resample_1hz(H.rl.load_carobd(f))) for f in H.rl.carobd_files(H.CAROBD)}
    hybrid = H.hybrid_rows(drives, doc)
    h_train, h_test = hybrid[hybrid["split"] == "train"], hybrid[hybrid["split"] == "test"]
    n_train_windows = int((h_train["variant"] == "healthy").sum())
    s_train = H.sim_rows(doc, n_train_windows, "train", 5_000_000)
    train = pd.concat([s_train, h_train], ignore_index=True)
    horizons = {doc["degradations"][f]["component"]: float(doc["degradations"][f]["horizon_days"]) for f in H.visible_faults(doc)}
    components = list(horizons)
    not_covered = [doc["degradations"][f]["component"] for f in doc["degradations"] if f not in H.visible_faults(doc)]

    # ── M2-OBD: which part, and how far along ──
    comp_labels = train["label"].to_numpy()
    m2 = fit_classifier(train, comp_labels)
    m2_threshold = budget_threshold(train, comp_labels, "none")
    m2_test = H.evaluate(decide(m2, h_test, "none", m2_threshold), h_test, doc)

    active = train[train["label"] != "none"]
    reg = HistGradientBoostingRegressor(**REGRESSOR_PARAMS).fit(active[FEATURES], active["progress"])
    test_active = h_test[h_test["label"] != "none"]
    pred_progress = np.clip(reg.predict(test_active[FEATURES]), 0, 1)
    days_true = (1 - test_active["progress"]) * test_active["label"].map(horizons)
    days_pred = (1 - pred_progress) * test_active["label"].map(horizons).to_numpy()
    reg_test = {"windows": int(len(test_active)),
                "mae_progress": round(float(mean_absolute_error(test_active["progress"], pred_progress)), 4),
                "mae_days": round(float(mean_absolute_error(days_true, days_pred)), 2),
                "mae_days_by_component": {c: round(float(mean_absolute_error(days_true[test_active["label"] == c],
                                                                              days_pred[(test_active["label"] == c).to_numpy()])), 2)
                                          for c in components}}

    # ── M1-OBD: the health class, from M2-OBD's verdict and wear estimate (served) ──
    m2_decision = decide(m2, h_test, "none", m2_threshold)
    wear = np.clip(reg.predict(h_test[FEATURES]), 0, 1)
    derived = np.where(m2_decision == "none", "Excellent", [health_label(p) for p in wear])
    # …against a separately trained health classifier at the same budget (not served)
    health_labels = train["progress"].map(health_label).to_numpy()
    m1 = fit_classifier(train, health_labels)
    m1_threshold = budget_threshold(train, health_labels, "Excellent")
    separate = decide(m1, h_test, "Excellent", m1_threshold)
    m1_test = {"served_derived_from_m2_obd": evaluate_health(derived, h_test),
               "separate_classifier_not_served": {"threshold_p_excellent": round(m1_threshold, 4),
                                                  **evaluate_health(separate, h_test)},
               "separate_agrees_with_m2_on_healthy_or_not": round(float(np.mean((separate == "Excellent") == (m2_decision == "none"))), 3)}

    common = {"features": FEATURES, "signals": SIGNALS, "window_s": WINDOW_S,
              "reader_cannot_see": READER_CANNOT_SEE, "not_covered": not_covered,
              "trained_on": "hybrid carOBD windows (training drives) + simulated windows; see docs/real-driving.md"}
    joblib.dump({"version": 1, "model": m2, "regressor": reg, "horizon_days": horizons, "healthy_class": "none",
                 "threshold": m2_threshold, **common},
                ARTIFACTS / "m2_obd_component_classifier.joblib")

    save_json({
        "what": "OBD-only M1/M2, trained on hybrid real+simulated-fault windows plus simulated windows, "
                "tested on held-out real Etios drives with simulated faults added",
        "caveat": "The faults are simulated and all real data is one car (see docs/real-driving.md section 4).",
        "train_rows": {"hybrid": int(len(h_train)), "simulated": int(len(s_train))},
        "test_rows": int(len(h_test)),
        "covers": components, "not_covered": not_covered, "alarm_budget": H.ALARM_BUDGET,
        "m2_obd": {"classifier_at_alarm_budget": {"threshold_p_healthy": round(m2_threshold, 4), **m2_test},
                   "progress_regressor": reg_test},
        "m1_obd": m1_test,
    }, ARTIFACTS / "obd_models_metrics.json")

    print(f"M2-OBD  false alarm {m2_test['healthy_false_alarm']:.3f}  bal.acc {m2_test['balanced_accuracy']:.3f}  "
          f"late recall {({c: v['late']['recall'] for c, v in m2_test['by_fault'].items()})}")
    print(f"M2-OBD  progress MAE {reg_test['mae_progress']}  days MAE {reg_test['mae_days']} {reg_test['mae_days_by_component']}")
    for k, v in m1_test.items():
        if not isinstance(v, dict):
            print(f"M1-OBD  {k}: {v}")
            continue
        print(f"M1-OBD  {k:16s} bal.acc {v['balanced_accuracy']:.3f}  healthy→Excellent {v['healthy_rated_excellent']:.3f}  "
              f"healthy→Needs Service+ {v['healthy_rated_needs_service_or_worse']:.3f}  worn→Needs Service+ {v['worn_rated_needs_service_or_worse']}")


if __name__ == "__main__":
    main()
