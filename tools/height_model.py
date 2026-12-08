"""Height model experiment: step method vs random forest vs CNN, one session held out at a time.

Target: cap_top_row from data/height_labels.csv (full-res row of the dough surface in
cols 650-950 of a 1600x1200 rig frame). Dark frames are skipped (mean brightness < 30,
trivial to detect); hidden frames train the CNN's "edge visible" output only.

Error is reported per held-out session on clear/ok frames (MAE in full-res px), and
separately on frames whose cap label was read by eye rather than snapped to a
brightness step (the step method is not graded on its own output there).

usage: uv run --group ml python tools/height_model.py [--epochs N] [--only SESSION ...]
"""
import argparse
import csv
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
PHOTOS = ROOT / "photos"
LABELS = ROOT / "data" / "height_labels.csv"
OUT = ROOT / "results" / "height_model"

# Preloaded region (full-res) and the model window inside it, all at half resolution.
REG_Y0, REG_X0 = 400, 600           # region rows 400-1200, cols 600-1000
REG_H, REG_W = 400, 200             # half-res size of the region
WIN_H, WIN_W = 320, 150             # window = 640 full-res rows x 300 cols
WIN_TOP, WIN_LEFT = 40, 25          # nominal window: full-res rows 480-1120, cols 650-950
MAX_DY, MAX_DX = 35, 20             # augmentation shifts (half-res px)
WEIGHT = {"clear": 1.0, "ok": 1.0, "unsure": 0.3}
DARK = 30


def load():
    rows = list(csv.DictReader(open(LABELS)))
    items = []
    for r in rows:
        f = PHOTOS / r["session"] / r["frame"]
        im = Image.open(f).convert("RGB")
        if im.size != (1600, 1200):
            continue
        full = np.asarray(im)
        if full.mean() < DARK:
            continue
        reg = im.crop((REG_X0, REG_Y0, REG_X0 + 2 * REG_W, REG_Y0 + 2 * REG_H)).resize((REG_W, REG_H), Image.BILINEAR)
        cap = float(r["cap_top_row"]) if r["cap_top_row"] else None
        if r["quality"] == "hidden":
            vis, w = 0, 1.0
        elif cap is not None and r["quality"] in WEIGHT:
            vis, w = 1, WEIGHT[r["quality"]]
        else:
            continue                                  # e.g. body-only low-fill labels
        items.append(dict(session=r["session"], frame=r["frame"], cap=cap, vis=vis, w=w,
                          quality=r["quality"], src=r.get("cap_src", ""),
                          reg=np.asarray(reg, dtype=np.uint8), prof=full[:, 650:950].astype(np.float32).mean(axis=(1, 2))))
    return items


def window(reg, dy=0, dx=0):
    t, l = WIN_TOP + dy, WIN_LEFT + dx
    return reg[t:t + WIN_H, l:l + WIN_W]


def win_row(cap, dy=0):
    """full-res cap row -> half-res row inside the (shifted) window"""
    return (cap - REG_Y0) / 2 - (WIN_TOP + dy)


# ---- method 1: brightness step (no labels needed) ---------------------------------
def step_predict(it, lo=560, hi=1050):
    k = np.convolve(it["prof"], np.ones(9) / 9, "same")
    g = np.zeros_like(k); g[8:-8] = k[16:] - k[:-16]
    return float(lo + np.argmax(g[lo:hi]))


# ---- method 2: random forest on row profiles --------------------------------------
def rf_features(reg, dy=0, dx=0):
    w = window(reg, dy, dx).astype(np.float32)
    L = w.mean(axis=(1, 2))
    rb = (w[..., 0] - w[..., 2]).mean(axis=1)
    g = np.gradient(np.convolve(L, np.ones(5) / 5, "same"))
    f = np.stack([L, rb, g])                       # 3 x 320
    return f.reshape(3, -1, 2).mean(axis=2).ravel()  # 4 full-res px bins -> 480 features


def rf_fold(train, test, seed=0):
    from sklearn.ensemble import RandomForestRegressor
    rng = np.random.default_rng(seed)
    X, y, sw = [], [], []
    for it in train:
        if not it["vis"]:
            continue
        for _ in range(6):
            dy, dx = int(rng.integers(-MAX_DY, MAX_DY + 1)), int(rng.integers(-MAX_DX, MAX_DX + 1))
            X.append(rf_features(it["reg"], dy, dx)); y.append(win_row(it["cap"], dy)); sw.append(it["w"])
    m = RandomForestRegressor(n_estimators=300, min_samples_leaf=2, n_jobs=-1, random_state=seed)
    m.fit(np.array(X), np.array(y), sample_weight=np.array(sw))
    p = m.predict(np.array([rf_features(it["reg"]) for it in test]))
    return [(v + WIN_TOP) * 2 + REG_Y0 for v in p]


