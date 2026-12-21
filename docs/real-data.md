# Real-data experiments

AutoSaarthi's models are trained on data the project generates itself (the vehicle
simulator and the seed scripts; see `ml/train/generate_dataset.py`). That makes the
live demo consistent, but it means the accuracy figures in `ml/artifacts/m*_metrics.json`
describe the simulator, not real cars.

This page covers two **separate** experiments on data the project did not generate.
They sit beside the app: nothing here feeds `train_all.py`, the backend or the
phone and web apps, and no existing model or metrics file changes.

## In one paragraph

On real truck telemetry (EngineAD, 25 trucks, 269,112 five-minute segments), three
standard "learn normal, flag the unusual" detectors score **at chance** on held-out
trucks and held-out time blocks: median per-truck ROC-AUC 0.50 to 0.52. They raise an
alert on 6% to 8% of the early-fault segments and on 5% to 7% of the normal ones, so
the alerts carry no information. Even a model trained *with* fault labels reaches only
about 0.55. On a six-sensor engine-health table, standard classifiers reach ROC-AUC
0.69 to 0.70 (accuracy 0.66 against 0.63 for always answering "needs maintenance"):
a real but weak signal. **These results do not validate the app's models, and they
should not be described as doing so.** They show how hard real fleet data is, and that
how the data is split decides what a result looks like.

## The two datasets

### EngineAD (McGill University)

| | |
|---|---|
| What | Telemetry from 25 commercial trucks, about six months each, one reading per second |
| Record | DOI `10.5683/SP3/TX13P1`, version 2.2 (released 2026-08-18) on BorealisData |
| Licence | **CC BY-NC 4.0**: attribution required, non-commercial use only |
| Size | 25 pickle files, about 6.1 GB in all |
| Shape | Each file is a list of 300-row tables (5-minute segments): `PC1` to `PC8` (eight **anonymised principal components**, not named sensors), `label` (0 normal, 1 early fault, per second) and `vehicle_id` |
| Used here | 269,247 segments; 135 straddle a label change and are dropped; of the 269,112 used, 30,935 (11.5%) are early-fault |

Cite the dataset record and the two papers it names (the EngineAD paper, arXiv
2603.25955, and Hojjati et al. 2023); take the exact reference text from the
"Related publication" field of the record, not from this page. The record's text still
says to request access through GitHub, but the files are not restricted and download
without a request.

The files are **not** in this repository and must not be added to it or to any shipped
build (non-commercial licence). `data/raw/` is git-ignored.

### Engine-health table

| | |
|---|---|
| What | 19,535 rows: engine RPM, lub-oil pressure, fuel pressure, coolant pressure, lub-oil temperature, coolant temperature, and `Engine Condition` (1 = needs maintenance, 63.1% of rows) |
| Copy used | Hugging Face `jskswamy/predictive-maintenance-data`, pinned to commit `12fed242c043c5076fda8eba696e7d6dfe6f2075`, SHA-256 `1cce1819…688e1` |
| Licence | MIT, **as stated by the uploader**; the table circulates on Kaggle and Hugging Face and its original source and labelling method are not documented |
| Checked | Three other Hugging Face copies hold identical values (they differ in header case and line endings only). No two rows share identical sensor values |

Treat it as an unexplained benchmark, not as ground truth about cars.

## Running it

```
pip install -r requirements.txt
python ml/train/fetch_real_data.py --engine-health        # 1 MB
python ml/train/fetch_real_data.py --all-trucks           # about 6 GB, 25 files
python ml/train/eval_real_enginead.py                     # about 15 minutes on 4 cores
python ml/train/eval_real_engine_health.py                # about 2 minutes
python -m pytest backend/tests/test_real_data.py          # no downloads needed
```

- Every download is checked against a checksum pinned in `real_data.py` (MD5 for
  EngineAD, SHA-256 for the table). A file that does not match is deleted, not used, and
  the evaluation re-checks the files before opening them.
- A run can be stopped and started again; files that are already complete are skipped.
- For a quick trial, `--trucks 3 5 7 9 12 20` downloads and `eval_real_enginead.py
  --trucks 3 5 7 9 12 20` evaluates six trucks (about a minute). Partial runs write
  `*_partial` files, never the committed results.
