"""
Real-data helpers for the two external benchmarks in docs/real-data.md.

Nothing here feeds the app or train_all.py. The app's models are trained on the
simulator's data (generate_dataset.py); these helpers exist so a second,
independent check can be run on data the project did not generate:

  * EngineAD (McGill, CC BY-NC 4.0) — telemetry from 25 commercial trucks over
    six months, released as 300-second segments of 8 anonymised principal
    components, each segment labelled normal (0) or early fault (1).
  * An engine-health table (a Kaggle dataset, copied to Hugging Face) — 19,535
    rows of six engine sensors and a 0/1 "needs maintenance" label.

EngineAD ships as Python pickle files, and a pickle can run any code when it is
opened. So they are never opened with pickle.load: load_pickle_safely() only
rebuilds the handful of numpy/pandas classes a table is made of and refuses
everything else. The allow-list names exact classes, not whole packages,
because numpy and pandas both contain functions that execute strings or open
further pickles.
"""

from __future__ import annotations

import hashlib
import pickle
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, roc_auc_score

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"

# ── EngineAD ────────────────────────────────────────────────────────────────
ENGINEAD_DOI = "10.5683/SP3/TX13P1"
ENGINEAD_LICENCE = "CC BY-NC 4.0"
ENGINEAD_DIR = RAW / "enginead"
# EngineAD version 2.2 (released 2026-08-18), from the dataset record at
# https://doi.org/10.5683/SP3/TX13P1.  truck number → (file id, bytes, md5).
ENGINEAD_VERSION = "2.2"
ENGINEAD_FILES = {
    1: (1135169, 248470005, "4da0f7c0524e512f646533548ed74d9d"),
    2: (1135178, 488914875, "cc156eb5474a7c094eea60ed1c3c818e"),
    3: (1135172, 115748582, "1275b5674f4792354a6e5ce9d5d7e611"),
    4: (1135181, 170793708, "e05085879463a21f8a733a81375a55cb"),
    5: (1135164, 254465914, "6ee46f70aa8461e534b869bd06a7dbcf"),
    6: (1135175, 176744532, "d851e000d4a159607bbb4abe6e6a86f1"),
    7: (1135176, 103576440, "66a88e4d1629b5a16d3b7ef96679ea25"),
    8: (1135182, 305881936, "30ceff2da1bdae5e7e7793d0c047099a"),
    9: (1135184, 312666774, "4716e98e40d7ddcceb9c0e3a1218a8ce"),
    10: (1135166, 166781414, "77e063432abde401b72768bf9c4a86a8"),
    11: (1135173, 319136047, "63b835d6384d3c38fc871748f9ece1e4"),
    12: (1135161, 141896148, "d4f709c86e1088a4eb17e56108820d55"),
    13: (1135167, 226289660, "ae3ac7c65d8ef2e6a8a6ccd58641bed5"),
    14: (1135177, 143834677, "707ea8289cc2044740606da421f014ec"),
    15: (1135170, 270830683, "aef248213f81cd53a922d82df3adc58c"),
    16: (1135168, 241369589, "41f17e3dd83e23da8a8ca898d7025d1b"),
    17: (1135163, 292515119, "e298f12ccf593ff0858386cdc92cdfdb"),
    18: (1135174, 308519234, "a1329ca2cfd1f4b9a7f84031c2bcadf4"),
    19: (1135162, 215808093, "bed0e78360b15b95dd81d0e176d32b3a"),
    20: (1135179, 280072487, "64423332c9df42323963e00cd276c455"),
    21: (1135180, 139123605, "72e0ad03ae97f144f747361e7fbb7e30"),
    22: (1135183, 263775342, "893c682cfef39233c0d984ad474b74b4"),
    23: (1135160, 260687231, "ccb5d1f7c50c4363bdc1dc732f50c623"),
    24: (1135165, 354705747, "957e8b211919fa823eb5761439748342"),
    25: (1135171, 266502809, "e0a36c74e96c4440fb62f5d29f9a4167"),
}
PCS = [f"PC{i}" for i in range(1, 9)]
SEGMENT_LEN = 300  # ticks, one per second

# ── Engine-health table ─────────────────────────────────────────────────────
# Pinned to one commit of one Hugging Face copy. Three other copies hold the
# same numbers (checked value by value; they differ only in header case).
ENGINE_HEALTH_REPO = "jskswamy/predictive-maintenance-data"
ENGINE_HEALTH_COMMIT = "12fed242c043c5076fda8eba696e7d6dfe6f2075"
ENGINE_HEALTH_SHA256 = "1cce18195b6fbde5310650176a52c1049d38d4a8927ad9296bf43314a42688e1"
ENGINE_HEALTH_URL = (
    f"https://huggingface.co/datasets/{ENGINE_HEALTH_REPO}/resolve/{ENGINE_HEALTH_COMMIT}/engine_data.csv"
)
ENGINE_HEALTH_PATH = RAW / "engine_health" / "engine_data.csv"
ENGINE_HEALTH_COLUMNS = [
    "Engine RPM", "Lub Oil Pressure", "Fuel Pressure", "Coolant Pressure",
    "Lub Oil Temp", "Coolant Temp", "Engine Condition",
]

