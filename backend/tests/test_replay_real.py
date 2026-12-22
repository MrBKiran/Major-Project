"""
Tests for simulator/replay_real.py: replaying a real logged drive as AutoSaarthi telemetry.

What they protect:
  * a replayed row has exactly the simulator's keys, so the backend and apps need no changes;
  * what the log does not carry is null, never a made-up number, and the row says it is a replay;
  * a stopped real car is never reported PARKED (gear and park brake are unknown);
  * the pacing, the VIN check and the choice of drive behave, and a bad request fails with a message.
They use tiny stand-in files and a fake clock, so no download and no broker are needed.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from .test_real_logs import carobd_row, ved_csv, write_carobd

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "simulator"))
import real_logs as rl  # noqa: E402
import replay  # noqa: E402
import replay_real as rr  # noqa: E402


def one_second_log() -> pd.DataFrame:
    """A few seconds of a car that idles, pulls away, then has its engine switched off."""
    return pd.DataFrame({
        "ts_s": [0, 1, 2, 3],
        "engine_rpm": [900.0, 900.0, 1800.0, 0.0],
        "speed": [0.0, 0.0, 40.0, 0.0],
        "coolant_temp": [30.0, np.nan, 31.0, 31.0],
        "battery_voltage": [13.8, 13.8, 13.9, 12.4],
    })


def build_carobd_root(tmp_path: Path, names=("drive3", "idle1")) -> Path:
    d = tmp_path / "carobd" / "obdiidata"
    d.mkdir(parents=True)
    for n in names:
        write_carobd(d / f"{n}.csv", [carobd_row(rpm=900.0 + 10 * i, speed=20.0 + i) for i in range(8)])
    return tmp_path


# ── the row ──────────────────────────────────────────────────────────────────

def test_a_replayed_row_has_exactly_the_simulators_keys_plus_its_two_labels():
    sim_row = replay.Fleet().tick()[0]
    row = rr.make_row({"ts_s": 0, "engine_rpm": 900.0, "speed": 0.0}, vin="REAL-1", source="replay:x", ts=1.0)
    assert set(row) == set(sim_row) | {"source", "real_data"}


def test_signals_the_log_lacks_are_null_and_present_ones_are_numbers():
    row = rr.make_row({"ts_s": 5, "engine_rpm": 1234.5678, "speed": 12.0}, vin="REAL-1", source="s", ts=1.0)
    assert row["engine_rpm"] == 1234.568 and row["speed"] == 12.0
    for missing in ("lub_oil_pressure", "brake_fluid_pct", "tyre_pressure", "coolant_temp", "maf_rate"):
        assert row[missing] is None
    assert row["sim_seconds"] == 5.0


def test_gaps_and_odd_values_become_null_and_the_row_is_valid_json():
    row = rr.make_row({"ts_s": 0, "engine_rpm": 900.0, "coolant_temp": np.nan, "speed": np.inf,
                       "battery_voltage": "n/a", "engine_load": None}, vin="REAL-1", source="s", ts=1.0)
    for k in ("coolant_temp", "speed", "battery_voltage", "engine_load"):
        assert row[k] is None
    json.dumps(row, allow_nan=False)          # no NaN or Infinity, which strict JSON parsers reject


def test_the_row_says_it_is_a_replay_and_invents_no_faults_or_wear():
    row = rr.make_row({"ts_s": 0, "engine_rpm": 900.0}, vin="REAL-1", source="replay:carOBD/drive12.csv", ts=1.0)
    assert row["real_data"] is True and row["source"] == "replay:carOBD/drive12.csv"
    assert row["dtc_codes"] == [] and row["_progress"] is None and row["_degradation"] is None
    assert row["odometer_km"] is None and row["gear"] is None and row["park_brake"] is None


@pytest.mark.parametrize("rec,expected", [
    ({"engine_rpm": 0.0, "speed": 0.0}, "IGNITION_OFF"),
    ({"engine_rpm": 900.0, "speed": 0.0}, "STOPPED_BRIEF"),     # gear and park brake unknown: never PARKED
    ({"engine_rpm": 1800.0, "speed": 40.0}, "DRIVING"),
    ({"engine_rpm": 900.0, "speed": np.nan}, "STOPPED_BRIEF"),
])
def test_a_stopped_real_car_is_never_reported_parked(rec, expected):
    row = rr.make_row({"ts_s": 0, **rec}, vin="REAL-1", source="s", ts=1.0)
    assert row["drive_state"] == expected


def test_the_backends_own_ingest_accepts_a_replayed_row():
    from app.ingest import _row_to_telemetry
    row = rr.make_row({"ts_s": 0, "engine_rpm": 900.0, "speed": 0.0, "coolant_temp": 30.0},
                      vin="REAL-1", source="s", ts=1_700_000_000.0)
    t = _row_to_telemetry("REAL-1", row)
    assert (t.vin, t.engine_rpm, t.coolant_temp, t.lub_oil_pressure) == ("REAL-1", 900.0, 30.0, None)
    assert t.drive_state == "STOPPED_BRIEF" and t.dtc_codes == [] and t.ts.year == 2023


# ── replaying and pacing ─────────────────────────────────────────────────────

def test_rows_come_in_log_order_each_stamped_when_it_is_made():
    ticks = iter(range(100, 200))
    rows = list(rr.replay_rows(one_second_log(), vin="REAL-1", source="s", clock=lambda: float(next(ticks))))
    assert [r["sim_seconds"] for r in rows] == [0, 1, 2, 3]
    assert [r["ts"] for r in rows] == [100.0, 101.0, 102.0, 103.0]
    assert [r["drive_state"] for r in rows] == ["STOPPED_BRIEF", "STOPPED_BRIEF", "DRIVING", "IGNITION_OFF"]
    assert rows[1]["coolant_temp"] is None                       # the log's gap stays a gap


def test_rows_are_sent_one_over_speedup_seconds_apart_and_ticks_stops_early():
    sent, naps = [], []
    n = rr.run(rr.replay_rows(one_second_log(), vin="V", source="s"), sent.append,
               speedup=4.0, ticks=3, sleep=naps.append)
    assert n == 3 and len(sent) == 3 and len(naps) == 3
    assert all(0.20 < s <= 0.25 for s in naps)                   # 1/4 s, less the time the sink took


def test_the_whole_log_is_sent_when_no_limit_is_given():
    sent = []
    assert rr.run(rr.replay_rows(one_second_log(), vin="V", source="s"), sent.append, speedup=50, sleep=lambda s: None) == 4
    assert len(sent) == 4


@pytest.mark.parametrize("bad", [0, -1, math.nan])
def test_a_speedup_that_is_not_positive_is_refused(bad):
    with pytest.raises(ValueError, match="speedup"):
        rr.run(iter([]), lambda r: None, speedup=bad)


def test_the_printer_shows_a_gap_as_a_dash_instead_of_failing(capsys):
    row = rr.make_row({"ts_s": 0, "engine_rpm": 900.0, "speed": 0.0}, vin="REAL-1", source="replay:x", ts=1.0)
    rr.stdout_sink()(row)
    out = capsys.readouterr().out
    assert "coolant     -" in out and "rpm    900" in out and "[replay:x]" in out


# ── choosing a drive ─────────────────────────────────────────────────────────

def test_a_carobd_drive_is_found_by_name_with_or_without_the_extension(tmp_path):
    root = build_carobd_root(tmp_path) / "carobd"
    for name in ("drive3", "drive3.csv"):
        df, source = rr.load_carobd_drive(root, name)
        assert source == "replay:carOBD/drive3.csv" and len(df) >= 3
        # carOBD rows are 0.49 s apart, so seconds 0 holds rows 0 to 2 (rpm 900, 910, 920); the last one wins
        assert df["engine_rpm"].iloc[0] == 920.0 and df["coolant_temp"].iloc[0] == 53.0


def test_an_unknown_carobd_drive_is_refused_with_the_names_that_exist(tmp_path):
    root = build_carobd_root(tmp_path) / "carobd"
    with pytest.raises(ValueError, match="no carOBD drive called 'drive99'.*drive3"):
        rr.load_carobd_drive(root, "drive99")


def test_a_ved_trip_defaults_to_the_longest_petrol_car_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(rl, "ved_ice_ids", lambda root: {7})
    weeks = tmp_path / "weeks"
    weeks.mkdir()
    ved_csv(weeks / "VED_180101_week.csv")
    df, source = rr.load_ved_trip(weeks, tmp_path, "VED_180101_week.csv", None)
    assert set(df["trip"]) == {"7-1"} and source == "replay:VED/VED_180101_week.csv/7-1"
    df2, _ = rr.load_ved_trip(weeks, tmp_path, "VED_180101_week.csv", "7-2")
    assert set(df2["trip"]) == {"7-2"}


def test_a_ved_request_that_matches_nothing_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(rl, "ved_ice_ids", lambda root: {7})
    weeks = tmp_path / "weeks"
    weeks.mkdir()
    ved_csv(weeks / "VED_180101_week.csv")
    with pytest.raises(ValueError, match="no trip '99-9'"):
        rr.load_ved_trip(weeks, tmp_path, "VED_180101_week.csv", "99-9")
    with pytest.raises(ValueError, match="no VED week file"):
        rr.load_ved_trip(weeks, tmp_path, "VED_000000_week.csv", None)
    monkeypatch.setattr(rl, "ved_ice_ids", lambda root: {123})      # none of this week's cars
    with pytest.raises(ValueError, match="no petrol-car trips"):
        rr.load_ved_trip(weeks, tmp_path, "VED_180101_week.csv", None)


# ── the command line ─────────────────────────────────────────────────────────

def test_list_shows_the_available_carobd_drives(tmp_path, capsys):
    root = build_carobd_root(tmp_path)
    assert rr.main(["--source", "carobd", "--list", "--data-root", str(root)]) == 0
    out = capsys.readouterr().out
    assert "2 carOBD drives" in out and "drive3" in out and "idle1" in out


def test_a_drive_prints_as_json_rows_that_a_strict_parser_accepts(tmp_path, capsys):
    root = build_carobd_root(tmp_path)
    rc = rr.main(["--source", "carobd", "--file", "drive3", "--no-mqtt", "--json", "--ticks", "3",
                  "--speedup", "1000", "--data-root", str(root)])
    assert rc == 0
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("{")]
    rows = [json.loads(ln, parse_constant=lambda c: pytest.fail(f"non-JSON constant {c}")) for ln in lines]
    assert len(rows) == 3 and all(r["real_data"] and r["vin"] == "REAL-CAROBD-01" for r in rows)


@pytest.mark.parametrize("vin", ["", "A" * 18, "REAL/1", "REAL+1", "REAL#1", "REAL 1"])
def test_a_vin_that_cannot_be_an_mqtt_topic_or_fit_the_table_is_refused(tmp_path, capsys, vin):
    root = build_carobd_root(tmp_path)
    rc = rr.main(["--source", "carobd", "--file", "drive3", "--no-mqtt", "--vin", vin, "--data-root", str(root)])
    assert rc == 2 and "--vin" in capsys.readouterr().err


@pytest.mark.parametrize("argv,message", [
    (["--source", "carobd"], "needs --file"),
    (["--source", "ved"], "needs --week"),
    (["--source", "carobd", "--file", "drive3", "--speedup", "0"], "speedup"),
    (["--source", "carobd", "--file", "nope"], "no carOBD drive"),
])
def test_a_bad_request_fails_with_a_message_not_a_traceback(tmp_path, capsys, argv, message):
    root = build_carobd_root(tmp_path)
    assert rr.main([*argv, "--no-mqtt", "--data-root", str(root)]) == 2
    assert message in capsys.readouterr().err


def test_publishing_uses_the_simulators_sink_and_the_same_broker_settings(tmp_path, monkeypatch):
    root = build_carobd_root(tmp_path)
    seen, sent = {}, []

    def fake_mqtt_sink(host, port, prefix):
        seen.update(host=host, port=port, prefix=prefix)
        return sent.append

    monkeypatch.setattr(replay, "mqtt_sink", fake_mqtt_sink)
    monkeypatch.setenv("MQTT_HOST", "broker.test")
    monkeypatch.setenv("MQTT_PORT", "1884")
    monkeypatch.setenv("MQTT_TOPIC_PREFIX", "demo")
    rc = rr.main(["--source", "carobd", "--file", "drive3", "--ticks", "2", "--speedup", "1000",
                  "--data-root", str(root)])
    assert rc == 0 and seen == {"host": "broker.test", "port": 1884, "prefix": "demo"}
    assert len(sent) == 2 and sent[0]["vin"] == "REAL-CAROBD-01"
    rc = rr.main(["--source", "carobd", "--file", "drive3", "--ticks", "1", "--speedup", "1000", "--host", "h2",
                  "--port", "1", "--prefix", "p2", "--data-root", str(root)])
    assert rc == 0 and seen == {"host": "h2", "port": 1, "prefix": "p2"}


def test_the_broker_settings_come_from_the_projects_env_file(tmp_path, monkeypatch):
    # The shell does not have them, only .env does. Reading the shell alone published to
    # port 1883 while ingest listened on the port in .env.
    root = build_carobd_root(tmp_path)
    (tmp_path / ".env").write_text("MQTT_HOST=broker.env\nMQTT_PORT=1885  # not 1883\nMQTT_TOPIC_PREFIX=cars\n")
    seen = {}

    def fake_mqtt_sink(host, port, prefix):
        seen.update(host=host, port=port, prefix=prefix)
        return lambda row: None

    monkeypatch.setattr(replay, "mqtt_sink", fake_mqtt_sink)
    monkeypatch.setattr(replay, "ROOT", tmp_path)
    for key in ("MQTT_HOST", "MQTT_PORT", "MQTT_TOPIC_PREFIX"):
        monkeypatch.delenv(key, raising=False)
    rc = rr.main(["--source", "carobd", "--file", "drive3", "--ticks", "1", "--speedup", "1000",
                  "--data-root", str(root)])
    assert rc == 0 and seen == {"host": "broker.env", "port": 1885, "prefix": "cars"}
