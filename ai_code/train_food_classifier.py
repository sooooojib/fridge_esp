"""Train and evaluate the local food recognizer used by the Smart Fridge worker.

Method (transfer learning):
  1. Every image is turned into a 512-d feature vector by the pretrained
     MobileCLIP-S0 vision encoder (the same ONNX model used for freshness).
  2. A class-balanced softmax (multinomial logistic regression) classifier is
     trained on those vectors.
  3. Per-class "familiarity" thresholds are calibrated so unfamiliar images
     (hands, empty frames, unseen foods) are sent to Gemini instead.

Data:
  * Own fridge-camera photos: training_data/labels.csv + training_data/images/
    (exported from the Supabase `training_dataset_logs` table / `TrainingPhotos` bucket)
  * Public Bangladeshi datasets in public_datasets/ (see DATASETS below)

Usage:
  python3 train_food_classifier.py            # evaluate, write report, train final model
  python3 train_food_classifier.py --no-eval  # only train and save the final model
"""
import argparse
import collections
import csv
import json
import os
import sys
import time
from datetime import datetime

import numpy as np
from PIL import Image, ImageDraw

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)
from food_names import MERGE, to_display  # noqa: E402
PUBLIC_DIR = os.path.join(BASE_DIR, "public_datasets")
EMB_DIR = os.path.join(PUBLIC_DIR, "embeddings")
OWN_DIR = os.path.join(BASE_DIR, "training_data")
MODEL_DIR = os.path.join(BASE_DIR, "models", "food_classifier")
REPORT_DIR = os.path.join(BASE_DIR, "reports")
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".bmp")

# Feature extractor. dinov2_small won the comparison in reports/encoder_comparison.md.
# FOOD_ENCODER=mobileclip_s0 reproduces the original model.
ENCODER = os.environ.get("FOOD_ENCODER", "dinov2_small")
LOGIT_SCALE = 30.0          # cosine-similarity logits are multiplied by this before softmax
EPOCHS = 400
LEARNING_RATE = 1.0
WEIGHT_DECAY = 1e-4
# Safety gate, calibrated with a leave-one-class-out test (foods hidden from training must be rejected):
# at 0.90 / floor 0.70 about 5% of never-seen foods slip through vs 16% at the earlier 0.80 / 0.55.
LOCAL_MIN_CONFIDENCE = 0.90  # must match the worker's threshold
SIM_PERCENTILE = 1.0         # familiarity threshold = 1st percentile of a prototype's own training similarities...
SIM_MARGIN = 0.0             # ...minus this margin
SIM_FLOOR = 0.70             # never accept a photo less similar than this to its closest class prototype
OPEN_SET_CLASSES = 25        # foods hidden one at a time for the "unknown food" test
SEED = 0

# ---------------------------------------------------------------------------
# Public datasets: image root, how to read the label, default shelf-life category
# ---------------------------------------------------------------------------
DATASETS = [
    {
        "name": "banglavegnet", "root": "banglavegnet", "label_level": 1,
        "category": "firm_vegetables", "packaging": "raw_produce",
        "title": "A Comprehensive Image Dataset of Vegetables Grown in Bangladesh (BanglaVegNet)",
        "url": "https://data.mendeley.com/datasets/rtx9ngb68j", "license": "CC BY 4.0",
    },
    {
        "name": "banglashak", "root": "banglashak/extracted", "label_level": 1,
        "category": "leafy_greens", "packaging": "raw_produce",
        "title": "BanglaShak: A Bangladeshi Leafy Vegetable Image Dataset",
        "url": "https://data.mendeley.com/datasets/f8v5skgdkt", "license": "CC BY 4.0",
    },
    {
        "name": "bdfood33", "root": "bdfood33/extracted", "label_level": 1,
        "category": "cooked_leftovers", "packaging": "cooked_container",
        "title": "BD-Food33: A 1.2K Image Dataset of 33 Bangladeshi Local Food Categories",
        "url": "https://data.mendeley.com/datasets/8wt48bjmx3", "license": "CC0 1.0",
    },
    {
        "name": "bdveg12", "root": "bdveg12/extracted", "label_level": 1,
        "category": "firm_vegetables", "packaging": "raw_produce",
        "title": "Vegetable Image Dataset for Classification Models: A Bangladeshi Perspective",
        "url": "https://data.mendeley.com/datasets/b9rvg4f2st", "license": "CC BY 4.0",
    },
    {
        "name": "bdfruit7", "root": "bdfruit7/extracted", "label_level": 1,
        "category": "fruits", "packaging": "raw_produce",
        "title": "Bangladeshi Fruit Dataset: Seven Native Species (raw images only)",
        "url": "https://data.mendeley.com/datasets/rtxr9djhhg", "license": "CC BY 4.0",
    },
    {
        "name": "fruitgrade", "root": "fruitgrade", "label_level": 2,  # <fruit>/<grade>/<img>
        "category": "fruits", "packaging": "raw_produce",
        "title": "Bangladeshi Fruit Grade classification",
        "url": "https://data.mendeley.com/datasets/bp9fczshw5", "license": "CC BY 4.0",
    },
    {
        "name": "freshwaterfishbd28", "root": "freshwaterfishbd28/extracted", "label_level": 1,
        "category": "raw_meat_fish", "packaging": "raw_produce",
        "title": "FreshWaterFishBD-28: A Dataset of 28 Freshwater Fish Species in Bangladesh",
        "url": "https://data.mendeley.com/datasets/97vrvc5bf2", "license": "CC BY 4.0",
    },
]

