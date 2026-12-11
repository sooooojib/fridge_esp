"""Robust fruit freshness (v2): train + honest evaluation against v1.

Why v2: v1 (train_fruit_freshness.py) scored 89 % on the Fruit Grade dataset but gave three different,
confident answers for three fridge-camera photos of the same banana bunch. Fridge photos are dark,
colour-cast, close-up and show several fruits; dataset photos are bright single fruits whose
background often differs by grade.

v2 changes (image pipeline in fruit_freshness.py):
  1. normalize_photo (white balance + auto-contrast) on every image, in training and at runtime;
  2. train on 4 views per photo: full, fruit crop, simulated fridge-camera photo, simulated close-up;
  3. confidence calibrated (logit scale chosen by cross-validated log-loss);
  4. runtime scores 2-3 views and abstains (→ original method) when they disagree or confidence is low.

Evaluation (5-fold CV per fruit; all views of a photo stay in the same fold):
  * clean dataset photos (as in v1);
  * simulated fridge-camera photos (dark, colour cast, low contrast, noise, close-up crop) of the
    held-out photos — v1 sees them raw, v2 through its runtime pipeline;
  * external: fresh market fruit photos from another dataset (should rarely be called spoiled);
  * the user's 3 real fridge-camera banana photos (human label: aging).

Usage:  python3 train_fruit_freshness_robust.py
Output: models/fruit_freshness/fruit_freshness.npz (v1 file backed up first),
        reports/fruit_freshness_robust_report.md, reports/fruit_freshness_robust_metrics.json
"""
import json
import os
import shutil
import sys
import time
from datetime import datetime

import numpy as np
from PIL import Image

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)
import train_food_classifier as T  # noqa: E402
import fruit_freshness as FF  # noqa: E402
from food_names import to_display  # noqa: E402
from image_encoders import get_encoder  # noqa: E402

OUT_DIR = os.path.join(BASE_DIR, "models", "fruit_freshness")
CACHE = os.path.join(T.PUBLIC_DIR, f"embeddings_{T.ENCODER}", "fruitgrade_robust.npz")
EXT_CACHE = os.path.join(T.PUBLIC_DIR, f"embeddings_{T.ENCODER}", "fruit_external_robust.npz")
EXT_ROOT = os.path.join(T.PUBLIC_DIR, "bdfruit7", "extracted", "fruit dataset", "raw data")
EXT_FRUITS = {"Banana_data": "Banana", "Apple_data": "Apple", "Papaya_data": "Papaya"}
EXT_PER_FRUIT = 150
CAMERA_DIR = os.path.join(BASE_DIR, "recent_photos")
CAMERA_LABEL = ("Banana", 1)   # the user's 3 fridge photos: banana bunch, human label "aging"
GRADES = ["1st grade", "2nd grade", "3rd grade"]
STATES = FF.STATES
STATE_SCORES = np.array([94.0, 58.0, 12.0])
SCALES = [5.0, 10.0, 20.0, 30.0]
MIN_CONFS = [0.0, 0.5, 0.6, 0.7]
DEFAULT_MIN_CONF = 0.6
V1_SCALE = 30.0
SEED = 0


