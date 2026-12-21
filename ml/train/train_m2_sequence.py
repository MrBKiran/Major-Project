"""
M2 comparison: a GRU over the raw telemetry vs the XGBoost classifier in service.

The served M2 classifier (train_m2_failure.py) sees each vehicle as 135 numbers:
the mean, spread and slope of every signal over a window, plus odometer and
fault-code count. A recurrent network can instead read the window itself, tick
by tick, and learn its own summary. This script asks whether that buys
anything here.

Same vehicles, same split: the 180-tick sequences in vehicle_sequences.npz are
the very windows the tabular features were computed from (generate_sequences.py
checks this), and the test set is train_m2_failure.py's own 20% split
(train_test_split, random_state=42, stratified). The GRU also gets the two
inputs XGBoost has that are not part of the window: odometer and fault-code
count. XGBoost is retrained here with its production settings so both are
scored on identical rows.

The GRU is trained from three seeds and reported as mean ± spread, since a
neural network's result moves with its initialisation and a single number
would overstate what is known. Nothing here is served; the output is the
comparison: ml/artifacts/m2_sequence_metrics.json and m2_sequence_comparison.png.

    python ml/train/train_m2_sequence.py
"""

from __future__ import annotations

import copy
import sys
import time
from pathlib import Path

import matplotlib
import numpy as np
import torch
import xgboost as xgb
from sklearn.metrics import accuracy_score, f1_score
from sklearn.model_selection import train_test_split
from torch import nn

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import generate_sequences as gs  # noqa: E402
from common import ARTIFACTS, feature_columns, load_training_frame, save_json  # noqa: E402
from train_m2_failure import COMPONENTS  # noqa: E402

SEEDS = [0, 1, 2]
MAX_EPOCHS = 60
PATIENCE = 10
BATCH = 64
STATIC = ["odometer_km", "dtc_count"]
# How far a fault has progressed, for the by-stage table. "none" rows are their own stage.
STAGES = [("early wear (progress < 0.4)", 0.0, 0.4),
          ("mid (0.4 to 0.7)", 0.4, 0.7),
          ("late (0.7 and over)", 0.7, 1.01)]


class GRUClassifier(nn.Module):
    """Two GRU layers over the window; the last state and the average state,
    with the static inputs, go to a small classifier head."""

    def __init__(self, channels: int, static: int, classes: int, hidden: int = 64):
        super().__init__()
        self.gru = nn.GRU(channels, hidden, num_layers=2, batch_first=True, dropout=0.2)
        self.head = nn.Sequential(
            nn.Linear(2 * hidden + static, 64), nn.ReLU(), nn.Dropout(0.2), nn.Linear(64, classes))

    def forward(self, x: torch.Tensor, s: torch.Tensor) -> torch.Tensor:
        out, h = self.gru(x)
        return self.head(torch.cat([h[-1], out.mean(dim=1), s], dim=1))


def _predict(model: nn.Module, x: torch.Tensor, s: torch.Tensor) -> np.ndarray:
    model.eval()
    with torch.no_grad():
        return model(x, s).argmax(dim=1).numpy()


def train_gru(seed: int, x_tr, s_tr, y_tr, x_va, s_va, y_va) -> tuple[nn.Module, int]:
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    model = GRUClassifier(x_tr.shape[2], s_tr.shape[1], len(COMPONENTS))
    opt = torch.optim.Adam(model.parameters(), lr=2e-3)
    loss_fn = nn.CrossEntropyLoss()
    best, best_f1, best_epoch, waited = None, -1.0, 0, 0
    for epoch in range(1, MAX_EPOCHS + 1):
        model.train()
        order = rng.permutation(len(x_tr))
        for i in range(0, len(order), BATCH):
            b = torch.from_numpy(order[i:i + BATCH])
            opt.zero_grad()
            loss_fn(model(x_tr[b], s_tr[b]), y_tr[b]).backward()
            nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
        f1 = f1_score(y_va.numpy(), _predict(model, x_va, s_va), average="macro")
        if f1 > best_f1:
            best, best_f1, best_epoch, waited = copy.deepcopy(model.state_dict()), f1, epoch, 0
        else:
            waited += 1
            if waited >= PATIENCE:
                break
    model.load_state_dict(best)
    return model, best_epoch


