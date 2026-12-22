# Real driving data

AutoSaarthi's models learn from the project's own simulator (`simulator/vehicles.yaml`). This
guide adds real cars without needing a car or an OBD-II reader: two public datasets of real
driving, recorded through the same OBD-II port the app is designed for. With them you can:

1. **replay a real drive through the app**, so the backend and apps receive real readings;
2. **compare real readings with the simulator's**, signal by signal;
3. **test the normal-behaviour detector (M4) on real healthy driving**, to see whether its
   2% false-alarm rate holds on a real car;
4. **build hybrid training data**: real healthy driving with the simulator's faults added on
   top, and see whether it trains a better fault classifier than the simulator alone;
5. **score real cars in the app** with OBD-only models trained on that hybrid data.

What real data cannot do here: neither dataset contains a single real failure. So the failure
models (M1 health class, M2 component failure) stay trained on the simulator, and nothing below
measures how well any model detects real wear. Real logs also lack oil pressure, fuel pressure,
tyre pressure and brake fluid, which a plain OBD-II reader cannot read, so M1, M2 and the served
M4 cannot score a real car as they stand. Section 5 adds OBD-only versions of M1 and M2 for that.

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
`vehicles` table, so register the car once before replaying it:

```
cd backend
python -m app.db.real_cars                  # REAL-CAROBD-01, a Toyota Etios
python -m app.db.real_cars --source ved     # REAL-VED-01
python -m app.db.real_cars --remove         # take REAL-CAROBD-01 off again
```

This adds the vehicle and a placeholder owner, "Public dataset (no owner)", with no phone,
no email and no consent to calls or notifications. The owner's preferred centre (default
`SC-PUN-01`, `--centre` to change it) decides which dealer group sees the car: Western Auto
staff by default, plus the platform admin. OEM users don't see it; Toyota isn't one of the
demo's brands. It has no build batch, so root-cause clusters skip it. Registering again is
harmless, and the command refuses to take over an existing vehicle's ID.

Then replay a drive, log in as `admin@autosaarthi.io` or `advisor@westernauto.example`, open
the car and press **Run agent analysis**:

```
python simulator\replay_real.py --source carobd --file live4 --speedup 10
```

The fleet list marks the car **Real drive**. Its panel names the dataset, says brake pads and
the oil pump aren't checked, and shows no odometer, because the logs have none. Run with the
OBD-only models trained (section 5), the agents rate it with M1-OBD and M2-OBD.

**Checked end to end on 21 December 2026**, with TimescaleDB, Mosquitto, the ingest service
and the API running locally:
- `live4` (1,564 logged seconds) replayed at `--speedup 100`; all 1,564 rows were stored.
- The admin and the Western Auto advisor saw the car; the Mahindra quality engineer and the
  Southern Motors advisor didn't, and got a 404 on its page.
- The advisor's agent run finished with M1-OBD rating it Excellent and no part flagged.

The page itself was checked with the web tests, not in a browser.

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

## 4. Hybrid data: real driving with simulated faults

No public log has a labelled failure, and the simulator's healthy driving does not look like a
real car's (section 2). Hybrid data takes the healthy part from real driving and only the fault
from the simulator:

- **Real part.** The Etios's 129 drives, one reading a second, cut into five-minute windows of
  the engine running (a stall starts a new window). Drives are split 3 in 5 for training (77
  drives, 488 overlapping windows) and 2 in 5 for testing (51 drives, 173 windows). No drive is
  on both sides.
- **Fault part.** `ml/train/hybrid_real_faults.py` reads each fault from
  `simulator/vehicles.yaml` and applies it exactly as the simulator does (same drivers, same
  wear curves). A drift is added to the real readings; extra noise is added so the variance
  rises by the same amount as in the simulator. Readings are then rounded back to what a reader
  reports (RPM in quarters, whole degrees, millivolts), so a 0.4 °C drift stays invisible, as it
  would on a real car.
- **Labels** follow the training set's rule: wear below 15% counts as healthy.

Only the faults a plain OBD-II reader can see can be added:

| Fault | Added | Dropped (no real log has the signal) |
|---|---|---|
| Water-pump impeller wear | coolant drifts up (to +14 °C, slow then fast), RPM noisier | oil temperature |
| Battery sulphation | voltage drops (to −1.4 V, steadily) | — |
| Injector fouling | RPM noisier | fuel pressure |
| Brake-pad wear, oil-pump pressure loss | not possible: they only move brake fluid and oil pressure | |

Each training window appears as recorded plus twice per fault at random wear; each test window
appears as recorded plus once per fault at early wear (15–50%) and once at late wear (50–97%).
That gives 3,416 training rows and 1,211 test rows. They are written, with the features below,
to `data/hybrid/carobd_hybrid_windows.csv`. The file is git-ignored because it is derived from
carOBD; the script rebuilds it in about four minutes.

