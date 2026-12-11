"""Experiment: does colour normalization (+ ESP32-style colour augmentation) close the camera gap?

ESP32 photos are ~2x darker, ~2.7x lower contrast and yellow-green (blue/red 0.73 vs 0.84 in public
photos). Three variants are compared on identical tests:
  A  current model         (original photos)
  B  normalized            (gray-world white balance + contrast stretch on every photo, train and test)
  C  normalized + ESP aug  (B + extra copies of ~25 % of public photos made dark / flat / yellow-green)

The live model is NOT changed. Results -> reports/color_normalization_experiment.md
Run:  python3 experiment_color_normalization.py
"""
import collections
import csv
import os
import sys
import time
import zlib

import numpy as np
from PIL import Image

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.chdir(BASE)
import train_food_classifier as T  # noqa: E402
from fruit_freshness import normalize_photo  # noqa: E402
from image_encoders import get_encoder  # noqa: E402

CACHE_DIR = os.path.join(T.PUBLIC_DIR, "embeddings_dinov2_small_colornorm")
AUG_FRACTION = 0.25
REPORT = os.path.join(BASE, "reports", "color_normalization_experiment.md")
enc = get_encoder("dinov2_small")


def load_small(path):
    im = Image.open(path)
    if im.format == "JPEG":
        im.draft("RGB", (512, 512))
    im = im.convert("RGB")
    w, h = im.size
    s = 256 / min(w, h)
    im = im.resize((max(1, round(w * s)), max(1, round(h * s))), Image.Resampling.BICUBIC)
    return np.asarray(im, np.float32) / 255.0


def esp_cast(a, rng):
    """Make a photo look like the ESP32 camera: darker, flatter, yellow-green, a little noisy."""
    m = a.mean()
    a = m + (a - m) * rng.uniform(0.3, 0.6)                       # lower contrast
    a = a * rng.uniform(0.4, 0.7)                                 # darker
    a = a * np.array([1.0, rng.uniform(0.95, 1.1), rng.uniform(0.7, 0.9)], np.float32)  # yellow-green cast
    a = a + rng.normal(0, rng.uniform(0.005, 0.02), a.shape).astype(np.float32)        # sensor noise
    return np.clip(a, 0, 1)


def embed_arr(a):
    return enc.embed_image(Image.fromarray((np.clip(a, 0, 1) * 255).astype(np.uint8)))


def build(name, items, aug):
    """items: list of (abs_path, key). Returns {key: emb_norm} and {key: emb_aug} (aug only for chosen keys)."""
    path = os.path.join(CACHE_DIR, f"{name}.npz")
    norm, augd = {}, {}
    if os.path.exists(path):
        z = np.load(path)
        norm = dict(zip(z["nk"], z["nX"]))
        augd = dict(zip(z["ak"], z["aX"])) if len(z["ak"]) else {}
    rng = np.random.default_rng(zlib.crc32(name.encode()))
    todo = [(p, k) for p, k in items if k not in norm]
    if todo:
        print(f"[embed] {name}: {len(todo)} photos ({len(items) - len(todo)} cached)", flush=True)
    t0 = time.time()

    def save():
        np.savez(path, nk=np.array(list(norm)), nX=np.array(list(norm.values()), np.float32).reshape(-1, 768),
                 ak=np.array(list(augd)), aX=np.array(list(augd.values()), np.float32).reshape(-1, 768))

    for i, (p, k) in enumerate(todo):
        try:
            a = load_small(p)
            norm[k] = embed_arr(normalize_photo(a))
            if aug and rng.random() < AUG_FRACTION:
                augd[k] = embed_arr(normalize_photo(esp_cast(a, rng)))
        except Exception as exc:  # noqa: BLE001
            print("  skip", p, exc)
        if (i + 1) % 2000 == 0 or i + 1 == len(todo):
            save()
            print(f"  [{name}] {i + 1}/{len(todo)}  ({(time.time() - t0) / 60:.1f} min)", flush=True)
    return norm, augd


