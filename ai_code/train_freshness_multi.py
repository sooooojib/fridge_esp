"""Fruit & vegetable freshness from several public datasets (v3), with a cross-dataset test.

Datasets (all CC BY 4.0, Mendeley Data; only the ones present on disk are used):
  fruitgrade    Bangladeshi Fruit Grade (bp9fczshw5)  7 fruits, 1st/2nd/3rd grade -> fresh/aging/spoiled
  agrifreshnet  AgriFreshNET (42m5tb7yv9)            8 fruits/vegetables, fresh/semi-fresh/rotten
  freshrotten16 Fresh and Rotten Fruits (bdd69gyhv8)  16 fruits, fresh/rotten
  fruitnet      FruitNet (b6fftwbr2v)                 6 fruits, good/bad quality

Image pipeline and runtime: fruit_freshness.py (normalize + fruit crop + several views + abstain).
Training views per photo: full, fruit crop, simulated fridge-camera photo, simulated close-up
(see train_fruit_freshness_robust.py). Every (dataset, state) cell of a food gets equal total weight,
so no single dataset — and none of its photographic quirks — dominates.

Evaluations:
  1. 5-fold CV per food on the merged data (clean photos and simulated fridge-camera photos);
  2. CROSS-DATASET: for foods in 2+ datasets, train without dataset D and test on D. This shows
     whether the model learned freshness or just one dataset's look (background, lighting, camera);
  3. shared model on foods it never saw (leave-one-food-out) -> used for other produce only if good;
  4. external fresh market photos (should rarely be called spoiled) and the user's fridge photos.

Usage:  python3 train_freshness_multi.py
Output: models/fruit_freshness/fruit_freshness.npz, reports/freshness_multi_report.md (+ .json)
"""
import json
import os
import re
import shutil
import sys
import time
from datetime import datetime

import numpy as np
from PIL import Image

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)
import train_food_classifier as T  # noqa: E402
import train_fruit_freshness_robust as R  # noqa: E402
import fruit_freshness as FF  # noqa: E402
from food_names import to_display  # noqa: E402
from image_encoders import get_encoder  # noqa: E402

PD = T.PUBLIC_DIR
EMB = os.path.join(PD, f"embeddings_{T.ENCODER}")
OUT_DIR = os.path.join(BASE_DIR, "models", "fruit_freshness")
MAX_PER_CELL = 300            # photos per (dataset, food, state); the rest are not needed for a linear probe
MIN_PER_STATE = 30
SHARED_MIN_ACC = 0.75         # shared model used for foods without their own model only above this (LOFO, fresh vs spoiled)
SCALES = [3.0, 5.0, 10.0]
MIN_CONF = 0.6
SEED = 0
IMG_EXT = (".jpg", ".jpeg", ".png", ".bmp", ".webp")


# ---------------------------------------------------------------- dataset parsers: rel path -> (food, state) | None
def _state_word(s: str) -> int | None:
    s = s.lower().replace("_", " ")
    if re.search(r"semi\s*-?\s*fresh|mixed", s):
        return None if "mixed" in s else 1
    if re.search(r"\b(fresh|good|healthy)\b", s):
        return 0
    if re.search(r"\b(rotten|bad|spoiled|stale)\b", s):
        return 2
    return None


def parse_fruitgrade(rel):
    parts = rel.split("/")
    return T.normalize_label(parts[-3]), ["1st grade", "2nd grade", "3rd grade"].index(parts[-2])


def parse_agrifreshnet(rel):
    folder = rel.split("/")[-2]                                  # e.g. "Semi_Fresh eggplant(4-8)"
    m = re.match(r"^\s*(fresh|semi[\s_-]*fresh|rotten)\s*(.+?)\s*\(", folder, re.I)
    if not m:
        return None
    return to_display(m.group(2).strip().title()), _state_word(m.group(1))


