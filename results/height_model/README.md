# Height model test, 2026-11-27

`tools/height_model.py`, one session held out at a time (11 folds), labels from
`data/height_labels.csv` (cap_top_row). CNN = ImageNet ResNet18, 60 epochs, CPU, ~2.5 min/fold.
Raw output: `loso_predictions.csv`, `loso_summary.txt`, `run_e60.log`.

Mean absolute error, full-res px, held-out sessions:

| Method | clear/ok (214) | eye-read only (47) | unsure (61) | after removing per-session offset |
|---|---|---|---|---|
| Brightness step | 12 (circular: most labels were snapped to it) | 52 | 88 | 10.7 (137 on 11-25: wrong edge) |
| Random forest, row profiles | 43 | 78 | 39 | 16.4 |
| CNN | 18 (median 14) | 21 | 24 | 6.5 |
| Hybrid: step if within 40 px of CNN, else CNN | 7 (partly circular) | 13 | 23 | - |

- CNN error is mostly a constant offset per session (-56 to +33 px); the shape of the rise is tracked to ~6 px.
- Worst: 11-26 low fill (-56): no other session has a surface below row ~960, so it extrapolates.
- 11-24 22:02 (+33): the cap label there is the least certain (lit band; by eye 733, snapped 708, CNN ~750).

# Rerun, 2026-12-09 (17 sessions, window rows 350-1150)

+107 frames from 6 sessions (4 low fill, 1 big build to row 467). New labels are a
CNN hint snapped to the brightness step (+/-30 px) and spot-checked, so they partly
favour the step method. Raw output: `loso_summary_2026-12-09.txt`, `run_e60_2026-12-09.log`.

| | 11-27 | 12-09 |
|---|---|---|
| CNN MAE, all clear/ok | 18 (214 frames) | 19 (246) |
| CNN MAE, eye-read | 21 | 22 |
| 11-26 low fill | 56 | 44 |
| new low-fill sessions | - | 4-10 |
| 12-08 big build (held out) | - | 53 |

- The CNN does not extrapolate past the rows it was trained on. Held out, the 12-08
  build is tracked to within ~10 px down to row ~580 (the highest training label
  is 585), then the prediction flattens at 565-575 while the surface goes on to 467
  (error up to 106 px). The low-fill weak spot (11-26) was the same effect at the bottom.
- Fixes: more sessions at the extremes, and/or a row-wise output (edge score per row,
  fully convolutional along the height) that is shift-equivariant instead of
  regressing one number, so a surface at a new height looks like any other.

# Row-wise CNN, 2026-12-09 (`--row`)

Same 17 folds; the CNN predicts an edge score for every row (ResNet18 layers 1-3, width
averaged, 1-D conv head, cross-entropy against a Gaussian at the label) instead of one
regressed number. Raw output: `loso_summary_row.txt`, `loso_predictions_row.csv`,
`run_row_e60_2026-12-09.log`.

| | step | regression CNN | row CNN |
|---|---|---|---|
| all clear/ok (246) | 10 (med 0) | 19 (med 16) | 10 (med 3) |
| eye-read only (47) | 52 | 22 | 28 |
| unsure (132) | 93 | 13 | 33 |
| 12-08 big build, held out | 0 | 53 | 4 |
| 11-26 low fill | 0 | 44 | 1 |
| 11-19 (smeared glass, eye-read) | 12 | 19 | 37 |

- Extrapolation is fixed: held out, the 12-08 build is tracked to 0-13 px all the way
  up to row 467 (the regression CNN stopped at ~570). Low fill too.
- But it behaves like a learned brightness-edge finder: best where the label sits on the
  step, worse where the true surface is not the strongest edge (eye-read and unsure
  frames, the smeared 11-19 session; the lumpy first 4 frames of 12-08 pick the upper
  lump edge at ~646 vs the 716 snap label). Clear/ok labels are mostly step-snapped, so
  that column flatters both step and row CNN.
- Next: combine (row CNN scores with the regression CNN as a prior on where to look), and
  more eye-read labels on hard frames so the hard cases are actually graded.

# Combined: regression prior + row CNN + tracking, 2026-12-09 (`tools/height_combine.py`)

Row CNN log-probabilities, minus a Huber penalty for distance from the regression CNN
(weight 2, sd 20 rows), then Viterbi over each session (Huber on the row change, 10
half-res rows per 30 min). All held-out predictions; parameters chosen on these same 17
sessions from a small grid, so slightly optimistic.

| MAE (rows) | regression CNN | row CNN | combined |
|---|---|---|---|
| all clear/ok | 19 | 9.5 | 8.4 |
| eye-read | 22 | 28 | 21.8 |
| unsure | 13 | 33 | 15.7 |
| 12-08 big build | 53 | 3.6 | 3.2 |
| 11-19 smeared | 20 | 50 | 21 |

Best or near-best in every column. Tracking alone barely helped (the row CNN's misses are
a consistently wrong edge for a whole session, not one-frame jumps); the regression prior
is what fixes the smeared and lumpy frames. A heavier prior (weight 4) trades the 12-08
build (5 px) for slightly better hard frames (eye-read 20, unsure 13).

# First blind session, 2026-12-10 (watch_20261209_1227)

Labelled by eye before seeing any model output (eye anchors snapped to the step within
+/-30 px; 18 ok, 28 unsure), then both CNNs trained on the 17 earlier sessions and
predicted it (`--predict`, `--predict --row`). Hard session: smeared glass with a flat low
fill until 23:00, then a new feed with an unusually tall lit band.

| MAE (rows) | regression | row | combined |
|---|---|---|---|
| all (46) | 31.5 | 24.4 | 28.2 |
| ok (18) | 12.6 | 4.4 | 7.2 |
| unsure (28) | 43.6 | 37.3 | 41.6 |
| phase 1, smear | 19.8 | 21.2 | 21.5 |
| phase 2, new feed | 42.2 | 27.4 | 34.3 |

- The combination did not hold up here: the regression CNN was ~50 rows low all through
  phase 2 and its prior pulled the combined answer down with it. Row CNN alone was best.
  The in-sample tuning (prior weight 2) was optimistic, as expected.
- Labels here were snapped to the brightness step, which favours the row CNN; the 12:27-
  14:00 labels (~800) sit on a weak step where all three models say ~860, so those labels
  are doubtful too.
- One session is not enough to choose. Keep collecting; re-grade each new session blind.
