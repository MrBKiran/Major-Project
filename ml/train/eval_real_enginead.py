"""
Real-data check 1: can an anomaly detector built only from "normal" driving flag
the early-fault periods in real truck telemetry?

Data: EngineAD (McGill, CC BY-NC 4.0) — 25 commercial trucks, about six months
each. Every 300-second segment is labelled normal or early-fault by the dataset's
authors. The signals are 8 anonymised principal components, not named sensors,
so this tests the *method* (learn normal, score departures, judge on held-out
data). It does not test the app's own M4 model, whose inputs are named OBD signals.

Features per segment: mean, std, min, max, slope and roughness of each of the 8
components (48 numbers). Segments that straddle a label change are dropped.

Detectors (fit on normal segments only; the supervised line is for reference):
  isolation_forest   scikit-learn IsolationForest
  pca_error          reconstruction error after keeping 95% of the variance
  mahalanobis        distance from the normal cloud (Ledoit-Wolf covariance)
  supervised_hgb     gradient boosting trained WITH fault labels, other trucks only

Two protocols, both leave the tested data out of training:
  leave_trucks_out    5-fold over trucks: fit on other trucks, score the held-out
                      trucks. "raw" uses features as they are; "centred" subtracts
                      each truck's own median first (needs no labels, only a
                      stretch of that truck's own data to calibrate against).
  per_truck_blocked   fit on one truck's own earlier and later driving, test on a
                      contiguous block, with a gap (purge) so near-identical
                      neighbouring minutes never straddle the split.

Alerts use a threshold set at the 95th percentile of the *training* normal scores.

    python ml/train/fetch_real_data.py --all-trucks     # once, about 6 GB
    python ml/train/eval_real_enginead.py               # a few minutes
Writes ml/artifacts/real_enginead_metrics.json and real_enginead_auc.png.
"""

from __future__ import annotations

import argparse
import json
import time

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from sklearn.covariance import LedoitWolf  # noqa: E402
from sklearn.decomposition import PCA  # noqa: E402
from sklearn.ensemble import HistGradientBoostingClassifier, IsolationForest  # noqa: E402
from sklearn.model_selection import GroupKFold  # noqa: E402
from sklearn.preprocessing import StandardScaler  # noqa: E402

import real_data as rd  # noqa: E402
from common import ARTIFACTS, save_json  # noqa: E402

DETECTORS = ("isolation_forest", "pca_error", "mahalanobis")
SUPERVISED = "supervised_hgb"
MAX_IF_TRAIN = 30_000     # IsolationForest sees at most this many training segments
MIN_TRAIN = 100           # a truck's blocked fold needs at least this many normal segments


# ── detectors ───────────────────────────────────────────────────────────────
def fit_score(name: str, train: np.ndarray, test: np.ndarray, seed: int):
    """Fit `name` on `train` (normal segments only) → (scores of train, scores of test); higher = stranger."""
    scaler = StandardScaler().fit(train)
    a, b = scaler.transform(train), scaler.transform(test)
    if name == "isolation_forest":
        sub = a
        if len(a) > MAX_IF_TRAIN:
            sub = a[np.random.default_rng(seed).choice(len(a), MAX_IF_TRAIN, replace=False)]
        m = IsolationForest(n_estimators=200, random_state=seed, n_jobs=-1).fit(sub)
        return -m.score_samples(a), -m.score_samples(b)
    if name == "pca_error":
        m = PCA(n_components=0.95, svd_solver="full").fit(a)

        def err(z):
            return ((z - m.inverse_transform(m.transform(z))) ** 2).sum(axis=1)

        return err(a), err(b)
    if name == "mahalanobis":
        m = LedoitWolf().fit(a)
        return m.mahalanobis(a), m.mahalanobis(b)
    raise ValueError(name)


def centre_per_truck(X: np.ndarray, truck: np.ndarray) -> np.ndarray:
    """Subtract each truck's own median, using no labels."""
    out = X.copy()
    for t in np.unique(truck):
        m = truck == t
        out[m] = X[m] - np.median(X[m], axis=0)
    return out


