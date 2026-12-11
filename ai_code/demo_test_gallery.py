"""Test the food recognizer on photos it has NEVER seen, from every dataset (public + own), and draw a gallery.

1. Split every dataset 80 % train / 20 % test (own photos too), seed 0.
2. Train the same model as the live one (DINOv2 embeddings + softmax + safety gate) on the 80 %.
3. Report accuracy per dataset on the 20 %, and draw random test photos with true label vs prediction.

Run:  python3 demo_test_gallery.py [photos_per_dataset]      (default 4; takes ~1 min, uses cached embeddings)
Out:  reports/test_gallery.png  +  printed table
"""
import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.chdir(BASE)
import train_food_classifier as T  # noqa: E402

PER_DS = int(sys.argv[1]) if len(sys.argv) > 1 else 4
OUT = os.path.join(BASE, "reports", "test_gallery.png")
NICE = {"own": "My fridge photos", "freshwaterfishbd28": "Fish (FreshWaterFishBD-28)", "bdfruit7": "BD Fruits",
        "bdveg12": "BD Vegetables", "banglavegnet": "BanglaVegNet", "banglashak": "BanglaShak (shak)",
        "bdfood33": "BD-Food33 (dishes)", "fruitgrade": "Fruit Grade"}
FONT = "/System/Library/Fonts/Supplemental/Arial.ttf"
FONT_B = "/System/Library/Fonts/Supplemental/Arial Bold.ttf"


def load_with_paths():
    """Same data as train_food_classifier.load_all(), plus the image path of every embedding."""
    Xo, yo, rows = T.load_own_photos()
    X, y, src, paths = [Xo], [yo], [np.array(["own"] * len(yo))], [os.path.join(T.OWN_DIR, "images", r["filename"]) for r in rows]
    for ds in T.DATASETS:
        cache = os.path.join(T.EMB_DIR, f"{ds['name']}.npz")
        if not os.path.exists(cache):
            continue
        root = os.path.join(T.PUBLIC_DIR, ds["root"])
        rel = list(np.load(cache)["paths"])
        emb = T.encoder_cache(ds["name"], root, rel)
        rel = [p for p in rel if p in emb]
        X.append(np.array([emb[p] for p in rel], np.float32))
        y.append(np.array([T.normalize_label(p.split("/")[-1 - ds["label_level"]]) for p in rel]))
        src.append(np.array([ds["name"]] * len(rel)))
        paths += [os.path.join(root, p) for p in rel]
    return np.vstack(X), np.concatenate(y), np.concatenate(src), np.array(paths)


def main():
    X, y, src, paths = load_with_paths()
    rng = np.random.default_rng(0)
    test = np.zeros(len(y), bool)
    for s in np.unique(src):  # 20 % of every dataset is held out
        idx = rng.permutation(np.where(src == s)[0])
        test[idx[: max(1, len(idx) // 5)]] = True
    print(f"Training on {(~test).sum():,} photos, testing on {test.sum():,} photos the model has never seen...", flush=True)
    model = T.train_softmax(X[~test], y[~test])
    fam = T.familiarity(model[0], X[~test], y[~test], src[~test])
    pred, conf = T.predict_softmax(model, X[test])
    local = (conf >= T.LOCAL_MIN_CONFIDENCE) & T.familiar_mask(model[0], fam, X[test], pred)
    yt, st, pt = y[test], src[test], paths[test]
    ok = pred == yt

    print(f"\n{'Dataset':30} {'test photos':>11} {'correct':>8} {'local':>7} {'local correct':>14}")
    order = ["own"] + [d["name"] for d in T.DATASETS if d["name"] in set(st)]
    for s in order:
        m = st == s
        print(f"{NICE.get(s, s):30} {m.sum():11,} {ok[m].mean():8.1%} {local[m].mean():7.1%} "
              f"{ok[m & local].mean() if (m & local).any() else float('nan'):14.1%}")
    print(f"{'ALL':30} {len(yt):11,} {ok.mean():8.1%} {local.mean():7.1%} {ok[local].mean():14.1%}")
    wrong_local = int((local & ~ok).sum())
    print(f"\nWrong answers given locally (without Gemini): {wrong_local}")

    # Gallery: PER_DS random test photos per dataset; for own photos 2x as many
    picks = []
    for s in order:
        idx = np.where(st == s)[0]
        n = PER_DS * (2 if s == "own" else 1)
        picks += [(s, i) for i in rng.choice(idx, min(n, len(idx)), replace=False)]
    cols, tw, th, cap = 6, 230, 170, 86
    rows_n = int(np.ceil(len(picks) / cols))
    W, H = cols * (tw + 16) + 16, 90 + rows_n * (th + cap + 18) + 20
    img = Image.new("RGB", (W, H), (248, 250, 252))
    d = ImageDraw.Draw(img)
    f, fb, ft = ImageFont.truetype(FONT, 14), ImageFont.truetype(FONT_B, 14), ImageFont.truetype(FONT_B, 26)
    d.text((16, 18), f"Food recognizer on photos it has never seen  —  {ok.mean():.1%} correct on {len(yt):,} test photos",
           font=ft, fill=(15, 23, 42))
    d.text((16, 56), "green = correct · red = wrong · LOCAL = answered without Gemini · GEMINI = model not sure, asks the cloud",
           font=f, fill=(100, 116, 139))
    for k, (s, i) in enumerate(picks):
        r, c = divmod(k, cols)
        x, yy = 16 + c * (tw + 16), 90 + r * (th + cap + 18)
        try:
            im = Image.open(pt[i])
            im.draft("RGB", (tw * 2, th * 2))
            im = im.convert("RGB")
            im.thumbnail((tw, th))
        except Exception:  # noqa: BLE001
            im = Image.new("RGB", (tw, th), (200, 200, 200))
        good = bool(ok[i])
        col = (16, 185, 129) if good else (239, 68, 68)
        d.rectangle((x - 3, yy - 3, x + tw + 3, yy + th + cap + 3), outline=col, width=4, fill=(255, 255, 255))
        img.paste(im, (x + (tw - im.width) // 2, yy + (th - im.height) // 2))
        short = lambda t: t if len(t) <= 30 else t[:29] + "…"  # noqa: E731
        d.text((x + 6, yy + th + 6), NICE.get(s, s), font=f, fill=(100, 116, 139))
        d.text((x + 6, yy + th + 24), "true: " + short(yt[i]), font=f, fill=(15, 23, 42))
        d.text((x + 6, yy + th + 42), "model: " + short(pred[i]), font=fb, fill=col)
        d.text((x + 6, yy + th + 60), f"{conf[i]:.0%}  " + ("LOCAL" if local[i] else "GEMINI"), font=fb,
               fill=(6, 95, 70) if local[i] else (146, 64, 14))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    img.save(OUT, optimize=True)
    print("gallery ->", OUT)


if __name__ == "__main__":
    main()
