"""Figures for docs/models/HOW_THE_MODELS_WORK.md (PIL only). Every number shown is computed
from real photos with the real models.  Run:  python3 docs/models/make_model_figures.py
"""
import os
import sys

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

AI = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, AI)
sys.path.insert(0, os.path.join(AI, "docs", "presentation"))
os.chdir(AI)

import make_figures as mf  # shared drawing helpers (canvas, box, arrow, fonts, colours)
from make_figures import F, C, INK, MUTED, box, arrow, canvas

OUT = os.path.join(AI, "docs", "models", "img")
os.makedirs(OUT, exist_ok=True)

DISH = os.path.join(AI, "training_data", "images", "same_20261205_180432_b62b.jpg")       # Buter Dal (own photo)
BANANA = os.path.join(AI, "recent_photos", "TrainingPhotos__same_20261206_213443_da16.jpg")  # fridge-camera banana


def save(im, name):
    im.save(os.path.join(OUT, name), optimize=True)
    print("saved", name)


def fit(im, w, h):
    im = im.copy()
    im.thumbnail((w, h), Image.Resampling.LANCZOS)
    return im


def paste_center(base, im, x, y, w, h):
    base.paste(im, (int(x + (w - im.width) / 2), int(y + (h - im.height) / 2)))


def bgr_to_pil(bgr):
    return Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))


# Same OpenCV maths as the worker (re-implemented here so the figure script stays standalone)
def opencv_analysis(path):
    bgr = cv2.imread(path)
    h, w, _ = bgr.shape
    x0, y0, x1, y1 = int(w * 0.2), int(h * 0.2), int(w * 0.8), int(h * 0.8)
    roi = bgr[y0:y1, x0:x1]
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    lap = cv2.Laplacian(gray, cv2.CV_64F)
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    lab = cv2.cvtColor(roi, cv2.COLOR_BGR2LAB)
    mask = ((lab[:, :, 0] >= 28) | (hsv[:, :, 1] >= 30)).astype(np.uint8) * 255
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    mask = cv2.morphologyEx(cv2.morphologyEx(mask, cv2.MORPH_OPEN, k), cv2.MORPH_CLOSE, k) > 0
    L = lab[:, :, 0].astype(np.float32) * 100 / 255
    a = lab[:, :, 1].astype(np.float32) - 128
    b = lab[:, :, 2].astype(np.float32) - 128
    cut = max(12.0, float(np.median(L[mask])) * 0.52)
    green = (a < -8) & mask
    yellow = (b > 12) & (a >= -8) & mask
    blem = (L < cut) & (hsv[:, :, 1] < 55) & mask
    n = max(1, mask.sum())
    # CLAHE + sharpen (the enhanced photo Gemini and the freshness model see)
    l_ch, a_ch, b_ch = cv2.split(cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB))
    cl = cv2.createCLAHE(clipLimit=1.8, tileGridSize=(8, 8)).apply(l_ch)
    enh = cv2.cvtColor(cv2.merge((cl, a_ch, b_ch)), cv2.COLOR_LAB2BGR)
    enh = cv2.addWeighted(enh, 1.3, cv2.GaussianBlur(enh, (0, 0), 1.1), -0.3, 0)
    return dict(bgr=bgr, roi_box=(x0, y0, x1, y1), roi=roi, lap=lap, sharp=float(lap.var()), mask=mask,
                green=green, yellow=yellow, blem=blem, enh=enh,
                ratios=(green.sum() / n, yellow.sum() / n, blem.sum() / n))


