"""
M4 — Vehicle Anomaly Detector: four detectors compared, the best one served.

M4's job is the complement of M2's: M2 recognises the five wear patterns it was
taught; M4 flags anything that does not look like a healthy vehicle, including
failure modes never present in training. So every detector here is trained on
HEALTHY vehicles only and never sees a fault.

The first M4 (IsolationForest on deviation-from-nominal) caught ~10% of worn
vehicles. Its own metrics named the cause: every sensor's level moves with how
hard the vehicle works, as much as wear moves it. The detectors compared:

  1. IsolationForest on deviation-from-nominal   the original, kept as the baseline
  2. LSTM autoencoder                            deep learning, no load conditioning
  3. Load-conditioned residuals, linear          expected readings from the operating
                                                 context; score what they cannot explain
  4. Load-conditioned residuals, LSTM            same, with a recurrent expected-reading model

(3) and (4) share the scoring code in backend/app/ml/anomaly.py, which is also
what the backend runs, so the numbers below describe the served model exactly.

Evaluation, all on vehicles no detector trained on:
  healthy  1760 vehicles (the dataset's 260 + 1500 fresh runs), split 40/20/20/20
           into train / threshold calibration / validation / test
  faulty   the dataset's 1300 wearing vehicles, split 50/50 into validation and test
Threshold = 98th percentile of healthy calibration scores, so ~2% false alarms
by design. The served model is picked on VALIDATION (early-wear recall minus
false-alarm rate); every number reported is from the TEST vehicles.

Run:  python ml/train/train_m4_anomaly.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import joblib
import matplotlib
import numpy as np
import pandas as pd
import yaml
from sklearn.ensemble import IsolationForest
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(HERE))

import generate_dataset as gd  # noqa: E402
import generate_sequences as gs  # noqa: E402
from app.ml import anomaly as A  # noqa: E402
from common import ARTIFACTS, load_training_frame, save_json  # noqa: E402

SEED = 42
N_EXTRA_HEALTHY = 1500
FALSE_ALARM_TARGET = 0.02
LATE = 0.5          # "worn": progress ≥ 0.5, the band the first M4 was judged on
EARLY = (gd.ACTIONABLE_PROGRESS, LATE)


# ── data ────────────────────────────────────────────────────────────────────

def extra_healthy_runs(doc: dict) -> tuple[list[np.ndarray], pd.DataFrame]:
    """Fresh healthy vehicles (seeds outside the dataset's range) so the
    false-alarm rate is measured on hundreds of vehicles, not dozens."""
    cycles = list(doc["drive_cycles"].keys())
    seqs, rows = [], []
    for i in range(N_EXTRA_HEALTHY):
        seed = 1_000_000 + i
        cycle = cycles[i % len(cycles)]
        rows.append(gd.run_one(doc, None, 0.0, cycle, seed))
        seqs.append(gs.run_sequence(doc, None, 0.0, cycle, seed)[0])
    return seqs, pd.DataFrame(rows)


def as_frame(seq: np.ndarray) -> pd.DataFrame:
    return pd.DataFrame(seq, columns=gs.CHANNELS)


# ── detector 1: the original IsolationForest ───────────────────────────────

def if_features(df: pd.DataFrame) -> list[str]:
    return [c for c in df.columns if c.endswith(("_dev", "_long_slope"))] + ["dtc_count"]


def fit_isolation_forest(tab_train: pd.DataFrame):
    feats = if_features(tab_train)
    scaler = StandardScaler().fit(tab_train[feats].fillna(0.0))
    model = IsolationForest(n_estimators=200, contamination=0.02, random_state=SEED, n_jobs=1)
    model.fit(scaler.transform(tab_train[feats].fillna(0.0)))

    def score(tab: pd.DataFrame) -> np.ndarray:
        return -model.score_samples(scaler.transform(tab[feats].fillna(0.0)))
    return score


# ── detectors 3 and 4: load-conditioned residuals ──────────────────────────

def residual_detector(predictor: dict, train_seqs: list[np.ndarray]) -> tuple[dict, callable]:
    """Healthy residual spread and calibration for an expected-reading model."""
    pairs = [A.running_arrays(as_frame(s)) for s in train_seqs]
    pairs = [(c, t) for c, t in pairs if len(c) >= A.MIN_RUNNING_TICKS]
    resid = np.vstack([t - A.predict_expected(predictor, c) for c, t in pairs])
    sigma = resid.std(0) + 1e-9
    calib = A.calibrate(np.array([
        A.residual_stats(t - A.predict_expected(predictor, c), sigma) for c, t in pairs]))
    bundle = {"predictor": predictor, "sigma": sigma, "calib": calib}

    def score(seqs: list[np.ndarray]) -> np.ndarray:
        out = np.full(len(seqs), np.nan)
        for i, s in enumerate(seqs):
            c, t = A.running_arrays(as_frame(s))
            if len(c) >= A.MIN_RUNNING_TICKS:
                out[i] = A.window_score(A.residual_stats(t - A.predict_expected(predictor, c), sigma), calib)
        return out
    return bundle, score


def fit_linear_predictor(train_seqs: list[np.ndarray]) -> dict:
    pairs = [A.running_arrays(as_frame(s)) for s in train_seqs]
    return A.fit_linear(np.vstack([c for c, _ in pairs]), np.vstack([t for _, t in pairs]))


def fit_lstm_predictor(train_seqs: list[np.ndarray], epochs: int = 60) -> dict:
    import torch
    from app.ml.seq_nets import ExpectedReadingLSTM

    torch.manual_seed(SEED)
    pairs = [A.running_arrays(as_frame(s)) for s in train_seqs]
    pairs = [(c, t) for c, t in pairs if len(c) >= A.MIN_RUNNING_TICKS]
    C, T = np.vstack([c for c, _ in pairs]), np.vstack([t for _, t in pairs])
    ctx_mu, ctx_sd = C.mean(0), C.std(0) + 1e-9
    tgt_mu, tgt_sd = T.mean(0), T.std(0) + 1e-9

    L = max(len(c) for c, _ in pairs)
    x = np.zeros((len(pairs), L, C.shape[1]), np.float32)
    y = np.zeros((len(pairs), L, T.shape[1]), np.float32)
    m = np.zeros((len(pairs), L, 1), np.float32)
    for i, (c, t) in enumerate(pairs):
        x[i, :len(c)] = (c - ctx_mu) / ctx_sd
        y[i, :len(t)] = (t - tgt_mu) / tgt_sd
        m[i, :len(c)] = 1.0
    x, y, m = map(torch.from_numpy, (x, y, m))

    net = ExpectedReadingLSTM(C.shape[1], T.shape[1], hidden=32)
    opt = torch.optim.Adam(net.parameters(), lr=3e-3)
    gen = torch.Generator().manual_seed(SEED)
    for _ in range(epochs):
        for idx in torch.randperm(len(x), generator=gen).split(32):
            opt.zero_grad()
            loss = (((net(x[idx]) - y[idx]) ** 2) * m[idx]).sum() / (m[idx].sum() * T.shape[1])
            loss.backward()
            opt.step()
    net.eval()
    return {
        "kind": "lstm", "n_context": C.shape[1], "n_targets": T.shape[1], "hidden": 32,
        "state": {k: v.detach().numpy().copy() for k, v in net.state_dict().items()},
        "ctx_mu": ctx_mu, "ctx_sd": ctx_sd, "tgt_mu": tgt_mu, "tgt_sd": tgt_sd,
    }


# ── detector 2: plain LSTM autoencoder (reference) ─────────────────────────

def fit_lstm_autoencoder(train_seqs: list[np.ndarray], epochs: int = 40):
    """Reconstructs all 16 channels through an 8-number bottleneck. No load
    input: it has to learn what "normal" looks like on its own."""
    import torch
    from torch import nn

    torch.manual_seed(SEED)
    X = np.stack(train_seqs).astype(np.float32)
    mu, sd = X.reshape(-1, X.shape[2]).mean(0), X.reshape(-1, X.shape[2]).std(0) + 1e-6

    class AE(nn.Module):
        def __init__(self, n: int, hidden: int = 32, latent: int = 8):
            super().__init__()
            self.enc = nn.LSTM(n, hidden, batch_first=True)
            self.to_latent = nn.Linear(hidden, latent)
            self.dec = nn.LSTM(latent, hidden, batch_first=True)
            self.out = nn.Linear(hidden, n)

        def forward(self, x):
            _, (h, _) = self.enc(x)
            z = self.to_latent(h[-1])[:, None, :].expand(-1, x.shape[1], -1)
            d, _ = self.dec(z)
            return self.out(d)

    net = AE(X.shape[2])
    opt = torch.optim.Adam(net.parameters(), lr=3e-3)
    xt = torch.from_numpy((X - mu) / sd)
    gen = torch.Generator().manual_seed(SEED)
    for _ in range(epochs):
        for idx in torch.randperm(len(xt), generator=gen).split(32):
            opt.zero_grad()
            loss = ((net(xt[idx]) - xt[idx]) ** 2).mean()
            loss.backward()
            opt.step()
    net.eval()

    def score(seqs: list[np.ndarray]) -> np.ndarray:
        with torch.no_grad():
            z = torch.from_numpy(((np.stack(seqs).astype(np.float32)) - mu) / sd)
            return ((net(z) - z) ** 2).mean(dim=(1, 2)).numpy()
    return score


# ── evaluation ──────────────────────────────────────────────────────────────

def threshold_from(s_cal: np.ndarray) -> float:
    return float(np.nanpercentile(s_cal, 100 * (1 - FALSE_ALARM_TARGET)))


def hits(s: np.ndarray, threshold: float) -> np.ndarray:
    """An unscorable window (too few engine-running readings) counts as a miss:
    a detector that cannot look has not detected anything."""
    return np.where(np.isnan(s), False, s > threshold)


def evaluate(name: str, threshold: float, s_healthy: np.ndarray,
             s_faulty: np.ndarray, progress: np.ndarray) -> dict:
    late = progress >= LATE
    early = (progress >= EARLY[0]) & (progress < EARLY[1])
    return {
        "model": name,
        "recall_worn": round(float(hits(s_faulty, threshold)[late].mean()), 4),
        "recall_early_wear": round(float(hits(s_faulty, threshold)[early].mean()), 4),
        "false_alarm_rate": round(float(hits(s_healthy, threshold).mean()), 4),
        "scorable_share": round(float((~np.isnan(np.concatenate([s_healthy, s_faulty]))).mean()), 4),
        "threshold": round(threshold, 4),
    }


PROGRESS_BINS = np.round(np.arange(0.0, 1.01, 0.1), 1)


def recall_by_progress(s: np.ndarray, threshold: float, progress: np.ndarray) -> list[float]:
    out = []
    for lo, hi in zip(PROGRESS_BINS[:-1], PROGRESS_BINS[1:]):
        mask = (progress >= lo) & (progress < hi)
        out.append(round(float(hits(s[mask], threshold).mean()), 4) if mask.any() else None)
    return out


def save_progress_plot(curves: dict[str, list[float]], false_alarm: dict[str, float], path: Path) -> None:
    centres = (PROGRESS_BINS[:-1] + PROGRESS_BINS[1:]) / 2
    fig, ax = plt.subplots(figsize=(7, 4))
    for name, ys in curves.items():
        ax.plot(centres, [np.nan if y is None else y for y in ys], marker="o", ms=3,
                label=f"{name} (false alarms {false_alarm[name]:.1%})")
    ax.axvline(gd.ACTIONABLE_PROGRESS, color="grey", lw=0.8, ls=":")
    ax.text(gd.ACTIONABLE_PROGRESS + 0.01, 0.03, "M2 starts\nlabelling wear", fontsize=7, color="grey")
    ax.set_xlabel("wear progress of the vehicle (0 = new part, 1 = failure)")
    ax.set_ylabel("share of vehicles flagged")
    ax.set_ylim(-0.02, 1.02)
    ax.set_title("M4: how early each detector notices wear (test vehicles)", fontsize=10)
    ax.legend(fontsize=7, loc="lower right")
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def per_component_recall(s: np.ndarray, threshold: float, degradation: np.ndarray,
                         progress: np.ndarray) -> dict:
    out = {}
    for deg in sorted(set(degradation)):
        mask = (degradation == deg) & (progress >= LATE)
        hit = np.where(np.isnan(s[mask]), False, s[mask] > threshold)
        out[deg] = round(float(hit.mean()), 4)
    return out


def save_score_plot(s_healthy: np.ndarray, s_faulty: np.ndarray, threshold: float,
                    baseline: tuple[np.ndarray, np.ndarray, float], path: Path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.6))
    for ax, (h, f, thr, title, log) in zip(axes, [
        (*baseline, "Before: IsolationForest on deviation", False),
        (s_healthy, s_faulty, threshold, "After: load-conditioned residuals", True),
    ]):
        h, f = h[~np.isnan(h)], f[~np.isnan(f)]
        lo, hi = min(h.min(), f.min()), max(h.max(), f.max())
        if log:   # worn vehicles score hundreds of times higher than healthy ones
            bins = np.logspace(np.log10(max(lo, 1e-2)), np.log10(hi), 40)
            ax.set_xscale("log")
        else:
            bins = np.linspace(lo, hi, 40)
        ax.hist(h, bins=bins, alpha=0.6, label="healthy")
        ax.hist(f, bins=bins, alpha=0.6, label="worn (progress ≥ 0.5)")
        ax.axvline(thr, color="k", lw=1, ls="--", label="threshold (2% false alarms)")
        ax.set_title(title, fontsize=10)
        ax.set_xlabel("anomaly score" + (" (log scale)" if log else ""))
        ax.set_ylabel("vehicles")
        ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def main() -> None:
    doc = yaml.safe_load(gd.SPEC_PATH.read_text(encoding="utf-8"))
    tab = load_training_frame()
    data = gs.load_sequences(check_against=tab)
    seqs = list(data["X"])

    print(f"[m4] generating {N_EXTRA_HEALTHY} extra healthy vehicles for calibration and test …")
    extra_seqs, extra_tab = extra_healthy_runs(doc)

    healthy_idx = np.flatnonzero(data["degradation"] == "none")
    h_seqs = [seqs[i] for i in healthy_idx] + extra_seqs
    h_tab = pd.concat([tab.iloc[healthy_idx], extra_tab], ignore_index=True)
    order = np.random.default_rng(SEED).permutation(len(h_seqs))
    fifth = len(order) // 5
    tr, cal = order[:2 * fifth], order[2 * fifth:3 * fifth]
    hval, te = order[3 * fifth:4 * fifth], order[4 * fifth:]

    faulty_idx = np.flatnonzero(data["degradation"] != "none")
    f_val, f_test = train_test_split(faulty_idx, test_size=0.5, random_state=SEED,
                                     stratify=data["degradation"][faulty_idx])

    def pick(seq_list, idx):
        return [seq_list[i] for i in idx]

    tr_seqs = pick(h_seqs, tr)
    # Per detector: scores for (calibration, healthy validation, healthy test,
    # wearing validation, wearing test).
    scores: dict[str, tuple[np.ndarray, ...]] = {}

    # 1. baseline
    if_score = fit_isolation_forest(h_tab.iloc[tr])
    scores["IsolationForest on deviation (original)"] = tuple(
        if_score(t) for t in (h_tab.iloc[cal], h_tab.iloc[hval], h_tab.iloc[te],
                              tab.iloc[f_val], tab.iloc[f_test]))

    # 2. plain LSTM autoencoder
    print("[m4] training the LSTM autoencoder …")
    ae_score = fit_lstm_autoencoder(tr_seqs)
    scores["LSTM autoencoder (no load input)"] = tuple(
        ae_score(s) for s in (pick(h_seqs, cal), pick(h_seqs, hval), pick(h_seqs, te),
                              pick(seqs, f_val), pick(seqs, f_test)))

    # 3 and 4. load-conditioned residuals
    print("[m4] fitting the expected-reading models …")
    candidates = {}
    for name, predictor in [
        ("Load-conditioned residuals, linear", fit_linear_predictor(tr_seqs)),
        ("Load-conditioned residuals, LSTM", fit_lstm_predictor(tr_seqs)),
    ]:
        bundle, score = residual_detector(predictor, tr_seqs)
        candidates[name] = bundle
        scores[name] = tuple(
            score(s) for s in (pick(h_seqs, cal), pick(h_seqs, hval), pick(h_seqs, te),
                               pick(seqs, f_val), pick(seqs, f_test)))

    prog = data["progress"]
    results, val, curves = [], {}, {}
    for name, (s_cal, s_hval, s_te, s_fval, s_ftest) in scores.items():
        thr = threshold_from(s_cal)
        row = evaluate(name, thr, s_te, s_ftest, prog[f_test])
        row["recall_by_progress_decile"] = curves[name] = recall_by_progress(s_ftest, thr, prog[f_test])
        results.append(row)
        val[name] = evaluate(name, thr, s_hval, s_fval, prog[f_val])
        print(f"[m4] {name:42s} worn {row['recall_worn']:.1%}  early {row['recall_early_wear']:.1%}  "
              f"false alarms {row['false_alarm_rate']:.1%}  scorable {row['scorable_share']:.0%}")

    # Pick the served model among the two load-conditioned ones on VALIDATION
    # vehicles only, on one balanced number: early-wear recall minus the
    # false-alarm rate (a missed fault and a needless call to an owner both
    # cost). The LSTM must win by more than a point; otherwise the linear model
    # is served — same job, no PyTorch needed at serving time.
    lin_name, rnn_name = list(candidates)
    lv, rv = val[lin_name], val[rnn_name]

    def balanced(v: dict) -> float:
        return v["recall_early_wear"] - v["false_alarm_rate"]
    chosen_name = rnn_name if balanced(rv) > balanced(lv) + 0.01 else lin_name
    chosen = next(r for r in results if r["model"] == chosen_name)
    print(f"[m4] validation: linear early {lv['recall_early_wear']:.1%} / false alarms {lv['false_alarm_rate']:.1%}"
          f"; LSTM early {rv['recall_early_wear']:.1%} / false alarms {rv['false_alarm_rate']:.1%}")

    bundle = candidates[chosen_name]
    bundle["threshold"] = chosen["threshold"]
    bundle["version"] = 2
    reliable = chosen["recall_worn"] >= 0.8 and chosen["false_alarm_rate"] <= 0.05
    bundle["reliable"] = reliable
    bundle["model_name"] = chosen_name

    s_cal, s_hval, s_te, s_fval, s_ftest = scores[chosen_name]
    by_component = per_component_recall(s_ftest, chosen["threshold"],
                                        data["degradation"][f_test], prog[f_test])
    base = scores["IsolationForest on deviation (original)"]
    worn_test = prog[f_test] >= LATE
    save_score_plot(s_te, s_ftest[worn_test], chosen["threshold"],
                    (base[2], base[4][worn_test], results[0]["threshold"]),
                    ARTIFACTS / "m4_score_distributions.png")
    save_progress_plot(curves, {r["model"]: r["false_alarm_rate"] for r in results},
                       ARTIFACTS / "m4_detection_by_wear.png")

    joblib.dump(bundle, ARTIFACTS / "m4_anomaly_detector.joblib")
    save_json({
        "served_model": chosen_name,
        "status": "reliable" if reliable else "NOT reliable — see comparison_table",
        "recall_worn": chosen["recall_worn"],
        "recall_early_wear": chosen["recall_early_wear"],
        "false_alarm_rate": chosen["false_alarm_rate"],
        "recall_worn_by_degradation": by_component,
        "comparison_table": results,
        "progress_deciles": [f"{lo:.1f}–{hi:.1f}" for lo, hi in zip(PROGRESS_BINS[:-1], PROGRESS_BINS[1:])],
        "validation_used_to_choose": {n: {k: val[n][k] for k in ("recall_early_wear", "false_alarm_rate")}
                                      for n in candidates},
        "evaluation": {
            "healthy_vehicles": {"train": int(len(tr)), "threshold_calibration": int(len(cal)),
                                 "validation": int(len(hval)), "test": int(len(te))},
            "wearing_vehicles": {"validation": int(len(f_val)), "test": int(len(f_test))},
            "worn": f"progress ≥ {LATE}", "early_wear": f"{EARLY[0]} ≤ progress < {EARLY[1]}",
            "threshold": "98th percentile of healthy calibration scores",
            "note": ("No detector saw a worn vehicle in training. Recall counts a window with too "
                     "few engine-running readings to score as a miss. All data is simulated "
                     "(simulator/vehicles.yaml); these numbers show the method, not field accuracy."),
        },
        "why_the_original_failed": (
            "It judged each sensor by its last reading's distance from the middle of the nominal "
            "band. Sensor levels move with drive-cycle load by about as much as wear moves them, "
            "so a hard-working healthy vehicle looked as abnormal as a worn one, and a last "
            "reading taken with the engine off looked broken. The load-conditioned models predict "
            "each health sensor from the operating context (engine load, throttle, air flow, "
            "manifold pressure, intake and ambient temperature, speed), score only what that "
            "cannot explain, and only over engine-running readings."
        ),
    }, ARTIFACTS / "m4_metrics.json")

    print(f"[m4] serving: {chosen['model']} — worn {chosen['recall_worn']:.1%}, "
          f"false alarms {chosen['false_alarm_rate']:.1%}, reliable={reliable}")
    print(f"[m4] artifacts written to {ARTIFACTS}")


if __name__ == "__main__":
    main()