### Does it train a better classifier?

Three classifiers with the same 37 features (each signal's level and spread, RPM jitter, idle
RPM spread, coolant peak and slope, share of cold readings) and the same settings, tested on the
same held-out real drives with faults added:

- **Simulator only**: trained on the same number of simulated windows, the way the app's models
  are trained now.
- **Hybrid**: trained on the hybrid training windows.
- **Both**: trained on the two together.

A classifier that calls everything a fault catches every fault, so each is held to the same
false-alarm budget: it may alarm on 5% of healthy windows, a level set on its own training data
(five folds grouped by drive, so the test drives play no part). This mirrors how M4 is
calibrated.

![Hybrid results](../ml/artifacts/hybrid_recall.png)

| Trained on | Healthy real windows flagged | Water pump, early / late | Battery, early / late | Injector, early / late |
|---|---|---|---|---|
| Simulator only | **96.5%** | 29% / 56% | 94% / 100% | 23% / 23% |
| Hybrid | 0.6% | 50% / 95% | 81% / 100% | 8% / 16% |
| Both | 2.3% | **68% / 97%** | **89% / 100%** | **18% / 33%** |

173 windows in each cell. The percentages under each fault are windows where the classifier
named the right part.

- **The simulator alone does not transfer.** On simulated test cars it flags 7% of healthy
  windows and scores 0.94 balanced accuracy. On the real car it flags 96.5% of healthy windows,
  mostly as a worn battery: the Etios charges at about 13.7 V, where the simulator's healthy car
  sits at 14.2 V. Its high battery figures mean nothing, because it calls nearly everything a
  fault.
- **Hybrid data fixes that, and adding simulated windows helps.** Trained on real driving, the
  classifier leaves 99% of healthy real windows alone and still catches 95% of late water-pump
  wear and all late battery wear. Adding the simulated windows ("Both") catches more early
  faults (68% of early water-pump wear against 50%) for 2.3% false alarms. That is the best of
  the three.
- **Injector fouling is barely visible.** Its only sign a reader sees is extra RPM noise, at
  most about 49 rpm, which is small next to real RPM's own variation. Even "Both" catches only a
  third of late cases. Without the budget the hybrid classifier would flag 40% of healthy
  windows, nearly all as injector fouling.
- **Controls.** With the training labels shuffled, balanced accuracy falls to 0.23 (chance is
  0.25), so the results do not come from a leak between training and test windows.

The classifiers' probabilities are overconfident (the healthy thresholds that give a 5% budget
are 0.0001 and 0.006, not 0.5), so the budget is set by ranking windows, not by a 50% cut-off.
On the test drives the budget held: 0.6% and 2.3% against the 5% allowed.

### Limits

- **The faults are simulated.** This measures how well a classifier separates the simulator's
  fault patterns from real driving noise. A real failing water pump may not drift the coolant
  the way `vehicles.yaml` says, so none of this is accuracy on real failures.
- **One car.** Every real window comes from one Toyota Etios. The test drives are other drives
  of the same car; nothing here says how a classifier does on another car.
- **Battery is the most optimistic result.** With the engine running, the reader shows the
  alternator's charging voltage. The simulator lowers it as the battery wears; a real sulphated
  battery may barely move it until the alternator cannot keep up.
- **Three of five parts.** Brake pads and the oil pump cannot be added, and oil temperature and
  fuel pressure are dropped from the other faults, so these faults are weaker than in the
  simulator's own data.

## 5. The hybrid data in the app: OBD-only models

The app's M1 and M2 cannot simply be retrained on hybrid data. They read 15 sensors, and five of
them (oil pressure, oil temperature, fuel pressure, tyre pressure, brake fluid) are in no real
log. Retraining them on eight signals would drop brake-pad and oil-pump predictions for every
car and change every committed result. So they stay as they are, and a second pair sits beside
them for cars seen through a plain reader:

- **M2-OBD** (`ml/train/train_obd_models.py`): which part is wearing, and how far. A classifier
  (none, water pump, battery, fuel injector) and a wear-progress regressor, trained on the
  hybrid training windows plus as many simulated ones: the "Both" recipe of section 4. Days to
  failure come from wear progress and the part's horizon, as in M2.
- **M1-OBD**: the health class, taken from M2-OBD's verdict. Healthy means Excellent; otherwise
  the wear estimate goes through the training set's cut-offs (below 25% Excellent, below 50%
  Good, below 80% Needs Service, else Critical). A separately trained health classifier was
  tested too. It rated fewer healthy drives Excellent (92% against 98%) and disagreed with M2-OBD
  on 13% of windows, so it is recorded but not served.

