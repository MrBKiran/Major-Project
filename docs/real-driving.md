# Real driving data

AutoSaarthi's models learn from the project's own simulator (`simulator/vehicles.yaml`). This
guide adds real cars without needing a car or an OBD-II reader: two public datasets of real
driving, recorded through the same OBD-II port the app is designed for. With them you can:

1. **replay a real drive through the app**, so the backend and apps receive real readings;
2. **compare real readings with the simulator's**, signal by signal;
3. **test the normal-behaviour detector (M4) on real healthy driving**, to see whether its
   2% false-alarm rate holds on a real car.

What real data cannot do here: neither dataset contains a single real failure. So the failure
models (M1 health class, M2 component failure) stay trained on the simulator, and nothing below
measures how well any model detects real wear. Real logs also lack oil pressure, fuel pressure,
tyre pressure and brake fluid, which a plain OBD-II reader cannot read, so M1, M2 and the served
M4 cannot score a real car as they stand.

## The two datasets

| | carOBD | VED (Vehicle Energy Dataset) |
|---|---|---|
| What | One 2014 Toyota Etios, 129 drives (idle, campus, commute, highway, long trips), logged for a master's thesis | 383 cars in Ann Arbor, USA, Nov 2017 to Nov 2018; 264 are petrol (the only ones used here) |
| Readings | about 2 a second; 27 OBD-II values | irregular, about 1 a second per signal, often with gaps |
| Signals the app uses | RPM, speed, throttle, engine load, coolant, manifold pressure, intake air temperature, battery voltage | RPM, speed, air flow, outside temperature |
| Licence | "free to everyone"; the author asks you to cite the thesis article | Apache-2.0 |
| Cite | the thesis article "Detecting Anomalies in the Engine Coolant Sensor Using One-Class Classifiers", IEEE ([link](https://ieeexplore.ieee.org/abstract/document/8891367)) | "Vehicle Energy Dataset (VED), A Large-scale Dataset for Vehicle Energy Consumption Research", IEEE Transactions on Intelligent Transportation Systems, 2020 ([doi](https://doi.org/10.1109/TITS.2020.3035596)) |
| Source | https://github.com/eron93br/carOBD | https://github.com/gsoh/VED |

Two things about the raw files that the loaders (`simulator/real_logs.py`) handle for you, because
each one silently produces wrong numbers otherwise:

- **carOBD rows end with an extra comma.** Read the normal way, pandas shifts every value one
  column to the left, so "coolant" holds the wrong sensor's readings. The loader reads it correctly
  and refuses a file whose readings are physically impossible.
- **carOBD's README says one reading a second; the files hold about two.** The engine run-time
  counter in all 129 files advances 0.49 s per row, so the loader uses 0.492 s.

Nothing from either dataset is committed. They go in `data/raw/`, which git ignores.

## Getting the data

From the project folder (Command Prompt on Windows; the same commands work in PowerShell and on
Linux with `/` instead of `\`):

```
git clone https://github.com/eron93br/carOBD data\raw\carobd
git clone https://github.com/gsoh/VED data\raw\ved
```

Then extract VED's two archives, `data\raw\ved\Data\VED_DynamicData_Part1.7z` and `...Part2.7z`,
into `data\raw\ved_extracted`. Use 7-Zip (right-click the file, 7-Zip, "Extract files...", and
type the folder), or:

```
pip install py7zr
py7zr x data\raw\ved\Data\VED_DynamicData_Part1.7z data\raw\ved_extracted
py7zr x data\raw\ved\Data\VED_DynamicData_Part2.7z data\raw\ved_extracted
```

You should end up with 54 files named like `VED_171101_week.csv` directly in
`data\raw\ved_extracted`. Sizes: carOBD about 92 MB, the VED download about 340 MB, extracted
about 3 GB. carOBD alone is enough for the replay; VED is only needed for the comparisons.

## 1. Replaying a real drive through the app

`simulator/replay_real.py` publishes a logged drive to the same MQTT topic as the simulator,
`fleet/{vin}/telemetry`, in the same row format, one logged second per second by default.

```
python simulator\replay_real.py --source carobd --list
python simulator\replay_real.py --source carobd --file drive12 --no-mqtt --ticks 20
python simulator\replay_real.py --source carobd --file drive12 --speedup 10
python simulator\replay_real.py --source ved --week VED_180321_week.csv --list
```

`--no-mqtt` prints the rows instead of publishing them. `--speedup 10` plays ten logged seconds
each second. The broker settings default to `MQTT_HOST`, `MQTT_PORT` and `MQTT_TOPIC_PREFIX`,
the same as the simulator and the ingest service.

What a replayed row contains:

- **Readings the log has**, rounded to three decimals.
- **`null` for readings it does not have** (oil pressure, brake fluid, tyre pressure, and air
  flow for carOBD). Nothing is filled in or made up.
- **`source`** (for example `replay:carOBD/drive12.csv`) and **`real_data: true`**, so the row
  says what it is.
- **No fault codes and no wear**: `dtc_codes` is empty and the simulator's hidden wear fields
  are `null`.
- **A cautious drive state.** The logs don't record the gear or the park brake, so a stopped
  car with the engine running reads `STOPPED_BRIEF`, never `PARKED`. The agent's safety rules
  treat that as "not safe to interrupt the driver".

**Where it shows up.** Rows are stored under the ID given with `--vin` (default
`REAL-CAROBD-01`, at most 17 letters, digits, `-` or `_`). The dashboard's fleet list reads the
`vehicles` table, so a new ID is stored but not listed. To watch a real drive on the dashboard,
replay it under one of the demo cars' IDs with the simulator stopped, for example
`--vin MH12AB1001`. The dashboard then shows the real drive as that demo car, and it does not
display the `source` label, so say so if you present it. The replay was tested with a stand-in
for the MQTT connection and against the backend's own ingest code; it was not run against a
real broker and dashboard.

## 2. How real driving compares with the simulator

`python ml\train\compare_real_sim.py` puts every shared signal side by side: 149,433 running
seconds of the Etios, 9.6 million of the 264 VED petrol cars, and healthy runs of each of the
simulator's five drive cycles. Results: `ml/artifacts/real_vs_sim_metrics.json`.

| Signal | Real, median (5th to 95th percentile) | Simulator, median (5th to 95th) | Real readings inside the simulator's normal band |
|---|---|---|---|
| RPM, Etios | 1,070 (650 to 2,047) | 2,013 (670 to 2,756) | 85% |
| RPM, VED | 1,296 (633 to 2,343) | same | 86% |
| Coolant, Etios (°C) | 87 (55 to 90) | 92.6 (87.9 to 94.0) | 83% |
| Battery voltage, Etios (V) | 13.73 (13.46 to 14.14) | 14.19 (13.91 to 14.31) | 80% |
| Engine load, Etios (%) | 30 (21 to 67) | 44 (31 to 54) | 88% |
| Manifold pressure, Etios (kPa) | 31 (21 to 68) | 53 (42 to 56) | 46% |
| Intake air temperature, Etios (°C) | 45 (31 to 60) | 39.5 (31.6 to 40.7) | 51% |
| Air flow, VED (g/s) | 5.8 (2.6 to 32.1) | 19.4 (11.9 to 22.3) | 78% |
| Outside temperature, VED (°C) | 15 (−5 to 33) | 36.8 (30.8 to 37.8) | 34% |
| Speed, VED (km/h) | 37 (0 to 82) | 30 (0 to 89) | 96% |

What it shows:

- **The simulator's signals are in the right physical ranges but not the right places within
  them.** Its engines turn at about twice the real median RPM, draw three times the real air flow,
  and sit at higher manifold pressure: they work harder than ordinary driving does.
- **Real engines start cold; simulated ones never do.** 10% of the Etios's running time has
  coolant below 70 °C (warming up from about 25 °C); the simulator has none.
- **The simulator's readings are steadier and more tightly bunched** than a real car's (narrow
  95% ranges for coolant, voltage and intake air), which matters for any detector calibrated on it.
- **The outside temperature differs by design.** The simulator models a hot-climate Indian fleet;
  VED was recorded through Michigan winters. That gap is climate, not a simulator error.
- **Some relationships are looser in the simulator.** RPM tracks air flow with a correlation of
  0.73 in VED but 0.40 in the simulator, and speed tracks RPM at 0.89 in the Etios against 0.67.

`vehicles.yaml` was deliberately left unchanged. Retuning it would change the training data, and
with it every trained model and every committed metric in `ml/artifacts/`. If you want to retune
it, these numbers are the place to start, but treat it as its own piece of work.

## 3. Does M4's 2% false-alarm rate hold on a real car?

M4 learns, from healthy simulated cars, what each sensor should read given how hard the engine is
working, and flags windows it cannot explain. It is calibrated so about 2% of healthy windows
alarm. `python ml\train\eval_real_m4.py` measures that on real healthy driving, using the
backend's scoring code (`backend/app/ml/anomaly.py`) unchanged, narrowed to the signals the logs
have:

- **Etios:** checks RPM, coolant and battery voltage, given engine load, throttle, manifold
  pressure, intake air temperature and speed.
- **VED:** checks RPM only, given air flow, outside temperature and speed.

Windows are built like the simulator's: one reading a minute, up to 180 per window, at several
start offsets. Results: `ml/artifacts/real_m4_metrics.json` and `real_m4_alarms.png`.

![False alarms on healthy driving](../ml/artifacts/real_m4_alarms.png)

| Detector | Tested on | Healthy windows flagged |
|---|---|---|
| Trained on the simulator | 800 held-out simulated cars | 2.1% |
| Trained on the simulator | the real Etios (2,455 windows) | **100%** |
| Trained on the simulator | the real Etios, warm engine only (2,175) | **100%** |
| Trained on the simulator | 84 VED cars, RPM only (6,957 windows) | **75.5%** (per car: median 80%) |
| Calibrated on 104 Etios drives (78 to fit, 26 to set the threshold) | 25 Etios drives it never saw (480 windows) | 2.9% |
| Same, warm engine only | the same 25 drives (420 windows) | 3.1% |

**The simulator-trained detector cannot be used on a real car as it is.** It flags every Etios
window, mostly because real coolant and battery voltage run at different levels from the
simulator's (their averages are behind almost all of the warm-engine alarms). On VED it flags
three windows in four.

**The method itself carries over once it is calibrated on the car.** Fitted on 78 of the Etios's
drives and given its threshold on 26 more, it flags 2.9% of the windows in the 25 drives it never
saw, close to the 2% it was set for.

How large a fault it can then notice was tested by adding a constant to one sensor in those 25
unseen drives. These faults are injected, not real:

| Offset added | Calibrated on the Etios, all readings | Calibrated on the Etios, warm engine only | Simulator-trained, on simulated cars |
|---|---|---|---|
| coolant +2 °C | 2.9% (not seen) | 3.1% (not seen) | 100% |
| coolant +4 °C | 2.9% (not seen) | 8.3% | 100% |
| coolant +10 °C | 2.9% (not seen) | 96.7% | 100% |
| coolant +20 °C | 47.7% | 100% | 100% |
| battery −0.3 V | 2.9% (not seen) | 9.3% | 100% |
| battery −0.6 V | 44.0% | 73.1% | 100% |
| battery −1.0 V | 95.6% | 100% | 100% |

- **A cold start hides coolant faults.** With warm-up included, coolant varies by 7.7 °C around
  what the load explains, so even +10 °C goes unseen. On a warm engine the variation is 2.9 °C,
  and +10 °C is caught almost every time. A real deployment would judge coolant only on a warm
  engine, or give the model the engine's warm-up as context.
- **The simulator flatters detection.** Every offset, even +2 °C, is caught in 100% of simulated
  windows, because simulated sensors are far steadier than real ones. On a real car the smallest
  reliably visible faults are around +10 °C of coolant and −0.6 to −1.0 V of battery voltage.

Limits: the calibration and offset tests use one car; VED scores only 84 of its 264 cars, because
most trips are too short to give 8 one-a-minute readings with all four signals present; and no
real fault exists in any of these logs.

## What to say in a report

- The models are trained and tested on simulated data. Their accuracy figures describe the
  simulator, not real cars.
- Real driving from two public datasets (one Etios, 264 US petrol cars) shows the simulator's
  signals are physically plausible but differ in level, spread and cold-start behaviour.
- A normal-behaviour detector trained on the simulator raises false alarms on almost all real
  healthy driving (100% on the Etios, 75% on VED). The same method, calibrated on the real car,
  holds about 3% on drives it has not seen, and catches injected faults of about +10 °C coolant
  (warm engine) and −0.6 to −1.0 V battery voltage.
- So the approach transfers, but each car (or car model) needs calibrating on its own healthy
  driving, and failure prediction on real cars would need real failure records, which no public
  dataset found for this project provides.

## Reproducing

```
python ml\train\compare_real_sim.py     # about 3 minutes; writes real_vs_sim_metrics.json
python ml\train\eval_real_m4.py         # about 5 minutes; writes real_m4_metrics.json and the chart
```

Both read `data/raw/` as described above, use fixed seeds, and gave byte-identical results on
repeat runs. Neither is part of `train_all.py`, so the app's normal setup does not need these
downloads.

Tests that need no download: `backend/tests/test_real_logs.py` (loaders),
`test_replay_real.py` (replay) and `test_real_m4.py` (the evaluation's building blocks). They
run with the rest of the backend tests. To run only these without the database, from `backend/`:

```
python -m pytest --noconftest tests/test_real_logs.py tests/test_replay_real.py tests/test_real_m4.py
```
