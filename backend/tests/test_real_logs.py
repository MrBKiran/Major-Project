"""
Tests for simulator/real_logs.py: the loaders for public real-driving OBD-II logs
(see docs/real-driving.md). They build tiny stand-in files, so no download is needed.

What they protect is quiet misreading of real data:
  * carOBD's rows end with a comma, which makes pandas shift every value one column;
  * real logs have gaps, irregular timestamps and sensors the app has no name for;
  * a column that has been misread must stop the load, not feed a model.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "simulator"))
import real_logs as rl  # noqa: E402

CAROBD_HEADER = (
    "ENGINE_RUN_TINE (),ENGINE_RPM (),VEHICLE_SPEED (),THROTTLE (),ENGINE_LOAD (),COOLANT_TEMPERATURE (),"
    "LONG_TERM_FUEL_TRIM_BANK_1 (),SHORT_TERM_FUEL_TRIM_BANK_1 (),INTAKE_MANIFOLD_PRESSURE (),FUEL_TANK (),"
    "ABSOLUTE_THROTTLE_B (),PEDAL_D (),PEDAL_E (),COMMANDED_THROTTLE_ACTUATOR (),FUEL_AIR_COMMANDED_EQUIV_RATIO (),"
    "ABSOLUTE_BAROMETRIC_PRESSURE (),RELATIVE_THROTTLE_POSITION (),INTAKE_AIR_TEMP (),TIMING_ADVANCE (),"
    "CATALYST_TEMPERATURE_BANK1_SENSOR1 (),CATALYST_TEMPERATURE_BANK1_SENSOR2 (),CONTROL_MODULE_VOLTAGE (),"
    "COMMANDED_EVAPORATIVE_PURGE (),TIME_RUN_WITH_MIL_ON (),TIME_SINCE_TROUBLE_CODES_CLEARED (),"
    "DISTANCE_TRAVELED_WITH_MIL_ON (),WARM_UPS_SINCE_CODES_CLEARED ()"
)


def carobd_row(rpm=900.0, speed=20.0, throttle=21.0, load=40.0, coolant=53.0, ltft=-4.7, stft=-10.9, map_=43.0,
               iat=30.0, volts=13.9) -> str:
    v = [95.0, rpm, speed, throttle, load, coolant, ltft, stft, map_, 80.0, 49.0, 16.0, 31.0, 17.0, 0.0, 100.0, 0.0,
         iat, 17.0, 402.7, 101.4, volts, 0.0, 0.0, 1886.0, 0.0, 63.0]
    assert len(v) == 27
    return ", ".join(f"{x:.6f}" for x in v) + ","          # a trailing comma, as in the real files


def write_carobd(path: Path, rows: list[str], header: str = CAROBD_HEADER) -> Path:
    path.write_text(header + "\r\n" + "\r\n".join(rows) + "\r\n")
    return path


# ── carOBD ──────────────────────────────────────────────────────────────────
def test_carobd_values_land_in_the_right_columns(tmp_path):
    f = write_carobd(tmp_path / "drive12.csv", [carobd_row(), carobd_row(rpm=1500.0, speed=35.0, coolant=60.0)])
    d = rl.load_carobd(f)
    assert d["engine_rpm"].tolist() == [900.0, 1500.0]
    assert d["speed"].tolist() == [20.0, 35.0]
    assert d["coolant_temp"].tolist() == [53.0, 60.0]       # not the fuel trim next to it
    assert d["intake_air_temp"].tolist() == [30.0, 30.0]
    assert d["battery_voltage"].tolist() == [13.9, 13.9]
    assert d["intake_manifold_pressure"].tolist() == [43.0, 43.0]


def test_plain_pandas_would_have_shifted_every_column(tmp_path):
    f = write_carobd(tmp_path / "x.csv", [carobd_row(rpm=900.0, coolant=53.0)])
    naive = pd.read_csv(f)                                   # what a careless loader does
    naive.columns = [c.split(" (")[0] for c in naive.columns]
    assert naive.loc[naive.index[0], "COOLANT_TEMPERATURE"] != 53.0     # the shift this loader exists to prevent
    assert rl.load_carobd(f)["coolant_temp"].iloc[0] == 53.0


def test_carobd_rows_are_half_a_second_apart_and_the_engine_state_follows_rpm(tmp_path):
    f = write_carobd(tmp_path / "idle3.csv", [carobd_row(rpm=0.0, speed=0.0), carobd_row(rpm=800.0)])
    d = rl.load_carobd(f)
    assert d["ts_s"].tolist() == pytest.approx([0.0, rl.CAROBD_SECONDS_PER_ROW])
    assert d["ignition"].tolist() == ["off", "on"]
    assert d["trip"].iloc[0] == "idle3" and d["kind"].iloc[0] == "idle" and d["source"].iloc[0] == "carOBD"
    assert rl.running_rows(d)["engine_rpm"].tolist() == [800.0]


def test_signals_the_log_does_not_carry_are_absent_not_invented(tmp_path):
    d = rl.load_carobd(write_carobd(tmp_path / "x.csv", [carobd_row()]))
    for missing in ("lub_oil_pressure", "lub_oil_temp", "fuel_pressure", "tyre_pressure", "brake_fluid_pct",
                    "maf_rate", "ambient_temp"):
        assert missing not in d.columns


@pytest.mark.filterwarnings("ignore::pandas.errors.ParserWarning")
def test_a_file_with_the_wrong_number_of_columns_is_refused(tmp_path):
    short = ",".join(CAROBD_HEADER.split(",")[:26])
    with pytest.raises(ValueError, match="expected 27 columns"):
        rl.load_carobd(write_carobd(tmp_path / "x.csv", [carobd_row()], header=short))


def test_a_file_missing_a_needed_column_is_refused(tmp_path):
    renamed = CAROBD_HEADER.replace("COOLANT_TEMPERATURE ()", "COOLANT_TEMP ()")
    with pytest.raises(ValueError, match="missing columns"):
        rl.load_carobd(write_carobd(tmp_path / "x.csv", [carobd_row()], header=renamed))


def test_a_misread_column_stops_the_load(tmp_path):
    rows = [carobd_row(volts=1885.0) for _ in range(10)]     # supply voltage reading like a time counter
    with pytest.raises(ValueError, match="battery_voltage.*misread"):
        rl.load_carobd(write_carobd(tmp_path / "x.csv", rows))


def test_carobd_files_are_ordered_by_kind_then_number_and_filtered(tmp_path):
    for name in ("long2", "idle10", "idle2", "drive1", "live3", "notes", "ufpe5"):
        (tmp_path / f"{name}.csv").write_text("x\n")
    assert [p.stem for p in rl.carobd_files(tmp_path)] == ["idle2", "idle10", "ufpe5", "live3", "drive1", "long2"]
    assert [p.stem for p in rl.carobd_files(tmp_path, kinds=("long", "idle"))] == ["long2", "idle2", "idle10"]
    (tmp_path / "obdiidata").mkdir()
    (tmp_path / "obdiidata" / "idle1.csv").write_text("x\n")
    assert [p.stem for p in rl.carobd_files(tmp_path)] == ["idle1"]      # the data folder wins when present


# ── VED ─────────────────────────────────────────────────────────────────────
def ved_csv(path: Path) -> Path:
    cols = ["DayNum", "VehId", "Trip", "Timestamp(ms)", "Latitude[deg]", "Longitude[deg]", "Vehicle Speed[km/h]",
            "MAF[g/sec]", "Engine RPM[RPM]", "Absolute Load[%]", "OAT[DegC]"]
    nan = np.nan
    rows = [  # VehId, Trip, ms, speed, maf, rpm, load, oat
        (7, 1, 5000, 30.0, nan, 1500.0, nan, nan),      # the trip clock starts at this reading (5 s in the file)
        (7, 1, 5400, 31.0, 6.0, nan, nan, 12.0),        # same second: the last reading of each signal wins
        (7, 1, 6100, 32.0, nan, 1600.0, 40.0, nan),
        (7, 1, 16100, 33.0, nan, 1700.0, nan, nan),     # a 10 s silence: held values must run out
        (7, 2, 100, 0.0, 2.0, 0.0, 10.0, 9.0),          # engine off
        (9, 3, 0, 50.0, 8.0, 2000.0, 50.0, 8.0),        # a car that is not in the ICE list
    ]
    pd.DataFrame([(1.0, v, t, ms, 42.0, -83.0, sp, maf, rpm, ld, oat) for v, t, ms, sp, maf, rpm, ld, oat in rows],
                 columns=cols).to_csv(path, index=False)
    return path


def test_ved_week_is_binned_to_seconds_held_briefly_and_zeroed_per_trip(tmp_path):
    d = rl.load_ved_week(ved_csv(tmp_path / "w.csv"), veh_ids={7})
    assert set(d["veh_id"]) == {7} and sorted(d["trip"].unique()) == ["7-1", "7-2"]
    t1 = d[d["trip"] == "7-1"].set_index("ts_s")
    assert t1.index.min() == 0 and t1.index.max() == 11                # 5 s .. 16 s, shifted to start at 0
    assert t1.loc[0, "speed"] == 31.0 and t1.loc[0, "engine_rpm"] == 1500.0     # last reading of each signal
    assert t1.loc[0, "maf_rate"] == 6.0 and t1.loc[0, "ambient_temp"] == 12.0
    assert np.isnan(t1.loc[0, "absolute_load"])                         # not read yet: a gap, not a guess
    assert t1.loc[1, "engine_rpm"] == 1600.0 and t1.loc[1, "absolute_load"] == 40.0
    assert t1.loc[1, "maf_rate"] == 6.0                                 # read a second earlier, held
    assert t1.loc[6, "engine_rpm"] == 1600.0 and np.isnan(t1.loc[6, "maf_rate"])    # 5 s hold: MAF ran out first
    assert np.isnan(t1.loc[7, "engine_rpm"]) and np.isnan(t1.loc[10, "speed"])      # then gaps
    assert t1.loc[11, "engine_rpm"] == 1700.0 and t1.loc[11, "speed"] == 33.0
    assert (d["source"] == "VED").all()


def test_ved_hold_limit_leaves_long_silences_as_gaps(tmp_path):
    d = rl.load_ved_week(ved_csv(tmp_path / "w.csv"), veh_ids={7}, hold_s=2)
    t1 = d[d["trip"] == "7-1"].set_index("ts_s")
    assert t1.loc[3, "engine_rpm"] == 1600.0 and np.isnan(t1.loc[4, "engine_rpm"])


def test_ved_engine_state_filtering_and_missing_optional_columns(tmp_path):
    f = ved_csv(tmp_path / "w.csv")
    assert set(rl.load_ved_week(f)["veh_id"]) == {7, 9}
    d = rl.load_ved_week(f, veh_ids={7})
    assert d[d["trip"] == "7-2"]["ignition"].iloc[0] == "off"          # rpm 0
    assert rl.load_ved_week(f, veh_ids={123}).empty
    slim = pd.read_csv(f).drop(columns=["Absolute Load[%]"])           # a layout without one optional signal
    slim.to_csv(tmp_path / "slim.csv", index=False)
    assert rl.load_ved_week(tmp_path / "slim.csv", veh_ids={7})["absolute_load"].isna().all()


def test_ved_static_tables_with_different_type_column_names(tmp_path):
    pytest.importorskip("openpyxl")
    data = tmp_path / "Data"
    data.mkdir()
    pd.DataFrame({"VehId": [2, 5], "Vehicle Type": ["ICE", "HEV"], "Vehicle Class": ["Car", "Car"],
                  "Engine Configuration & Displacement": ["4-FI 2.0L", "4-GAS/ELECTRIC 2.0L"]}
                 ).to_excel(data / "VED_Static_Data_ICE&HEV.xlsx", index=False)
    pd.DataFrame({"VehId": [41], "EngineType": ["EV"], "Vehicle Class": ["Car"],
                  "Engine Configuration & Displacement": ["ELECTRIC"]}
                 ).to_excel(data / "VED_Static_Data_PHEV&EV.xlsx", index=False)
    st = rl.load_ved_static(tmp_path)
    assert st["vehicle_type"].tolist() == ["ICE", "HEV", "EV"]
    assert rl.ved_ice_ids(tmp_path) == {2}


# ── shared ──────────────────────────────────────────────────────────────────
def test_resample_to_one_hertz_keeps_the_last_reading_and_bridges_short_gaps():
    df = pd.DataFrame({"ts_s": [0.0, 0.5, 1.0, 1.5, 4.0], "engine_rpm": [800.0, 810.0, 820.0, 830.0, 900.0],
                       "speed": [0.0, 1.0, np.nan, np.nan, 5.0], "trip": "t", "ignition": "on"})
    r = rl.resample_1hz(df, hold_s=2).set_index("ts_s")
    assert r.index.tolist() == [0, 1, 2, 3, 4]
    assert r.loc[0, "engine_rpm"] == 810.0 and r.loc[1, "engine_rpm"] == 830.0     # last reading of each second
    assert r.loc[1, "speed"] == 1.0                                                # held from second 0
    assert r.loc[2, "speed"] == 1.0 and np.isnan(r.loc[3, "speed"])                # 2 s hold, then a gap
    assert r.loc[4, "speed"] == 5.0 and r["trip"].eq("t").all()


def test_every_mapped_signal_is_a_signal_the_app_knows():
    mapped = [*rl.CAROBD_COLUMNS.values(), *rl.VED_COLUMNS.values()]
    assert set(mapped) <= set(rl.APP_SIGNALS)
    assert set(rl.PLAUSIBLE) <= set(rl.APP_SIGNALS)