# ---------------------------------------------------------------- simulated fridge-camera photos
def degrade(a: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Make a clean photo look like the fridge camera: dark, colour cast, low contrast, noisy, soft."""
    a = a * rng.uniform(0.25, 0.6)                                        # under-exposed
    a = a * np.array([rng.uniform(0.75, 1.0), 1.0, rng.uniform(0.65, 0.95)], np.float32)  # green/yellow cast
    m = a.mean()
    a = m + (a - m) * rng.uniform(0.5, 0.85)                              # low contrast
    a = a + rng.normal(0, 0.015, a.shape).astype(np.float32)              # sensor noise
    if rng.random() < 0.5:
        import cv2
        a = cv2.GaussianBlur(a, (3, 3), 0)
    return np.clip(a, 0, 1).astype(np.float32)


def closeup(a: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Random crop covering 50-75 % of the fruit box (the camera is very close to the food)."""
    box = FF.fruit_box(FF.normalize_photo(a))
    a = FF.crop(a, box)
    h, w = a.shape[:2]
    f = rng.uniform(0.5, 0.75)
    ch, cw = max(8, int(h * f)), max(8, int(w * f))
    y, x = rng.integers(0, h - ch + 1), rng.integers(0, w - cw + 1)
    return a[y:y + ch, x:x + cw]


# ---------------------------------------------------------------- embeddings
def embed_photo(enc, a_raw: np.ndarray, rng_train, rng_test) -> dict:
    """All embeddings needed for one photo (training views + test views)."""
    E = lambda a: enc.embed_image(FF.to_pil(a))  # noqa: E731
    n = FF.normalize_photo(a_raw)
    box = FF.fruit_box(n)
    out = {
        # training views (v2)
        "tr_full": E(n),
        "tr_obj": E(FF.normalize_photo(FF.crop(a_raw, box))),
        "tr_deg": E(FF.normalize_photo(degrade(FF.crop(a_raw, box) if rng_train.random() < 0.5 else a_raw, rng_train))),
        "tr_close": E(FF.normalize_photo(degrade(closeup(a_raw, rng_train), rng_train)
                                         if rng_train.random() < 0.7 else closeup(a_raw, rng_train))),
        # clean test, v2 runtime views: full + centre crop (+ fruit crop = tr_obj if a box was found)
        "te_center": E(FF.center_crop(n, 0.7)),
        "has_box": box is not None,
    }
    cam = degrade(closeup(a_raw, rng_test), rng_test)          # simulated fridge-camera test photo
    out["cam_raw"] = E(cam)                                     # what v1 sees
    views = FF.runtime_views(cam)                               # what v2 sees
    out["cam_v2"] = np.stack([E(v) for v in views] + [np.zeros_like(out["cam_raw"])] * (3 - len(views)))
    out["cam_nviews"] = len(views)
    return out


def build_cache(root, rel_paths, cache_path, label):
    if os.path.isfile(cache_path):
        d = np.load(cache_path)
        if list(d["paths"]) == list(rel_paths):
            return {k: d[k] for k in d.files}
    enc = get_encoder(T.ENCODER)
    rng_train, rng_test = np.random.default_rng(SEED), np.random.default_rng(SEED + 1)
    rows, t0 = [], time.time()
    for i, rel in enumerate(rel_paths):
        with Image.open(os.path.join(root, rel)) as im:
            rows.append(embed_photo(enc, FF.to_rgb_array(im), rng_train, rng_test))
        if (i + 1) % 200 == 0:
            el = time.time() - t0
            print(f"  [{label}] {i + 1}/{len(rel_paths)}  ({el:.0f}s, ~{el / (i + 1) * (len(rel_paths) - i - 1):.0f}s left)",
                  flush=True)
    d = {k: np.array([r[k] for r in rows]) for k in rows[0]}
    d["paths"] = np.array(rel_paths)
    os.makedirs(os.path.dirname(cache_path), exist_ok=True)
    np.savez(cache_path, **d)
    return d


# ---------------------------------------------------------------- classifier
def train(X, yi, scale, epochs=400, lr=1.0, wd=1e-4):
    W = np.zeros((X.shape[1], 3), np.float32)
    b = np.zeros(3, np.float32)
    Y = np.eye(3, dtype=np.float32)[yi]
    sw = (1.0 / np.bincount(yi, minlength=3)[yi]).astype(np.float32)
    sw /= sw.mean()
    for _ in range(epochs):
        P = FF.softmax_probs(X, W, b, scale)
        G = (P - Y) * sw[:, None] / len(yi)
        W -= lr * (X.T @ G * scale + wd * W)
        b -= lr * G.sum(0)
    return W, b


def v2_train_set(d, idx, yi):
    keys = ["tr_full", "tr_obj", "tr_deg", "tr_close"]
    return np.vstack([d[k][idx] for k in keys]), np.concatenate([yi[idx]] * len(keys))


def v2_clean_views(d, i):
    v = [d["tr_full"][i], d["te_center"][i]] + ([d["tr_obj"][i]] if d["has_box"][i] else [])
    return np.stack(v)


def v2_cam_views(d, i):
    return d["cam_v2"][i][:int(d["cam_nviews"][i])]


def folds_for(yi, k=5):
    rng = np.random.default_rng(SEED)
    f = np.zeros(len(yi), int)
    for c in range(3):
        i = np.where(yi == c)[0]
        rng.shuffle(i)
        f[i] = np.arange(len(i)) % k
    return f


def summarize(P, yi, trusted=None):
    trusted = np.ones(len(yi), bool) if trusted is None else trusted
    pred = P.argmax(1)
    r = {
        "acc": float((pred == yi).mean()),
        "fresh_vs_spoiled": float(np.mean(np.abs(pred - yi) == 2)),
        "score_mae": float(np.mean(np.abs(P @ STATE_SCORES - STATE_SCORES[yi]))),
        "nll": float(-np.mean(np.log(P[np.arange(len(yi)), yi] + 1e-9))),
        "mean_conf": float(P.max(1).mean()),
        "coverage": float(trusted.mean()),
    }
    r["acc_trusted"] = float((pred[trusted] == yi[trusted]).mean()) if trusted.any() else None
    r["fresh_vs_spoiled_trusted"] = float(np.mean(np.abs(pred[trusted] - yi[trusted]) == 2)) if trusted.any() else None
    return r


def evaluate_fruit(d, X1, yi, m_idx):
    """CV for one fruit. Returns per-photo probabilities for v1/v2 on clean and camera-sim tests."""
    f = folds_for(yi[m_idx])
    n = len(m_idx)
    out = {"v1_clean": np.zeros((n, 3)), "v1_cam": np.zeros((n, 3))}
    for s in SCALES:
        out[f"v2_clean_{s}"] = np.zeros((n, 3))
        out[f"v2_cam_{s}"] = np.zeros((n, 3))
        out[f"v2_cam_agree_{s}"] = np.zeros(n, bool)
    for k in range(5):
        tr, te = m_idx[f != k], np.where(f == k)[0]
        W1, b1 = train(X1[tr], yi[tr], V1_SCALE)
        out["v1_clean"][te] = FF.softmax_probs(X1[m_idx[te]], W1, b1, V1_SCALE)
        out["v1_cam"][te] = FF.softmax_probs(d["cam_raw"][m_idx[te]], W1, b1, V1_SCALE)
        Xtr, ytr = v2_train_set(d, tr, yi)
        for s in SCALES:
            W2, b2 = train(Xtr, ytr, s)
            for j in te:
                i = m_idx[j]
                out[f"v2_clean_{s}"][j] = FF.softmax_probs(v2_clean_views(d, i), W2, b2, s).mean(0)
                Pc = FF.softmax_probs(v2_cam_views(d, i), W2, b2, s)
                out[f"v2_cam_{s}"][j] = Pc.mean(0)
                out[f"v2_cam_agree_{s}"][j] = len(set(Pc.argmax(1))) == 1
    return out


# ---------------------------------------------------------------- main
def main():
    t0 = time.time()
    ds = next(x for x in T.DATASETS if x["name"] == "fruitgrade")
    root = os.path.join(T.PUBLIC_DIR, ds["root"])
    X1_all, fruit, grade = T.load_fruit_grades()            # v1 features (raw full image)
    rel = list(np.load(os.path.join(T.EMB_DIR, "fruitgrade.npz"))["paths"])
    rel = [p for p in rel if p in set(T.encoder_cache("fruitgrade", root, rel))]
    assert len(rel) == len(fruit)
    yi = np.array([GRADES.index(g) for g in grade])
    fruits = sorted(set(fruit))
    print(f"[data] {len(yi)} graded photos, {len(fruits)} fruits; embedding 9 views per photo (cached)...")
    d = build_cache(root, rel, CACHE, "fruit grade")

    # ---- cross-validation
    cv = {}
    for fr in fruits:
        m_idx = np.where(fruit == fr)[0]
        cv[fr] = evaluate_fruit(d, X1_all, yi, m_idx)
        print(f"  CV {fr}: v1 cam-sim acc {summarize(cv[fr]['v1_cam'], yi[m_idx])['acc']:.3f}", flush=True)
    cat = lambda key: np.vstack([cv[fr][key] for fr in fruits])  # noqa: E731
    cat1 = lambda key: np.concatenate([cv[fr][key] for fr in fruits])  # noqa: E731
    y_cat = np.concatenate([yi[fruit == fr] for fr in fruits])

    nll_by_scale = {s: summarize(cat(f"v2_clean_{s}"), y_cat)["nll"] for s in SCALES}
    scale = min(nll_by_scale, key=nll_by_scale.get)
    print(f"[calibration] CV log-loss by logit scale: {nll_by_scale} → {scale}")

    res = {"v1_clean": summarize(cat("v1_clean"), y_cat), "v1_cam": summarize(cat("v1_cam"), y_cat),
           "v2_clean": summarize(cat(f"v2_clean_{scale}"), y_cat), "v2_cam_all": summarize(cat(f"v2_cam_{scale}"), y_cat)}
    Pcam, agree = cat(f"v2_cam_{scale}"), cat1(f"v2_cam_agree_{scale}")
    gate = {mc: summarize(Pcam, y_cat, agree & (Pcam.max(1) >= mc)) for mc in MIN_CONFS}
    res["v2_cam_gated"] = gate[DEFAULT_MIN_CONF]
    per_fruit = {}
    for fr in fruits:
        yf = yi[fruit == fr]
        Pc, ag = cv[fr][f"v2_cam_{scale}"], cv[fr][f"v2_cam_agree_{scale}"]
        per_fruit[fr] = {"n": int(len(yf)),
                         "v1_clean": summarize(cv[fr]["v1_clean"], yf)["acc"],
                         "v2_clean": summarize(cv[fr][f"v2_clean_{scale}"], yf)["acc"],
                         "v1_cam": summarize(cv[fr]["v1_cam"], yf)["acc"],
                         "v2_cam": summarize(Pc, yf)["acc"],
                         "v2_cam_gated": summarize(Pc, yf, ag & (Pc.max(1) >= DEFAULT_MIN_CONF))}

    # ---- final models
    final_v1, final_v2 = {}, {}
    for fr in fruits:
        idx = np.where(fruit == fr)[0]
        final_v1[fr] = train(X1_all[idx], yi[idx], V1_SCALE)
        final_v2[fr] = train(*v2_train_set(d, idx, yi), scale)

    # ---- external check: fresh market fruit (different photographer, white background)
    ext_rel, ext_fruit = [], []
    rng = np.random.default_rng(SEED)
    for folder, name in EXT_FRUITS.items():
        files = sorted(f for f in os.listdir(os.path.join(EXT_ROOT, folder)) if f.lower().endswith((".jpg", ".jpeg", ".png")))
        for f in rng.choice(files, min(EXT_PER_FRUIT, len(files)), replace=False):
            ext_rel.append(f"{folder}/{f}")
            ext_fruit.append(to_display(name))
    ext_fruit = np.array(ext_fruit)
    de = build_cache(EXT_ROOT, ext_rel, EXT_CACHE, "external")
    ext = {}
    for name in sorted(set(ext_fruit)):
        if name not in final_v2:
            continue
        idx = np.where(ext_fruit == name)[0]
        W1, b1 = final_v1[name]
        W2, b2 = final_v2[name]
        # v1 sees the raw full photo (no normalization), exactly as at runtime
        P1 =FF.softmax_probs(_raw_full(EXT_ROOT, [ext_rel[i] for i in idx]), W1, b1, V1_SCALE)
        P2, tr2 = [], []
        for i in idx:
            p, ok = FF.combine_views(FF.softmax_probs(v2_clean_views(de, i), W2, b2, scale), DEFAULT_MIN_CONF)
            P2.append(p)
            tr2.append(ok)
        P2, tr2 = np.array(P2), np.array(tr2)
        ext[name] = {"n": int(len(idx)),
                     "v1_dist": np.bincount(P1.argmax(1), minlength=3).tolist(),
                     "v2_dist": np.bincount(P2.argmax(1), minlength=3).tolist(),
                     "v2_trusted_dist": np.bincount(P2[tr2].argmax(1), minlength=3).tolist(),
                     "v2_coverage": float(tr2.mean())}
        print(f"  external {name}: v1 {ext[name]['v1_dist']}  v2 {ext[name]['v2_dist']}  "
              f"v2 trusted {ext[name]['v2_trusted_dist']} (fresh/aging/spoiled)")

    # ---- the user's real fridge-camera photos
    enc = get_encoder(T.ENCODER)
    cam_name = to_display(CAMERA_LABEL[0])
    camera = []
    for f in sorted(os.listdir(CAMERA_DIR)):
        if not f.startswith("TrainingPhotos__"):
            continue
        raw_emb = enc.embed_path(os.path.join(CAMERA_DIR, f))
        with Image.open(os.path.join(CAMERA_DIR, f)) as im:
            a = FF.to_rgb_array(im)
        p1 = FF.softmax_probs(raw_emb, *final_v1[cam_name], V1_SCALE)
        views = FF.runtime_views(a)
        Pv = FF.softmax_probs(np.stack([enc.embed_image(FF.to_pil(v)) for v in views]), *final_v2[cam_name], scale)
        p2, ok = FF.combine_views(Pv, DEFAULT_MIN_CONF)
        camera.append({"photo": f.replace("TrainingPhotos__", ""), "v1": p1.round(2).tolist(),
                       "v2": p2.round(2).tolist(), "v2_views": Pv.round(2).tolist(), "v2_trusted": ok})
        print(f"  camera {f}: v1 {p1.round(2)}  v2 {p2.round(2)} trusted={ok}  views {Pv.round(2).tolist()}")

    # ---- save model (back up v1 first)
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, "fruit_freshness.npz")
    backup = os.path.join(OUT_DIR, "fruit_freshness_v1_backup.npz")
    if os.path.isfile(path) and not os.path.isfile(backup):
        shutil.copy(path, backup)
    save = {"encoder": np.array(T.ENCODER), "scale": np.float32(scale), "fruits": np.array(fruits),
            "robust": np.array(True), "min_conf": np.float32(DEFAULT_MIN_CONF),
            "state_scores": STATE_SCORES.astype(np.float32)}
    for i, fr in enumerate(fruits):
        save[f"W_{i}"], save[f"b_{i}"] = final_v2[fr]
    np.savez(path, **save)

    # ---- report
    write_report(res, gate, per_fruit, nll_by_scale, scale, ext, camera, cam_name, len(yi), t0)
    with open(os.path.join(T.REPORT_DIR, "fruit_freshness_robust_metrics.json"), "w", encoding="utf-8") as f:
        json.dump({"results": res, "gate": {str(k): v for k, v in gate.items()}, "per_fruit": per_fruit,
                   "nll_by_scale": {str(k): v for k, v in nll_by_scale.items()}, "scale": scale,
                   "external": ext, "camera": camera}, f, indent=2)