**How the backend chooses** (`backend/app/ml/predict.py`): a window in which all five
reader-blind sensors are missing goes to the OBD-only models; every other window goes to M1, M2
and M4 exactly as before. The OBD-only models read the last five minutes of the engine running.
With less than that, or before `train_obd_models.py` has been run, the answer says so instead
of a score. M4 is not retrained: it reads oil and fuel pressure, so for a reader-only car it
explains why it cannot score (section 3 shows the method calibrated on one real car).

**Results on the held-out real drives** (faults added, 173 windows a cell; `ml/artifacts/obd_models_metrics.json`):

| | Result |
|---|---|
| Healthy windows M2-OBD flags | 2.3% (budget 5%, set on training drives) |
| Late wear named correctly: water pump / battery / injector | 97% / 100% / 33% |
| Early wear named correctly: water pump / battery / injector | 68% / 89% / 18% |
| Wear-progress error (mean absolute) | 0.11, about 2.9 days (battery 1.3, water pump 2.3, injector 5.0) |
| Healthy windows M1-OBD rates Excellent | 97.7%; 2.3% rated Needs Service or worse |
| Worn past 50% rated Needs Service or worse: water pump / battery / injector | 93% / 96% / 31% |

Run through the real path (replay rows → ingest → `predict.py`), three held-out Etios drives
came back Excellent and healthy as recorded; with 70% battery wear added, Needs Service and
"battery, 5 to 8 days"; with 85% water-pump wear added, Needs Service or Critical and "water
pump, 2 to 8 days".

Everything in section 4's limits applies: the faults are simulated, the real data is one car,
and brake pads and the oil pump are not covered (each answer lists them under `not_covered`).

To build the models, after getting carOBD (above):

```
python ml\train\train_all.py --hybrid-only    # 5 to 20 minutes
```

This keeps the committed `obd_models_metrics.json`; add `--update-metrics` to record new numbers.
They can differ slightly from one computer to another. `setup.ps1 -HybridModels` does the download
and the training in one go. A plain `train_all.py` or `setup.ps1` leaves this model out, because it
needs the carOBD download, so CI and a fresh setup work without it.

## What to say in a report

- The models are trained and tested on simulated data. Their accuracy figures describe the
  simulator, not real cars.
- Real driving from two public datasets (one Etios, 264 US petrol cars) shows the simulator's
  signals are physically plausible but differ in level, spread and cold-start behaviour.
- A normal-behaviour detector trained on the simulator raises false alarms on almost all real
  healthy driving (100% on the Etios, 75% on VED). The same method, calibrated on the real car,
  holds about 3% on drives it has not seen, and catches injected faults of about +10 °C coolant
  (warm engine) and −0.6 to −1.0 V battery voltage.
- Hybrid data (real healthy driving with the simulator's faults added) trains a fault
  classifier that transfers to the real car where a simulator-only one does not: 2.3% false
  alarms on unseen drives against 96.5%, with late water-pump and battery wear caught almost
  every time. The faults are still simulated and the real data is one car, so this shows the
  method, not accuracy on real failures.
- The app scores a reader-only car with OBD-only models trained on that hybrid data; the
  original models still score full-sensor cars, unchanged.
- So the approach transfers, but each car (or car model) needs calibrating on its own healthy
  driving, and failure prediction on real cars would need real failure records, which no public
  dataset found for this project provides.

## Reproducing

```
python ml\train\compare_real_sim.py     # about 3 minutes; writes real_vs_sim_metrics.json
python ml\train\eval_real_m4.py         # about 5 minutes; writes real_m4_metrics.json and the chart
python ml\train\hybrid_real_faults.py   # about 4 minutes; writes the hybrid dataset, hybrid_metrics.json and the chart
python ml\train\train_obd_models.py     # about 5 minutes; writes M2-OBD and obd_models_metrics.json
```

All four read `data/raw/` as described above, use fixed seeds, and gave byte-identical results on
repeat runs. None is part of `train_all.py`, so the app's normal setup does not need these
downloads.

Tests that need no download: `backend/tests/test_real_logs.py` (loaders),
`test_replay_real.py` (replay), `test_real_m4.py` (the evaluation's building blocks) and
`test_hybrid_faults.py` (the fault is the simulator's, labels, the split) and
`test_obd_models.py` (which windows go to the OBD-only models, and their answers). They
run with the rest of the backend tests. To run only these without the database, from `backend/`:

```
python -m pytest --noconftest tests/test_real_logs.py tests/test_replay_real.py tests/test_real_m4.py tests/test_hybrid_faults.py tests/test_obd_models.py
```
