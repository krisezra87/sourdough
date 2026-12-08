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