- Memory: the largest file (truck 2, 489 MB) peaks at about 1.1 GB while loading. Disk:
  about 6 GB for the trucks, plus a feature cache (tens of MB) in `data/processed/`.
- Both evaluations use fixed seeds; rerunning reproduces the numbers below.
- `eval_real_enginead.py --replot` redraws the chart from the saved metrics.

### Why the pickle files are opened with a guard

A pickle file can run any code when it is opened, and EngineAD ships as pickles.
`real_data.load_pickle_safely` rebuilds only the exact numpy and pandas classes a
table is made of and refuses everything else. The list names classes, not packages,
because numpy and pandas both contain functions that run strings or open further
pickles. `backend/tests/test_real_data.py` checks that a file which would run a shell
command, one that calls numpy's string-executing helper, and one that makes pandas open
a second file are all refused without running. Do not open these files with
`pickle.load` or `pandas.read_pickle`.

## Experiment 1: EngineAD, anomaly detection

**Question.** Can a detector built from normal driving alone flag the early-fault
periods of trucks, or time blocks, it has never seen?

**Features.** For each segment and each of the 8 components: mean, standard deviation,
minimum, maximum, slope and roughness (mean absolute second-to-second change), 48
numbers in all.

**Detectors** (each fitted on normal segments only):

- `isolation_forest`: scikit-learn IsolationForest, 200 trees.
- `pca_error`: reconstruction error after keeping 95% of the variance.
- `mahalanobis`: distance from the normal cloud, Ledoit-Wolf covariance.
- `supervised_hgb`: a gradient-boosting classifier trained **with** fault labels on
  other trucks. A yardstick for "what is learnable", not a candidate: it needs labels
  that a real deployment would not have.

**Protocols.** Both keep the tested data out of training.

- *Other trucks.* 5-fold split over trucks; fit on the other 20, score the held-out 5.
  "Raw" uses the features as they are. "Centred" first subtracts each truck's own
  median (no labels, but it assumes a stretch of that truck's own driving to calibrate
  against).
- *Same truck, other time blocks.* Cut one truck's timeline into 5 contiguous blocks;
  fit on the other blocks, test on one, leaving a gap of 5 segments (about 25 minutes)
  each side. Consecutive segments are consecutive minutes of one drive and look alike,
  so a random split would let a detector see a test segment's twin.

**Metrics.** ROC-AUC and average precision per truck (a truck counts when it has both
normal and fault segments: all 25 do), summarised by median and quartiles. Alerts use a
threshold at the 95th percentile of the training-normal scores; the tables give the
share of held-out normal segments that raised one (false alarms) and the share of
fault segments that did (faults caught). With a 5% threshold, a detector that sees
nothing would show both near 5%.

### Results

Median per-truck ROC-AUC (0.5 is chance), 25 trucks:

| Trained on | Method | Median AUC | Quartiles | Trucks above 0.5 | False alarms | Faults caught |
|---|---|---|---|---|---|---|
| Other trucks, raw | IsolationForest | 0.507 | 0.479 to 0.555 | 14 of 25 | 5.5% | 5.7% |
| | PCA error | 0.506 | 0.481 to 0.552 | 15 of 25 | 5.8% | 7.2% |
| | Mahalanobis | 0.500 | 0.486 to 0.559 | 12 of 25 | 6.8% | 7.7% |
| | supervised (yardstick) | 0.551 | 0.521 to 0.568 | 21 of 25 | | |
| Other trucks, centred | IsolationForest | 0.518 | 0.480 to 0.531 | 14 of 25 | 5.1% | 6.3% |
| | PCA error | 0.511 | 0.486 to 0.555 | 14 of 25 | 6.3% | 7.6% |
| | Mahalanobis | 0.506 | 0.485 to 0.555 | 14 of 25 | 7.1% | 8.0% |
| | supervised (yardstick) | 0.537 | 0.500 to 0.573 | 18 of 25 | | |
| Same truck, other blocks | IsolationForest | 0.503 | 0.479 to 0.556 | 13 of 25 | 5.1% | 5.8% |
| | PCA error | 0.511 | 0.487 to 0.554 | 15 of 25 | 5.3% | 6.2% |
| | Mahalanobis | 0.504 | 0.483 to 0.547 | 15 of 25 | 5.4% | 6.3% |