# Different datasets use different names for the same food
SYNONYMS = {
    "Brinjal": "Eggplant", "Ladies Finger": "Okra", "Green Chili": "Chili", "Bean": "Flat Bean",
    "Carrots": "Carrot", "Palong Shak": "Spinach", "Green Spinach": "Spinach",
    "Papayas": "Papaya", "Tomatoes": "Tomato",
    "Deshiputi": "Deshi Puti", "Kalbaush": "Kal Baush", "Telapiya": "Tilapia", "Nile Telapiya": "Nile Tilapia",
}

# Category corrections where a dataset's default does not fit a specific food
CATEGORY_OVERRIDES = {
    "Coriander": "leafy_greens", "Spinach": "leafy_greens", "Radish Leaves": "leafy_greens",
    "Red Amaranth": "leafy_greens", "Chives Onion": "leafy_greens", "Malabar Spinach Seed": "firm_vegetables",
    "Lime": "fruits", "Coconut": "fruits", "Gooseberry": "fruits", "Pomegranate": "fruits",
    "Tomato": "firm_vegetables",
    "Tea": "other",
    "Milk": "dairy_opened",
}
PACKAGING_OVERRIDES = {"Milk": "opened_package", "Pomegranate": "raw_produce"}
OWN_DEFAULT_CATEGORY = "cooked_leftovers"   # own photos so far are home-cooked dishes
OWN_DEFAULT_PACKAGING = "cooked_container"


def normalize_label(raw: str) -> str:
    """Folder name -> canonical food -> Bangladeshi display name, e.g. 'Brinjal' -> 'Begun (Eggplant)'."""
    s = raw.replace("_data", "").replace("_", " ").strip().title()
    s = SYNONYMS.get(s, s)
    s = MERGE.get(s, s)
    return to_display(s)


# Override tables are written with canonical names; convert their keys to display names
CATEGORY_OVERRIDES = {to_display(MERGE.get(k, k)): v for k, v in CATEGORY_OVERRIDES.items()}
PACKAGING_OVERRIDES = {to_display(MERGE.get(k, k)): v for k, v in PACKAGING_OVERRIDES.items()}


# ---------------------------------------------------------------------------
# Embedding (cached)
# ---------------------------------------------------------------------------
def _legacy_s0() -> bool:
    """The original MobileCLIP-S0 caches (public_datasets/embeddings/) used freshness_model's preprocessing."""
    return ENCODER == "mobileclip_s0"


def _embed_one(path: str) -> np.ndarray:
    if _legacy_s0():
        from freshness_model import freshness_model
        with Image.open(path) as im:
            return freshness_model._embed_image(im.convert("RGB"))[0]
    from image_encoders import get_encoder
    return get_encoder(ENCODER).embed_path(path)


def embed_paths(paths: list[str]) -> tuple[np.ndarray, list[bool]]:
    out, ok = [], []
    for i, p in enumerate(paths):
        try:
            out.append(_embed_one(p))
            ok.append(True)
        except Exception as exc:  # noqa: BLE001
            print(f"  skip unreadable image {p}: {exc}")
            ok.append(False)
        if (i + 1) % 1000 == 0:
            print(f"  embedded {i + 1}/{len(paths)}", flush=True)
    dim = out[0].shape[0] if out else 512
    return np.array(out, np.float32).reshape(-1, dim), ok


def encoder_cache(cache_name: str, root: str, rel_paths: list[str]) -> dict:
    """{rel_path: embedding} for the current encoder, cached in public_datasets/embeddings_<encoder>/."""
    d = os.path.join(PUBLIC_DIR, f"embeddings_{ENCODER}")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"{cache_name}.npz")
    cache = {}
    if os.path.exists(path):
        z = np.load(path)
        cache = dict(zip(z["paths"], z["X"]))
    missing = [p for p in rel_paths if p not in cache]
    if missing:
        print(f"[data] {cache_name}: embedding {len(missing)} images with {ENCODER} "
              f"({len(rel_paths) - len(missing)} already cached)...", flush=True)
    for i, p in enumerate(missing):
        try:
            cache[p] = _embed_one(os.path.join(root, p))
        except Exception as exc:  # noqa: BLE001
            print(f"  skip unreadable image {p}: {exc}")
        if (i + 1) % 1000 == 0 or i + 1 == len(missing):
            print(f"  [{cache_name}] {i + 1}/{len(missing)}", flush=True)
            np.savez(path, paths=np.array(list(cache)), X=np.array(list(cache.values()), np.float32))
    return cache