def parse_freshrotten16(rel):
    folder = rel.split("/")[-2]                                  # e.g. "FreshBanana", "RottenPomegranate"
    m = re.match(r"^(Fresh|Rotten)\s*_?(.+)$", folder, re.I)
    if not m:
        return None
    return to_display(m.group(2).strip().title()), 0 if m.group(1).lower() == "fresh" else 2


def parse_by_folder_words(rel):
    """Generic: some folder holds the state word ('Fresh', 'Rotten', 'Good', 'Bad') and a fruit name."""
    for part in reversed(rel.split("/")[:-1]):
        st = _state_word(part)
        if st is None:
            continue
        food = re.sub(r"(?i)\b(fresh|rotten|good|bad|quality|fruits?|images?|semi|mixed|spoiled|stale)\b|[_\-\d()]", " ", part)
        food = re.sub(r"\s+", " ", food).strip()
        if not food:   # state-only folder, e.g. "Good Quality_Fruits/Apple_Good" -> look at the child folder
            continue
        return to_display(food.title()), st
    # state word in a parent folder, fruit name in a child folder
    parts = rel.split("/")[:-1]
    for i, part in enumerate(parts):
        st = _state_word(part)
        if st is not None and i + 1 < len(parts):
            food = re.sub(r"(?i)\b(fresh|rotten|good|bad|quality|fruits?)\b|[_\-\d()]", " ", parts[i + 1])
            food = re.sub(r"\s+", " ", food).strip()
            if food:
                return to_display(food.title()), st
    return None


SOURCES = [
    {"name": "fruitgrade", "root": os.path.join(PD, "fruitgrade"), "parse": parse_fruitgrade,
     "title": "Bangladeshi Fruit Grade", "url": "https://data.mendeley.com/datasets/bp9fczshw5"},
    {"name": "agrifreshnet", "root": os.path.join(PD, "agrifreshnet", "extracted"), "parse": parse_agrifreshnet,
     "title": "AgriFreshNET", "url": "https://data.mendeley.com/datasets/42m5tb7yv9"},
    {"name": "freshrotten16", "root": os.path.join(PD, "freshrotten16", "extracted"), "parse": parse_freshrotten16,
     "title": "Fresh and Rotten Fruits Dataset", "url": "https://data.mendeley.com/datasets/bdd69gyhv8"},
    {"name": "fruitnet", "root": os.path.join(PD, "fruitnet", "extracted"), "parse": parse_by_folder_words,
     "title": "FruitNet", "url": "https://data.mendeley.com/datasets/b6fftwbr2v"},
]


def list_source(src):
    """Rel paths with (food, state), capped per (food, state) cell. Fruit Grade keeps its existing full list."""
    if src["name"] == "fruitgrade":
        rel = list(np.load(os.path.join(T.EMB_DIR, "fruitgrade.npz"))["paths"])
        rel = [p for p in rel if p in set(T.encoder_cache("fruitgrade", os.path.join(PD, "fruitgrade"), rel))]
        root = os.path.join(PD, "fruitgrade")
        return root, rel, [parse_fruitgrade(p) for p in rel]
    root = src["root"]
    if not os.path.isdir(root):
        return root, [], []
    cells: dict[tuple, list] = {}
    for dp, _, fs in os.walk(root):
        for f in fs:
            if not f.lower().endswith(IMG_EXT) or f.startswith("."):
                continue
            rel = os.path.relpath(os.path.join(dp, f), root)
            lab = src["parse"](rel)
            if lab and lab[1] is not None:
                cells.setdefault(lab, []).append(rel)
    rng = np.random.default_rng(SEED)
    rel, labs = [], []
    for lab in sorted(cells):
        files = sorted(cells[lab])
        if len(files) < MIN_PER_STATE:
            continue
        for p in rng.choice(files, min(MAX_PER_CELL, len(files)), replace=False):
            rel.append(str(p))
            labs.append(lab)
    return root, rel, labs


