"""
Download the two real datasets used by the real-data experiments (docs/real-data.md).

    python ml/train/fetch_real_data.py --engine-health        # 1 MB
    python ml/train/fetch_real_data.py --trucks 7 12 20        # a few trucks
    python ml/train/fetch_real_data.py --all-trucks            # all 25, about 6 GB

Everything lands in data/raw/, which git ignores. Each file is checked against a
checksum pinned in this script, so a truncated download, a changed upstream file
or a swapped file is refused rather than used. Files already on disk with the
right checksum are skipped, so an interrupted run can simply be started again.

EngineAD is CC BY-NC 4.0 (non-commercial, attribution required): cite
Hojjati et al. 2023 and the 2026 EngineAD paper, and do not put the files in the
repository or in any shipped build.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

import requests

from real_data import (
    ENGINE_HEALTH_PATH, ENGINE_HEALTH_SHA256, ENGINE_HEALTH_URL, ENGINEAD_DIR, ENGINEAD_DOI, ENGINEAD_FILES,
)

DATAVERSE = "https://borealisdata.ca/api/access/datafile"



def _digest(path: Path, algo: str) -> str:
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _download(url: str, dest: Path, algo: str, expected: str, expected_bytes: int | None = None) -> None:
    """Fetch url to dest, via a temporary name, and keep it only if the checksum matches."""
    if dest.exists() and _digest(dest, algo) == expected:
        print(f"  {dest.name}: already here, checksum ok")
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    h = hashlib.new(algo)
    got = 0
    with requests.get(url, stream=True, timeout=(15, 120)) as r:
        r.raise_for_status()
        with open(part, "wb") as f:
            for block in r.iter_content(1 << 20):
                f.write(block)
                h.update(block)
                got += len(block)
    if h.hexdigest() != expected or (expected_bytes is not None and got != expected_bytes):
        part.unlink(missing_ok=True)
        raise SystemExit(
            f"{dest.name}: downloaded {got} bytes with {algo} {h.hexdigest()}, expected "
            f"{expected_bytes} bytes and {expected}. Not kept."
        )
    part.replace(dest)
    print(f"  {dest.name}: {got / 1e6:.1f} MB, checksum ok")


def fetch_engine_health() -> None:
    print("Engine-health table (Hugging Face, pinned commit):")
    _download(ENGINE_HEALTH_URL, ENGINE_HEALTH_PATH, "sha256", ENGINE_HEALTH_SHA256)


def fetch_trucks(numbers: list[int]) -> None:
    missing = [n for n in numbers if n not in ENGINEAD_FILES]
    if missing:
        raise SystemExit(f"no such truck(s): {missing}; EngineAD has trucks 1 to 25")
    total = sum(ENGINEAD_FILES[n][1] for n in numbers)
    print(f"EngineAD (doi:{ENGINEAD_DOI}, CC BY-NC 4.0): {len(numbers)} truck(s), {total / 1e9:.2f} GB")
    for n in sorted(numbers):
        file_id, size, md5 = ENGINEAD_FILES[n]
        _download(f"{DATAVERSE}/{file_id}", ENGINEAD_DIR / f"truck_{n}-1.pickle", "md5", md5, size)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--engine-health", action="store_true", help="the 19,535-row engine table (1 MB)")
    p.add_argument("--trucks", type=int, nargs="+", metavar="N", help="EngineAD trucks by number (1-25)")
    p.add_argument("--all-trucks", action="store_true", help="all 25 EngineAD trucks (about 6 GB)")
    a = p.parse_args(argv)
    if not (a.engine_health or a.trucks or a.all_trucks):
        p.error("choose --engine-health, --trucks N [N ...] or --all-trucks")
    if a.engine_health:
        fetch_engine_health()
    if a.trucks or a.all_trucks:
        fetch_trucks(sorted(ENGINEAD_FILES) if a.all_trucks else a.trucks)
    return 0


if __name__ == "__main__":
    sys.exit(main())
