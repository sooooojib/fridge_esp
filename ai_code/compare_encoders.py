"""Compare image feature extractors (encoders) for the food recognizer on the same data.

Encoders:
  * mobileclip_s0  - current model (Apple MobileCLIP-S0, already used for freshness)
  * mobileclip_s2  - larger MobileCLIP (Apple)
  * dinov2_small   - Meta DINOv2 ViT-S/14, image-only self-supervised model

Protocol (identical for every encoder):
  * Subset: up to FISH_PER_CLASS images per fish species, up to OTHER_PER_CLASS per other
    food, plus all own fridge-camera photos.
  * Public subset: stratified 80/20 split (same split for all encoders).
  * Own photos: 5-fold CV, public training split always included in training.
  * Same class-balanced softmax classifier; its logit scale is chosen per encoder on a
    validation split carved from the training data (fair tuning, test data untouched).

Usage:  python3 compare_encoders.py            (downloads models on first run, ~230 MB)
Output: reports/encoder_comparison.md, reports/encoder_comparison.json
"""
import collections
import json
import os
import sys
import time

import numpy as np
from PIL import Image

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)
import image_encoders as IE  # noqa: E402
import train_food_classifier as T  # noqa: E402

FISH_PER_CLASS = 120
OTHER_PER_CLASS = 35
SCALES = [15.0, 30.0, 60.0]
CARPS = {"Rui (Rohu)", "Mrigel (Mrigal Carp)", "Grass Carp", "Kalibaus (Orange-fin Labeo)", "Katla (Catla)",
         "Kalo Rui (Black Rohu)", "Carpio (Common Carp)", "Silver Carp", "Mirror Carp"}

ENCODERS = IE.ENCODERS
Encoder = IE.Encoder


def cached_embeddings(enc: Encoder, cache_name: str, paths: list[str], root: str) -> dict:
    """Embeddings for root/paths, cached in public_datasets/embeddings_<encoder>/<cache_name>.npz."""
    d = os.path.join(T.PUBLIC_DIR, f"embeddings_{enc.name}")
    os.makedirs(d, exist_ok=True)
    cache_path = os.path.join(d, f"{cache_name}.npz")
    cache = {}
    if os.path.exists(cache_path):
        z = np.load(cache_path)
        cache = dict(zip(z["paths"], z["X"]))
    missing = [p for p in paths if p not in cache]
    for i, p in enumerate(missing):
        try:
            cache[p] = enc.embed_path(os.path.join(root, p))
        except Exception as exc:  # noqa: BLE001
            print(f"  skip {p}: {exc}")
        if (i + 1) % 500 == 0:
            print(f"  [{enc.name}] {cache_name}: {i + 1}/{len(missing)}", flush=True)
            np.savez(cache_path, paths=np.array(list(cache)), X=np.array(list(cache.values())))
    if missing:
        np.savez(cache_path, paths=np.array(list(cache)), X=np.array(list(cache.values())))
    return cache


# ---------------------------------------------------------------------------
def build_subset(rng):
    """List of (dataset, rel_path, label) for the comparison subset."""
    items = []
    for ds in T.DATASETS:
        z = np.load(os.path.join(T.EMB_DIR, f"{ds['name']}.npz"))
        paths = list(z["paths"])
        labels = [T.normalize_label(p.split("/")[-1 - ds["label_level"]]) for p in paths]
        by = collections.defaultdict(list)
        for p, y in zip(paths, labels):
            by[y].append(p)
        cap = FISH_PER_CLASS if ds["name"] == "freshwaterfishbd28" else OTHER_PER_CLASS
        for y, ps in by.items():
            for i in rng.permutation(len(ps))[:cap]:
                items.append((ds["name"], ps[i], y))
    return items


def train_eval(Xtr, ytr, Xte, scale):
    T.LOGIT_SCALE = scale
    m = T.train_softmax(Xtr, ytr)
    return T.predict_softmax(m, Xte)


def pick_scale(Xtr, ytr, rng):
    idx = rng.permutation(len(ytr))
    nv = len(ytr) // 5
    va, tr = idx[:nv], idx[nv:]
    best = max(SCALES, key=lambda s: (train_eval(Xtr[tr], ytr[tr], Xtr[va], s)[0] == ytr[va]).mean())
    return best