# ── summaries ───────────────────────────────────────────────────────────────
def _r(x, n=4):
    return None if x is None else round(float(x), n)


def summarise(y, truck, score, thr, pooled: bool) -> dict:
    """Per-truck and overall numbers for one method. `thr` is the alert threshold per segment."""
    ok = np.isfinite(score)
    per, totals = {}, {"normal": 0, "normal_alerts": 0, "fault": 0, "fault_alerts": 0}
    for t in np.unique(truck):
        m = (truck == t) & ok
        if not m.any():
            continue
        r = rd.rank_metrics(score[m], y[m])
        c = rd.alert_counts(score[m], y[m], thr[m])
        per[int(t)] = {"auc": _r(r["auc"]), "ap": _r(r["ap"]), **c}
        totals = rd.add_counts(totals, c)
    both = [v for v in per.values() if v["auc"] is not None]
    aucs = np.array([v["auc"] for v in both])
    out = {
        "trucks_scored": len(per),
        "trucks_with_both_classes": len(both),
        "auc_median": _r(np.median(aucs)) if len(aucs) else None,
        "auc_q1": _r(np.percentile(aucs, 25)) if len(aucs) else None,
        "auc_q3": _r(np.percentile(aucs, 75)) if len(aucs) else None,
        "auc_min": _r(aucs.min()) if len(aucs) else None,
        "auc_max": _r(aucs.max()) if len(aucs) else None,
        "trucks_above_chance": int((aucs > 0.5).sum()),
        "ap_median": _r(np.median([v["ap"] for v in both])) if both else None,
        "ap_chance_median": _r(np.median([v["fault"] / (v["fault"] + v["normal"]) for v in both])) if both else None,
        "false_alarm_rate": _r(totals["normal_alerts"] / max(totals["normal"], 1)),
        "recall": _r(totals["fault_alerts"] / max(totals["fault"], 1)),
        "false_alarm_rate_median_truck": _r(np.median([v["normal_alerts"] / v["normal"] for v in per.values() if v["normal"]])),
        "alert_counts": totals,
    }
    if pooled:
        r = rd.rank_metrics(score[ok], y[ok])
        out["pooled_auc"], out["pooled_ap"] = _r(r["auc"]), _r(r["ap"])
    out["per_truck"] = per
    return out


# ── protocol 1: leave trucks out ────────────────────────────────────────────
def leave_trucks_out(tab: dict, centred: bool, folds: int, seed: int, log=print) -> dict:
    X, y, truck = tab["features"], tab["y"], tab["truck"]
    if centred:
        X = centre_per_truck(X, truck)
    methods = (*DETECTORS, SUPERVISED)
    score = {m: np.full(len(y), np.nan) for m in methods}
    thr = {m: np.full(len(y), np.nan) for m in DETECTORS}
    for i, (tr, te) in enumerate(GroupKFold(n_splits=folds).split(X, y, groups=truck), 1):
        held_out = sorted(int(t) for t in np.unique(truck[te]))
        log(f"    fold {i}/{folds}: trucks {held_out} held out, {len(tr)} training segments")
        normal = tr[y[tr] == 0]
        for m in DETECTORS:
            s_train, s_test = fit_score(m, X[normal], X[te], seed)
            score[m][te] = s_test
            thr[m][te] = rd.alert_threshold(s_train)
        clf = HistGradientBoostingClassifier(max_iter=200, class_weight="balanced", random_state=seed).fit(X[tr], y[tr])
        score[SUPERVISED][te] = clf.predict_proba(X[te])[:, 1]
    return {
        m: summarise(y, truck, score[m], thr.get(m, np.zeros(len(y))), pooled=True)
        if m in DETECTORS
        else _drop_alerts(summarise(y, truck, score[m], np.full(len(y), np.inf), pooled=True))
        for m in methods
    }