# ------------------------------------------------------------------ 1. overview
def fig_overview():
    im, d = canvas(1600, 640, "Which model does what — one photo, five steps")
    steps = [
        ("1. OpenCV", "quality check\nblur, barcode,\ncolour measurements", "gray"),
        ("2. DINOv2 + softmax", "LOCAL ML model\n\"which food is it?\"\n134 foods, 30 ms", "purple"),
        ("3. Gemini", "CLOUD AI, only when\nthe local model is unsure\n(+ expiry date, mold)", "blue"),
        ("4. MobileCLIP + OpenCV", "freshness score\n0–100", "green"),
        ("5. Rules", "shelf life × freshness\n+ food-safety limits\n→ expiry date", "orange"),
    ]
    x, w, gap = 40, 270, 41
    for i, (t, s, st) in enumerate(steps):
        box(d, x + i * (w + gap), 150, w, 200, t, s, st, tsize=22, ssize=17)
        if i:
            arrow(d, (x + i * (w + gap) - gap + 2, 250), (x + i * (w + gap) - 4, 250))
    # dashed "only if unsure" hint between 2 and 3
    d.text((800, 395), "Step 3 is skipped when the local model is confident (≥ 90 %) and the photo looks familiar",
           font=F(18), fill=MUTED, anchor="ma")
    box(d, 40, 450, 360, 140, "Camera photo", "ESP32-S3, 1280×720 JPEG", "dark", tsize=22, ssize=17)
    box(d, 1200, 450, 360, 140, "Inventory + app", "name, freshness %,\nexpiry date", "teal", tsize=22, ssize=17)
    arrow(d, (400, 520), (470, 520))
    d.text((800, 520), "runs on the laptop CPU  ·  only step 3 needs internet", font=F(20, True), fill=INK, anchor="mm")
    arrow(d, (1130, 520), (1198, 520))
    save(im, "m01_overview.png")


# ------------------------------------------------------------------ 2. OpenCV steps
def fig_opencv(r):
    im, d = canvas(1600, 470, "OpenCV: classic image processing (no learning) — real fridge-camera photo")
    W, H = 290, 220
    xs = [40 + i * 310 for i in range(5)]
    orig = bgr_to_pil(r["bgr"])
    dr = ImageDraw.Draw(orig)
    dr.rectangle(r["roi_box"], outline=(250, 204, 21), width=8)
    roi = bgr_to_pil(r["roi"])
    mask = Image.fromarray((r["mask"] * 255).astype(np.uint8)).convert("RGB")
    cmap = np.full(r["roi"].shape, 40, np.uint8)
    cmap[r["mask"]] = (90, 90, 90)
    cmap[r["green"]] = (60, 200, 90)
    cmap[r["yellow"]] = (240, 200, 40)
    cmap[r["blem"]] = (230, 50, 50)
    cmap = Image.fromarray(cmap)
    enh = bgr_to_pil(r["enh"])
    panels = [(orig, "1. Photo + centre box", "only the centre 60 % is measured"),
              (roi, "2. Sharpness (blur gate)", f"Laplacian variance = {r['sharp']:.1f}\n≥ 0.8 → sharp enough, keep"),
              (cmap, "3. Colour measurement", "each pixel in CIELAB colour space:\ngreen / yellow / dark spot / other"),
              (enh, "4. CLAHE + sharpen", "better contrast for the AI\n(Gemini, MobileCLIP)")]
    xs = [40 + i * 390 for i in range(4)]
    W = 350
    for (p, t, s), x in zip(panels, xs):
        paste_center(im, fit(p, W, H), x, 100, W, H)
        d.text((x + W / 2, 335), t, font=F(19, True), fill=INK, anchor="ma")
        for j, ln in enumerate(s.split("\n")):
            d.text((x + W / 2, 365 + j * 24), ln, font=F(16), fill=MUTED, anchor="ma")
    g, y, b = r["ratios"]
    leg = [((60, 200, 90), f"green {g:.0%}"), ((240, 200, 40), f"yellow {y:.0%}"), ((230, 50, 50), f"dark spots {b:.0%}")]
    lx = xs[2] - 10
    for i, (col, t) in enumerate(leg):
        d.rectangle((lx + i * 100, 425, lx + i * 100 + 14, 439), fill=col)
        d.text((lx + i * 100 + 20, 432), t, font=F(13), fill=INK, anchor="lm")
    save(im, "m02_opencv_steps.png")