# ---------------------------------------------------------------- training with per-(dataset, state) weights
def train_w(X, yi, w, scale, epochs=400, lr=1.0, wd=1e-4):
    W = np.zeros((X.shape[1], 3), np.float32)
    b = np.zeros(3, np.float32)
    Y = np.eye(3, dtype=np.float32)[yi]
    w = (w / w.mean()).astype(np.float32)
    for _ in range(epochs):
        P = FF.softmax_probs(X, W, b, scale)
        G = (P - Y) * w[:, None] / len(yi)
        W -= lr * (X.T @ G * scale + wd * W)
        b -= lr * G.sum(0)
    return W, b


def cell_weights(src_ids, yi):
    keys = list(zip(src_ids, yi))
    counts = {k: keys.count(k) for k in set(keys)}
    return np.array([1.0 / counts[k] for k in keys], np.float32)


VIEW_KEYS = ["tr_full", "tr_obj", "tr_deg", "tr_close"]


def train_views(D, idx, scale):
    X = np.vstack([D[k][idx] for k in VIEW_KEYS])
    y = np.concatenate([D["y"][idx]] * len(VIEW_KEYS))
    w = np.concatenate([cell_weights(list(D["src"][idx]), list(D["y"][idx]))] * len(VIEW_KEYS))
    return train_w(X, y, w, scale)


def clean_probs(D, i, W, b, scale):
    v = [D["tr_full"][i], D["te_center"][i]] + ([D["tr_obj"][i]] if D["has_box"][i] else [])
    return FF.softmax_probs(np.stack(v), W, b, scale)


def cam_probs(D, i, W, b, scale):
    return FF.softmax_probs(D["cam_v2"][i][:int(D["cam_nviews"][i])], W, b, scale)


def summary(P, y, trusted=None):
    trusted = np.ones(len(y), bool) if trusted is None else trusted
    pred = P.argmax(1)
    sp_true, sp_pred = y == 2, pred == 2
    t = trusted
    return {
        "n": int(len(y)),
        "acc": float((pred == y).mean()),
        "spoiled_vs_not_acc": float((sp_true == sp_pred).mean()),
        "fresh_vs_spoiled": float(np.mean(np.abs(pred - y) == 2)),
        "nll": float(-np.mean(np.log(P[np.arange(len(y)), y] + 1e-9))),
        "coverage": float(t.mean()),
        "acc_trusted": float((pred[t] == y[t]).mean()) if t.any() else None,
        "fresh_vs_spoiled_trusted": float(np.mean(np.abs(pred[t] - y[t]) == 2)) if t.any() else None,
    }


def stratified_folds(keys, k=5):
    rng = np.random.default_rng(SEED)
    f = np.zeros(len(keys), int)
    for key in set(keys):
        i = np.array([j for j, kk in enumerate(keys) if kk == key])
        rng.shuffle(i)
        f[i] = np.arange(len(i)) % k
    return f


