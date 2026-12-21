"""
Tests for the real-data helpers in ml/train/real_data.py (see docs/real-data.md).

They need no downloaded data: they build tiny stand-ins, so they run anywhere. What
they protect is the part that could do harm or quietly flatter a result:

  * the pickle loader must refuse anything but plain numpy/pandas tables, because
    EngineAD ships as pickle files and a pickle can run code when it is opened;
  * the time-blocked split must leave a gap and never put a segment in both halves;
  * a downloaded file that does not match its published checksum must not be read.
"""

from __future__ import annotations

import os
import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ml" / "train"))
import real_data as rd  # noqa: E402


# ── helpers ─────────────────────────────────────────────────────────────────
def make_segment(label: int | list = 0, rows: int = rd.SEGMENT_LEN, seed: int = 0, vehicle: str = "7") -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    df = pd.DataFrame(rng.normal(size=(rows, len(rd.PCS))), columns=rd.PCS)
    df["label"] = label
    df["vehicle_id"] = vehicle
    return df


def dump(obj, path: Path) -> Path:
    with open(path, "wb") as f:
        pickle.dump(obj, f)
    return path


class Boom:
    """Pickles into a call to `fn(*args)` the moment it is loaded by an ordinary pickle.load."""

    def __init__(self, fn, *args):
        self.fn, self.args = fn, args

    def __reduce__(self):
        return self.fn, self.args


# ── the pickle loader ───────────────────────────────────────────────────────
def test_a_plain_pickle_that_runs_a_command_is_refused_and_does_not_run(tmp_path):
    marker = tmp_path / "ran"
    bad = dump(Boom(os.system, f"touch {marker}"), tmp_path / "bad.pickle")
    with pytest.raises(pickle.UnpicklingError, match="refusing to load"):
        rd.load_pickle_safely(bad)
    assert not marker.exists()


def test_a_numpy_function_that_executes_a_string_is_refused_too(tmp_path):
    # numpy ships functions that exec() their argument, so allowing "everything in numpy" would be unsafe.
    runstring = getattr(__import__("numpy.testing._private.utils", fromlist=["x"]), "runstring", None)
    if runstring is None:
        pytest.skip("this numpy has no runstring")
    marker = tmp_path / "ran"
    bad = dump(Boom(runstring, f"open({str(marker)!r}, 'w').close()", {}), tmp_path / "bad.pickle")
    with pytest.raises(pickle.UnpicklingError, match="refusing to load"):
        rd.load_pickle_safely(bad)
    assert not marker.exists()


def test_pandas_read_pickle_cannot_be_used_to_open_a_second_file(tmp_path):
    inner = dump([make_segment()], tmp_path / "inner.pickle")
    outer = dump(Boom(pd.read_pickle, str(inner)), tmp_path / "outer.pickle")
    with pytest.raises(pickle.UnpicklingError, match="refusing to load"):
        rd.load_pickle_safely(outer)


def test_a_list_of_tables_round_trips(tmp_path):
    segs = [make_segment(0, seed=1), make_segment(1, seed=2)]
    got = rd.load_pickle_safely(dump(segs, tmp_path / "ok.pickle"))
    assert len(got) == 2
    for a, b in zip(segs, got):
        pd.testing.assert_frame_equal(a, b)


def test_the_allow_list_names_classes_not_whole_packages():
    assert all(isinstance(m, str) and isinstance(n, str) and n for m, n in rd.ALLOWED_GLOBALS)
    assert not any(n == "*" for _, n in rd.ALLOWED_GLOBALS)
    assert ("os", "system") not in rd.ALLOWED_GLOBALS and ("builtins", "eval") not in rd.ALLOWED_GLOBALS


# ── reading a truck ─────────────────────────────────────────────────────────
def test_a_truck_file_becomes_arrays_with_one_label_per_segment(tmp_path):
    mixed = make_segment(0, seed=3)
    mixed.loc[100:, "label"] = 1
    segs = [make_segment(0, seed=1), make_segment(1, seed=2), mixed]
    d = rd.load_enginead_truck(dump(segs, tmp_path / "truck_7-1.pickle"))
    assert d["X"].shape == (3, rd.SEGMENT_LEN, len(rd.PCS))
    assert d["y"].tolist() == [0, 1, -1]
    assert d["vehicle"] == "7"


def test_a_segment_of_the_wrong_length_is_rejected(tmp_path):
    path = dump([make_segment(rows=299)], tmp_path / "truck_7-1.pickle")
    with pytest.raises(ValueError, match="segment 0"):
        rd.load_enginead_truck(path)


def test_a_file_that_is_not_a_list_of_segments_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="non-empty list"):
        rd.load_enginead_truck(dump(make_segment(), tmp_path / "truck_7-1.pickle"))


# ── features ────────────────────────────────────────────────────────────────
def test_segment_features_have_the_documented_shape_and_order():
    ticks, channels = rd.SEGMENT_LEN, len(rd.PCS)
    X = np.zeros((2, ticks, channels))
    X[0] = np.arange(channels)                      # each channel constant: value = its index
    X[1, :, 0] = 2.0 * np.arange(ticks)             # channel 0 a ramp of 2 per tick
    F = rd.segment_features(X)
    assert F.shape == (2, channels * len(rd.STATS)) and len(rd.FEATURE_NAMES) == F.shape[1]
    col = {n: i for i, n in enumerate(rd.FEATURE_NAMES)}
    assert F[0, col["PC4_mean"]] == pytest.approx(3.0)
    assert F[0, col["PC4_std"]] == pytest.approx(0.0) and F[0, col["PC4_slope"]] == pytest.approx(0.0)
    assert F[0, col["PC4_roughness"]] == pytest.approx(0.0)
    assert F[1, col["PC1_slope"]] == pytest.approx(2.0, rel=1e-5)
    assert F[1, col["PC1_roughness"]] == pytest.approx(2.0, rel=1e-5)
    assert F[1, col["PC1_min"]] == pytest.approx(0.0) and F[1, col["PC1_max"]] == pytest.approx(2.0 * (ticks - 1), rel=1e-5)