# ------------------------------------------------------------------ 3. blur gate
def fig_blur(path):
    im, d = canvas(1300, 560, "Blur gate: Laplacian = how strong the edges are")
    pil = Image.open(path).convert("RGB")
    blurred = pil.filter(ImageFilter.GaussianBlur(25))
    rows = []
    for p in (pil, blurred):
        g = cv2.cvtColor(np.array(p), cv2.COLOR_RGB2GRAY)
        h, w = g.shape
        g = g[int(h * .2):int(h * .8), int(w * .2):int(w * .8)]
        lap = cv2.Laplacian(g, cv2.CV_64F)
        edge = np.clip(np.abs(lap) * 6, 0, 255).astype(np.uint8)
        rows.append((p, Image.fromarray(edge).convert("RGB"), float(lap.var())))
    for i, (p, e, v) in enumerate(rows):
        y = 100 + i * 220
        im.paste(fit(p, 320, 200), (40, y))
        im.paste(fit(e, 320, 200), (400, y))
        ok = v >= 0.8  # MIN_SHARPNESS in the worker
        box(d, 790, y + 20, 470, 160, ("SHARP → keep" if ok else "BLURRY → skip"),
            f"edge strength (variance) = {v:.2f}\nlimit in the worker: 0.8", "green" if ok else "red", tsize=24, ssize=19)
    d.text((200, 545), "photo", font=F(16, True), fill=MUTED, anchor="mb")
    d.text((560, 545), "edge map (Laplacian)", font=F(16, True), fill=MUTED, anchor="mb")
    save(im, "m03_blur_gate.png")


# ------------------------------------------------------------------ 4. DINOv2
def fig_dino(path):
    from food_classifier import food_classifier
    pil = Image.open(path).convert("RGB")
    emb = food_classifier.embed(pil)
    im, d = canvas(1600, 600, "DINOv2-small: turns a photo into 768 numbers (an \"embedding\")")
    # 224 crop with 16x16 patch grid
    w, h = pil.size
    s = 256 / min(w, h)
    rs = pil.resize((round(w * s), round(h * s)), Image.Resampling.BICUBIC)
    l, t = (rs.width - 224) // 2, (rs.height - 224) // 2
    crop = rs.crop((l, t, l + 224, t + 224)).resize((336, 336), Image.Resampling.NEAREST)
    dr = ImageDraw.Draw(crop)
    for k in range(1, 16):
        dr.line((k * 21, 0, k * 21, 336), fill=(255, 255, 255), width=1)
        dr.line((0, k * 21, 336, k * 21), fill=(255, 255, 255), width=1)
    im.paste(crop, (40, 130))
    d.text((208, 480), "224×224 photo cut into", font=F(17), fill=INK, anchor="ma")
    d.text((208, 503), "16×16 = 256 small patches", font=F(17, True), fill=INK, anchor="ma")
    arrow(d, (390, 300), (470, 300))
    box(d, 475, 170, 400, 260, "Vision Transformer", "12 layers of \"attention\":\nevery patch looks at\nevery other patch\n\npretrained by Meta on 142 M\nimages · FROZEN (not changed)",
        "purple", tsize=24, ssize=17)
    arrow(d, (875, 300), (955, 300))
    # embedding strip
    x0, y0, bw, bh = 960, 175, 600, 250
    v = emb / (np.abs(emb).max() + 1e-9)
    cols = 64
    rows = int(np.ceil(len(v) / cols))
    cw, ch = bw / cols, bh / rows
    for i, val in enumerate(v):
        rr, cc = divmod(i, cols)
        c = (int(255 * (1 - max(0, -val))), int(255 * (1 - abs(val))), int(255 * (1 - max(0, val))))
        c = (int(255 - 200 * max(0, val)), int(255 - 160 * abs(val)), int(255 - 200 * max(0, -val)))
        d.rectangle((x0 + cc * cw, y0 + rr * ch, x0 + (cc + 1) * cw - 1, y0 + (rr + 1) * ch - 1), fill=c)
    d.rectangle((x0, y0, x0 + bw, y0 + bh), outline=INK, width=2)
    d.text((x0 + bw / 2, 140), "768 numbers for this photo: " + ", ".join(f"{v:+.3f}" for v in emb[:4]) + ", …", font=F(16), fill=INK, anchor="ma")
    d.text((x0 + bw / 2, 445), "red = positive  ·  blue = negative", font=F(16), fill=MUTED, anchor="ma")
    d.text((x0 + bw / 2, 480), "Similar-looking foods → similar numbers.", font=F(19, True), fill=INK, anchor="ma")
    d.text((x0 + bw / 2, 508), "The classifier only has to learn from these numbers.", font=F(17), fill=MUTED, anchor="ma")
    save(im, "m04_dinov2_embedding.png")
    return emb


