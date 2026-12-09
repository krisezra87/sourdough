"""Combine the two height models and track the surface over time (2026-12-09).

Per frame, the row-wise CNN's per-row log-probabilities (results/height_model/row_scores.npz,
from `height_model.py --row`) get a penalty for distance from the regression CNN's answer
(loso_predictions.csv): Huber in units of PRIOR_SD rows, weight PRIOR_W. Then a Viterbi
pass over each session picks the path with the best total score, with a Huber penalty on
the row change between frames (SMOOTH_SD rows per 30 min, growing with sqrt(gap)).
The regression CNN says roughly where; the row CNN finds the exact edge, and can still
go past the regression CNN's range when its edge is strong; tracking stops one-frame
jumps to smears. Parameters were picked on the same 17 sessions (slightly optimistic).

usage: .venv/bin/python tools/height_combine.py [--prior-w 2] [--prior-sd 20] [--no-track]
"""
import argparse
import csv
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parent.parent / "results" / "height_model"


def huber(z):
    return np.where(z < 1, 0.5 * z * z, z - 0.5)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--prior-w", type=float, default=2.0)
    ap.add_argument("--prior-sd", type=float, default=20.0)     # full-res rows
    ap.add_argument("--smooth-w", type=float, default=1.0)
    ap.add_argument("--smooth-sd", type=float, default=10.0)    # half-res rows per 30 min
    ap.add_argument("--no-track", action="store_true")
    a = ap.parse_args()
    d = np.load(OUT / "row_scores.npz")
    keys, S = list(d["keys"]), d["scores"]
    rows = np.arange(S.shape[1]); full = (rows + int(d["win_top"])) * 2 + int(d["reg_y0"])
    lab = {(r["session"], r["frame"]): r for r in csv.DictReader(open(OUT / "loso_predictions_row.csv"))}
    reg = {(r["session"], r["frame"]): float(r["cnn"]) for r in csv.DictReader(open(OUT / "loso_predictions.csv"))}
    sess = defaultdict(list)
    for i, k in enumerate(keys):
        s, f = k.split("/")
        sess[s].append((datetime.strptime(f[:13], "%Y%m%d_%H%M"), f, i))
    D = np.abs(rows[:, None] - rows[None, :]).astype(np.float32)
    P = {}
    for s, items in sess.items():
        items.sort()
        U = [S[i] - (a.prior_w * huber(np.abs(full - reg[(s, f)]) / a.prior_sd) if (s, f) in reg else 0)
             for _, f, i in items]
        if a.no_track:
            path = [int(np.argmax(u)) for u in U]
        else:
            cost, back = -U[0], []
            for j in range(1, len(items)):
                dt = max((items[j][0] - items[j - 1][0]).total_seconds() / 1800, 1)
                tot = cost[:, None] + a.smooth_w * huber(D / (a.smooth_sd * np.sqrt(dt)))
                b = np.argmin(tot, 0); cost = tot[b, rows] - U[j]; back.append(b)
            path = [int(np.argmin(cost))]
            for b in reversed(back):
                path.append(int(b[path[-1]]))
            path = path[::-1]
        for (_, f, _), p in zip(items, path):
            P[(s, f)] = float(full[p])
    groups = {"clear/ok": lambda r: r["quality"] in ("clear", "ok"),
              "eye-read": lambda r: r["quality"] in ("clear", "ok") and r["src"] != "snap",
              "unsure": lambda r: r["quality"] == "unsure",
              "12-08 build": lambda r: r["session"] == "watch_20261208_2239" and r["quality"] in ("clear", "ok"),
              "11-19 smeared": lambda r: r["session"] == "watch_20261119_1529"}
    for g, f in groups.items():
        e = [abs(P[(r["session"], r["frame"])] - float(r["cap"])) for r in lab.values() if r["vis"] == "1" and f(r)]
        print(f"{g:>14}: MAE {np.mean(e):5.1f}  median {np.median(e):5.1f}  n {len(e)}")


if __name__ == "__main__":
    main()
