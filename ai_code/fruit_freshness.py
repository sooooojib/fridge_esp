"""Learned fruit freshness (fresh / aging / spoiled), trained by train_fruit_freshness_robust.py.

v2 (robust) pipeline, shared by training and runtime:
  1. normalize_photo: gray-world white balance + auto-contrast, so dark / colour-cast fridge-camera
     photos look like normally exposed photos.
  2. fruit_box: crop to the fruit (pixels that differ from the border colour), so the background
     cannot decide the answer.
  3. Several views (full, fruit crop, centre crop) are scored and averaged. If the views disagree, or
     the averaged confidence is low, predict() returns None and the caller keeps the original method.

predict() also returns None for fruits without a learned model.
"""
import os
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image

from food_names import to_display

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_PATH = os.path.join(BASE_DIR, "models", "fruit_freshness", "fruit_freshness.npz")
STATES = ["fresh", "aging", "spoiled"]
SHARED_CATEGORIES = ("fruits", "firm_vegetables")  # produce only; never cooked food, fish or meat


# ---------------------------------------------------------------- image pipeline (shared with training)
def to_rgb_array(im: Image.Image, max_side: int = 512) -> np.ndarray:
    if im.format == "JPEG":
        im.draft("RGB", (max_side, max_side))
    im = im.convert("RGB")
    im.thumbnail((max_side, max_side), Image.Resampling.BILINEAR)
    return np.asarray(im, dtype=np.float32) / 255.0


def normalize_photo(a: np.ndarray) -> np.ndarray:
    """Gray-world white balance, then stretch brightness so the 1st..99th percentile spans 0..1."""
    mean = a.reshape(-1, 3).mean(0) + 1e-6
    gains = np.clip(mean.mean() / mean, 0.6, 1.8)
    a = np.clip(a * gains, 0, 1)
    lum = a @ np.array([0.299, 0.587, 0.114], np.float32)
    lo, hi = np.percentile(lum, 1), np.percentile(lum, 99)
    if hi - lo > 0.05:
        a = np.clip((a - lo) / (hi - lo), 0, 1)
    return a


def fruit_box(a: np.ndarray) -> tuple[int, int, int, int] | None:
    """Bounding box (x0, y0, x1, y1) of the object, found as pixels that differ from the border colours.

    Returns None when no clear object is found (e.g. the fruit fills the frame), so callers use the
    full image.
    """
    h, w = a.shape[:2]
    s = 128 / max(h, w)
    small = cv2.resize(a, (max(8, round(w * s)), max(8, round(h * s))), interpolation=cv2.INTER_AREA)
    lab = cv2.cvtColor(small, cv2.COLOR_RGB2Lab)
    sh, sw = lab.shape[:2]
    bw = max(2, round(0.06 * min(sh, sw)))
    border = np.concatenate([lab[:bw].reshape(-1, 3), lab[-bw:].reshape(-1, 3),
                             lab[:, :bw].reshape(-1, 3), lab[:, -bw:].reshape(-1, 3)])
    cv2.setRNGSeed(0)  # deterministic: the same photo must always get the same crop
    _, _, centers = cv2.kmeans(border.astype(np.float32), 3, None,
                               (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.1), 5,
                               cv2.KMEANS_PP_CENTERS)
    dist = np.min(np.linalg.norm(lab[:, :, None, :] - centers[None, None], axis=-1), axis=-1)
    mask = (dist > 18).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    n, lbl, stats, _ = cv2.connectedComponentsWithStats(mask)
    if n <= 1:
        return None
    i = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    area = stats[i, cv2.CC_STAT_AREA] / (sh * sw)
    if area < 0.03 or area > 0.85:
        return None
    x, y, bw_, bh_ = stats[i, :4]
    pad = 0.08
    x0, y0 = max(0, x - pad * bw_), max(0, y - pad * bh_)
    x1, y1 = min(sw, x + bw_ * (1 + pad)), min(sh, y + bh_ * (1 + pad))
    return int(x0 / s), int(y0 / s), int(x1 / s), int(y1 / s)