# ------------------------------------------------------------------ 5. embedding map
def fig_embedding_map():
    dat = np.load("models/food_classifier/food_classifier.npz", allow_pickle=False)
    P = dat["prototypes"].astype(np.float32)
    pc = dat["prototype_class"]
    classes = [str(c) for c in dat["classes"]]
    cats = [str(c) for c in dat["categories"]]
    X = P - P.mean(0)
    _, _, Vt = np.linalg.svd(X, full_matrices=False)
    Y = X @ Vt[:2].T
    im, d = canvas(1500, 820, "Food \"map\": every dot is one food's average embedding (squeezed from 768 to 2 numbers)")
    palette = {"fruits": "orange", "firm_vegetables": "green", "leafy_greens": "teal", "raw_meat_fish": "blue",
               "cooked_leftovers": "red", "dairy_opened": "purple", "dairy_sealed": "purple", "other": "gray"}
    x0, y0, W, H = 70, 90, 1060, 690
    mn, mx = Y.min(0), Y.max(0)
    pos = lambda p: (x0 + (p[0] - mn[0]) / (mx[0] - mn[0]) * W, y0 + (p[1] - mn[1]) / (mx[1] - mn[1]) * H)
    d.rectangle((x0 - 10, y0 - 10, x0 + W + 10, y0 + H + 10), outline=(203, 213, 225), width=2, fill=(255, 255, 255))
    show = {"Kola (Banana)", "Begun (Eggplant)", "Palong Shak (Spinach)", "Buter Dal", "Tomato"}
    shown = set()
    for p, ci in zip(Y, pc):
        cat = cats[ci]
        col = C[palette.get(cat, "gray")][0]
        x, y = pos(p)
        d.ellipse((x - 6, y - 6, x + 6, y + 6), fill=col)
        name = classes[ci]
        if name in show and name not in shown:
            shown.add(name)
            tw = d.textlength(name, font=F(15, True))
            d.rounded_rectangle((x + 10, y - 11, x + 18 + tw, y + 11), 5, fill=(255, 255, 255), outline=(203, 213, 225))
            d.text((x + 14, y), name, font=F(15, True), fill=INK, anchor="lm")
    fish = np.array([pos(p) for p, ci in zip(Y, pc) if cats[ci] == "raw_meat_fish"])
    fx, fy = fish[:, 0].mean(), fish[:, 1].min() - 40
    d.text((fx, fy), "28 fish species (Rui, Katla, Mrigel, Ilish …)", font=F(16, True), fill=C["blue"][2], anchor="lm" if fx < 300 else "mm")
    lx = 1170
    labels = [("fruits", "Fruits"), ("firm_vegetables", "Vegetables"), ("leafy_greens", "Leafy greens (shak)"),
              ("raw_meat_fish", "Fish"), ("cooked_leftovers", "Cooked dishes"), ("dairy_sealed", "Dairy"), ("other", "Other")]
    for i, (k, t) in enumerate(labels):
        d.ellipse((lx, 110 + i * 40, lx + 16, 126 + i * 40), fill=C[palette[k]][0])
        d.text((lx + 26, 118 + i * 40), t, font=F(18), fill=INK, anchor="lm")
    d.text((lx, 420), "Same type → same area,", font=F(18, True), fill=INK)
    d.text((lx, 448), "although the model was", font=F(18), fill=INK)
    d.text((lx, 472), "never told the types.", font=F(18), fill=INK)
    d.text((lx, 520), "Look-alike fish (Rui, Katla,", font=F(17), fill=MUTED)
    d.text((lx, 544), "Mrigel) sit very close →", font=F(17), fill=MUTED)
    d.text((lx, 568), "they are the hardest pair.", font=F(17), fill=MUTED)
    save(im, "m05_embedding_map.png")