def load_variant_data():
    os.makedirs(CACHE_DIR, exist_ok=True)
    with open(os.path.join(T.OWN_DIR, "labels.csv"), encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r.get("item_name")]
    own_items = [(os.path.join(T.OWN_DIR, "images", r["filename"]), r["filename"]) for r in rows]
    on, _ = build("own_photos", own_items, aug=False)
    rows = [r for r in rows if r["filename"] in on]
    Xo = np.array([on[r["filename"]] for r in rows], np.float32)
    yo = np.array([T.normalize_label(r["item_name"]) for r in rows])
    Xp, yp, sp, Xa, ya, sa, akey = [], [], [], [], [], [], []
    for ds in T.DATASETS:
        cache = os.path.join(T.EMB_DIR, f"{ds['name']}.npz")
        if not os.path.exists(cache):
            continue
        root = os.path.join(T.PUBLIC_DIR, ds["root"])
        rel = list(np.load(cache)["paths"])
        n, a = build(ds["name"], [(os.path.join(root, r), r) for r in rel], aug=True)
        for r in rel:
            if r not in n:
                continue
            lab = T.normalize_label(r.split("/")[-1 - ds["label_level"]])
            Xp.append(n[r]); yp.append(lab); sp.append(ds["name"])
            if r in a:
                Xa.append(a[r]); ya.append(lab); sa.append("esp_" + ds["name"]); akey.append(len(yp) - 1)
    return (Xo, yo, np.array(Xp, np.float32), np.array(yp), np.array(sp),
            np.array(Xa, np.float32).reshape(-1, 768), np.array(ya), np.array(sa), np.array(akey))


def trusted(model, fam, X, pred, conf):
    return (conf >= T.LOCAL_MIN_CONFIDENCE) & T.familiar_mask(model[0], fam, X, pred)


