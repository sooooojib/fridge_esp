"""Train and evaluate the learned fruit freshness model (Option A).

Labels come from the Bangladeshi Fruit Grade dataset (https://data.mendeley.com/datasets/bp9fczshw5,
CC BY 4.0): 1st grade = fresh, 2nd grade = aging (spots, soft), 3rd grade = spoiled (black/rotten/moldy).

Model: the same frozen image encoder as the food recognizer (DINOv2-small by default) + a
class-balanced softmax classifier over {fresh, aging, spoiled}:
  * one model per fruit that has grade data (7 fruits), and
  * one shared model trained on all of them, used for other fruits only if it generalizes
    (checked with leave-one-fruit-out evaluation).

The predicted probabilities replace the zero-shot MobileCLIP prompt score inside
freshness_model.py (score = 94*p_fresh + 58*p_aging + 12*p_spoiled, the same mapping), and are
still blended with the OpenCV colour score and capped by Gemini's mold check.

Usage:  python3 train_fruit_freshness.py
Output: models/fruit_freshness/fruit_freshness.npz, reports/fruit_freshness_report.md
"""
import json
import os
import sys
import time
from datetime import datetime

import numpy as np
from PIL import Image

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)
import train_food_classifier as T  # noqa: E402
from food_names import english_part  # noqa: E402

OUT_DIR = os.path.join(BASE_DIR, "models", "fruit_freshness")
GRADES = ["1st grade", "2nd grade", "3rd grade"]
STATES = ["fresh", "aging", "spoiled"]
STATE_SCORES = np.array([94.0, 58.0, 12.0])   # same mapping as freshness_model.py
SHARED_MIN_LOFO = 0.70                          # shared model used for other fruits only above this accuracy
SEED = 0


def grade_index(g):
    return np.array([GRADES.index(x) for x in g])


def train(X, yi):
    m = T.train_softmax(X, np.array([STATES[i] for i in yi]))
    return m


def probs(model, X):
    classes, W, b = model
    Z = X @ W * T.LOGIT_SCALE + b
    P = np.exp(Z - Z.max(1, keepdims=True))
    P /= P.sum(1, keepdims=True)
    order = [list(classes).index(s) for s in STATES]   # reorder columns to fresh, aging, spoiled
    return P[:, order]


def metrics(P, yi):
    pred = P.argmax(1)
    exp_score = P @ STATE_SCORES
    return {
        "acc": float((pred == yi).mean()),
        "fresh_vs_spoiled_confusion": float(np.mean(np.abs(pred - yi) == 2)),
        "score_mae": float(np.mean(np.abs(exp_score - STATE_SCORES[yi]))),
        "spoiled_recall": float((pred[yi == 2] == 2).mean()) if (yi == 2).any() else None,
    }


def cv_probs(X, yi, k=5):
    rng = np.random.default_rng(SEED)
    folds = np.zeros(len(yi), int)
    for c in range(3):
        i = np.where(yi == c)[0]
        rng.shuffle(i)
        folds[i] = np.arange(len(i)) % k
    P = np.zeros((len(yi), 3))
    for f in range(k):
        tr = folds != f
        P[~tr] = probs(train(X[tr], yi[tr]), X[~tr])
    return P


def current_method_probs(fruit_names, paths_root, rel_paths):
    """The existing zero-shot method: MobileCLIP-S0 + fresh/aging/spoiled text prompts (freshness_model.py)."""
    from freshness_model import LOGIT_SCALE, freshness_model as fm
    P = np.zeros((len(rel_paths), 3))
    proto_cache = {}
    for i, (fr, rel) in enumerate(zip(fruit_names, rel_paths)):
        name = english_part(fr)
        if name not in proto_cache:
            f, a, s = fm._build_prompts(name, "fruits", "raw_produce")
            proto_cache[name] = np.vstack([fm._embed_prompt_group(f), fm._embed_prompt_group(a), fm._embed_prompt_group(s)])
        with Image.open(os.path.join(paths_root, rel)) as im:
            emb = fm._embed_image(im.convert("RGB"))
        z = (emb @ proto_cache[name].T)[0] * LOGIT_SCALE
        p = np.exp(z - z.max())
        P[i] = p / p.sum()
        if (i + 1) % 1000 == 0:
            print(f"  current method: {i + 1}/{len(rel_paths)}", flush=True)
    return P


