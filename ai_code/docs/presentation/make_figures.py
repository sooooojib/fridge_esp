"""Generate presentation figures into ai_code/docs/presentation/img/ (PIL only, no matplotlib)."""
import json
import os
import random
import shutil
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

AI = "/Users/sajib/Desktop/frigde/ai_code"
sys.path.insert(0, AI)
os.chdir(AI)
OUT = os.path.join(AI, "docs", "presentation", "img")
os.makedirs(OUT, exist_ok=True)

FONT = "/System/Library/Fonts/Supplemental/Arial.ttf"
FONT_B = "/System/Library/Fonts/Supplemental/Arial Bold.ttf"


def F(size, bold=False):
    return ImageFont.truetype(FONT_B if bold else FONT, size)


BG = (248, 250, 252)
INK = (15, 23, 42)
MUTED = (100, 116, 139)
C = {  # (border, fill, text)
    "gray": ((100, 116, 139), (255, 255, 255), (15, 23, 42)),
    "blue": ((59, 130, 246), (239, 246, 255), (30, 64, 175)),
    "purple": ((139, 92, 246), (245, 243, 255), (91, 33, 182)),
    "green": ((16, 185, 129), (236, 253, 245), (6, 95, 70)),
    "orange": ((245, 158, 11), (255, 251, 235), (146, 64, 14)),
    "red": ((239, 68, 68), (254, 242, 242), (153, 27, 27)),
    "teal": ((20, 184, 166), (240, 253, 250), (17, 94, 89)),
    "dark": ((30, 41, 59), (15, 23, 42), (255, 255, 255)),
}


def canvas(w, h, title=None):
    im = Image.new("RGB", (w, h), BG)
    d = ImageDraw.Draw(im)
    if title:
        d.text((40, 28), title, font=F(30, True), fill=INK)
    return im, d


def box(d, x, y, w, h, title, sub="", style="gray", r=16, tsize=22, ssize=17):
    b, f, t = C[style]
    d.rounded_rectangle((x, y, x + w, y + h), r, fill=f, outline=b, width=3)
    lines = sub.split("\n") if sub else []
    total = tsize + sum(ssize + 6 for _ in lines)
    ty = y + (h - total) / 2 - 2
    d.text((x + w / 2, ty), title, font=F(tsize, True), fill=t, anchor="ma")
    for i, ln in enumerate(lines):
        d.text((x + w / 2, ty + tsize + 8 + i * (ssize + 6)), ln, font=F(ssize),
               fill=t if style == "dark" else tuple(int(c * 0.85) for c in t), anchor="ma")


def arrow(d, p0, p1, color=(71, 85, 105), width=3, label=None, lstyle="gray"):
    d.line([p0, p1], fill=color, width=width)
    x0, y0 = p0
    x1, y1 = p1
    ang = np.arctan2(y1 - y0, x1 - x0)
    s = 12
    pts = [(x1, y1), (x1 - s * np.cos(ang - 0.45), y1 - s * np.sin(ang - 0.45)),
           (x1 - s * np.cos(ang + 0.45), y1 - s * np.sin(ang + 0.45))]
    d.polygon(pts, fill=color)
    if label:
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        b, f, t = C[lstyle]
        tw = d.textlength(label, font=F(15, True))
        d.rounded_rectangle((mx - tw / 2 - 8, my - 13, mx + tw / 2 + 8, my + 13), 8, fill=f, outline=b, width=2)
        d.text((mx, my), label, font=F(15, True), fill=t, anchor="mm")


def save(im, name):
    im.save(os.path.join(OUT, name), optimize=True)
    print("saved", name)