# ------------------------------------------------------------------ 6. softmax + gate (two real photos)
def fig_softmax():
    from food_classifier import food_classifier
    im, d = canvas(1600, 640, "Softmax classifier + safety gate on two real fridge-camera photos")
    cases = [(DISH, "Own photo: Buter Dal"), (BANANA, "Banana (new lighting)")]
    for i, (path, title) in enumerate(cases):
        pil = Image.open(path).convert("RGB")
        p = food_classifier.predict(pil)
        x = 40 + i * 790
        im.paste(fit(pil, 260, 200), (x, 100))
        d.text((x, 315), title, font=F(18, True), fill=INK)
        bx, bw = x + 290, 340
        for j, (name, prob) in enumerate(p.top3):
            y = 105 + j * 62
            d.text((bx, y), name, font=F(16, j == 0), fill=INK)
            d.rounded_rectangle((bx, y + 24, bx + bw, y + 46), 6, fill=(226, 232, 240))
            d.rounded_rectangle((bx, y + 24, bx + max(8, bw * prob), y + 46), 6, fill=C["purple"][0])
            d.text((bx + bw + 10, y + 35), f"{prob:.0%}", font=F(17, True), fill=INK, anchor="lm")
        c_ok = p.confidence >= 0.90
        s_ok = p.is_familiar
        y = 360
        for k, (txt, ok) in enumerate([(f"confidence {p.confidence:.0%}  (needs ≥ 90 %)", c_ok),
                                       (f"similarity {p.similarity:.2f}  (needs ≥ {p.similarity_threshold:.2f})", s_ok)]):
            col = C["green" if ok else "red"]
            d.rounded_rectangle((x, y + k * 56, x + 640, y + k * 56 + 44), 10, fill=col[1], outline=col[0], width=2)
            d.text((x + 16, y + k * 56 + 22), ("PASS  " if ok else "FAIL  ") + txt, font=F(19, True), fill=col[2], anchor="lm")
        trusted = c_ok and s_ok
        box(d, x, 490, 640, 90, ("LOCAL ANSWER: " + p.label) if trusted else "NOT SURE → ask Gemini",
            "no internet needed" if trusted else "safe: the local model never guesses", "green" if trusted else "orange",
            tsize=22, ssize=16)
    save(im, "m06_softmax_gate.png")


# ------------------------------------------------------------------ 7. MobileCLIP zero-shot freshness
def fig_clip(r_banana):
    from freshness_model import freshness_model as fm
    pil = bgr_to_pil(r_banana["enh"])
    img = fm._embed_image(pil)
    fresh, aging, spoiled = fm._build_prompts("banana", "fruits", "loose")
    T = np.vstack([fm._embed_prompt_group(g) for g in (fresh, aging, spoiled)])
    sims = (img @ T.T)[0]
    logits = sims * 85.0
    pr = np.exp(logits - logits.max())
    pr /= pr.sum()
    im, d = canvas(1600, 600, "MobileCLIP-S0: compares the photo with sentences (\"zero-shot\" = no training)")
    im.paste(fit(pil, 300, 230), (40, 150))
    d.text((190, 400), "photo → 512 numbers", font=F(17, True), fill=INK, anchor="ma")
    groups = [("fresh", fresh[0], "green"), ("aging", aging[0], "orange"), ("spoiled", spoiled[0], "red")]
    for i, (lab, sent, st) in enumerate(groups):
        y = 110 + i * 140
        box(d, 470, y, 560, 110, f"\"{sent}\"", f"+ {len((fresh, aging, spoiled)[i]) - 1} similar sentences → 512 numbers", st, tsize=17, ssize=15)
        arrow(d, (345, 265), (468, y + 55))
        arrow(d, (1030, y + 55), (1110, y + 55))
        d.text((1120, y + 40), f"similarity {sims[i]:.3f}", font=F(18), fill=INK, anchor="lm")
        bw = 300
        d.rounded_rectangle((1120, y + 62, 1120 + bw, y + 84), 6, fill=(226, 232, 240))
        d.rounded_rectangle((1120, y + 62, 1120 + max(8, bw * pr[i]), y + 84), 6, fill=C[st][0])
        d.text((1430, y + 73), f"{pr[i]:.0%}", font=F(18, True), fill=INK, anchor="lm")
    d.text((800, 545), "Small differences in similarity × 85 → softmax → probabilities for fresh / aging / spoiled",
           font=F(18), fill=MUTED, anchor="ma")
    save(im, "m07_mobileclip_zero_shot.png")
    return pr