def main():
    t0 = time.time()
    X, fruit, grade = T.load_fruit_grades()
    yi = grade_index(grade)
    fruits = sorted(set(fruit))
    print(f"[data] {len(yi)} graded photos, {len(fruits)} fruits, encoder {T.ENCODER}")

    # 1) Per-fruit models (5-fold CV)
    per_fruit = {}
    P_all = np.zeros((len(yi), 3))
    for fr in fruits:
        m = fruit == fr
        P_all[m] = cv_probs(X[m], yi[m])
        per_fruit[fr] = {**metrics(P_all[m], yi[m]), "n": int(m.sum())}
        print(f"  {fr:24s} acc {per_fruit[fr]['acc']:.3f}  fresh↔spoiled {per_fruit[fr]['fresh_vs_spoiled_confusion']:.3f}")
    overall_learned = metrics(P_all, yi)

    # 2) Shared model: leave-one-fruit-out (does it work on a fruit it never saw?)
    lofo = {}
    for fr in fruits:
        m = fruit == fr
        lofo[fr] = metrics(probs(train(X[~m], yi[~m]), X[m]), yi[m])
    lofo_mean = float(np.mean([v["acc"] for v in lofo.values()]))
    use_shared = lofo_mean >= SHARED_MIN_LOFO
    print(f"  shared model, leave-one-fruit-out mean acc {lofo_mean:.3f} → use for other fruits: {use_shared}")

    # 3) Current zero-shot method on the same photos (baseline)
    print("[baseline] scoring the same photos with the current zero-shot method...")
    ds = next(d for d in T.DATASETS if d["name"] == "fruitgrade")
    rel = list(np.load(os.path.join(T.EMB_DIR, "fruitgrade.npz"))["paths"])
    if not T._legacy_s0():
        emb_keys = set(T.encoder_cache("fruitgrade", os.path.join(T.PUBLIC_DIR, ds["root"]), rel))
        rel = [p for p in rel if p in emb_keys]
    P_base = current_method_probs(fruit, os.path.join(T.PUBLIC_DIR, ds["root"]), rel)
    base = metrics(P_base, yi)
    base_per_fruit = {fr: metrics(P_base[fruit == fr], yi[fruit == fr]) for fr in fruits}

    # 4) Final models on all data
    os.makedirs(OUT_DIR, exist_ok=True)
    save = {"encoder": np.array(T.ENCODER), "scale": np.float32(T.LOGIT_SCALE), "fruits": np.array(fruits),
            "use_shared": np.array(use_shared), "state_scores": STATE_SCORES.astype(np.float32)}
    for i, fr in enumerate(fruits):
        m = fruit == fr
        c, W, b = train(X[m], yi[m])
        order = [list(c).index(s) for s in STATES]
        save[f"W_{i}"], save[f"b_{i}"] = W[:, order], b[order]
    c, W, b = train(X, yi)
    order = [list(c).index(s) for s in STATES]
    save["W_shared"], save["b_shared"] = W[:, order], b[order]
    np.savez(os.path.join(OUT_DIR, "fruit_freshness.npz"), **save)

    # 5) Report
    pct = lambda v: f"{100 * v:.1f}%"  # noqa: E731
    L = ["# Learned Fruit Freshness — Evaluation Report",
         f"_Generated {datetime.now():%Y-%m-%d %H:%M} by `train_fruit_freshness.py`_\n",
         "## Data and labels",
         f"[Bangladeshi Fruit Grade]({ds['url']}) ({ds['license']}): {len(yi):,} photos of {len(fruits)} fruits. "
         "Grades are used as freshness states: **1st = fresh**, **2nd = aging** (spots, softening), "
         "**3rd = spoiled** (blackened, rotten, moldy).\n",
         "## Method",
         f"Frozen {T.ENCODER} image embedding → class-balanced softmax over fresh / aging / spoiled. One model per "
         "fruit; a shared model is kept for fruits without grade data if it generalizes (leave-one-fruit-out). "
         "Freshness score = 94·p(fresh) + 58·p(aging) + 12·p(spoiled), the same mapping the existing model uses; "
         "it is still blended with the OpenCV colour score and capped by Gemini's mold/rot check.\n",
         "## Results: learned model vs current zero-shot method (same photos)",
         "| Fruit | Photos | **Learned** accuracy | Current method accuracy | Learned: fresh↔spoiled confusions | "
         "Learned: score error (MAE, points) | Current: score error |",
         "|---|---|---|---|---|---|---|"]
    for fr in fruits:
        a, bb = per_fruit[fr], base_per_fruit[fr]
        L.append(f"| {fr} | {a['n']} | **{pct(a['acc'])}** | {pct(bb['acc'])} | {pct(a['fresh_vs_spoiled_confusion'])} | "
                 f"{a['score_mae']:.1f} | {bb['score_mae']:.1f} |")
    L.append(f"| **All** | {len(yi)} | **{pct(overall_learned['acc'])}** | {pct(base['acc'])} | "
             f"{pct(overall_learned['fresh_vs_spoiled_confusion'])} | {overall_learned['score_mae']:.1f} | "
             f"{base['score_mae']:.1f} |\n")
    L.append(f"- Spoiled fruit correctly detected (recall): learned **{pct(overall_learned['spoiled_recall'])}** vs "
             f"current {pct(base['spoiled_recall'])}.")
    L.append("- Chance level for 3 states is 33%. Learned results use 5-fold cross-validation per fruit.\n")
    L.append("## Does one shared model work on fruits it never saw? (leave-one-fruit-out)")
    L.append("| Held-out fruit | Accuracy |\n|---|---|")
    for fr in fruits:
        L.append(f"| {fr} | {pct(lofo[fr]['acc'])} |")
    L.append(f"\nMean {pct(lofo_mean)} → shared model {'**is**' if use_shared else 'is **not**'} used for other fruits "
             f"(threshold {pct(SHARED_MIN_LOFO)}); {'other fruits' if use_shared else 'fruits without grade data'} "
             f"{'use the shared model' if use_shared else 'keep the zero-shot method'}.\n")
    L.append("## Limitations")
    L.append("1. **Background shortcut risk:** in this dataset, grades were often photographed on different "
             "backgrounds (white paper vs cardboard/wood). The model may partly use the background, which "
             "inflates accuracy. Testing on fridge-camera photos of ageing fruit is needed.")
    L.append("2. **Grades are coarse** (3 levels) and assigned per photo, not by days of storage.")
    L.append("3. **Only 7 fruits** have learned models; vegetables, greens, fish and cooked food keep the existing "
             "method. For cooked food and raw fish/meat, time-based safety caps remain essential, because spoilage "
             "is often invisible.")
    L.append(f"\n_Run time {time.time() - t0:.0f} s._")
    os.makedirs(T.REPORT_DIR, exist_ok=True)
    with open(os.path.join(T.REPORT_DIR, "fruit_freshness_report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    with open(os.path.join(T.REPORT_DIR, "fruit_freshness_metrics.json"), "w", encoding="utf-8") as f:
        json.dump({"per_fruit": per_fruit, "overall": overall_learned, "baseline": base,
                   "baseline_per_fruit": base_per_fruit, "lofo": lofo, "lofo_mean": lofo_mean,
                   "use_shared": use_shared}, f, indent=2)
    print("\n".join(L))


if __name__ == "__main__":
    main()
