"""ml/train/train_all.py: what it must never do to the committed metrics and plots."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "ml" / "train" / "train_all.py"


@pytest.fixture(scope="module")
def train_all():
    spec = importlib.util.spec_from_file_location("train_all", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_a_training_run_cannot_change_the_committed_records(train_all, tmp_path):
    (tmp_path / "m2_metrics.json").write_text('{"ai4i_benchmark_table": [1, 2]}')
    (tmp_path / "m1_confusion_matrix.png").write_bytes(b"png-before")

    with train_all.keep_records(tmp_path):
        (tmp_path / "m2_metrics.json").write_text('{"ai4i_benchmark_table": []}')   # emptied
        (tmp_path / "m1_confusion_matrix.png").unlink()                              # deleted
        (tmp_path / "new_plot.png").write_bytes(b"x")                                # added
        (tmp_path / "m1_health_classifier.joblib").write_bytes(b"model")             # a model

    assert (tmp_path / "m2_metrics.json").read_text() == '{"ai4i_benchmark_table": [1, 2]}'
    assert (tmp_path / "m1_confusion_matrix.png").read_bytes() == b"png-before"
    assert not (tmp_path / "new_plot.png").exists()
    assert (tmp_path / "m1_health_classifier.joblib").read_bytes() == b"model"       # kept


def test_update_metrics_keeps_the_new_numbers(train_all, tmp_path):
    (tmp_path / "m4_metrics.json").write_text("old")
    with train_all.keep_records(tmp_path, keep=False):
        (tmp_path / "m4_metrics.json").write_text("new")
    assert (tmp_path / "m4_metrics.json").read_text() == "new"


def test_records_come_back_even_when_training_fails(train_all, tmp_path):
    (tmp_path / "m1_metrics.json").write_text("before")
    with pytest.raises(RuntimeError):
        with train_all.keep_records(tmp_path):
            (tmp_path / "m1_metrics.json").write_text("half-written")
            raise RuntimeError("training crashed")
    assert (tmp_path / "m1_metrics.json").read_text() == "before"


def test_missing_models_names_what_the_backend_needs(train_all, tmp_path):
    assert set(train_all.missing_models(tmp_path)) == set(train_all.REQUIRED)
    for name in train_all.REQUIRED:
        (tmp_path / name).write_bytes(b"m")
    assert train_all.missing_models(tmp_path) == []


def test_the_backends_three_required_models_are_in_the_list(train_all):
    # api_health refuses to be "ready" without these; train_all must produce them.
    for name in ("m1_health_classifier.joblib", "m2_component_classifier.joblib",
                 "m2_progress_regressor.joblib"):
        assert name in train_all.REQUIRED


def test_missing_lists_the_untrained_models_and_trains_nothing(train_all, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(train_all, "missing_models", lambda: ["ueba_baseline.joblib"])
    monkeypatch.setattr(train_all, "run_step", lambda script: pytest.fail(f"ran {script}"))
    assert train_all.main(["--missing"]) == 0
    assert capsys.readouterr().out.split() == ["ueba_baseline.joblib"]


def test_hybrid_only_trains_that_model_and_keeps_the_committed_metrics(train_all, tmp_path, monkeypatch):
    metrics = tmp_path / "obd_models_metrics.json"
    metrics.write_text("committed")
    ran = []

    def fake_step(script):
        ran.append(script)
        metrics.write_text("new")

    monkeypatch.setattr(train_all, "ARTIFACTS", tmp_path)
    monkeypatch.setattr(train_all, "CAROBD", tmp_path)
    monkeypatch.setattr(train_all, "run_step", fake_step)
    assert train_all.main(["--hybrid-only"]) == 0
    assert ran == ["train_obd_models.py"] and metrics.read_text() == "committed"
    assert train_all.main(["--hybrid-only", "--update-metrics"]) == 0
    assert metrics.read_text() == "new"


def test_hybrid_only_without_the_download_says_how_to_get_it(train_all, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(train_all, "CAROBD", tmp_path / "carobd")
    monkeypatch.setattr(train_all, "run_step", lambda script: pytest.fail(f"ran {script}"))
    assert train_all.main(["--hybrid-only"]) == 1
    assert "git clone" in capsys.readouterr().err