def crop(a: np.ndarray, box) -> np.ndarray:
    if box is None:
        return a
    x0, y0, x1, y1 = box
    return a[y0:y1, x0:x1]


def center_crop(a: np.ndarray, frac: float) -> np.ndarray:
    h, w = a.shape[:2]
    ch, cw = int(h * frac), int(w * frac)
    return a[(h - ch) // 2:(h - ch) // 2 + ch, (w - cw) // 2:(w - cw) // 2 + cw]


def runtime_views(a_raw: np.ndarray) -> list[np.ndarray]:
    """Views scored at runtime: full photo, fruit crop (if found), centre 70 % — all normalized."""
    a = normalize_photo(a_raw)
    views = [a, center_crop(a, 0.7)]
    box = fruit_box(a)
    if box is not None:
        views.append(normalize_photo(crop(a_raw, box)))
    return views


def to_pil(a: np.ndarray) -> Image.Image:
    return Image.fromarray((np.clip(a, 0, 1) * 255).astype(np.uint8))


def softmax_probs(E: np.ndarray, W: np.ndarray, b: np.ndarray, scale: float) -> np.ndarray:
    Z = E @ W * scale + b
    P = np.exp(Z - Z.max(-1, keepdims=True))
    return P / P.sum(-1, keepdims=True)


def combine_views(P: np.ndarray, min_conf: float, require_agreement: bool = True) -> tuple[np.ndarray, bool]:
    """Average the per-view probabilities; trusted only if views agree and confidence is high enough."""
    p = P.mean(0)
    agree = len(set(P.argmax(1))) == 1 or not require_agreement
    return p, bool(agree and p.max() >= min_conf)


# ---------------------------------------------------------------- runtime model
@dataclass
class FruitFreshness:
    p_fresh: float
    p_aging: float
    p_spoiled: float
    source: str  # "fruit:<name>"


class FruitFreshnessModel:
    def __init__(self, model_path: str = MODEL_PATH):
        self.model_path = model_path
        self._loaded = False

    def is_available(self) -> bool:
        return os.path.isfile(self.model_path)

    def _ensure_loaded(self):
        if self._loaded:
            return
        d = np.load(self.model_path, allow_pickle=False)
        from image_encoders import get_encoder
        self.encoder = get_encoder(str(d["encoder"]))
        self.scale = float(d["scale"])
        self.min_conf = float(d["min_conf"]) if "min_conf" in d else 0.0
        self.robust = bool(d["robust"]) if "robust" in d else False
        self.fruits = [str(f) for f in d["fruits"]]
        self.models = {f: (d[f"W_{i}"], d[f"b_{i}"]) for i, f in enumerate(self.fruits)}
        # shared model for produce without its own model, only if training showed it generalizes
        self.shared = (d["W_shared"], d["b_shared"]) if "W_shared" in d and bool(d["use_shared"]) else None
        self._loaded = True

    def predict(self, pil_img: Image.Image, item_name: str, category: str) -> FruitFreshness | None:
        if not self.is_available():
            return None
        self._ensure_loaded()
        name = to_display(item_name)
        if name in self.models:
            (W, b), source = self.models[name], f"fruit:{name}"
        elif self.shared is not None and self.robust and category in SHARED_CATEGORIES:
            (W, b), source = self.shared, "shared"
        else:
            return None
        if not self.robust:  # v1 model file: single full-image view
            p = softmax_probs(self.encoder.embed_image(pil_img), W, b, self.scale)
            return FruitFreshness(float(p[0]), float(p[1]), float(p[2]), f"fruit:{name}")
        views = runtime_views(to_rgb_array(pil_img))
        E = np.stack([self.encoder.embed_image(to_pil(v)) for v in views])
        p, trusted = combine_views(softmax_probs(E, W, b, self.scale), self.min_conf)
        if not trusted:
            return None  # views disagree or low confidence → caller keeps the original method
        return FruitFreshness(float(p[0]), float(p[1]), float(p[2]), source)


fruit_freshness = FruitFreshnessModel()