def evaluate(tag, Xo, yo, Xp, yp, sp, Xa=None, ya=None, sa=None, akey=None):
    """Same tests for every variant. Augmented copies are only ever added to the TRAINING side."""
    R = {"variant": tag}
    use_aug = Xa is not None and len(Xa)
    own_src = np.array(["own"] * len(yo))
    # 1) Camera gap: train on public photos only, test on the 131 own fridge-camera photos
    Xtr, ytr, str_ = Xp, yp, sp
    if use_aug:
        Xtr, ytr, str_ = np.vstack([Xp, Xa]), np.concatenate([yp, ya]), np.concatenate([sp, sa])
    known = np.isin(yo, ytr)
    m = T.train_softmax(Xtr, ytr)
    pr, cf = T.predict_softmax(m, Xo[known])
    fam = T.familiarity(m[0], Xtr, ytr, str_)
    ok = pr == yo[known]
    tr = trusted(m, fam, Xo[known], pr, cf)
    R["gap_n"] = int(known.sum())
    R["gap_acc"] = float(ok.mean())
    R["gap_local"] = float(tr.mean())
    R["gap_local_wrong"] = int((tr & ~ok).sum())
    # 2) Own photos, 5-fold CV with all public data (the deployed setting)
    Xpp, ypp, spp = (np.vstack([Xp, Xa]), np.concatenate([yp, ya]), np.concatenate([sp, sa])) if use_aug else (Xp, yp, sp)
    pred, conf, familiar = T.cv_own(Xo, yo, Xpp, ypp, spp)
    ok = pred == yo
    R["own_acc"] = float(ok.mean())
    R["own_local"] = float(((conf >= T.LOCAL_MIN_CONFIDENCE) & familiar).mean())
    R["own_local_wrong"] = int(((conf >= T.LOCAL_MIN_CONFIDENCE) & familiar & ~ok).sum())
    # 3) Public 80/20 held-out (same split for all variants; aug copies of TEST photos are excluded)
    rng = np.random.default_rng(T.SEED)
    perm = rng.permutation(len(yp))
    te, trn = perm[: len(yp) // 5], perm[len(yp) // 5:]
    Xtr, ytr, str_ = np.vstack([Xp[trn], Xo]), np.concatenate([yp[trn], yo]), np.concatenate([sp[trn], own_src])
    if use_aug:
        keep = np.isin(akey, trn)
        Xtr, ytr, str_ = np.vstack([Xtr, Xa[keep]]), np.concatenate([ytr, ya[keep]]), np.concatenate([str_, sa[keep]])
    m = T.train_softmax(Xtr, ytr)
    pr, cf = T.predict_softmax(m, Xp[te])
    fam = T.familiarity(m[0], Xtr, ytr, str_)
    ok = pr == yp[te]
    tr = trusted(m, fam, Xp[te], pr, cf)
    R["pub_acc"] = float(ok.mean())
    R["pub_local"] = float(tr.mean())
    R["pub_local_acc"] = float(ok[tr].mean())
    # 4) Unknown foods: every food hidden in turn (80 photos per food, as in the main report)
    Xall, yall = np.vstack([Xp, Xo]), np.concatenate([yp, yo])
    sall = np.concatenate([sp, own_src])
    if use_aug:
        Xall, yall, sall = np.vstack([Xall, Xa]), np.concatenate([yall, ya]), np.concatenate([sall, sa])
    rng = np.random.default_rng(0)
    real = ~np.char.startswith(sall.astype(str), "esp_")
    keep = np.concatenate([rng.permutation(np.where(yall == c)[0])[:80] for c in sorted(set(yall))])
    Xk, yk, sk, rk = Xall[keep], yall[keep], sall[keep], real[keep]
    acc = tot = 0
    for c in sorted(set(yk)):
        trm = yk != c
        tst = (~trm) & rk  # test only on real photos of the hidden food
        m = T.train_softmax(Xk[trm], yk[trm])
        pr, cf = T.predict_softmax(m, Xk[tst])
        acc += int(trusted(m, T.familiarity(m[0], Xk[trm], yk[trm], sk[trm]), Xk[tst], pr, cf).sum())
        tot += int(tst.sum())
    R["unknown_accepted"] = acc / max(1, tot)
    print(f"[{tag}] " + ", ".join(f"{k}={v:.3f}" if isinstance(v, float) else f"{k}={v}" for k, v in R.items()), flush=True)
    return R


def write_report(rs):
    p = lambda v: f"{100 * v:.1f} %"  # noqa: E731
    L = ["# Colour normalization experiment", "",
         "ESP32 photos are about 2× darker, 2.7× lower in contrast and yellow-green compared with public photos "
         "(mean blue/red 0.73 vs 0.84). Three variants were tested with identical splits:", "",
         "- **A — current:** original photos.",
         "- **B — normalized:** gray-world white balance + 1–99 % contrast stretch on every photo (training and camera).",
         f"- **C — normalized + ESP augmentation:** B plus dark / low-contrast / yellow-green / noisy copies of "
         f"{int(AUG_FRACTION * 100)} % of the public photos (training side only).", "",
         "| Test | " + " | ".join(r["variant"] for r in rs) + " |", "|---|" + "---|" * len(rs)]
    rows = [
        ("**Camera gap:** trained on public photos only → own camera photos, accuracy", "gap_acc", p),
        ("Camera gap: answered locally (no Gemini)", "gap_local", p),
        ("Camera gap: wrong among local answers", "gap_local_wrong", str),
        ("Own photos (5-fold CV, with all public data), accuracy", "own_acc", p),
        ("Own photos: answered locally", "own_local", p),
        ("Own photos: wrong among local answers", "own_local_wrong", str),
        ("Public held-out (9,727 photos), accuracy", "pub_acc", p),
        ("Public held-out: answered locally", "pub_local", p),
        ("Public held-out: accuracy of local answers", "pub_local_acc", p),
        ("Unknown foods wrongly accepted (every food hidden in turn)", "unknown_accepted", p),
    ]
    for lab, k, f in rows:
        L.append(f"| {lab} | " + " | ".join(f(r[k]) for r in rs) + " |")
    L += ["", f"Camera-gap test uses the {rs[0]['gap_n']} own photos whose food exists in the public data.",
          "_Generated by `experiment_color_normalization.py`._"]
    os.makedirs(os.path.dirname(REPORT), exist_ok=True)
    with open(REPORT, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    print("report ->", REPORT)


def main():
    t0 = time.time()
    Xo, yo, _, Xp, yp, sp = T.load_all()
    rA = evaluate("A current", Xo, yo, Xp, yp, sp)
    Xo2, yo2, Xp2, yp2, sp2, Xa, ya, sa, akey = load_variant_data()
    rB = evaluate("B normalized", Xo2, yo2, Xp2, yp2, sp2)
    rC = evaluate("C normalized + ESP aug", Xo2, yo2, Xp2, yp2, sp2, Xa, ya, sa, akey)
    write_report([rA, rB, rC])
    print(f"total {(time.time() - t0) / 60:.0f} min")


if __name__ == "__main__":
    main()