def by_stage(component: np.ndarray, progress: np.ndarray, true: np.ndarray, pred: np.ndarray) -> dict:
    out = {}
    healthy = component == "none"
    out["healthy"] = round(float(np.mean(true[healthy] == pred[healthy])), 4)
    for name, lo, hi in STAGES:
        m = ~healthy & (progress >= lo) & (progress < hi)
        out[name] = round(float(np.mean(true[m] == pred[m])), 4) if m.any() else None
    return out


def main() -> None:
    torch.use_deterministic_algorithms(True)
    t0 = time.time()
    df = load_training_frame()
    seq = gs.load_sequences(check_against=df)
    feats = feature_columns(df)
    label = {c: i for i, c in enumerate(COMPONENTS)}
    y = df["component"].map(label).to_numpy()

    # train_m2_failure.py's split, reproduced on row numbers.
    idx_train, idx_test = train_test_split(
        np.arange(len(df)), test_size=0.2, random_state=42, stratify=df["component"])

    # XGBoost, production settings, same rows.
    booster = xgb.XGBClassifier(
        n_estimators=150, max_depth=6, learning_rate=0.1,
        objective="multi:softprob", eval_metric="mlogloss", random_state=42)
    X = df[feats].fillna(0.0).to_numpy()
    booster.fit(X[idx_train], y[idx_train])
    xgb_pred = booster.predict(X[idx_test])

    # GRU inputs: each channel standardised with training-set statistics.
    raw = seq["X"].astype(np.float32)
    mu = raw[idx_train].reshape(-1, raw.shape[2]).mean(0)
    sd = raw[idx_train].reshape(-1, raw.shape[2]).std(0) + 1e-6
    xs = torch.from_numpy((raw - mu) / sd)
    st = df[STATIC].to_numpy(np.float32)
    st = torch.from_numpy((st - st[idx_train].mean(0)) / (st[idx_train].std(0) + 1e-6))
    yt = torch.from_numpy(y).long()

    # Early stopping needs its own rows, carved out of the training split.
    fit_idx, val_idx = train_test_split(
        idx_train, test_size=0.15, random_state=0, stratify=y[idx_train])

    gru_runs = []
    for seed in SEEDS:
        model, epoch = train_gru(seed, xs[fit_idx], st[fit_idx], yt[fit_idx],
                                 xs[val_idx], st[val_idx], yt[val_idx])
        pred = _predict(model, xs[idx_test], st[idx_test])
        gru_runs.append({
            "seed": seed, "best_epoch": epoch, "pred": pred,
            "accuracy": round(accuracy_score(y[idx_test], pred), 4),
            "f1_macro": round(f1_score(y[idx_test], pred, average="macro"), 4),
        })
        print(f"  GRU seed {seed}: acc {gru_runs[-1]['accuracy']:.4f}  "
              f"f1 {gru_runs[-1]['f1_macro']:.4f}  (best epoch {epoch})", flush=True)

    comp = df["component"].to_numpy()[idx_test]
    prog = df["progress"].to_numpy()[idx_test]
    truth = y[idx_test]
    xgb_stage = by_stage(comp, prog, truth, xgb_pred)
    gru_stage_runs = [by_stage(comp, prog, truth, r["pred"]) for r in gru_runs]
    gru_stage = {k: round(float(np.mean([s[k] for s in gru_stage_runs])), 4) for k in xgb_stage}
    gru_stage_spread = {k: round(float(np.std([s[k] for s in gru_stage_runs])), 4) for k in xgb_stage}

    accs = [r["accuracy"] for r in gru_runs]
    f1s = [r["f1_macro"] for r in gru_runs]
    xgb_row = {"accuracy": round(accuracy_score(truth, xgb_pred), 4),
               "f1_macro": round(f1_score(truth, xgb_pred, average="macro"), 4)}
    gru_row = {"accuracy_mean": round(float(np.mean(accs)), 4),
               "accuracy_spread": round(float(np.std(accs)), 4),
               "f1_macro_mean": round(float(np.mean(f1s)), 4),
               "f1_macro_spread": round(float(np.std(f1s)), 4)}
    diff = gru_row["f1_macro_mean"] - xgb_row["f1_macro"]
    if abs(diff) <= 2 * max(gru_row["f1_macro_spread"], 0.005):
        verdict = ("No meaningful difference: the GRU's macro F1 is within its own seed-to-seed "
                   "spread of XGBoost's. The hand-built window features already carry what the "
                   "network learns, so XGBoost stays in service: it is faster, needs no deep-"
                   "learning runtime and its predictions can be explained with SHAP.")
    elif diff > 0:
        verdict = (f"The GRU is ahead by {diff:.3f} macro F1, more than its seed-to-seed spread. "
                   "Worth considering for service, at the cost of a deep-learning runtime and "
                   "of SHAP explanations, which the tree model gives directly.")
    else:
        verdict = (f"XGBoost is ahead by {-diff:.3f} macro F1, more than the GRU's seed-to-seed "
                   f"spread: with {len(idx_train):,} training windows (the GRU fits on "
                   f"{len(fit_idx):,} and stops early on the rest), the hand-built features beat "
                   "learning a summary from raw ticks. XGBoost stays in service.")
    print(f"  XGBoost: acc {xgb_row['accuracy']:.4f}  f1 {xgb_row['f1_macro']:.4f}")
    print(f"  {verdict}")

    _chart(xgb_stage, gru_stage, gru_stage_spread)
    save_json({
        "question": "Does a GRU reading the raw telemetry window beat the XGBoost classifier "
                    "on the same vehicles?",
        "data": {
            "windows": int(len(df)), "ticks_per_window": int(raw.shape[1]),
            "channels": [str(c) for c in seq["channels"]],
            "test_rows": int(len(idx_test)),
            "split": "train_m2_failure.py's own: 20% test, stratified, random_state=42",
            "gru_extra_inputs": STATIC,
            "gru_early_stopping_rows": int(len(val_idx)),
        },
        "xgboost_in_service": {**xgb_row, "inputs": f"{len(feats)} window features"},
        "gru": {**gru_row, "seeds": [{k: v for k, v in r.items() if k != "pred"} for r in gru_runs],
                "architecture": "2-layer GRU (64 units) → last + mean state, with odometer and "
                                "fault-code count → 64-unit head → 6 classes",
                "training": f"Adam 2e-3, batch {BATCH}, early stopping on validation macro F1 "
                            f"(patience {PATIENCE}, at most {MAX_EPOCHS} epochs)"},
        "accuracy_by_stage": {"xgboost": xgb_stage, "gru_mean": gru_stage,
                              "gru_spread": gru_stage_spread},
        "verdict": verdict,
        "limits": "Simulated vehicles, as for every M2 number: this compares methods on the "
                  "same data, not how either would do on real cars.",
    }, ARTIFACTS / "m2_sequence_metrics.json")
    print(f"wrote ml/artifacts/m2_sequence_metrics.json, m2_sequence_comparison.png "
          f"({time.time() - t0:.0f}s)")


def _chart(xgb_stage: dict, gru_stage: dict, gru_spread: dict) -> None:
    names = list(xgb_stage)
    pos = np.arange(len(names))
    fig, ax = plt.subplots(figsize=(8, 4.2))
    ax.bar(pos - 0.2, [xgb_stage[k] for k in names], 0.4, color="#2563eb",
           label="XGBoost on window features (in service)")
    ax.bar(pos + 0.2, [gru_stage[k] for k in names], 0.4, color="#e07a00",
           yerr=[gru_spread[k] for k in names], capsize=4,
           label=f"GRU on raw ticks (mean of {len(SEEDS)} seeds)")
    ax.set_xticks(pos, [n.replace(" (", "\n(") for n in names])
    ax.set_ylim(0, 1.05)
    ax.set_ylabel("share of test vehicles classified correctly")
    ax.set_title("M2: which component is failing, by how far the fault has progressed")
    ax.legend(frameon=False, loc="lower right")
    fig.tight_layout()
    fig.savefig(ARTIFACTS / "m2_sequence_comparison.png", dpi=120)
    plt.close(fig)


if __name__ == "__main__":
    main()
