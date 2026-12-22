"""
Train every model the backend needs, in one command.

    python ml/train/train_all.py                  # from the project root
    python ml/train/train_all.py --update-metrics # keep the new metrics and plots too
    python ml/train/train_all.py --missing        # only list what is not trained yet
    python ml/train/train_all.py --hybrid-only    # train only the OBD-only model, for replayed
                                                  # real cars (needs data/raw/carobd)

Why this exists: the trained models (ml/artifacts/*.joblib) are not in git, so a
fresh checkout has none, and /api/health/ready answers 503 until they exist.

By default the committed metrics and plots (ml/artifacts/*.json, *.png) are put
back exactly as they were after training. They are the record of the reviewed
run, and a rerun on a machine without data/raw/ai4i2020.csv would otherwise
overwrite the AI4I benchmark table in m2_metrics.json with an empty one. Pass
--update-metrics when you really want the new numbers.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ARTIFACTS = ROOT / "ml" / "artifacts"
DATASET = ROOT / "data" / "synthetic" / "vehicle_training_set.csv"
# Raw telemetry sequences for the sequence models. Not committed (about 13 MB
# compressed, rebuilt deterministically in seconds); it must describe the same
# simulated vehicles as DATASET, so it is rebuilt whenever DATASET is.
SEQUENCES = ROOT / "data" / "synthetic" / "vehicle_sequences.npz"
AI4I = ROOT / "data" / "raw" / "ai4i2020.csv"

# What the backend refuses to run without (see app/api_health.py), plus the
# anomaly detector and the UEBA Layer B baseline, which it uses when present
# (without the baseline, Layer B falls back to fixed cold-start rules).
REQUIRED = [
    "m1_health_classifier.joblib",
    "m2_component_classifier.joblib",
    "m2_progress_regressor.joblib",
    "m4_anomaly_detector.joblib",
    "ueba_baseline.joblib",
]
STEPS = ["train_m1_health.py", "train_m2_failure.py", "train_m4_anomaly.py",
         "train_ueba_baseline.py"]
# Scores cars seen through a plain OBD-II reader. Not in STEPS: it needs the carOBD
# download (docs/real-driving.md), which a normal setup and CI do without.
HYBRID_STEP = "train_obd_models.py"
HYBRID_MODEL = "m2_obd_component_classifier.joblib"
CAROBD = ROOT / "data" / "raw" / "carobd"
RECORD_SUFFIXES = (".json", ".png")


@contextmanager
def keep_records(artifacts: Path, keep: bool = True):
    """Put the metrics and plots in `artifacts` back as they were when the block ends.

    Files the block adds are removed; files it changes or deletes are restored.
    Model files (.joblib) are never touched. With keep=False this does nothing.
    """
    if not keep:
        yield
        return
    before = {p.name: p.read_bytes() for p in artifacts.iterdir()
              if p.is_file() and p.suffix in RECORD_SUFFIXES}
    try:
        yield
    finally:
        for p in artifacts.iterdir():
            if p.is_file() and p.suffix in RECORD_SUFFIXES and p.name not in before:
                p.unlink()
        for name, data in before.items():
            (artifacts / name).write_bytes(data)


def missing_models(artifacts: Path = ARTIFACTS) -> list[str]:
    return [n for n in REQUIRED if not (artifacts / n).exists()]


def run_step(script: str) -> None:
    print(f"\n=== {script}", flush=True)
    subprocess.run([sys.executable, str(HERE / script)], cwd=HERE, check=True)


def train_hybrid(keep: bool = True) -> int:
    if not CAROBD.is_dir():
        print("The carOBD drives are not in data/raw/carobd. Get them first (about 92 MB):\n"
              "  git clone --depth 1 https://github.com/eron93br/carOBD data/raw/carobd", file=sys.stderr)
        return 1
    with keep_records(ARTIFACTS, keep=keep):
        run_step(HYBRID_STEP)
    print(f"\nTrained: {HYBRID_MODEL}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--update-metrics", action="store_true",
                    help="keep the new metrics and plots instead of restoring the committed ones")
    only = ap.add_mutually_exclusive_group()
    only.add_argument("--missing", action="store_true",
                      help="list the models that are not trained yet, one per line, and exit")
    only.add_argument("--hybrid-only", action="store_true",
                      help="train only the OBD-only model (needs data/raw/carobd)")
    args = ap.parse_args(argv)

    if args.missing:
        for name in missing_models():
            print(name)
        return 0
    if args.hybrid_only:
        return train_hybrid(keep=not args.update_metrics)

    if not DATASET.exists():
        print(f"{DATASET.relative_to(ROOT)} is missing; generating it first.")
        run_step("generate_dataset.py")
        SEQUENCES.unlink(missing_ok=True)
    if not SEQUENCES.exists():
        print(f"{SEQUENCES.relative_to(ROOT)} is missing; generating it first.")
        run_step("generate_sequences.py")
    if not AI4I.exists():
        print(f"note: {AI4I.relative_to(ROOT)} is not here, so the AI4I benchmark table in "
              "m2_metrics.json is left empty by the training run"
              + (" (and WILL be overwritten: --update-metrics)." if args.update_metrics
                 else " (the committed table is kept)."))

    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    with keep_records(ARTIFACTS, keep=not args.update_metrics):
        for step in STEPS:
            run_step(step)

    missing = missing_models()
    if missing:
        print("\nStill missing after training: " + ", ".join(missing), file=sys.stderr)
        return 1
    print("\nAll models trained: " + ", ".join(REQUIRED))
    print("Metrics and plots " + ("updated." if args.update_metrics else "left as committed."))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