def _drop_alerts(s: dict) -> dict:
    """The supervised line has no comparable alert threshold; keep only its ranking numbers."""
    for k in ("false_alarm_rate", "recall", "false_alarm_rate_median_truck", "alert_counts"):
        s.pop(k, None)
    for v in s["per_truck"].values():
        for k in ("normal_alerts", "fault_alerts"):
            v.pop(k, None)
    return s


# ── protocol 2: each truck against its own history ──────────────────────────
def per_truck_blocked(tab: dict, blocks: int, purge: int, seed: int, log=print) -> dict:
    X, y, truck = tab["features"], tab["y"], tab["truck"]
    score = {m: np.full(len(y), np.nan) for m in DETECTORS}
    thr = {m: np.full(len(y), np.nan) for m in DETECTORS}
    skipped = 0
    for t in np.unique(truck):
        idx = np.flatnonzero(truck == t)  # time order: the table is built segment by segment
        Xt, yt = X[idx], y[idx]
        for tr, te in rd.blocked_folds(len(idx), blocks, purge):
            normal = tr[yt[tr] == 0]
            if len(normal) < MIN_TRAIN:
                skipped += 1
                continue
            for m in DETECTORS:
                s_train, s_test = fit_score(m, Xt[normal], Xt[te], seed)
                score[m][idx[te]] = s_test
                thr[m][idx[te]] = rd.alert_threshold(s_train)
        log(f"    truck {int(t):2d} done")
    out = {m: summarise(y, truck, score[m], thr[m], pooled=False) for m in DETECTORS}
    out["skipped_folds"] = skipped
    return out


# ── why the split matters ───────────────────────────────────────────────────
def within_truck_supervised(tab: dict, blocks: int, purge: int, seed: int, log=print) -> dict:
    """A supervised model trained on the same truck, judged two ways.

    Blocked: contiguous time blocks with a gap, as in the protocol above.
    Random: half the segments at random for training, the other half for testing.
    Consecutive segments are consecutive minutes of the same drive and look alike, so
    the random split lets the model "recognise" a test segment from its neighbours.
    The distance between the two numbers is how much a careless split would flatter
    the result. Supervised here is a yardstick, not a candidate: it needs fault labels.
    """
    X, y, truck = tab["features"], tab["y"], tab["truck"]
    per = {}
    for t in np.unique(truck):
        idx = np.flatnonzero(truck == t)
        Xt, yt = X[idx], y[idx]
        if len(np.unique(yt)) < 2:
            continue
        oof = np.full(len(idx), np.nan)
        for tr, te in rd.blocked_folds(len(idx), blocks, purge):
            if len(np.unique(yt[tr])) < 2:
                continue
            clf = HistGradientBoostingClassifier(max_iter=100, class_weight="balanced", random_state=seed).fit(Xt[tr], yt[tr])
            oof[te] = clf.predict_proba(Xt[te])[:, 1]
        ok = np.isfinite(oof)
        blocked = rd.rank_metrics(oof[ok], yt[ok])["auc"] if ok.any() else None
        perm = np.random.default_rng(seed + int(t)).permutation(len(idx))
        half = len(idx) // 2
        clf = HistGradientBoostingClassifier(max_iter=100, class_weight="balanced", random_state=seed).fit(Xt[perm[:half]], yt[perm[:half]])
        random_split = rd.rank_metrics(clf.predict_proba(Xt[perm[half:]])[:, 1], yt[perm[half:]])["auc"]
        per[int(t)] = {"blocked_auc": _r(blocked), "random_split_auc": _r(random_split)}
        log(f"    truck {int(t):2d}: blocked {per[int(t)]['blocked_auc']}  random split {per[int(t)]['random_split_auc']}")
    b = [v["blocked_auc"] for v in per.values() if v["blocked_auc"] is not None]
    r = [v["random_split_auc"] for v in per.values() if v["random_split_auc"] is not None]
    return {"trucks": len(per), "blocked_auc_median": _r(np.median(b)) if b else None,
            "random_split_auc_median": _r(np.median(r)) if r else None, "per_truck": per}