def _raw_full(root, rels):
    enc = get_encoder(T.ENCODER)
    return np.stack([enc.embed_path(os.path.join(root, r)) for r in rels])


def write_report(res, gate, per_fruit, nll_by_scale, scale, ext, camera, cam_name, n, t0):
    pct = lambda v: "—" if v is None else f"{100 * v:.1f}%"  # noqa: E731
    L = ["# Robust Fruit Freshness (v2) — Evaluation Report",
         f"_Generated {datetime.now():%Y-%m-%d %H:%M} by `train_fruit_freshness_robust.py`_\n",
         "## Why a v2",
         "v1 scored 89 % on the Fruit Grade dataset, but three fridge-camera photos of the same banana bunch got "
         "three different confident answers. Fridge photos are dark, colour-cast close-ups of several fruits; the "
         "dataset shows bright single fruits, often on a different background per grade.\n",
         "## What changed",
         "1. Every photo is normalized (white balance + auto-contrast) before the model sees it.",
         "2. Training uses 4 views per photo: full, fruit crop, simulated fridge-camera photo, simulated close-up.",
         f"3. Confidence calibrated: logit scale chosen by cross-validated log-loss "
         f"({', '.join(f'{k:g}: {v:.3f}' for k, v in nll_by_scale.items())} → **{scale:g}**; v1 used 30).",
         f"4. At runtime 2–3 views are scored; if they disagree or confidence < {DEFAULT_MIN_CONF:.0%}, the learned "
         "model abstains and the original method is used.\n",
         f"## Results (5-fold CV per fruit, {n:,} photos; chance = 33 %)",
         "| Test | Model | Accuracy | Fresh↔spoiled | Score error (MAE) | Mean confidence | Answers given |",
         "|---|---|---|---|---|---|---|"]
    rows = [("Clean dataset photos", "v1", res["v1_clean"]), ("Clean dataset photos", "v2", res["v2_clean"]),
            ("Simulated fridge camera", "v1", res["v1_cam"]), ("Simulated fridge camera", "v2 (no abstain)", res["v2_cam_all"]),
            ("Simulated fridge camera", f"**v2 (abstain rule)**", res["v2_cam_gated"])]
    for t, m, r in rows:
        acc = r["acc_trusted"] if "abstain" in m else r["acc"]
        fs = r["fresh_vs_spoiled_trusted"] if "abstain" in m else r["fresh_vs_spoiled"]
        L.append(f"| {t} | {m} | {pct(acc)} | {pct(fs)} | {r['score_mae']:.1f} | {pct(r['mean_conf'])} | {pct(r['coverage'])} |")
    L.append("\n_Accuracy for the abstain rule is on the answers it gives; the rest fall back to the original method._\n")
    L.append("**Abstain threshold trade-off (simulated fridge camera):**\n")
    L.append("| Min confidence | Answers given | Accuracy on answers | Fresh↔spoiled on answers |\n|---|---|---|---|")
    for mc, r in gate.items():
        L.append(f"| {mc:.0%} | {pct(r['coverage'])} | {pct(r['acc_trusted'])} | {pct(r['fresh_vs_spoiled_trusted'])} |")
    L.append("\n**Per fruit (accuracy):**\n")
    L.append("| Fruit | Photos | v1 clean | v2 clean | v1 camera-sim | v2 camera-sim | v2 camera-sim with abstain (answers given) |")
    L.append("|---|---|---|---|---|---|---|")
    for fr, r in per_fruit.items():
        g = r["v2_cam_gated"]
        L.append(f"| {fr} | {r['n']} | {pct(r['v1_clean'])} | {pct(r['v2_clean'])} | {pct(r['v1_cam'])} | "
                 f"{pct(r['v2_cam'])} | {pct(g['acc_trusted'])} ({pct(g['coverage'])}) |")
    L.append("\n## External check: fresh market fruit from another dataset")
    L.append("Bangladeshi Fruit Dataset (different photographer, white background, mostly fresh fruit). "
             "Predictions as fresh / aging / spoiled counts; calling these *spoiled* is an error.\n")
    L.append("| Fruit | Photos | v1 | v2 | v2 answers after abstain rule (answers given) |\n|---|---|---|---|---|")
    for name, r in ext.items():
        L.append(f"| {name} | {r['n']} | {' / '.join(map(str, r['v1_dist']))} | {' / '.join(map(str, r['v2_dist']))} | "
                 f"{' / '.join(map(str, r['v2_trusted_dist']))} ({pct(r['v2_coverage'])}) |")
    L.append(f"\n## Real fridge-camera photos ({cam_name}, same bunch, human label: aging)")
    L.append("| Photo | v1 (fresh / aging / spoiled) | v2 averaged | v2 decision |\n|---|---|---|---|")
    for c in camera:
        v2 = c["v2"]
        dec = STATES[int(np.argmax(v2))] if c["v2_trusted"] else "abstain → original method"
        L.append(f"| {c['photo']} | {' / '.join(f'{x:.2f}' for x in c['v1'])} | {' / '.join(f'{x:.2f}' for x in v2)} | {dec} |")
    L.append("\n## Limitations")
    L.append("- The camera simulation is an approximation; only 3 real fridge photos (one bunch) were available. "
             "A proper validation needs labelled fridge photos of several fruits at different ages.")
    L.append("- Grades are coarse (3 levels) and the dataset background still differs by grade; cropping to the "
             "fruit reduces but does not remove this shortcut.")
    L.append(f"\n_Run time {time.time() - t0:.0f} s._")
    os.makedirs(T.REPORT_DIR, exist_ok=True)
    with open(os.path.join(T.REPORT_DIR, "fruit_freshness_robust_report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()