# ---------------------------------------------------------------- main
def main():
    t0 = time.time()
    parts, used = [], []
    for src in SOURCES:
        root, rel, labs = list_source(src)
        if not rel:
            print(f"[data] {src['name']}: not on disk, skipped")
            continue
        cache = R.CACHE if src["name"] == "fruitgrade" else os.path.join(EMB, f"fresh_{src['name']}.npz")
        print(f"[data] {src['name']}: {len(rel)} photos, {len(set(l[0] for l in labs))} foods — embedding (cached)...", flush=True)
        d = R.build_cache(root, rel, cache, src["name"])
        d["food"] = np.array([l[0] for l in labs])
        d["y"] = np.array([l[1] for l in labs])
        d["src"] = np.array([src["name"]] * len(rel))
        parts.append(d)
        used.append(src)
    keys = VIEW_KEYS + ["te_center", "has_box", "cam_v2", "cam_nviews", "food", "y", "src"]
    D = {k: np.concatenate([p[k] for p in parts]) for k in keys}
    foods_all = sorted(set(D["food"]))

    # foods that get their own model: 2+ states with enough photos
    foods = [f for f in foods_all
             if sum((np.sum((D["food"] == f) & (D["y"] == s)) >= MIN_PER_STATE) for s in range(3)) >= 2]
    print(f"[data] {len(D['y'])} photos, {len(foods_all)} foods, {len(foods)} with their own model; "
          f"sources: {', '.join(s['name'] for s in used)}")

    # ---- 1) CV per food (and scale calibration)
    cv = {s: {} for s in SCALES}
    for f in foods:
        idx = np.where(D["food"] == f)[0]
        folds = stratified_folds(list(zip(D["src"][idx], D["y"][idx])))
        for s in SCALES:
            Pc, Pm, ag = np.zeros((len(idx), 3)), np.zeros((len(idx), 3)), np.zeros(len(idx), bool)
            for k in range(5):
                tr, te = idx[folds != k], np.where(folds == k)[0]
                W, b = train_views(D, tr, s)
                for j in te:
                    Pc[j] = clean_probs(D, idx[j], W, b, s).mean(0)
                    pv = cam_probs(D, idx[j], W, b, s)
                    Pm[j], ag[j] = pv.mean(0), len(set(pv.argmax(1))) == 1
            cv[s][f] = (idx, Pc, Pm, ag)
        print(f"  CV {f}: clean acc {summary(cv[SCALES[1]][f][1], D['y'][idx])['acc']:.3f}", flush=True)
    nll = {s: summary(np.vstack([cv[s][f][1] for f in foods]), np.concatenate([D["y"][cv[s][f][0]] for f in foods]))["nll"]
           for s in SCALES}
    scale = min(nll, key=nll.get)
    print(f"[calibration] log-loss {nll} -> scale {scale}")
    per_food = {}
    for f in foods:
        idx, Pc, Pm, ag = cv[scale][f]
        y = D["y"][idx]
        per_food[f] = {"n": int(len(idx)), "sources": sorted(set(D["src"][idx])),
                       "states": np.bincount(y, minlength=3).tolist(),
                       "clean": summary(Pc, y), "cam": summary(Pm, y),
                       "cam_gated": summary(Pm, y, ag & (Pm.max(1) >= MIN_CONF))}
    allc = lambda key: np.vstack([cv[scale][f][key] for f in foods])  # noqa: E731
    y_all = np.concatenate([D["y"][cv[scale][f][0]] for f in foods])
    Pm_all, ag_all = allc(2), np.concatenate([cv[scale][f][3] for f in foods])
    overall = {"clean": summary(allc(1), y_all), "cam": summary(Pm_all, y_all),
               "cam_gated": summary(Pm_all, y_all, ag_all & (Pm_all.max(1) >= MIN_CONF))}

    # ---- 2) cross-dataset: train without dataset X, test on X (same food)
    cross = []
    for f in foods:
        srcs = sorted(set(D["src"][D["food"] == f]))
        if len(srcs) < 2:
            continue
        for held in srcs:
            te = np.where((D["food"] == f) & (D["src"] == held))[0]
            tr = np.where((D["food"] == f) & (D["src"] != held))[0]
            if len(set(D["y"][tr])) < 2:
                continue
            W, b = train_views(D, tr, scale)
            P = np.array([clean_probs(D, i, W, b, scale).mean(0) for i in te])
            y = D["y"][te]
            # within-dataset reference: CV result on the same photos
            idx_f, Pc_f = cv[scale][f][0], cv[scale][f][1]
            pos = {g: k for k, g in enumerate(idx_f)}
            ref = summary(np.array([Pc_f[pos[i]] for i in te]), y)
            cross.append({"food": f, "test_dataset": held, "train_datasets": sorted(set(D["src"][tr])),
                          "within": ref, "cross": summary(P, y),
                          "pred_dist": np.bincount(P.argmax(1), minlength=3).tolist(),
                          "true_dist": np.bincount(y, minlength=3).tolist()})
            print(f"  cross {f:24s} test={held:13s} within {ref['spoiled_vs_not_acc']:.3f}  "
                  f"cross {cross[-1]['cross']['spoiled_vs_not_acc']:.3f} (spoiled-vs-not)", flush=True)

    # ---- 3) shared model on unseen foods (leave-one-food-out)
    lofo = {}
    for f in foods:
        tr, te = np.where(D["food"] != f)[0], np.where(D["food"] == f)[0]
        W, b = train_views(D, tr, scale)
        P = np.array([clean_probs(D, i, W, b, scale).mean(0) for i in te])
        lofo[f] = summary(P, D["y"][te])
    lofo_mean = float(np.mean([v["spoiled_vs_not_acc"] for v in lofo.values()]))
    use_shared = lofo_mean >= SHARED_MIN_ACC
    print(f"[shared] leave-one-food-out spoiled-vs-not {lofo_mean:.3f} -> use for other produce: {use_shared}")

    # ---- final models
    final = {f: train_views(D, np.where(D["food"] == f)[0], scale) for f in foods}
    shared = train_views(D, np.arange(len(D["y"])), scale)

    # ---- 4) external fresh market photos + user's camera photos
    ext = external_check(final, scale)
    camera = camera_check(final, scale)

    # ---- save
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, "fruit_freshness.npz")
    backup = os.path.join(OUT_DIR, "fruit_freshness_v2_backup.npz")
    if os.path.isfile(path) and not os.path.isfile(backup):
        shutil.copy(path, backup)
    save = {"encoder": np.array(T.ENCODER), "scale": np.float32(scale), "fruits": np.array(foods),
            "robust": np.array(True), "min_conf": np.float32(MIN_CONF), "use_shared": np.array(use_shared),
            "W_shared": shared[0], "b_shared": shared[1]}
    for i, f in enumerate(foods):
        save[f"W_{i}"], save[f"b_{i}"] = final[f]
    np.savez(path, **save)

    res = {"sources": [s["name"] for s in used], "n": int(len(D["y"])), "foods": foods, "scale": scale,
           "nll": {str(k): v for k, v in nll.items()}, "overall": overall, "per_food": per_food,
           "cross": cross, "lofo": lofo, "lofo_mean": lofo_mean, "use_shared": use_shared,
           "external": ext, "camera": camera}
    with open(os.path.join(T.REPORT_DIR, "freshness_multi_metrics.json"), "w", encoding="utf-8") as fh:
        json.dump(res, fh, indent=2)
    write_report(res, used, t0)