# ---- method 3: CNN (ImageNet ResNet18, 2 outputs: row, edge visible) ---------------
def cnn_fold(train, test, epochs, seed=0):
    import torch
    import torch.nn as nn
    import torchvision
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    mean = torch.tensor([0.485, 0.456, 0.406]).view(3, 1, 1)
    std = torch.tensor([0.229, 0.224, 0.225]).view(3, 1, 1)

    def tensor(w):
        return (torch.from_numpy(np.ascontiguousarray(w)).permute(2, 0, 1).float() / 255 - mean) / std

    def batch(items, aug):
        xs, ys, vs, ws = [], [], [], []
        for it in items:
            dy = int(rng.integers(-MAX_DY, MAX_DY + 1)) if aug else 0
            dx = int(rng.integers(-MAX_DX, MAX_DX + 1)) if aug else 0
            w = window(it["reg"], dy, dx).astype(np.float32)
            if aug:
                w = w * rng.uniform(0.75, 1.25) + rng.uniform(-20, 20)       # brightness / offset
                w = (w - w.mean()) * rng.uniform(0.8, 1.2) + w.mean()        # contrast
                w = w * rng.uniform(0.92, 1.08, size=3)                      # colour cast
                if rng.random() < 0.5:
                    w = w[:, ::-1]
                w = np.clip(w, 0, 255)
            xs.append(tensor(w.astype(np.uint8)))
            ys.append(win_row(it["cap"], dy) / WIN_H if it["vis"] else 0.0)
            vs.append(float(it["vis"])); ws.append(it["w"])
        return torch.stack(xs), torch.tensor(ys), torch.tensor(vs), torch.tensor(ws)

    net = torchvision.models.resnet18(weights=torchvision.models.ResNet18_Weights.DEFAULT)
    net.fc = nn.Linear(net.fc.in_features, 2)
    opt = torch.optim.AdamW(net.parameters(), lr=3e-4, weight_decay=1e-4)
    steps = epochs * int(np.ceil(len(train) / 16))
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=1e-3, total_steps=steps)
    bce = nn.BCEWithLogitsLoss(reduction="none")
    net.train()
    for ep in range(epochs):
        order = rng.permutation(len(train))
        for i in range(0, len(order), 16):
            x, y, v, w = batch([train[j] for j in order[i:i + 16]], aug=True)
            out = net(x)
            reg = (nn.functional.smooth_l1_loss(out[:, 0], y, reduction="none", beta=0.02) * v * w).sum() / (v * w).sum().clamp(min=1e-6)
            cls = (bce(out[:, 1], v)).mean()
            loss = reg + 0.2 * cls
            opt.zero_grad(); loss.backward(); opt.step(); sched.step()
    net.eval()
    with torch.no_grad():
        x, _, _, _ = batch(test, aug=False)
        out = net(x)
    rows = [((float(o[0]) * WIN_H) + WIN_TOP) * 2 + REG_Y0 for o in out]
    vis = [float(torch.sigmoid(o[1])) for o in out]
    return rows, vis


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--epochs", type=int, default=25)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--no-cnn", action="store_true")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    items = load()
    sessions = sorted({it["session"] for it in items})
    print(f"{len(items)} usable frames, {len(sessions)} sessions, loaded in {time.time() - t0:.0f} s", flush=True)
    preds = []
    for s in sessions:
        if a.only and s not in a.only:
            continue
        test = [it for it in items if it["session"] == s]
        train = [it for it in items if it["session"] != s]
        if not any(it["vis"] for it in test):
            continue
        t = time.time()
        step = [step_predict(it) for it in test]
        rf = rf_fold(train, test)
        cnn, vis = (cnn_fold(train, test, a.epochs) if not a.no_cnn else ([np.nan] * len(test), [np.nan] * len(test)))
        for it, p1, p2, p3, pv in zip(test, step, rf, cnn, vis):
            preds.append(dict(session=s, frame=it["frame"], quality=it["quality"], src=it["src"], vis=it["vis"],
                              cap=it["cap"], step=p1, rf=p2, cnn=p3, cnn_vis=pv))
        print(f"{s}: {len(test)} frames, {time.time() - t:.0f} s", flush=True)
    with open(OUT / "loso_predictions.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(preds[0])); w.writeheader(); w.writerows(preds)
    summarize(preds)


def summarize(preds):
    def mae(rows, k):
        e = [abs(r[k] - r["cap"]) for r in rows if not np.isnan(r[k])]
        return (np.mean(e), np.median(e), len(e)) if e else (np.nan, np.nan, 0)
    by = defaultdict(list)
    for p in preds:
        by[p["session"]].append(p)
    lines = ["session | n (clear/ok) | step MAE | RF MAE | CNN MAE | n eye-read | step | RF | CNN"]
    allg, alle = [], []
    for s, rows in by.items():
        g = [r for r in rows if r["vis"] and r["quality"] in ("clear", "ok")]
        e = [r for r in g if r["src"] != "snap"]
        allg += g; alle += e
        lines.append(f"{s[6:]} | {len(g)} | " + " | ".join(f"{mae(g, k)[0]:.0f}" for k in ("step", "rf", "cnn"))
                     + f" | {len(e)} | " + " | ".join(f"{mae(e, k)[0]:.0f}" if e else "-" for k in ("step", "rf", "cnn")))
    lines.append(f"ALL | {len(allg)} | " + " | ".join(f"{mae(allg, k)[0]:.0f} (med {mae(allg, k)[1]:.0f})" for k in ("step", "rf", "cnn"))
                 + f" | {len(alle)} | " + " | ".join(f"{mae(alle, k)[0]:.0f}" for k in ("step", "rf", "cnn")))
    uns = [r for r in preds if r["vis"] and r["quality"] == "unsure"]
    lines.append(f"unsure frames ({len(uns)}), MAE vs by-eye label: " + ", ".join(f"{k} {mae(uns, k)[0]:.0f}" for k in ("step", "rf", "cnn")))
    hid = [r for r in preds if not r["vis"]]
    if hid and not np.isnan(hid[0]["cnn_vis"]):
        vis_ok = [r for r in preds if r["vis"] and r["quality"] in ("clear", "ok")]
        lines.append(f"CNN edge-visible: hidden frames flagged {sum(r['cnn_vis'] < 0.5 for r in hid)}/{len(hid)}, "
                     f"clear/ok frames passed {sum(r['cnn_vis'] >= 0.5 for r in vis_ok)}/{len(vis_ok)}")
    txt = "\n".join(lines)
    print(txt)
    (OUT / "loso_summary.txt").write_text(txt + "\n")


if __name__ == "__main__":
    main()