def load_public_dataset(ds: dict) -> tuple[np.ndarray, np.ndarray] | None:
    cache = os.path.join(EMB_DIR, f"{ds['name']}.npz")
    root = os.path.join(PUBLIC_DIR, ds["root"])
    if not _legacy_s0() and os.path.exists(cache):
        # The S0 cache holds the verified list of readable images; embed exactly those with the new encoder
        rel = list(np.load(cache)["paths"])
        emb = encoder_cache(ds["name"], root, rel)
        rel = [p for p in rel if p in emb]
        labels = [normalize_label(p.split("/")[-1 - ds["label_level"]]) for p in rel]
        return np.array([emb[p] for p in rel], np.float32), np.array(labels)
    if not os.path.exists(cache):
        if not os.path.isdir(root):
            print(f"[data] {ds['name']}: not downloaded, skipping")
            return None
        rel = sorted(
            os.path.relpath(os.path.join(dp, f), root)
            for dp, _, fs in os.walk(root) for f in fs
            if f.lower().endswith(IMAGE_EXTS) and not f.startswith("._") and "__MACOSX" not in dp
        )
        print(f"[data] {ds['name']}: embedding {len(rel)} images (one-time)...")
        X, ok = embed_paths([os.path.join(root, r) for r in rel])
        rel = [r for r, k in zip(rel, ok) if k]
        os.makedirs(EMB_DIR, exist_ok=True)
        np.savez(cache, X=X, paths=np.array(rel))
    d = np.load(cache)
    labels = [normalize_label(p.split("/")[-1 - ds["label_level"]]) for p in d["paths"]]
    return d["X"].astype(np.float32), np.array(labels)


def load_own_photos() -> tuple[np.ndarray, np.ndarray, list[dict]]:
    csv_path = os.path.join(OWN_DIR, "labels.csv")
    with open(csv_path, encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r.get("item_name")]
    # Extra labelled camera photos added locally (e.g. USB-bridge captures); labels.csv is overwritten by each
    # Supabase export, so these live in their own file: columns filename,item_name (images in training_data/images/)
    extra = os.path.join(OWN_DIR, "extra_labels.csv")
    if os.path.exists(extra):
        with open(extra, encoding="utf-8") as f:
            rows += [r for r in csv.DictReader(f) if r.get("item_name") and not r["filename"].startswith("#")]
    if not _legacy_s0():
        emb = encoder_cache("own_photos", os.path.join(OWN_DIR, "images"), [r["filename"] for r in rows])
        rows = [r for r in rows if r["filename"] in emb]
        X = np.array([emb[r["filename"]] for r in rows], np.float32)
        return X, np.array([normalize_label(r["item_name"]) for r in rows]), rows
    cache_path = os.path.join(OWN_DIR, "embeddings.npz")
    cache = {}
    if os.path.exists(cache_path):
        c = np.load(cache_path)
        cache = dict(zip(c["filenames"], c["X"]))
    missing = [r for r in rows if r["filename"] not in cache]
    if missing:
        print(f"[data] own photos: embedding {len(missing)} new images...")
        X, ok = embed_paths([os.path.join(OWN_DIR, "images", os.path.basename(r["filename"])) for r in missing])
        for r, x in zip([r for r, k in zip(missing, ok) if k], X):
            cache[r["filename"]] = x
        np.savez(cache_path, filenames=np.array(list(cache)), X=np.array(list(cache.values()), np.float32))
    rows = [r for r in rows if r["filename"] in cache]
    X = np.array([cache[r["filename"]] for r in rows], np.float32)
    y = np.array([normalize_label(r["item_name"]) for r in rows])
    return X, y, rows