# ── plot ────────────────────────────────────────────────────────────────────
def plot_auc(path, p1: dict, p2: dict) -> None:
    blue, vermilion = "#0072B2", "#D55E00"  # colour-blind-safe pair: raw / centred
    fig, axes = plt.subplots(1, 2, figsize=(13, 5.4), sharex=True, gridspec_kw={"width_ratios": [1.35, 1]})
    rng = np.random.default_rng(0)

    def draw(ax, rows, title):
        data = [[v["auc"] for v in s["per_truck"].values() if v["auc"] is not None] for _, _, s in rows]
        pos = np.arange(len(rows))
        bp = ax.boxplot(data, positions=pos, vert=False, widths=0.55, patch_artist=True, showfliers=False)
        for patch, (_, colour, _) in zip(bp["boxes"], rows):
            patch.set_facecolor(colour)
            patch.set_alpha(0.28)
            patch.set_edgecolor(colour)
        for med in bp["medians"]:
            med.set_color("#222222")
        for p, d, (_, colour, _) in zip(pos, data, rows):
            ax.scatter(d, p + rng.uniform(-0.18, 0.18, len(d)), s=16, color=colour, zorder=3)
        ax.axvline(0.5, color="#666666", ls="--", lw=1)
        ax.set_yticks(pos, [r[0] for r in rows])
        ax.invert_yaxis()
        ax.set_xlabel("ROC-AUC per truck (dot = one truck; dashed = chance)")
        ax.set_title(title, fontsize=11)
        ax.grid(axis="x", alpha=0.25)

    names = {"isolation_forest": "IsolationForest", "pca_error": "PCA error", "mahalanobis": "Mahalanobis",
             SUPERVISED: "supervised (reference)"}
    rows1 = [(f"{names[m]}, {v}", c, p1[v][m]) for m in (*DETECTORS, SUPERVISED)
             for v, c in (("raw", blue), ("centred", vermilion))]
    draw(axes[0], rows1, "Trained on other trucks\n(blue: raw features, vermilion: centred on each truck's median)")
    draw(axes[1], [(names[m], blue, p2[m]) for m in DETECTORS], "Trained on the same truck's other time blocks\n(5 blocks, gap of 5 segments)")
    axes[0].set_xlim(0.2, 0.8)
    fig.tight_layout()
    fig.savefig(path, dpi=140)
    plt.close(fig)