def main():
    t_start = time.time()
    rng = np.random.default_rng(0)
    items = build_subset(rng)
    own_rows = T.load_own_photos()[2]
    y_pub = np.array([y for _, _, y in items])
    ds_pub = np.array([d for d, _, _ in items])
    y_own = np.array([T.normalize_label(r["item_name"]) for r in own_rows])
    print(f"[subset] {len(items)} public images ({len(set(y_pub))} foods) + {len(y_own)} own photos")

    # Same stratified 80/20 split and own-photo folds for every encoder
    test_mask = np.zeros(len(items), bool)
    for y in set(y_pub):
        i = np.where(y_pub == y)[0]
        rng.shuffle(i)
        test_mask[i[: max(1, len(i) // 5)]] = True
    own_folds = T.stratified_folds(y_own, 5, np.random.default_rng(1))
    roots = {d["name"]: os.path.join(T.PUBLIC_DIR, d["root"]) for d in T.DATASETS}

    results = {}
    for name in ENCODERS:
        t0 = time.time()
        print(f"\n[{name}] loading...", flush=True)
        enc = Encoder(name)
        # Public subset embeddings
        Xp = np.zeros((len(items), 0), np.float32)
        vecs = []
        for ds in T.DATASETS:
            sel = [p for d, p, _ in items if d == ds["name"]]
            cache = cached_embeddings(enc, ds["name"], sel, roots[ds["name"]])
            vecs.append({p: cache.get(p) for p in sel})
        lookup = {(ds["name"], p): v for ds, vv in zip(T.DATASETS, vecs) for p, v in vv.items()}
        keep = np.array([lookup[(d, p)] is not None for d, p, _ in items])
        dim = next(v for v in lookup.values() if v is not None).shape[0]
        Xp = np.array([lookup[(d, p)] if lookup[(d, p)] is not None else np.zeros(dim, np.float32)
                       for d, p, _ in items], np.float32)
        # Own photos
        oc = cached_embeddings(enc, "own_photos", [r["filename"] for r in own_rows], os.path.join(T.OWN_DIR, "images"))
        Xo = np.array([oc[r["filename"]] for r in own_rows], np.float32)
        embed_s = time.time() - t0

        # Speed: model inference only, single image, after warm-up
        sample = [os.path.join(roots[d], p) for d, p, _ in items[:: max(1, len(items) // 30)]][:30]
        arrs = []
        for p in sample:
            with Image.open(p) as im:
                arrs.append(enc.preprocess(im))
        enc.embed_array(arrs[0])
        t = time.perf_counter()
        for a in arrs:
            enc.embed_array(a)
        ms = (time.perf_counter() - t) * 1000 / len(arrs)

        tr = ~test_mask & keep
        te = test_mask & keep
        scale = pick_scale(Xp[tr], y_pub[tr], np.random.default_rng(2))
        Xtr = np.vstack([Xp[tr], Xo])
        ytr = np.concatenate([y_pub[tr], y_own])
        pred, conf = train_eval(Xtr, ytr, Xp[te], scale)
        yt, dt = y_pub[te], ds_pub[te]
        ok = pred == yt
        hi = conf >= T.LOCAL_MIN_CONFIDENCE
        fish = dt == "freshwaterfishbd28"
        carp = np.isin(yt, list(CARPS))

        own_pred = np.empty(len(y_own), object)
        own_conf = np.zeros(len(y_own))
        for f in range(5):
            m = own_folds != f
            own_pred[~m], own_conf[~m] = train_eval(np.vstack([Xp[tr], Xo[m]]), np.concatenate([y_pub[tr], y_own[m]]),
                                                    Xo[~m], scale)
        own_ok = own_pred == y_own
        results[name] = {
            "dim": int(dim), "logit_scale": scale, "ms_per_image": round(ms, 1), "embed_seconds": round(embed_s),
            "n_test": int(te.sum()),
            "overall": float(ok.mean()), "fish": float(ok[fish].mean()), "carps": float(ok[carp].mean()),
            "non_fish": float(ok[~fish].mean()),
            "confident_share": float(hi.mean()), "confident_acc": float(ok[hi].mean()),
            "own_photos": float(own_ok.mean()), "own_confident_share": float((own_conf >= T.LOCAL_MIN_CONFIDENCE).mean()),
            "own_errors": collections.Counter(f"{a} → {b}" for a, b in zip(y_own, own_pred) if a != b).most_common(),
            "license": ENCODERS[name]["license"],
        }
        r = results[name]
        print(f"[{name}] overall {r['overall']:.3f} | fish {r['fish']:.3f} | carps {r['carps']:.3f} | "
              f"non-fish {r['non_fish']:.3f} | own {r['own_photos']:.2f} | {ms:.0f} ms/img | scale {scale:g}", flush=True)

    # Report
    pct = lambda v: f"{100 * v:.1f}%"  # noqa: E731
    n_test = next(iter(results.values()))["n_test"]
    L = ["# Feature Extractor Comparison", "",
         f"Same subset for every encoder: {len(items):,} public images ({len(set(y_pub))} foods; up to "
         f"{FISH_PER_CLASS} per fish species, {OTHER_PER_CLASS} per other food) + {len(y_own)} own photos. "
         f"Public test set: {n_test:,} images (stratified 20%). Own photos: 5-fold CV. Same classifier; logit "
         f"scale tuned per encoder on a validation split of the training data.", "",
         "| Encoder | Overall | Fish (28) | Carps only | Non-fish | Own photos | Confident answers (≥0.80) | "
         "Correct when confident | Speed (ms/image, CPU) | Feature size | License |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    for n, r in results.items():
        L.append(f"| {n} | **{pct(r['overall'])}** | {pct(r['fish'])} | {pct(r['carps'])} | {pct(r['non_fish'])} | "
                 f"{pct(r['own_photos'])} | {pct(r['confident_share'])} | {pct(r['confident_acc'])} | "
                 f"{r['ms_per_image']} | {r['dim']} | {r['license']} |")
    L.append("")
    for n, r in results.items():
        if r["own_errors"]:
            L.append(f"- {n} own-photo errors: " + ", ".join(f"{e} ({c})" for e, c in r["own_errors"]))
    L.append(f"\n_Total run time {time.time() - t_start:.0f} s. Note: subset accuracies are not directly comparable "
             "to the full-data report (fewer training images per class)._")
    os.makedirs(T.REPORT_DIR, exist_ok=True)
    with open(os.path.join(T.REPORT_DIR, "encoder_comparison.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    with open(os.path.join(T.REPORT_DIR, "encoder_comparison.json"), "w", encoding="utf-8") as f:
        json.dump({"subset_size": len(items), "results": results}, f, indent=2, default=str)
    print("\n" + "\n".join(L))


if __name__ == "__main__":
    main()