# ── Safe pickle loading ─────────────────────────────────────────────────────
# Exactly what an EngineAD file (and a freshly pickled list of DataFrames) uses.
# numpy 1.x spells two of these under numpy.core instead of numpy._core.
ALLOWED_GLOBALS = frozenset({
    ("builtins", "slice"),
    ("numpy", "dtype"),
    ("numpy", "ndarray"),
    ("numpy._core.multiarray", "_reconstruct"),
    ("numpy._core.numeric", "_frombuffer"),
    ("numpy.core.multiarray", "_reconstruct"),
    ("numpy.core.numeric", "_frombuffer"),
    ("pandas._libs.internals", "_unpickle_block"),
    ("pandas.core.frame", "DataFrame"),
    ("pandas.core.indexes.base", "Index"),
    ("pandas.core.indexes.base", "_new_Index"),
    ("pandas.core.indexes.range", "RangeIndex"),
    ("pandas.core.internals.managers", "BlockManager"),
})


class _AllowListUnpickler(pickle.Unpickler):
    def find_class(self, module: str, name: str):
        if (module, name) not in ALLOWED_GLOBALS:
            raise pickle.UnpicklingError(
                f"refusing to load {module}.{name}: not one of the numpy/pandas classes a table needs"
            )
        return super().find_class(module, name)


def load_pickle_safely(path: Path | str):
    """Open a pickle of numpy/pandas tables without letting it run anything else."""
    with open(path, "rb") as f:
        return _AllowListUnpickler(f).load()