Median average precision is 0.077 to 0.086 for the three detectors against 0.076 for a
detector that guesses (the share of fault segments per truck); pooled over all trucks it
is about 0.125 against 0.115. Per-truck numbers are in
`ml/artifacts/real_enginead_metrics.json`, and the chart is
`ml/artifacts/real_enginead_auc.png`.

**Reading it.**

- The three detectors are indistinguishable from each other and from chance. Alerts fire
  about as often on early-fault segments (6% to 8%) as on normal ones (5% to 7%).
- Even the supervised yardstick, which sees fault labels, only reaches 0.55 on other
  trucks and 0.56 on the same truck's other time blocks.
- **The split changes the story.** Give the same supervised model a random half of one
  truck's segments to train on and test it on the other half, and its median AUC is
  **0.755**. With time blocks it is 0.559. The gap is neighbouring minutes leaking across
  the split, not skill. An evaluation that used a random split would have reported
  roughly 0.75 for this data. The per-truck pairs are in the metrics file under
  `split_leakage_check`.

### What this does and does not show

It shows that, with 48 summary features and these three standard detectors, the
early-fault periods in EngineAD cannot be told from normal driving on held-out data.

It does not show that the idea behind the app's M4 detector is wrong, or that it works:

- EngineAD's inputs are anonymised principal components, not named OBD signals, so this
  is not a test of M4 (which takes named sensors and engine load).
- The segment summaries may throw away what matters (short events, ordering within the
  five minutes). Sequence models, which the dataset's authors' paper may use, were not
  tried here.
- How the dataset's authors defined "early fault" is in their paper; I did not check
  whether it corresponds to anything visible in these signals. Possible reasons for the
  result (a label tied to a repair date rather than a visible change, information lost
  in the anonymisation) are untested guesses.

## Experiment 2: engine-health table, classification

**Question.** How much does a standard classifier get from six engine sensors?

Rows here are independent snapshots, so ordinary stratified k-fold (5 folds, repeated 3
times) is a fair split. A **control** repeats everything with the labels shuffled; a
model scoring above chance on shuffled labels would mean the evaluation leaks.

| Model | Accuracy | ROC-AUC | Macro-F1 | ROC-AUC, labels shuffled |
|---|---|---|---|---|
| Always answer "needs maintenance" | 0.630 | 0.500 | 0.387 | 0.500 |
| Logistic regression | 0.661 | 0.689 | 0.580 | 0.489 |
| Random forest | 0.660 | 0.687 | 0.603 | 0.496 |
| Gradient boosting | 0.666 | 0.698 | 0.608 | 0.497 |

(Across the 15 splits the spread is about 0.007 to 0.010.) The three models agree, the
shuffled control sits at chance, and no two rows share identical sensor values, so there
is a real but weak signal: three to four points of accuracy over guessing. The label's origin is
undocumented, so the table cannot say what "needs maintenance" means physically.
Per-model numbers are in `ml/artifacts/real_engine_health_metrics.json`.

## What to say in a report

- The app's models are trained and scored on simulated data; their accuracy figures
  describe the simulator.
- Two public real-data datasets were used as independent checks. On the truck fleet data,
  standard unsupervised detectors found no detectable early-fault signal under leak-free
  splits (median ROC-AUC 0.50 to 0.52), and a careless random split would have suggested
  0.75. On the engine-health table, standard classifiers reached ROC-AUC 0.69 to 0.70.
- Say what the first result is: a negative result on an anonymised, difficult dataset,
  not evidence that the app works on real vehicles.

## Files

| File | Purpose |
|---|---|
| `ml/train/real_data.py` | Safe pickle loader, pinned checksums, features, time-blocked split, metrics |
| `ml/train/fetch_real_data.py` | Checksum-verified downloads into `data/raw/` |
| `ml/train/eval_real_enginead.py` | Experiment 1; writes `ml/artifacts/real_enginead_metrics.json` and `real_enginead_auc.png` |
| `ml/train/eval_real_engine_health.py` | Experiment 2; writes `ml/artifacts/real_engine_health_metrics.json` |
| `backend/tests/test_real_data.py` | 22 tests; no downloads needed |
