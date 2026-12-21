"""
Real-data check 2: how much can six engine sensors say about "needs maintenance"?

Data: the "Automotive Vehicles Engine Health" table (19,535 rows: engine RPM, oil
pressure, fuel pressure, coolant pressure, oil temperature, coolant temperature,
and a 0/1 "Engine Condition" label). It circulates on Kaggle and Hugging Face; its
original source and labelling method are not documented, so treat it as an
unexplained benchmark, not as ground truth about cars. The copy used is pinned to
one Hugging Face commit and checked against a SHA-256 before it is read.

Rows are independent snapshots, so ordinary stratified k-fold is a fair split
here (unlike the truck time series in eval_real_enginead.py). Four models are
compared with 5-fold x 3 repeats, plus a control that repeats everything with the
labels shuffled: a model that scores above chance on shuffled labels would mean
the evaluation itself leaks.

    python ml/train/fetch_real_data.py --engine-health
    python ml/train/eval_real_engine_health.py
Writes ml/artifacts/real_engine_health_metrics.json.
"""

from __future__ import annotations

import argparse

import numpy as np
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score, roc_auc_score
from sklearn.model_selection import RepeatedStratifiedKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

import real_data as rd
from common import ARTIFACTS, save_json

FOLDS, REPEATS = 5, 3


def make_models(seed: int) -> dict:
    return {
        "majority_class": DummyClassifier(strategy="most_frequent"),
        "logistic_regression": make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000)),
        "random_forest": RandomForestClassifier(n_estimators=300, min_samples_leaf=3, n_jobs=-1, random_state=seed),
        "hist_gradient_boosting": HistGradientBoostingClassifier(random_state=seed),
    }


def cross_validate(models: dict, X: np.ndarray, y: np.ndarray, seed: int) -> dict:
    cv = RepeatedStratifiedKFold(n_splits=FOLDS, n_repeats=REPEATS, random_state=seed)
    out = {}
    for name, model in models.items():
        acc, auc, f1 = [], [], []
        for tr, te in cv.split(X, y):
            model.fit(X[tr], y[tr])
            p = model.predict_proba(X[te])[:, 1]
            pred = (p >= 0.5).astype(int)
            acc.append(accuracy_score(y[te], pred))
            auc.append(roc_auc_score(y[te], p))
            f1.append(f1_score(y[te], pred, average="macro"))
        out[name] = {k: {"mean": round(float(np.mean(v)), 4), "std": round(float(np.std(v)), 4)}
                     for k, v in (("accuracy", acc), ("roc_auc", auc), ("macro_f1", f1))}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--path", default=str(rd.ENGINE_HEALTH_PATH))
    a = ap.parse_args(argv)

    df = rd.load_engine_health(a.path)
    features = rd.ENGINE_HEALTH_COLUMNS[:-1]
    X = df[features].to_numpy(np.float64)
    y = df["Engine Condition"].to_numpy(int)
    print(f"{len(df)} rows, {y.mean():.1%} labelled 'needs maintenance'")

    dup = df.duplicated(subset=features, keep=False)
    conflicting = int((df[dup].groupby(features)["Engine Condition"].nunique() > 1).sum()) if dup.any() else 0

    print("cross-validating (5-fold x 3 repeats)")
    real = cross_validate(make_models(a.seed), X, y, a.seed)
    print("control: same models, labels shuffled")
    control = cross_validate(make_models(a.seed), X, np.random.default_rng(a.seed).permutation(y), a.seed)

    result = {
        "what": "Four standard classifiers on a real engine-sensor table, with a shuffled-label control",
        "not": "This table is not the app's data: it has six sensors and a label of unknown origin, "
               "so it says nothing about the app's component models.",
        "dataset": {
            "source": f"https://huggingface.co/datasets/{rd.ENGINE_HEALTH_REPO}",
            "commit": rd.ENGINE_HEALTH_COMMIT, "sha256": rd.ENGINE_HEALTH_SHA256,
            "licence": "MIT, as stated by the uploader; the table's original source is not documented",
            "rows": len(df), "features": features, "label": "Engine Condition (1 = needs maintenance)",
            "positive_rate": round(float(y.mean()), 4),
            "rows_sharing_identical_features_with_another_row": int(dup.sum()),
            "identical-feature groups with conflicting labels": conflicting,
        },
        "config": {"folds": FOLDS, "repeats": REPEATS, "seed": a.seed},
        "results": real,
        "shuffled_label_control": control,
    }
    save_json(result, ARTIFACTS / "real_engine_health_metrics.json")

    print(f"\n{'model':24s} {'accuracy':>10s} {'ROC-AUC':>10s} {'macro-F1':>10s}   control AUC")
    for m, r in real.items():
        print(f"{m:24s} {r['accuracy']['mean']:10.3f} {r['roc_auc']['mean']:10.3f} {r['macro_f1']['mean']:10.3f}"
              f"   {control[m]['roc_auc']['mean']:.3f}")
    print("wrote ml/artifacts/real_engine_health_metrics.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