def thumb(path, size, crop_square=True):
    im = Image.open(path)
    if im.format == "JPEG":
        im.draft("RGB", (size * 2, size * 2))
    im = im.convert("RGB")
    if crop_square:
        w, h = im.size
        s = min(w, h)
        im = im.crop(((w - s) // 2, (h - s) // 2, (w - s) // 2 + s, (h - s) // 2 + s))
        return im.resize((size, size), Image.Resampling.LANCZOS)
    im.thumbnail((size, size))
    return im


def bar_chart(title, items, w=1200, h=520, maxv=100.0, unit="%", note=None, highlight=None):
    """items: list of (label, value, style)."""
    im, d = canvas(w, h, title)
    left, top, right = 380, 95, w - 120
    n = len(items)
    rowh = (h - top - (60 if note else 30)) / n
    for i, (lab, v, style) in enumerate(items):
        y = top + i * rowh + rowh * 0.18
        bh = rowh * 0.64
        d.text((left - 18, y + bh / 2), lab, font=F(20, highlight == i), fill=INK, anchor="rm")
        d.rounded_rectangle((left, y, right, y + bh), 8, fill=(226, 232, 240))
        bw = (right - left) * min(v, maxv) / maxv
        d.rounded_rectangle((left, y, left + max(bw, 12), y + bh), 8, fill=C[style][0])
        d.text((left + bw + 10, y + bh / 2), f"{v:.1f}{unit}", font=F(20, True), fill=INK, anchor="lm")
    if note:
        d.text((40, h - 38), note, font=F(16), fill=MUTED)
    return im


# ------------------------------------------------------------------ 1. architecture
def fig_architecture():
    im, d = canvas(1500, 610, None)
    d.text((40, 24), "Smart Fridge — System Architecture", font=F(30, True), fill=INK)
    box(d, 40, 140, 300, 170, "ESP32-S3 + Camera", "OV3660, 1280×720 JPEG\nInput / Output buttons\nLCD + buzzer + LED", "blue")
    box(d, 440, 140, 300, 170, "Supabase Cloud", "Storage bucket: Photos\nPostgres: inventory +\nlogs tables", "teal")
    box(d, 840, 140, 300, 170, "AI Worker (Python)", "Polls every 3 s\nLocal ML models (CPU)\nGemini as fallback", "purple")
    box(d, 1200, 140, 260, 170, "Flutter App", "Inventory, freshness\n& expiry dates", "green")
    arrow(d, (340, 225), (440, 225), label="upload photo")
    arrow(d, (740, 205), (840, 205), label="new photo")
    arrow(d, (840, 255), (740, 255), label="results")
    d.line([(590, 140), (590, 105), (1330, 105)], fill=(71, 85, 105), width=3)
    arrow(d, (1330, 105), (1330, 140))
    arrow(d, (960, 105), (961, 105), label="app reads inventory")
    box(d, 840, 420, 300, 110, "Google Gemini", "Only for hard cases:\npackages, blemishes, unknown", "orange", tsize=20, ssize=16)
    arrow(d, (990, 310), (990, 420), label="if unsure")
    d.text((40, 565), "User presses INPUT (put food in) or OUTPUT (take food out) → photo → AI → inventory updates in the app.",
           font=F(17), fill=MUTED)
    save(im, "01_architecture.png")


# ------------------------------------------------------------------ 2. worker flow
def fig_worker_flow():
    im, d = canvas(1500, 1180, "AI Worker — What Happens to Each Photo")
    X, W = 330, 520
    steps = [
        (110, "New photo in Supabase", "input_*.jpg  (output_*.jpg = takeout, logged only)", "gray"),
        (230, "1. Quality check (OpenCV)", "Blur gate (sharpness), CIELAB colour metrics, blemish ratio", "blue"),
        (350, "2. Barcode check", "OpenCV barcode detector → Open Food Facts lookup", "blue"),
        (470, "3. Local food recognizer (ML)", "DINOv2-small + softmax, 134 Bangladeshi foods, ~20 ms", "purple"),
        (650, "5. Freshness score (1–100)", "MobileCLIP zero-shot + OpenCV colour score (+ safety caps)", "green"),
        (770, "6. Expiry date", "shelf life × freshness; caps: fish/meat ≤ 2 d, leftovers ≤ 3 d", "orange"),
        (890, "7. Save to Supabase", "food_inventory_logs + current_fridge_inventory (+ recognition_source)", "dark"),
    ]
    for y, t, s, st in steps:
        box(d, X, y, W, 90, t, s, st, tsize=21, ssize=15)
    for (y0, *_), (y1, *_) in zip(steps, steps[1:]):
        if y0 == 470:
            continue
        arrow(d, (X + W / 2, y0 + 90), (X + W / 2, y1))
    # gate split
    box(d, 30, 590, 230, 150, "Confident & familiar?", "confidence ≥ 0.90\nsimilarity ≥ threshold", "purple", tsize=17, ssize=15)
    arrow(d, (X, 515), (145, 515))
    arrow(d, (145, 515), (145, 590))
    arrow(d, (260, 695), (X, 695))
    d.text((295, 668), "YES", font=F(16, True), fill=C["green"][0], anchor="mm")
    box(d, 1000, 470, 440, 150, "4. Gemini (cloud) fallback", "used when: barcode / package,\nunfamiliar image, confidence < 0.90,\nvisible blemishes (mold check)", "orange", tsize=20, ssize=15)
    arrow(d, (X + W, 515), (1000, 515), label="NO", lstyle="orange")
    arrow(d, (1220, 620), (1220, 695))
    arrow(d, (1220, 695), (X + W, 695))
    # rejections
    box(d, 1000, 225, 440, 100, "Rejected: blurry photo", "logged, never sent to AI", "red", tsize=19, ssize=15)
    arrow(d, (X + W, 275), (1000, 275), label="too blurry", lstyle="red")
    d.text((40, 1020), "Design idea: cheap, fast, offline local model first — expensive cloud model only for hard cases.",
           font=F(19, True), fill=INK)
    d.text((40, 1055), "Safety rules (mold → expires today, raw fish/meat ≤ 2 days, leftovers ≤ 3 days) override every model.",
           font=F(18), fill=MUTED)
    save(im, "02_worker_flow.png")


# ------------------------------------------------------------------ 3. recognizer model
def fig_recognizer():
    im, d = canvas(1500, 600, "Food Recognizer — Transfer Learning + Safety Gate")
    sample = "public_datasets/bdveg12/extracted"
    p = None
    for dp, _, fs in os.walk(sample):
        jp = [f for f in fs if f.lower().endswith(".jpg")]
        if jp and "brinjal" in dp.lower() or (jp and "eggplant" in dp.lower()):
            p = os.path.join(dp, sorted(jp)[3])
            break
    if p is None:
        for dp, _, fs in os.walk(sample):
            jp = [f for f in fs if f.lower().endswith(".jpg")]
            if jp:
                p = os.path.join(dp, jp[0])
                break
    im.paste(thumb(p, 190), (40, 150))
    d.text((135, 355), "Photo", font=F(18, True), fill=INK, anchor="ma")
    box(d, 280, 130, 290, 230, "DINOv2-small", "Vision Transformer\n(Meta, pretrained on\n142 M images)\nFROZEN — not trained", "blue", tsize=22, ssize=16)
    box(d, 640, 175, 200, 140, "Embedding", "768 numbers\n(CLS + mean patch)", "gray", tsize=20, ssize=16)
    box(d, 910, 130, 270, 230, "Softmax classifier", "multinomial logistic\nregression, 134 foods\n≈103k weights\nTRAINED (≈1 min, CPU)", "purple", tsize=21, ssize=16)
    box(d, 1240, 130, 230, 230, "Safety gate", "confidence ≥ 0.90\nAND similarity to\nthat food's photos\n≥ calibrated threshold", "orange", tsize=21, ssize=15)
    arrow(d, (230, 245), (280, 245))
    arrow(d, (570, 245), (640, 245))
    arrow(d, (840, 245), (910, 245))
    arrow(d, (1180, 245), (1240, 245))
    box(d, 1000, 430, 220, 90, "Begun (Eggplant)", "99 % → answer locally", "green", tsize=19, ssize=15)
    box(d, 1250, 430, 220, 90, "Not sure", "→ ask Gemini", "red", tsize=19, ssize=15)
    arrow(d, (1300, 360), (1110, 430), lstyle="green")
    arrow(d, (1380, 360), (1360, 430))
    d.text((40, 430), "Why this design?", font=F(20, True), fill=INK)
    for i, t in enumerate(["• ~48k images: too few to train a deep network from scratch",
                           "• Frozen features + linear model: fast, no GPU, hard to overfit",
                           "• Gate makes it safe: unsure → cloud, never a confident guess"]):
        d.text((40, 465 + i * 32), t, font=F(18), fill=MUTED)
    save(im, "03_recognizer_model.png")


# ------------------------------------------------------------------ 4. datasets
def fig_datasets():
    rows = [
        ("Own fridge photos (100)", "training_data/images"),
        ("FreshWaterFishBD-28 (31,606)", "public_datasets/freshwaterfishbd28/extracted"),
        ("Bangladeshi Fruit (5,470)", "public_datasets/bdfruit7/extracted"),
        ("BD Vegetables-12 (4,319)", "public_datasets/bdveg12/extracted"),
        ("Fruit Grade (3,615)", "public_datasets/fruitgrade"),
        ("BanglaVegNet (1,877)", "public_datasets/banglavegnet"),
        ("BD-Food33 dishes (1,211)", "public_datasets/bdfood33/extracted"),
        ("BanglaShak greens (539)", "public_datasets/banglashak/extracted"),
    ]
    T = 140
    im, d = canvas(330 + 7 * (T + 8) + 30, 90 + len(rows) * (T + 10) + 30, "Training Data — 48,737 images, 134 foods")
    rng = random.Random(4)
    for r, (lab, root) in enumerate(rows):
        files = []
        for dp, _, fs in os.walk(root):
            files += [os.path.join(dp, f) for f in fs if f.lower().endswith((".jpg", ".jpeg", ".png"))]
        files.sort()
        y = 90 + r * (T + 10)
        d.text((310, y + T / 2), lab, font=F(19, True), fill=INK, anchor="rm")
        for k, p in enumerate(rng.sample(files, 7)):
            try:
                im.paste(thumb(p, T), (330 + k * (T + 8), y))
            except Exception:
                pass
    save(im, "04_datasets.png")


# ------------------------------------------------------------------ 5–6. charts
def fig_charts():
    enc = json.load(open("reports/encoder_comparison.json"))["results"]
    items = [("MobileCLIP-S0 (old)", 100 * enc["mobileclip_s0"]["overall"], "gray"),
             ("MobileCLIP-S2", 100 * enc["mobileclip_s2"]["overall"], "blue"),
             ("DINOv2-small (chosen)", 100 * enc["dinov2_small"]["overall"], "green"),
             ("Carps only: S0", 100 * enc["mobileclip_s0"]["carps"], "gray"),
             ("Carps only: S2", 100 * enc["mobileclip_s2"]["carps"], "blue"),
             ("Carps only: DINOv2", 100 * enc["dinov2_small"]["carps"], "green")]
    save(bar_chart("Choosing the Feature Extractor (same data, same classifier)", items, h=470,
                   note="Accuracy on a 6,677-image subset. DINOv2: best on look-alike fish, 20 ms/photo on a laptop CPU.",
                   highlight=2), "05_encoder_comparison.png")
    m = json.load(open("reports/food_classifier_metrics.json"))
    items = [("Unseen test photos (9,727)", 100 * m["public"]["acc"], "green"),
             ("Fish species (28)", 100 * m["fish"]["acc"], "green"),
             ("Answers the gate accepts", 100 * m["public"]["acc_trusted"], "green"),
             ("Photos answered locally", 100 * m["public"]["trusted_coverage"], "blue"),
             ("Unknown foods accepted: before", 16.0, "red"),
             ("Unknown foods accepted: after", 100 * m["open_set"]["accepted_rate"], "orange")]
    save(bar_chart("Food Recognition Results", items, h=470,
                   note="Unknown-food test: 25 foods hidden from training one at a time — how often does the gate wrongly accept them?",
                   highlight=0), "06_recognition_results.png")
    items = [("Original method (zero-shot)", 28.6, "red"),
             ("Chance level (3 states)", 33.3, "gray"),
             ("Learned v1 (1 dataset)", 89.0, "blue"),
             ("Learned v3 (3 datasets)", 94.7, "green"),
             ("v3: spoiled vs not, same datasets", 98.5, "green"),
             ("v3: spoiled vs not, NEW dataset", 75.9, "orange")]
    save(bar_chart("Freshness — fresh / aging / spoiled accuracy", items, h=470,
                   note="Cross-dataset test: train on 2 datasets, test on the 3rd (new photographer, background, light). The honest number.",
                   highlight=5), "11_freshness_results.png")


# ------------------------------------------------------------------ 7. confusion matrices
def fig_confusion():
    for n in ["confusion_own_photos.png", "confusion_fish.png"]:
        shutil.copy(os.path.join("reports", n), os.path.join(OUT, "07_" + n))
        print("copied", n)


# ------------------------------------------------------------------ 8. real camera test
def fig_camera_test():
    from food_classifier import food_classifier
    files = sorted(f for f in os.listdir("recent_photos") if f.endswith(".jpg"))
    T = 300
    im, d = canvas(40 + 3 * (T + 20), 110 + 2 * (T + 130), "Real Fridge-Camera Test — 6 photos")
    for k, f in enumerate(files):
        p = os.path.join("recent_photos", f)
        with Image.open(p) as ph:
            pred = food_classifier.predict(ph)
        x, y = 40 + (k % 3) * (T + 20), 90 + (k // 3) * (T + 130)
        im.paste(thumb(p, T), (x, y))
        ok = pred.is_familiar and pred.confidence >= 0.90
        verdict = "LOCAL ✓" if ok else ("UNFAMILIAR → Gemini" if not pred.is_familiar else "LOW CONF → Gemini")
        d.text((x, y + T + 8), f"Top guess: {pred.label}", font=F(17, True), fill=INK)
        d.text((x, y + T + 32), f"conf {pred.confidence:.2f} · similarity {pred.similarity:.2f} (need {pred.similarity_threshold:.2f})",
               font=F(15), fill=MUTED)
        d.text((x, y + T + 56), verdict, font=F(18, True), fill=C["green" if ok else "orange"][0])
    save(im, "08_camera_test.png")


# ------------------------------------------------------------------ 9–10. freshness pictures
def fig_freshness_data():
    root = "public_datasets/fruitgrade/Fruit grade"
    T = 130
    rows = [("Mango 1st grade (fresh)", "Mango/1st grade"), ("Mango 3rd grade (spoiled)", "Mango/3rd grade"),
            ("Banana 1st grade (fresh)", "Banana/1st grade"), ("Banana 3rd grade (spoiled)", "Banana/3rd grade")]
    agri = "public_datasets/agrifreshnet/extracted/Processed Data"
    rows += [("AgriFreshNET banana: fresh", f"@{agri}/Fresh Banana(1-4)"), ("… semi-fresh", f"@{agri}/Semi fresh banana(4-7)"),
             ("… rotten", f"@{agri}/Rotten banana(7-13)")]
    im, d = canvas(330 + 7 * (T + 6) + 30, 90 + len(rows) * (T + 8) + 50, "Freshness Data — and its Hidden Shortcut")
    rng = random.Random(2)
    for r, (lab, sub) in enumerate(rows):
        folder = sub[1:] if sub.startswith("@") else os.path.join(root, sub)
        fs = sorted(os.listdir(folder))
        y = 90 + r * (T + 8)
        d.text((310, y + T / 2), lab, font=F(18, True), fill=INK, anchor="rm")
        for k, n in enumerate(rng.sample(fs, 7)):
            im.paste(thumb(os.path.join(folder, n), T), (330 + k * (T + 6), y))
    d.text((40, im.height - 40), "Fruit Grade: fresh mangoes often on wood, spoiled on white → a model can 'cheat' using the background. "
           "AgriFreshNET: same cloth for all stages.", font=F(16), fill=MUTED)
    save(im, "09_freshness_data.png")


def fig_normalization():
    import fruit_freshness as FF
    import cv2
    files = sorted(f for f in os.listdir("recent_photos") if f.startswith("TrainingPhotos"))
    T = 340
    im, d = canvas(40 + 3 * (T + 20), 110 + 2 * (T * 9 // 16 + 60) + 20, "Making Fridge Photos Look Normal (v2/v3 pipeline)")
    for k, f in enumerate(files):
        with Image.open(os.path.join("recent_photos", f)) as ph:
            a = FF.to_rgb_array(ph)
        n = FF.normalize_photo(a)
        b = FF.fruit_box(n)
        nn = (n * 255).astype(np.uint8).copy()
        if b:
            cv2.rectangle(nn, b[:2], b[2:], (255, 0, 0), 4)
        for row, arr, lab in [(0, (a * 255).astype(np.uint8), "Raw camera photo"), (1, nn, "Normalized + fruit crop (red)")]:
            t = Image.fromarray(arr)
            t.thumbnail((T, T))
            x, y = 40 + k * (T + 20), 90 + row * (t.height + 60)
            im.paste(t, (x, y))
            d.text((x, y + t.height + 8), lab, font=F(16, True), fill=INK)
    save(im, "10_normalization.png")


# ------------------------------------------------------------------ 12. better design
def fig_better_design():
    im, d = canvas(1500, 470, "Future Design — Freshness from Several Signals")
    box(d, 40, 110, 330, 120, "Time in fridge", "already recorded at INPUT\n+ typical shelf life per food", "blue", tsize=21, ssize=16)
    box(d, 40, 250, 330, 120, "Camera (ML)", "visible damage, mold,\nlearned fresh/aging/spoiled", "purple", tsize=21, ssize=16)
    box(d, 40, 390 - 0, 330, 60, "Gas sensor (MQ-135 / MQ-3)", "", "teal", tsize=19)
    box(d, 560, 180, 380, 200, "Freshness & expiry", "start from shelf life,\nshorten when camera sees damage\nor gas level rises", "green", tsize=23, ssize=17)
    box(d, 1120, 210, 330, 140, "App alert", "\"Bananas: eat within\n1 day\"", "orange", tsize=22, ssize=17)
    for y in (170, 310, 420):
        arrow(d, (370, y), (560, 280))
    arrow(d, (940, 280), (1120, 280))
    save(im, "12_future_design.png")


if __name__ == "__main__":
    which = sys.argv[1:] or ["all"]
    fns = {"arch": fig_architecture, "flow": fig_worker_flow, "rec": fig_recognizer, "data": fig_datasets,
           "charts": fig_charts, "conf": fig_confusion, "cam": fig_camera_test, "fdata": fig_freshness_data,
           "norm": fig_normalization, "future": fig_better_design}
    for k, fn in fns.items():
        if "all" in which or k in which:
            fn()