def external_check(final, scale):
    folders = {"Banana_data": "Banana", "Apple_data": "Apple", "Papaya_data": "Papaya",
               "Orange_data": "Orange", "Guava_data": "Guava", "Grape_data": "Grape"}
    rel, food = [], []
    rng = np.random.default_rng(SEED)
    for folder, name in folders.items():
        disp = to_display(name)
        if disp not in final or not os.path.isdir(os.path.join(R.EXT_ROOT, folder)):
            continue
        files = sorted(f for f in os.listdir(os.path.join(R.EXT_ROOT, folder)) if f.lower().endswith(IMG_EXT))
        for f in rng.choice(files, min(R.EXT_PER_FRUIT, len(files)), replace=False):
            rel.append(f"{folder}/{f}")
            food.append(disp)
    if not rel:
        return {}
    d = R.build_cache(R.EXT_ROOT, rel, os.path.join(EMB, "fresh_external_multi.npz"), "external")
    food = np.array(food)
    out = {}
    for name in sorted(set(food)):
        W, b = final[name]
        P, tr = [], []
        for i in np.where(food == name)[0]:
            v = [d["tr_full"][i], d["te_center"][i]] + ([d["tr_obj"][i]] if d["has_box"][i] else [])
            p, ok = FF.combine_views(FF.softmax_probs(np.stack(v), W, b, scale), MIN_CONF)
            P.append(p)
            tr.append(ok)
        P, tr = np.array(P), np.array(tr)
        out[name] = {"n": int(len(P)), "dist": np.bincount(P.argmax(1), minlength=3).tolist(),
                     "trusted_dist": np.bincount(P[tr].argmax(1), minlength=3).tolist(), "coverage": float(tr.mean())}
        print(f"  external {name}: {out[name]['dist']}  trusted {out[name]['trusted_dist']}")
    return out