# ------------------------------------------------------------------ 8. freshness blend + expiry
def fig_blend(pr, r_banana):
    neural = round(pr[0] * 94 + pr[1] * 58 + pr[2] * 12)
    blem = r_banana["ratios"][2]
    ocv = 94.0
    if blem > 0.15:
        ocv -= min(25.0, (blem - 0.15) * 60.0)
    ocv = round(ocv)
    final = round(0.65 * neural + 0.35 * ocv)
    days = max(1, round(7 * final / 100))
    im, d = canvas(1600, 560, f"From probabilities to an expiry date (real banana photo)")
    box(d, 40, 110, 420, 170, "AI score (MobileCLIP)",
        f"fresh {pr[0]:.0%}×94 + aging {pr[1]:.0%}×58\n+ spoiled {pr[2]:.0%}×12\n= {neural}", "purple", tsize=22, ssize=18)
    box(d, 40, 320, 420, 170, "Colour score (OpenCV)",
        f"94 − penalty for dark spots\n(dark spots {blem:.0%}, penalty starts at 15 %)\n= {ocv}", "gray", tsize=22, ssize=18)
    box(d, 560, 200, 400, 200, "Freshness", f"65 % × {neural} + 35 % × {ocv}\n= {final} / 100\n\nmold found → max 20", "green", tsize=26, ssize=19)
    box(d, 1060, 200, 500, 200, "Expiry date", f"fruit shelf life 7 days × {final} %\n≈ {days} days from today\n\nsafety limits: raw fish/meat ≤ 2 d,\ncooked food ≤ 3 d, mold → today",
        "orange", tsize=26, ssize=18)
    arrow(d, (460, 195), (560, 280))
    arrow(d, (460, 405), (560, 320))
    arrow(d, (960, 300), (1060, 300))
    save(im, "m08_freshness_to_expiry.png")


# ------------------------------------------------------------------ 9. Gemini
def fig_gemini():
    im, d = canvas(1600, 520, "Gemini (Google, cloud): the \"expert\" for hard photos")
    box(d, 40, 120, 330, 170, "Enhanced photo", "CLAHE + sharpened,\nmax 896 px wide\n(fewer tokens = cheaper)", "dark", tsize=22, ssize=17)
    box(d, 40, 320, 330, 150, "Text prompt", "OpenCV numbers, barcode,\nfoods already in fridge,\nnaming rules (Bangla)", "gray", tsize=22, ssize=17)
    box(d, 480, 170, 420, 250, "Gemini model cascade", "3.1-flash-lite → 3.5-flash-lite\n→ 3.5-flash → 3.6-flash → …\n\nif one model is busy or times out,\nthe next one is tried", "blue", tsize=23, ssize=18)
    arrow(d, (370, 205), (480, 260))
    arrow(d, (370, 395), (480, 340))
    box(d, 1010, 110, 550, 360, "Structured JSON answer",
        "is_food_detected: true / false\nitem_name: \"Kola (Banana)\"\nestimated_quantity: 3\ncategory: fruits\npackaging_state: loose\nprinted_expiry_date: (read by OCR)\nmold_or_rot_detected: false\nblemish_severity: 0–10",
        "teal", tsize=22, ssize=18)
    arrow(d, (900, 295), (1010, 295))
    save(im, "m09_gemini.png")


if __name__ == "__main__":
    fig_overview()
    r_dish = opencv_analysis(DISH)
    r_banana = opencv_analysis(BANANA)
    fig_opencv(r_banana)
    fig_blur(DISH)
    fig_dino(DISH)
    fig_embedding_map()
    fig_softmax()
    pr = fig_clip(r_banana)
    fig_blend(pr, r_banana)
    fig_gemini()