# ── main ────────────────────────────────────────────────────────────────────
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--trucks", type=int, nargs="+", help="use only these trucks (results go to a *_partial file)")
    ap.add_argument("--folds", type=int, default=5)
    ap.add_argument("--blocks", type=int, default=5)
    ap.add_argument("--purge", type=int, default=5)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--no-verify", action="store_true", help="skip the checksum check of the data files")
    ap.add_argument("--replot", action="store_true", help="redraw the figure from the saved metrics file and stop")
    a = ap.parse_args(argv)

    if a.replot:
        saved = json.loads((ARTIFACTS / "real_enginead_metrics.json").read_text(encoding="utf-8"))
        plot_auc(ARTIFACTS / "real_enginead_auc.png", saved["leave_trucks_out"], saved["per_truck_blocked"])
        print("redrew ml/artifacts/real_enginead_auc.png")
        return 0

    files = rd.enginead_files()
    if a.trucks:
        files = [p for p in files if int(p.name.split("_")[1].split("-")[0]) in set(a.trucks)]
    if len(files) < a.folds + 1:
        raise SystemExit(f"found {len(files)} truck file(s) in {rd.ENGINEAD_DIR}; run fetch_real_data.py first "
                         f"(need at least {a.folds + 1})")
    full = len(files) == len(rd.ENGINEAD_FILES)
    suffix = "" if full else "_partial"

    t0 = time.time()
    md5s = {} if a.no_verify else rd.verify_enginead_files(files)
    print(f"EngineAD: {len(files)} truck file(s){'' if a.no_verify else ', checksums verified'}")
    raw = rd.build_enginead_table(files, cache=rd.PROCESSED / f"enginead_features_{len(files)}trucks.npz")
    n_all = len(raw["y"])
    mixed = int((raw["y"] == -1).sum())
    finite = np.isfinite(raw["features"]).all(axis=1)
    keep = (raw["y"] >= 0) & finite
    tab = {k: v[keep] for k, v in raw.items()}
    print(f"{n_all} segments: {mixed} mixed-label dropped, {int((~finite).sum())} non-finite dropped, "
          f"{int(keep.sum())} used ({int((tab['y'] == 1).sum())} early-fault, {int((tab['y'] == 0).sum())} normal)")

    p1 = {}
    for variant in ("raw", "centred"):
        print(f"  leave-trucks-out, {variant} features")
        p1[variant] = leave_trucks_out(tab, variant == "centred", a.folds, a.seed)
    print("  per-truck blocked")
    p2 = per_truck_blocked(tab, a.blocks, a.purge, a.seed)
    print("  supervised yardstick, blocked vs random split")
    p3 = within_truck_supervised(tab, a.blocks, a.purge, a.seed)

    result = {
        "what": "Anomaly detection on real truck telemetry (EngineAD), judged on trucks / time blocks the detector never saw",
        "not": "This does not validate the app's own models: EngineAD's inputs are anonymised principal components, not named sensors.",
        "dataset": {
            "name": "EngineAD", "doi": rd.ENGINEAD_DOI, "version": rd.ENGINEAD_VERSION, "licence": rd.ENGINEAD_LICENCE,
            "trucks": sorted(int(t) for t in np.unique(raw["truck"])),
            "segments_total": n_all, "segments_mixed_label_dropped": mixed,
            "segments_non_finite_dropped": int((~finite).sum()), "segments_used": int(keep.sum()),
            "early_fault_segments": int((tab["y"] == 1).sum()), "normal_segments": int((tab["y"] == 0).sum()),
            "file_md5": {str(k): v for k, v in sorted(md5s.items())} or "not verified (--no-verify)",
        },
        "features": {"channels": rd.PCS, "statistics": list(rd.STATS), "count": len(rd.FEATURE_NAMES)},
        "config": {"seed": a.seed, "leave_trucks_out_folds": a.folds, "blocks": a.blocks, "purge_segments": a.purge,
                   "alert_threshold": "95th percentile of the training normal scores",
                   "isolation_forest": {"n_estimators": 200, "max_train_segments": MAX_IF_TRAIN},
                   "pca_error": {"variance_kept": 0.95}, "mahalanobis": {"covariance": "Ledoit-Wolf"},
                   "supervised_hgb": {"max_iter": 200, "class_weight": "balanced"}},
        "leave_trucks_out": p1,
        "per_truck_blocked": p2,
        "split_leakage_check": p3,
    }
    save_json(result, ARTIFACTS / f"real_enginead_metrics{suffix}.json")
    plot_auc(ARTIFACTS / f"real_enginead_auc{suffix}.png", p1, p2)

    print(f"\nmedian per-truck ROC-AUC (trucks with both classes), {time.time() - t0:.0f} s")
    for label, block in (("other trucks, raw", p1["raw"]), ("other trucks, centred", p1["centred"]),
                         ("own history", p2)):
        for m in (*DETECTORS, SUPERVISED):
            if m in block:
                s = block[m]
                print(f"  {label:22s} {m:17s} median {s['auc_median']}  IQR {s['auc_q1']}-{s['auc_q3']}  "
                      f"trucks>0.5: {s['trucks_above_chance']}/{s['trucks_with_both_classes']}")
    print(f"  same-truck supervised yardstick: blocked median {p3['blocked_auc_median']}, "
          f"random-split median {p3['random_split_auc_median']}")
    print(f"wrote ml/artifacts/real_enginead_metrics{suffix}.json and real_enginead_auc{suffix}.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