def camera_check(final, scale):
    enc = get_encoder(T.ENCODER)
    name = to_display("Banana")
    out = []
    if name not in final or not os.path.isdir(R.CAMERA_DIR):
        return out
    W, b = final[name]
    for f in sorted(os.listdir(R.CAMERA_DIR)):
        if not f.startswith("TrainingPhotos__"):
            continue
        with Image.open(os.path.join(R.CAMERA_DIR, f)) as im:
            views = FF.runtime_views(FF.to_rgb_array(im))
        Pv = FF.softmax_probs(np.stack([enc.embed_image(FF.to_pil(v)) for v in views]), W, b, scale)
        p, ok = FF.combine_views(Pv, MIN_CONF)
        out.append({"photo": f.replace("TrainingPhotos__", ""), "p": p.round(2).tolist(),
                    "views": Pv.round(2).tolist(), "trusted": ok})
        print(f"  camera {f}: {p.round(2)} trusted={ok} views {Pv.round(2).tolist()}")
    return out


def write_report(r, used, t0):
    pct = lambda v: "—" if v is None else f"{100 * v:.1f}%"  # noqa: E731
    S = FF.STATES
    L = ["# Fruit & Vegetable Freshness from Multiple Datasets (v3) — Evaluation Report",
         f"_Generated {datetime.now():%Y-%m-%d %H:%M} by `train_freshness_multi.py`_\n",
         "## Data"]
    L.append("| Dataset | Licence |\n|---|---|")
    for s in used:
        L.append(f"| [{s['title']}]({s['url']}) | CC BY 4.0 |")
    L.append(f"\n{r['n']:,} photos, **{len(r['foods'])} foods with their own freshness model**. States: fresh / aging / "
             "spoiled (2-state datasets contribute fresh and spoiled only). Every (dataset, state) cell of a food "
             "gets equal weight.\n")
    L.append("## Method")
    L.append(f"Frozen DINOv2-small embeddings of normalized photos (white balance + auto-contrast), 4 training views "
             f"per photo (full, fruit crop, simulated fridge camera, simulated close-up) → softmax per food. "
             f"Logit scale {r['scale']:g} (lowest cross-validated log-loss). At runtime 2–3 views are averaged; the "
             f"model abstains if views disagree or confidence < {MIN_CONF:.0%}, and the original method is used.\n")
    o = r["overall"]
    L.append("## Results: 5-fold CV per food (merged data)")
    L.append("| Test | Accuracy (3 states) | Spoiled vs not | Fresh↔spoiled | Answers given | Accuracy on answers |")
    L.append("|---|---|---|---|---|---|")
    L.append(f"| Clean photos | {pct(o['clean']['acc'])} | {pct(o['clean']['spoiled_vs_not_acc'])} | "
             f"{pct(o['clean']['fresh_vs_spoiled'])} | 100% | — |")
    L.append(f"| Simulated fridge camera | {pct(o['cam']['acc'])} | {pct(o['cam']['spoiled_vs_not_acc'])} | "
             f"{pct(o['cam']['fresh_vs_spoiled'])} | {pct(o['cam_gated']['coverage'])} | {pct(o['cam_gated']['acc_trusted'])} |\n")
    L.append("| Food | Photos | Datasets | fresh/aging/spoiled photos | Clean acc | Camera-sim acc | Camera-sim with abstain (answers) |")
    L.append("|---|---|---|---|---|---|---|")
    for f, v in r["per_food"].items():
        L.append(f"| {f} | {v['n']} | {', '.join(v['sources'])} | {'/'.join(map(str, v['states']))} | "
                 f"{pct(v['clean']['acc'])} | {pct(v['cam']['acc'])} | {pct(v['cam_gated']['acc_trusted'])} "
                 f"({pct(v['cam_gated']['coverage'])}) |")
    L.append("\n## Cross-dataset test: does it work on photos from a *different* dataset?")
    L.append("For each food in 2+ datasets: train without dataset X, test on X. \"Within\" = the CV result on the same "
             "photos when X's other photos *were* in training. A large drop means the model had learned that "
             "dataset's look, not freshness.\n")
    L.append("| Food | Test dataset | Trained on | Spoiled vs not: within | **Spoiled vs not: cross** | 3-state cross | True f/a/s | Predicted f/a/s |")
    L.append("|---|---|---|---|---|---|---|---|")
    for c in r["cross"]:
        L.append(f"| {c['food']} | {c['test_dataset']} | {', '.join(c['train_datasets'])} | "
                 f"{pct(c['within']['spoiled_vs_not_acc'])} | **{pct(c['cross']['spoiled_vs_not_acc'])}** | "
                 f"{pct(c['cross']['acc'])} | {'/'.join(map(str, c['true_dist']))} | {'/'.join(map(str, c['pred_dist']))} |")
    if r["cross"]:
        w = np.mean([c["within"]["spoiled_vs_not_acc"] for c in r["cross"]])
        x = np.mean([c["cross"]["spoiled_vs_not_acc"] for c in r["cross"]])
        L.append(f"\nMean spoiled-vs-not: within {pct(w)} → cross-dataset **{pct(x)}**.\n")
    L.append("## One shared model for foods without their own model (leave-one-food-out)")
    L.append("| Unseen food | Spoiled vs not | 3-state |\n|---|---|---|")
    for f, v in r["lofo"].items():
        L.append(f"| {f} | {pct(v['spoiled_vs_not_acc'])} | {pct(v['acc'])} |")
    L.append(f"\nMean spoiled-vs-not {pct(r['lofo_mean'])} → shared model {'**is**' if r['use_shared'] else 'is **not**'} "
             f"used for other produce (threshold {pct(SHARED_MIN_ACC)}).\n")
    L.append("## External check: fresh market fruit (Bangladeshi Fruit Dataset; calling these spoiled is an error)")
    L.append("| Fruit | Photos | Predicted fresh/aging/spoiled | After abstain rule (answers given) |\n|---|---|---|---|")
    for f, v in r["external"].items():
        L.append(f"| {f} | {v['n']} | {'/'.join(map(str, v['dist']))} | {'/'.join(map(str, v['trusted_dist']))} "
                 f"({pct(v['coverage'])}) |")
    L.append("\n## Real fridge-camera photos (banana bunch, human label: aging)")
    L.append("| Photo | fresh / aging / spoiled | Decision |\n|---|---|---|")
    for c in r["camera"]:
        L.append(f"| {c['photo']} | {' / '.join(f'{x:.2f}' for x in c['p'])} | "
                 f"{S[int(np.argmax(c['p']))] if c['trusted'] else 'abstain → original method'} |")
    L.append("\n## Limitations")
    L.append("- Public photos are mostly single fruits in good light; fridge photos are darker close-ups. The camera "
             "simulation narrows but does not close this gap; labelled fridge photos are the real test.")
    L.append("- \"Aging\" is defined differently by each dataset (2nd grade vs semi-fresh); fresh/rotten datasets "
             "have no aging class.")
    L.append(f"\n_Run time {time.time() - t0:.0f} s._")
    with open(os.path.join(T.REPORT_DIR, "freshness_multi_report.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()
