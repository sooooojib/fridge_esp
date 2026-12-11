"""Local food recognizer: frozen image encoder embedding + trained linear classifier.

The model file is produced by train_food_classifier.py and records which encoder it was
trained with (DINOv2-small by default; older files without that field use MobileCLIP-S0
through the freshness model). At runtime a photo is embedded with that same encoder,
then scored by a softmax classifier over all known foods.

Two safety checks decide whether the local answer can be trusted:
  * confidence  - softmax probability of the top class (>= LOCAL_MIN_CONFIDENCE)
  * familiarity - cosine similarity between the photo and the closest prototype
                  (mean embedding per class and data source) of the predicted
                  class must reach that prototype's calibrated threshold.
                  This catches hands, empty frames and foods the model never saw,
                  which a closed-set classifier would otherwise label confidently.
"""
import os
from dataclasses import dataclass, field

import numpy as np
from PIL import Image

from freshness_model import freshness_model

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_PATH = os.path.join(BASE_DIR, "models", "food_classifier", "food_classifier.npz")


@dataclass
class FoodPrediction:
    label: str
    confidence: float
    similarity: float
    similarity_threshold: float
    category: str
    packaging_state: str
    top3: list[tuple[str, float]] = field(default_factory=list)

    @property
    def is_familiar(self) -> bool:
        return self.similarity >= self.similarity_threshold

    def is_trusted(self, min_confidence: float) -> bool:
        return self.confidence >= min_confidence and self.is_familiar

    def describe(self) -> str:
        alts = ", ".join(f"{n} {p:.2f}" for n, p in self.top3)
        return (
            f"{self.label} (conf {self.confidence:.2f}, similarity {self.similarity:.2f}"
            f"/{self.similarity_threshold:.2f}) | top-3: {alts}"
        )


class LocalFoodClassifier:
    def __init__(self, model_path: str = MODEL_PATH):
        self.model_path = model_path
        self._loaded = False

    def is_available(self) -> bool:
        return os.path.isfile(self.model_path)

    def _ensure_loaded(self):
        if self._loaded:
            return
        if not self.is_available():
            raise FileNotFoundError(
                f"Food classifier not found at {self.model_path}. Run train_food_classifier.py first."
            )
        d = np.load(self.model_path, allow_pickle=False)
        self.encoder_name = str(d["encoder"]) if "encoder" in d.files else "mobileclip_s0_legacy"
        self._encoder = None
        if self.encoder_name != "mobileclip_s0_legacy":
            from image_encoders import get_encoder
            self._encoder = get_encoder(self.encoder_name)
        self.W = d["W"].astype(np.float32)
        self.b = d["b"].astype(np.float32)
        self.scale = float(d["scale"])
        self.classes = [str(c) for c in d["classes"]]
        self.categories = [str(c) for c in d["categories"]]
        self.packaging = [str(c) for c in d["packaging"]]
        self.prototypes = d["prototypes"].astype(np.float32)
        self.prototype_class = d["prototype_class"].astype(np.int32)
        self.prototype_thresholds = d["prototype_thresholds"].astype(np.float32)
        self._loaded = True

    @property
    def num_classes(self) -> int:
        self._ensure_loaded()
        return len(self.classes)

    def predict_embedding(self, emb: np.ndarray) -> FoodPrediction:
        self._ensure_loaded()
        emb = emb.reshape(-1).astype(np.float32)
        logits = emb @ self.W * self.scale + self.b
        probs = np.exp(logits - logits.max())
        probs /= probs.sum()
        order = np.argsort(-probs)[:3]
        i = int(order[0])
        # Closest prototype relative to its own threshold decides familiarity
        k = np.where(self.prototype_class == i)[0]
        sims = self.prototypes[k] @ emb
        best = int(np.argmax(sims - self.prototype_thresholds[k]))
        return FoodPrediction(
            label=self.classes[i],
            confidence=float(probs[i]),
            similarity=float(sims[best]),
            similarity_threshold=float(self.prototype_thresholds[k][best]),
            category=self.categories[i],
            packaging_state=self.packaging[i],
            top3=[(self.classes[j], float(probs[j])) for j in order],
        )

    def embed(self, pil_img: Image.Image) -> np.ndarray:
        self._ensure_loaded()
        if self._encoder is None:  # legacy MobileCLIP-S0 model file
            return freshness_model._embed_image(pil_img.convert("RGB"))
        return self._encoder.embed_image(pil_img)

    def predict(self, pil_img: Image.Image) -> FoodPrediction:
        return self.predict_embedding(self.embed(pil_img))


food_classifier = LocalFoodClassifier()
