"""
Window features for the OBD-only models (M1-OBD, M2-OBD).

The app's M1/M2 read 15 sensors, five of which (oil pressure, oil temperature, fuel
pressure, tyre pressure, brake fluid) a plain OBD-II reader cannot report. A real car
seen through a reader, such as a replayed public drive (simulator/replay_real.py),
sends those as null. The OBD-only models are trained on the hybrid data of
docs/real-driving.md (real Etios driving with the simulator's faults added, plus
simulated windows) and read only the eight signals below, over the last five minutes
of the engine running.

This module is the single source of the window and its features: training
(ml/train/hybrid_real_faults.py, train_obd_models.py) and serving (app/ml/predict.py)
both import it.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

# What carOBD records, and so what the OBD-only models read.
SIGNALS = ["engine_rpm", "coolant_temp", "battery_voltage", "engine_load", "throttle_position",
           "intake_manifold_pressure", "intake_air_temp", "speed"]

# Sensors a plain OBD-II reader does not report. A window where all of them are missing
# came from a reader, so the full M1/M2 cannot score it.
READER_CANNOT_SEE = ["lub_oil_pressure", "lub_oil_temp", "fuel_pressure", "tyre_pressure", "brake_fluid_pct"]

WINDOW_S = 300       # five minutes of the engine running, one reading a second

# Health class from wear progress, as the training set labels it
# (ml/train/generate_dataset.py::health_class): below 0.25 Excellent, below 0.5 Good,
# below 0.8 Needs Service, else Critical. M1-OBD is M2-OBD's verdict mapped through this.
HEALTH_CUTOFFS = [(0.25, "Excellent"), (0.5, "Good"), (0.8, "Needs Service")]


def health_class(progress: float) -> str:
    for upper, label in HEALTH_CUTOFFS:
        if progress < upper:
            return label
    return "Critical"


def obd_only(window: pd.DataFrame) -> bool:
    """True when every sensor a reader cannot see is missing throughout the window."""
    if window.empty:
        return False
    for name in READER_CANNOT_SEE:
        if name in window.columns and pd.to_numeric(window[name], errors="coerce").notna().any():
            return False
    return True


def running_tail(window: pd.DataFrame, n: int = WINDOW_S) -> pd.DataFrame | None:
    """The last `n` readings with the engine turning and all eight signals present, or None."""
    if window.empty or any(s not in window.columns for s in SIGNALS):
        return None
    w = window[SIGNALS].apply(pd.to_numeric, errors="coerce")
    w = w[(w["engine_rpm"] > 0) & w.notna().all(axis=1)]
    if len(w) < n:
        return None
    return w.tail(n).reset_index(drop=True)


def features(w: pd.DataFrame) -> dict:
    """What the OBD-only models see of a window: levels, spread and a few fault-shaped summaries."""
    f = {}
    for s in SIGNALS:
        v = w[s].to_numpy(dtype=float)
        f[f"{s}_mean"] = float(np.mean(v))
        f[f"{s}_std"] = float(np.std(v))
        f[f"{s}_p10"] = float(np.quantile(v, 0.1))
        f[f"{s}_p90"] = float(np.quantile(v, 0.9))
    rpm = w["engine_rpm"].to_numpy(dtype=float)
    idle = w["speed"].to_numpy(dtype=float) < 1
    f["rpm_jitter"] = float(np.std(np.diff(rpm)))
    f["idle_rpm_std"] = float(np.std(rpm[idle])) if idle.sum() >= 20 else float("nan")
    coolant = w["coolant_temp"].to_numpy(dtype=float)
    f["coolant_max"] = float(np.max(coolant))
    f["coolant_slope_per_min"] = float(np.polyfit(np.arange(len(coolant)) / 60.0, coolant, 1)[0])
    f["cold_share"] = float(np.mean(coolant < 70))
    return f


FEATURES = list(features(pd.DataFrame({s: np.zeros(WINDOW_S) for s in SIGNALS})).keys())