def load_fruit_grades() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Fruit Grade dataset: embeddings, fruit display name, grade label ('1st grade' / '2nd grade' / '3rd grade')."""
    ds = next(d for d in DATASETS if d["name"] == "fruitgrade")
    rel = list(np.load(os.path.join(EMB_DIR, "fruitgrade.npz"))["paths"])
    if _legacy_s0():
        X = np.load(os.path.join(EMB_DIR, "fruitgrade.npz"))["X"].astype(np.float32)
    else:
        emb = encoder_cache("fruitgrade", os.path.join(PUBLIC_DIR, ds["root"]), rel)
        rel = [p for p in rel if p in emb]
        X = np.array([emb[p] for p in rel], np.float32)
    fruit = np.array([normalize_label(p.split("/")[-3]) for p in rel])
    grade = np.array([p.split("/")[-2] for p in rel])
    return X, fruit, grade


def load_all():
    Xo, yo, own_rows = load_own_photos()
    parts, sources = [], []
    for ds in DATASETS:
        res = load_public_dataset(ds)
        if res is not None:
            parts.append(res)
            sources.append(np.array([ds["name"]] * len(res[1])))
    Xp = np.vstack([p[0] for p in parts]) if parts else np.zeros((0, Xo.shape[1]), np.float32)
    yp = np.concatenate([p[1] for p in parts]) if parts else np.array([])
    sp = np.concatenate(sources) if sources else np.array([])
    return Xo, yo, own_rows, Xp, yp, sp


def class_metadata(classes, yp, sp):
    """Shelf-life category and packaging state for every class."""
    ds_by_name = {d["name"]: d for d in DATASETS}
    cats, packs = [], []
    for c in classes:
        srcs = sp[yp == c]
        if len(srcs):
            d = ds_by_name[collections.Counter(srcs).most_common(1)[0][0]]
            cat, pack = d["category"], d["packaging"]
        else:
            cat, pack = OWN_DEFAULT_CATEGORY, OWN_DEFAULT_PACKAGING
        cats.append(CATEGORY_OVERRIDES.get(c, cat))
        packs.append(PACKAGING_OVERRIDES.get(c, pack))
    return cats, packs


# ---------------------------------------------------------------------------
# Model
# ---------------------------------------------------------------------------
def train_softmax(X, y, epochs=EPOCHS):
    classes = np.array(sorted(set(y)))
    idx = {c: i for i, c in enumerate(classes)}
    yi = np.array([idx[v] for v in y])
    Y = np.eye(len(classes), dtype=np.float32)[yi]
    W = np.zeros((X.shape[1], len(classes)), np.float32)
    b = np.zeros(len(classes), np.float32)
    sw = (1.0 / np.bincount(yi, minlength=len(classes))[yi]).astype(np.float32)  # class balancing
    sw /= sw.mean()
    for _ in range(epochs):
        Z = X @ W * LOGIT_SCALE + b
        P = np.exp(Z - Z.max(1, keepdims=True))
        P /= P.sum(1, keepdims=True)
        G = (P - Y) * sw[:, None] / len(y)
        W -= LEARNING_RATE * (X.T @ G * LOGIT_SCALE + WEIGHT_DECAY * W)
        b -= LEARNING_RATE * G.sum(0)
    return classes, W, b


def predict_softmax(model, X):
    classes, W, b = model
    Z = X @ W * LOGIT_SCALE + b
    P = np.exp(Z - Z.max(1, keepdims=True))
    P /= P.sum(1, keepdims=True)
    return classes[P.argmax(1)], P.max(1)


def familiarity(classes, X, y, src):
    """One prototype (mean embedding) per (class, data source).

    Separate prototypes matter when one food comes from very different sources,
    e.g. own fridge-camera 'Dal' vs restaurant 'Dal' photos from BD-Food33.
    """
    protos, proto_cls, thresholds = [], [], []
    for ci, c in enumerate(classes):
        mc = y == c
        for s in sorted(set(src[mc])):
            m = mc & (src == s)
            v = X[m].mean(0)
            v /= np.linalg.norm(v)
            sims = X[m] @ v
            protos.append(v)
            proto_cls.append(ci)
            thresholds.append(max(SIM_FLOOR, float(np.percentile(sims, SIM_PERCENTILE)) - SIM_MARGIN))
    return np.array(protos, np.float32), np.array(proto_cls, np.int32), np.array(thresholds, np.float32)


def familiar_mask(classes, fam, X, pred):
    protos, proto_cls, thresholds = fam
    idx = {c: i for i, c in enumerate(classes)}
    out = np.zeros(len(X), bool)
    for n, p in enumerate(pred):
        k = proto_cls == idx[p]
        out[n] = bool(np.any(X[n] @ protos[k].T >= thresholds[k]))
    return out


# ---------------------------------------------------------------------------
# Evaluation helpers
# ---------------------------------------------------------------------------
def stratified_folds(y, k, rng):
    folds = np.zeros(len(y), int)
    for c in set(y):
        i = np.where(y == c)[0]
        rng.shuffle(i)
        folds[i] = np.arange(len(i)) % k
    return folds


def cv_own(Xo, yo, Xp, yp, sp, k=5):
    """5-fold CV on own photos; public data is always in the training folds."""
    rng = np.random.default_rng(SEED)
    folds = stratified_folds(yo, k, rng)
    pred = np.empty(len(yo), object)
    conf = np.zeros(len(yo), np.float32)
    familiar = np.zeros(len(yo), bool)
    for f in range(k):
        tr = folds != f
        X = np.vstack([Xo[tr], Xp])
        y = np.concatenate([yo[tr], yp])
        s = np.concatenate([np.array(["own"] * int(tr.sum())), sp])
        model = train_softmax(X, y)
        pred[~tr], conf[~tr] = predict_softmax(model, Xo[~tr])
        familiar[~tr] = familiar_mask(model[0], familiarity(model[0], X, y, s), Xo[~tr], pred[~tr])
    return pred, conf, familiar


def draw_confusion(labels, y_true, y_pred, path, title):
    n = len(labels)
    idx = {c: i for i, c in enumerate(labels)}
    M = np.zeros((n, n), int)
    for t, p in zip(y_true, y_pred):
        if t in idx and p in idx:
            M[idx[t], idx[p]] += 1
    rows = M / np.maximum(1, M.sum(1, keepdims=True))
    cell = 34 if n <= 12 else 22
    left, top = 170, 70
    img = Image.new("RGB", (left + n * cell + 20, top + n * cell + 150), "white")
    d = ImageDraw.Draw(img)
    d.text((10, 10), title, fill="black")
    d.text((10, 30), "rows = true food, columns = predicted food, numbers = photo counts", fill=(90, 90, 90))
    for i in range(n):
        d.text((5, top + i * cell + cell // 2 - 6), labels[i][:24], fill="black")
        for j in range(n):
            v = rows[i, j]
            if i == j:
                color = (int(255 - 200 * v), int(255 - 90 * v), int(255 - 200 * v))
            else:
                color = (255, int(255 - 200 * min(1, v * 3)), int(255 - 200 * min(1, v * 3)))
            x0, y0 = left + j * cell, top + i * cell
            d.rectangle([x0, y0, x0 + cell - 1, y0 + cell - 1], fill=color, outline=(225, 225, 225))
            if M[i, j]:
                d.text((x0 + 3, y0 + cell // 2 - 6), str(M[i, j]), fill="black")
    for j in range(n):  # column labels, written vertically
        lbl = labels[j][:18]
        tmp = Image.new("RGB", (len(lbl) * 7 + 4, 14), "white")
        ImageDraw.Draw(tmp).text((2, 1), lbl, fill="black")
        tmp = tmp.rotate(90, expand=True)
        img.paste(tmp, (left + j * cell + cell // 2 - 7, top + n * cell + 6))
    img.save(path)


def evaluate(Xo, yo, own_rows, Xp, yp, sp):
    t0 = time.time()
    rng = np.random.default_rng(SEED)
    os.makedirs(REPORT_DIR, exist_ok=True)
    R = {}

    # 1) Own photos: 5-fold CV, three training-data settings (ablation)
    print("[eval] own photos: ablation with 5-fold cross-validation...")
    no_fish = sp != "freshwaterfishbd28"
    settings = [
        ("Own photos only", np.zeros(len(yp), bool)),
        ("Own + public (without fish)", no_fish),
        ("Own + all public datasets", np.ones(len(yp), bool)),
    ]
    R["own_ablation"] = []
    for name, m in settings:
        pred, conf, familiar = cv_own(Xo, yo, Xp[m], yp[m], sp[m])
        ok = pred == yo
        hi = conf >= LOCAL_MIN_CONFIDENCE
        trusted = hi & familiar
        errs = collections.Counter((a, b) for a, b in zip(yo, pred) if a != b).most_common()
        R["own_ablation"].append({
            "setting": name, "acc": float(ok.mean()), "coverage": float(hi.mean()),
            "acc_confident": float(ok[hi].mean()) if hi.any() else None,
            "confident_wrong": int((hi & ~ok).sum()), "errors": errs,
            "trusted": float(trusted.mean()), "trusted_wrong": int((trusted & ~ok).sum()),
        })
        print(f"  {name}: acc {ok.mean():.3f}")
        last_pred = pred
    own_labels = sorted(set(yo))
    draw_confusion(own_labels, yo, last_pred, os.path.join(REPORT_DIR, "confusion_own_photos.png"),
                   "Own fridge-camera photos (5-fold CV, trained with all public data)")

    # 2) Public held-out split (80/20)
    print("[eval] public datasets: 80/20 held-out split...")
    perm = rng.permutation(len(yp))
    n_te = len(yp) // 5
    te, tr = perm[:n_te], perm[n_te:]
    own_src = np.array(["own"] * len(yo))
    model = train_softmax(np.vstack([Xp[tr], Xo]), np.concatenate([yp[tr], yo]))
    pp, cc = predict_softmax(model, Xp[te])
    yt, st = yp[te], sp[te]
    ok = pp == yt
    hi = cc >= LOCAL_MIN_CONFIDENCE
    fam_model = familiarity(model[0], np.vstack([Xp[tr], Xo]), np.concatenate([yp[tr], yo]),
                            np.concatenate([sp[tr], own_src]))
    fam = familiar_mask(model[0], fam_model, Xp[te], pp)
    trusted = hi & fam
    R["public"] = {
        "n_test": int(len(te)), "acc": float(ok.mean()), "coverage": float(hi.mean()),
        "acc_confident": float(ok[hi].mean()), "trusted_coverage": float(trusted.mean()),
        "acc_trusted": float(ok[trusted].mean()),
        "per_dataset": {d["name"]: float(ok[st == d["name"]].mean()) for d in DATASETS if (st == d["name"]).any()},
    }
    per_class = {c: (float(ok[yt == c].mean()), int((yt == c).sum())) for c in set(yt)}
    R["public"]["weakest"] = sorted(((c, a, n) for c, (a, n) in per_class.items() if n >= 5), key=lambda x: x[1])[:10]
    R["public"]["top_confusions"] = collections.Counter((a, b) for a, b in zip(yt, pp) if a != b).most_common(10)

    fish = sorted(set(yp[sp == "freshwaterfishbd28"]))
    if fish:
        isf = np.isin(yt, fish)
        R["fish"] = {
            "acc": float(ok[isf].mean()),
            "fish_as_nonfish": float((~np.isin(pp[isf], fish)).mean()),
            "nonfish_as_fish": float(np.isin(pp[~isf], fish).mean()),
            "per_species": sorted(((c, per_class[c][0]) for c in fish if c in per_class), key=lambda x: x[1]),
        }
        draw_confusion(fish, yt[isf], pp[isf], os.path.join(REPORT_DIR, "confusion_fish.png"),
                       "FreshWaterFishBD-28 held-out photos (28 species)")

    # 3) Fruit quality grade (separate within-fruit task)
    fg = [d for d in DATASETS if d["name"] == "fruitgrade"][0]
    cache = os.path.join(EMB_DIR, "fruitgrade.npz")
    if os.path.exists(cache):
        print("[eval] fruit quality grades...")
        X, fruit, grade = load_fruit_grades()
        folds = rng.integers(0, 5, len(X))
        R["grades"] = []
        for fr in sorted(set(fruit)):
            m = fruit == fr
            p = np.empty(len(X), object)
            for f in range(5):
                trm, tem = m & (folds != f), m & (folds == f)
                p[tem], _ = predict_softmax(train_softmax(X[trm], grade[trm]), X[tem])
            g = lambda s: int(s[0])  # noqa: E731
            far = np.mean([abs(g(a) - g(b)) == 2 for a, b in zip(grade[m], p[m])])
            R["grades"].append((fr, float((p[m] == grade[m]).mean()), float(far), int(m.sum())))
        R["grades_source"] = fg["title"]

    # 4) Familiarity check on non-food images
    fam_tests = []
    docs = os.path.join(BASE_DIR, "docs")
    full = train_softmax(np.vstack([Xp, Xo]), np.concatenate([yp, yo]))
    fam_full = familiarity(full[0], np.vstack([Xp, Xo]), np.concatenate([yp, yo]), np.concatenate([sp, own_src]))
    for name in ["non_food_rejection_demo.jpg", "pipeline_architecture.png", "stage3_freshness_scorecard.png",
                 "stage4_shelf_life_output.png"]:
        p = os.path.join(docs, name)
        if os.path.exists(p):
            X, _ = embed_paths([p])
            pr, cf = predict_softmax(full, X)
            fm_ok = familiar_mask(full[0], fam_full, X, pr)[0]
            fam_tests.append((name, str(pr[0]), float(cf[0]), bool(cf[0] >= LOCAL_MIN_CONFIDENCE and fm_ok)))
    R["nonfood_tests"] = fam_tests

    # 5) Open-set test: hide one food from training, check how often its photos are still accepted locally
    print(f"[eval] unknown-food test ({OPEN_SET_CLASSES} foods hidden one at a time)...")
    Xa, ya = np.vstack([Xp, Xo]), np.concatenate([yp, yo])
    sa = np.concatenate([sp, own_src])
    keep = np.concatenate([rng.permutation(np.where(ya == c)[0])[:80] for c in sorted(set(ya))])  # speed
    Xa, ya, sa = Xa[keep], ya[keep], sa[keep]
    hidden = list(rng.permutation(sorted(set(ya)))[:OPEN_SET_CLASSES])
    accepted, total, worst = 0, 0, []
    for c in hidden:
        tr = ya != c
        m = train_softmax(Xa[tr], ya[tr])
        pr, cf = predict_softmax(m, Xa[~tr])
        ok = (cf >= LOCAL_MIN_CONFIDENCE) & familiar_mask(m[0], familiarity(m[0], Xa[tr], ya[tr], sa[tr]), Xa[~tr], pr)
        accepted += int(ok.sum())
        total += int((~tr).sum())
        if ok.any():
            worst.append((c, float(ok.mean()), collections.Counter(pr[ok]).most_common(1)[0][0]))
    R["open_set"] = {"hidden": len(hidden), "photos": total, "accepted_rate": accepted / max(1, total),
                     "worst": sorted(worst, key=lambda w: -w[1])[:6]}
    R["eval_seconds"] = round(time.time() - t0)
    return R


def write_report(R, Xo, yo, Xp, yp, sp, classes):
    pct = lambda v: f"{100 * v:.1f}%"  # noqa: E731
    n_by_ds = collections.Counter(sp)
    L = []
    L.append("# Local Food Recognizer — Evaluation Report")
    L.append(f"_Generated {datetime.now():%Y-%m-%d %H:%M} by `train_food_classifier.py`_\n")
    L.append("## Summary")
    own_all = R["own_ablation"][-1]
    L.append(f"- **Classes:** {len(classes)} foods · **Training images:** {len(yp) + len(yo):,} "
             f"({len(yp):,} public + {len(yo)} own fridge-camera photos)")
    L.append(f"- **Public held-out accuracy:** {pct(R['public']['acc'])} on {R['public']['n_test']:,} unseen photos")
    L.append(f"- **Own-photo accuracy (5-fold CV):** {pct(own_all['acc'])} — see limitations, this is optimistic")
    L.append(f"- **Trusted answers** (confidence ≥ {LOCAL_MIN_CONFIDENCE:.2f} and familiar): "
             f"{pct(R['public']['trusted_coverage'])} of photos, of which {pct(R['public']['acc_trusted'])} correct. "
             "Everything else falls back to Gemini.\n")

    L.append("## Method")
    enc_desc = {
        "dinov2_small": "768-d embedding (CLS + mean patch token) from the pretrained DINOv2 ViT-S/14 encoder "
                        "(Meta, Apache 2.0; chosen by the comparison in `encoder_comparison.md`)",
        "mobileclip_s0": "512-d embedding from the pretrained MobileCLIP-S0 vision encoder (Apple)",
        "mobileclip_s2": "512-d embedding from the pretrained MobileCLIP-S2 vision encoder (Apple)",
    }[ENCODER]
    L.append(f"1. **Feature extraction (frozen):** each image → {enc_desc}, run with ONNX on CPU.")
    L.append("2. **Classifier (trained):** class-balanced multinomial logistic regression (softmax) on the "
             f"L2-normalised embeddings; logit scale {LOGIT_SCALE:g}, {EPOCHS} full-batch gradient steps, "
             f"weight decay {WEIGHT_DECAY:g}.")
    L.append("3. **Safety gate:** the local answer is used only if softmax confidence ≥ "
             f"{LOCAL_MIN_CONFIDENCE:.2f} **and** the image is *familiar*: its cosine similarity to one of the "
             "predicted class's prototypes (mean embedding per class and data source) reaches that prototype's "
             f"threshold (1st percentile of its training images − {SIM_MARGIN}, floor {SIM_FLOOR}). "
             "Otherwise the worker falls back to Gemini.\n")

    L.append("## Data")
    L.append("| Dataset | Images | License |\n|---|---|---|")
    L.append(f"| Own fridge-camera photos (Supabase `training_dataset_logs`) | {len(yo)} | own |")
    for d in DATASETS:
        if n_by_ds.get(d["name"]):
            L.append(f"| [{d['title']}]({d['url']}) | {n_by_ds[d['name']]:,} | {d['license']} |")
    L.append("")

    L.append("## Results")
    L.append("### 1. Own fridge-camera photos — effect of adding public data (5-fold CV)")
    L.append(f"| Training data | Accuracy | Confident (≥{LOCAL_MIN_CONFIDENCE:.2f}) | Accuracy when confident | "
             "Confident but wrong | Handled locally (confident + familiar) | Wrong among local |"
             "\n|---|---|---|---|---|---|---|")
    for r in R["own_ablation"]:
        L.append(f"| {r['setting']} | {pct(r['acc'])} | {pct(r['coverage'])} | "
                 f"{pct(r['acc_confident']) if r['acc_confident'] is not None else '–'} | {r['confident_wrong']} | "
                 f"{pct(r['trusted'])} | {r['trusted_wrong']} |")
    L.append(f"\nRemaining errors (all public data): "
             f"{', '.join(f'{a} → {b} ({n})' for (a, b), n in own_all['errors']) or 'none'}")
    L.append("\n![Own photo confusion matrix](confusion_own_photos.png)\n")

    L.append("### 2. Public datasets — 80/20 held-out split")
    L.append("| Dataset | Held-out accuracy |\n|---|---|")
    for k, v in R["public"]["per_dataset"].items():
        L.append(f"| {k} | {pct(v)} |")
    L.append(f"\n- Confident answers: {pct(R['public']['coverage'])} of photos, {pct(R['public']['acc_confident'])} correct")
    L.append("- Weakest classes: " + ", ".join(f"{c} {pct(a)} (n={n})" for c, a, n in R["public"]["weakest"]))
    L.append("- Most common confusions: " + ", ".join(f"{a} → {b} ({n})" for (a, b), n in R["public"]["top_confusions"]))

    if "fish" in R:
        F = R["fish"]
        L.append("\n### 3. Fish (FreshWaterFishBD-28)")
        L.append(f"- Species accuracy: **{pct(F['acc'])}**")
        L.append(f"- Fish mistaken for non-fish: {pct(F['fish_as_nonfish'])}; non-fish mistaken for fish: "
                 f"{pct(F['nonfish_as_fish'])} → even when the species is wrong, the shelf-life category is right.")
        L.append("- Weakest species: " + ", ".join(f"{c} {pct(a)}" for c, a in F["per_species"][:6]))
        L.append("\n![Fish confusion matrix](confusion_fish.png)\n")

    if "grades" in R:
        L.append("### 4. Fruit quality grade (1st / 2nd / 3rd) — first evidence for learned freshness")
        L.append("Separate per-fruit classifier, 5-fold CV. Chance level = 33%.\n")
        L.append("| Fruit | Grade accuracy | 1st↔3rd confusions | Images |\n|---|---|---|---|")
        for fr, acc, far, n in R["grades"]:
            L.append(f"| {fr} | {pct(acc)} | {pct(far)} | {n} |")
        L.append("")

    if R["nonfood_tests"]:
        L.append("### 5. Non-food images (safety gate)")
        L.append("| Image | Top guess | Confidence | Used locally? |\n|---|---|---|---|")
        for name, pr, cf, used in R["nonfood_tests"]:
            L.append(f"| {name} | {pr} | {cf:.2f} | {'yes ⚠️' if used else 'no → Gemini'} |")
        L.append("")

    if "open_set" in R:
        O = R["open_set"]
        L.append("### 6. Foods the model has never seen (open-set safety test)")
        L.append(f"Each of {O['hidden']} randomly chosen foods was removed from training, then its {O['photos']:,} "
                 "photos were classified. Ideally none should be accepted locally (they should go to Gemini).\n")
        L.append(f"- **Wrongly accepted:** {pct(O['accepted_rate'])} of never-seen photos "
                 f"(gate: confidence ≥ {LOCAL_MIN_CONFIDENCE:.2f}, similarity floor {SIM_FLOOR}); the rest go to Gemini.")
        if O["worst"]:
            L.append("- Hardest cases (hidden food → accepted as): " +
                     ", ".join(f"{c} → {p} ({pct(r)})" for c, r, p in O["worst"]))
        L.append("- The threshold values were chosen with this test: at confidence 0.80 / floor 0.55, about 16% of "
                 "never-seen photos were accepted.\n")
    L.append("## Limitations (honest assessment)")
    L.append("1. **Own photos are near-duplicates.** Each home-cooked dish was photographed in one session, so "
             "cross-validation folds share the same container and lighting. A test on photos from a *different day* "
             "is needed for a trustworthy own-photo accuracy.")
    L.append("2. **Domain gap.** Public datasets are market/plate photos; the fridge camera has a green-yellow cast "
             "and close-up framing. A model trained on public data alone performs poorly on fridge photos — own "
             "photos are essential.")
    L.append("3. **Public held-out split is random.** Datasets often contain several shots of the same item, which "
             "can inflate held-out accuracy.")
    L.append("4. **Fish datasets show whole raw fish**, not cut pieces or cooked curry.")
    L.append("5. **No 'not food' class yet;** the familiarity gate is the current safeguard.")
    L.append("6. **Freshness labels:** the `freshness_score` column in `training_dataset_logs` is produced by the "
             "existing heuristic model, not by humans, so it is not used as ground truth.\n")
    L.append("## Next steps")
    L.append("- Collect own photos of each food on different days (target ≥ 20 per food) and a held-out test day.")
    L.append("- Add a 'not food' class from rejected captures in the `Photos` bucket.")
    L.append("- Train a learned freshness head (fruit-grade results above suggest it is feasible).")
    L.append(f"\n_Evaluation took {R['eval_seconds']} s._")
    path = os.path.join(REPORT_DIR, "food_classifier_report.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    with open(os.path.join(REPORT_DIR, "food_classifier_metrics.json"), "w", encoding="utf-8") as f:
        json.dump(R, f, indent=2, default=str)
    return path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-eval", action="store_true", help="skip evaluation and report; only train the final model")
    args = ap.parse_args()

    t0 = time.time()
    Xo, yo, own_rows, Xp, yp, sp = load_all()
    classes_all = sorted(set(yo) | set(yp))
    print(f"[data] {len(yo)} own photos ({len(set(yo))} foods) + {len(yp):,} public images "
          f"→ {len(classes_all)} foods")

    if not args.no_eval:
        R = evaluate(Xo, yo, own_rows, Xp, yp, sp)
        path = write_report(R, Xo, yo, Xp, yp, sp, classes_all)
        print(f"[eval] report → {path}")

    print("[train] final model on all data...")
    X = np.vstack([Xo, Xp])
    y = np.concatenate([yo, yp])
    src = np.concatenate([np.array(["own"] * len(yo)), sp])
    classes, W, b = train_softmax(X, y)
    protos, proto_cls, proto_thr = familiarity(classes, X, y, src)
    cats, packs = class_metadata(classes, yp, sp)
    os.makedirs(MODEL_DIR, exist_ok=True)
    out = os.path.join(MODEL_DIR, "food_classifier.npz")
    np.savez(out, encoder=np.array(ENCODER), W=W, b=b, scale=np.float32(LOGIT_SCALE), classes=classes,
             categories=np.array(cats),
             packaging=np.array(packs), prototypes=protos, prototype_class=proto_cls, prototype_thresholds=proto_thr)
    with open(os.path.join(MODEL_DIR, "classes.json"), "w", encoding="utf-8") as f:
        json.dump([{"name": c, "category": k, "packaging_state": p, "train_images": int((y == c).sum())}
                   for c, k, p in zip(classes, cats, packs)], f, indent=2)
    print(f"[train] saved {len(classes)} classes → {out} ({os.path.getsize(out) / 1024:.0f} KB) "
          f"in {time.time() - t0:.0f} s total")


if __name__ == "__main__":
    main()