def sha256_of(path: Path | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ── EngineAD: loading and features ──────────────────────────────────────────
def load_enginead_truck(path: Path | str) -> dict:
    """One truck's file → raw segments, one label per segment, and the truck's name.

    y is 0 (every tick normal), 1 (every tick early fault) or -1 (the segment
    straddles a change; a handful per truck, left out of every experiment).
    """
    segments = load_pickle_safely(path)
    if not isinstance(segments, list) or not segments:
        raise ValueError(f"{path}: expected a non-empty list of segments")
    X = np.empty((len(segments), SEGMENT_LEN, len(PCS)), dtype=np.float32)
    y = np.empty(len(segments), dtype=np.int8)
    for i, seg in enumerate(segments):
        if not isinstance(seg, pd.DataFrame) or len(seg) != SEGMENT_LEN or not {*PCS, "label"} <= set(seg.columns):
            raise ValueError(f"{path}: segment {i} is not a {SEGMENT_LEN}-row table with {PCS} and 'label'")
        X[i] = seg[PCS].to_numpy(np.float32)
        labels = seg["label"].to_numpy()
        y[i] = 1 if (labels == 1).all() else 0 if (labels == 0).all() else -1
    name = str(segments[0]["vehicle_id"].iloc[0]) if "vehicle_id" in segments[0] else Path(path).stem
    return {"X": X, "y": y, "vehicle": name}


STATS = ("mean", "std", "min", "max", "slope", "roughness")
FEATURE_NAMES = [f"{pc}_{s}" for pc in PCS for s in STATS]
FEATURE_VERSION = 1  # bump when segment_features changes, so cached tables are rebuilt


def segment_features(X: np.ndarray) -> np.ndarray:
    """(segments, ticks, channels) → (segments, channels × 6).

    Per channel: mean, standard deviation, min, max, least-squares slope per tick,
    and roughness (mean absolute tick-to-tick change). Order matches FEATURE_NAMES.
    """
    X = np.asarray(X, dtype=np.float64)
    n, ticks, channels = X.shape
    t = np.arange(ticks, dtype=np.float64) - (ticks - 1) / 2.0
    slope = np.einsum("ntc,t->nc", X, t) / (t ** 2).sum()
    stats = np.stack(
        [X.mean(1), X.std(1), X.min(1), X.max(1), slope, np.abs(np.diff(X, axis=1)).mean(1)], axis=2
    )
    return stats.reshape(n, channels * len(STATS)).astype(np.float32)


def enginead_files(directory: Path | str = ENGINEAD_DIR) -> list[Path]:
    """The truck files present, in truck-number order."""
    return sorted(Path(directory).glob("truck_*-1.pickle"), key=lambda p: int(p.name.split("_")[1].split("-")[0]))


def build_enginead_table(files: list[Path], cache: Path | None = None, log=print) -> dict:
    """Features and labels for every segment of every file, in time order per truck.

    Returns arrays aligned row by row: features, y (0/1/-1), truck (the number in
    the file name), pos (segment index within its truck, i.e. time order).
    With cache set, the table is read from / saved to that .npz; the key is the
    file names and sizes, so adding or replacing a file rebuilds it.
    """
    key = hashlib.sha256(
        "|".join([f"v{FEATURE_VERSION}"] + [f"{p.name}:{p.stat().st_size}" for p in files]).encode()
    ).hexdigest()
    if cache is not None and Path(cache).exists():
        with np.load(cache, allow_pickle=False) as z:
            if str(z["key"]) == key:
                log(f"  features read from {Path(cache).name}")
                return {k: z[k] for k in ("features", "y", "truck", "pos")}
    parts: dict[str, list] = {"features": [], "y": [], "truck": [], "pos": []}
    for p in files:
        number = int(p.name.split("_")[1].split("-")[0])
        d = load_enginead_truck(p)
        parts["features"].append(segment_features(d["X"]))
        parts["y"].append(d["y"])
        parts["truck"].append(np.full(len(d["y"]), number, dtype=np.int16))
        parts["pos"].append(np.arange(len(d["y"]), dtype=np.int32))
        log(f"  {p.name}: {len(d['y']):5d} segments, {int((d['y'] == 1).sum()):4d} early-fault, "
            f"{int((d['y'] == -1).sum())} mixed")
    table = {k: np.concatenate(v) for k, v in parts.items()}
    if cache is not None:
        Path(cache).parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(cache, key=np.array(key), **table)
    return table


# ── Splits and metrics ──────────────────────────────────────────────────────
def blocked_folds(n: int, k: int = 5, purge: int = 5):
    """Contiguous time blocks, one per fold; yields (train_idx, test_idx).

    Neighbouring segments are consecutive minutes of the same drive and look
    alike, so a random split would let a detector see the test segments' twins.
    Training skips `purge` segments on each side of the test block.
    """
    if not 2 <= k <= n:
        raise ValueError("need 2 <= k <= n")
    edges = np.linspace(0, n, k + 1).astype(int)
    for a, b in zip(edges[:-1], edges[1:]):
        train = np.concatenate([np.arange(0, max(a - purge, 0)), np.arange(min(b + purge, n), n)])
        yield train.astype(int), np.arange(a, b)


def rank_metrics(score, y) -> dict:
    """ROC-AUC and average precision of `score` for y == 1; None when only one class is present."""
    y = np.asarray(y)
    if len(y) == 0 or y.min() == y.max():
        return {"auc": None, "ap": None}
    return {"auc": float(roc_auc_score(y, score)), "ap": float(average_precision_score(y, score))}


def alert_threshold(train_normal_scores, quantile: float = 0.95) -> float:
    """Score above which a segment raises an alert: 5% of the training normals would."""
    return float(np.quantile(train_normal_scores, quantile))


def alert_counts(score, y, threshold: float) -> dict:
    """How many held-out normals and faults score above the threshold."""
    score, y = np.asarray(score), np.asarray(y)
    return {
        "normal": int((y == 0).sum()), "normal_alerts": int(((y == 0) & (score > threshold)).sum()),
        "fault": int((y == 1).sum()), "fault_alerts": int(((y == 1) & (score > threshold)).sum()),
    }


def add_counts(total: dict, part: dict) -> dict:
    return {k: total.get(k, 0) + v for k, v in part.items()}


# ── Engine-health table ─────────────────────────────────────────────────────
def load_engine_health(path: Path | str = ENGINE_HEALTH_PATH, verify: bool = True) -> pd.DataFrame:
    """The 19,535-row table, columns renamed to ENGINE_HEALTH_COLUMNS.

    With verify, the file must be byte-identical to the pinned copy.
    """
    if verify and sha256_of(path) != ENGINE_HEALTH_SHA256:
        raise ValueError(f"{path} is not the pinned copy (sha256 differs); fetch it again with fetch_real_data.py")
    df = pd.read_csv(path)
    if [c.lower() for c in df.columns] != [c.lower() for c in ENGINE_HEALTH_COLUMNS]:
        raise ValueError(f"{path}: unexpected columns {list(df.columns)}")
    df.columns = ENGINE_HEALTH_COLUMNS
    return df


def md5_of(path: Path | str) -> str:
    h = hashlib.md5()  # noqa: S324 - integrity check against the publisher's checksum, not security
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def verify_enginead_files(files: list[Path]) -> dict[int, str]:
    """Check each truck file against the pinned checksum before anything opens it.

    Returns {truck number: md5}. A file that is unknown, the wrong size or has a
    different checksum raises ValueError, so edited or damaged data is never read.
    """
    out: dict[int, str] = {}
    for p in files:
        number = int(p.name.split("_")[1].split("-")[0])
        if number not in ENGINEAD_FILES:
            raise ValueError(f"{p.name}: not an EngineAD {ENGINEAD_VERSION} file")
        _, size, md5 = ENGINEAD_FILES[number]
        if p.stat().st_size != size or md5_of(p) != md5:
            raise ValueError(f"{p.name}: does not match the published checksum; fetch it again with fetch_real_data.py")
        out[number] = md5
    return out