def test_the_feature_table_is_cached_and_rebuilt_when_a_file_changes(tmp_path):
    a = dump([make_segment(0, seed=1), make_segment(1, seed=2)], tmp_path / "truck_1-1.pickle")
    b = dump([make_segment(0, seed=3)], tmp_path / "truck_2-1.pickle")
    cache, seen = tmp_path / "cache.npz", []
    first = rd.build_enginead_table([a, b], cache=cache, log=seen.append)
    assert first["features"].shape[0] == 3 and first["truck"].tolist() == [1, 1, 2] and first["pos"].tolist() == [0, 1, 0]
    assert first["y"].tolist() == [0, 1, 0]
    seen.clear()
    again = rd.build_enginead_table([a, b], cache=cache, log=seen.append)
    assert any("read from" in line for line in seen)
    np.testing.assert_array_equal(first["features"], again["features"])
    dump([make_segment(0, seed=3), make_segment(0, seed=4)], b)    # a different file under the same name
    seen.clear()
    rebuilt = rd.build_enginead_table([a, b], cache=cache, log=seen.append)
    assert not any("read from" in line for line in seen) and rebuilt["features"].shape[0] == 4


# ── the time-blocked split ──────────────────────────────────────────────────
@pytest.mark.parametrize("n,k,purge", [(100, 5, 5), (57, 4, 3), (20, 5, 0), (1000, 5, 10)])
def test_blocked_folds_cover_every_segment_once_and_never_leak(n, k, purge):
    seen = []
    for train, test in rd.blocked_folds(n, k, purge):
        assert len(test) > 0 and len(train) > 0
        assert test.tolist() == list(range(test[0], test[-1] + 1))                 # one contiguous block
        assert not set(train) & set(test)
        gap = np.minimum(np.abs(train - test[0]), np.abs(train - test[-1]))        # distance to the block edge
        assert gap.min() > purge or train.size == 0
        seen.extend(test.tolist())
    assert sorted(seen) == list(range(n))


def test_blocked_folds_reject_nonsense():
    with pytest.raises(ValueError):
        list(rd.blocked_folds(10, 1, 0))
    with pytest.raises(ValueError):
        list(rd.blocked_folds(3, 5, 0))


# ── metrics ─────────────────────────────────────────────────────────────────
def test_rank_metrics_perfect_and_single_class():
    assert rd.rank_metrics([0.1, 0.2, 0.8, 0.9], [0, 0, 1, 1]) == {"auc": 1.0, "ap": 1.0}
    assert rd.rank_metrics([0.1, 0.2], [0, 0]) == {"auc": None, "ap": None}
    assert rd.rank_metrics([], []) == {"auc": None, "ap": None}


def test_alert_threshold_and_counts_accept_one_threshold_per_segment():
    thr = rd.alert_threshold(np.arange(101.0))
    assert thr == pytest.approx(95.0)
    score, y = np.array([1.0, 9.0, 2.0, 8.0]), np.array([0, 0, 1, 1])
    assert rd.alert_counts(score, y, 5.0) == {"normal": 2, "normal_alerts": 1, "fault": 2, "fault_alerts": 1}
    assert rd.alert_counts(score, y, np.array([10.0, 10.0, 0.0, 10.0])) == {
        "normal": 2, "normal_alerts": 0, "fault": 2, "fault_alerts": 1}
    assert rd.add_counts({"a": 1}, {"a": 2, "b": 3}) == {"a": 3, "b": 3}


# ── checksums ───────────────────────────────────────────────────────────────
def test_the_pinned_truck_list_is_complete_and_well_formed():
    assert sorted(rd.ENGINEAD_FILES) == list(range(1, 26))
    ids = [i for i, _, _ in rd.ENGINEAD_FILES.values()]
    assert len(set(ids)) == 25
    for _, size, md5 in rd.ENGINEAD_FILES.values():
        assert size > 0 and len(md5) == 32 and set(md5) <= set("0123456789abcdef")


def test_a_truck_file_that_does_not_match_its_checksum_is_refused(tmp_path):
    fake = dump([make_segment()], tmp_path / "truck_7-1.pickle")
    with pytest.raises(ValueError, match="published checksum"):
        rd.verify_enginead_files([fake])


def test_a_file_that_is_not_an_enginead_truck_is_refused(tmp_path):
    odd = dump([make_segment()], tmp_path / "truck_99-1.pickle")
    with pytest.raises(ValueError, match="not an EngineAD"):
        rd.verify_enginead_files([odd])


def test_the_engine_health_table_must_be_the_pinned_copy(tmp_path):
    csv = tmp_path / "engine_data.csv"
    csv.write_text(",".join(c.lower() for c in rd.ENGINE_HEALTH_COLUMNS) + "\n" + ",".join(["1"] * 7) + "\n")
    with pytest.raises(ValueError, match="pinned copy"):
        rd.load_engine_health(csv)
    df = rd.load_engine_health(csv, verify=False)          # header case does not matter; names are normalised
    assert list(df.columns) == rd.ENGINE_HEALTH_COLUMNS and len(df) == 1


def test_the_engine_health_table_with_other_columns_is_refused(tmp_path):
    csv = tmp_path / "other.csv"
    csv.write_text("a,b\n1,2\n")
    with pytest.raises(ValueError, match="unexpected columns"):
        rd.load_engine_health(csv, verify=False)
