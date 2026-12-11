import os
from dataclasses import dataclass
from datetime import datetime
import numpy as np
import onnxruntime as ort
from PIL import Image
from tokenizers import Tokenizer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_DIR = os.path.join(BASE_DIR, "models", "mobileclip_s0")

# Calibrated CLIP softmax temperature for 3-tier freshness (fresh / aging / spoiled)
LOGIT_SCALE = 85.0


@dataclass
class FreshnessPrediction:
    score: int
    neural_score: int
    opencv_score: int
    summary: str


class LocalFreshnessModel:
    """Model 2: Dedicated MobileCLIP-S0 (ONNX) + OpenCV CIELAB freshness predictor."""

    def __init__(self, model_dir: str = MODEL_DIR):
        self.model_dir = model_dir
        self._vision_sess: ort.InferenceSession | None = None
        self._text_sess: ort.InferenceSession | None = None
        self._tokenizer: Tokenizer | None = None

    def _ensure_loaded(self):
        if self._vision_sess is not None:
            return
        vision_path = os.path.join(self.model_dir, "onnx", "vision_model.onnx")
        text_path = os.path.join(self.model_dir, "onnx", "text_model.onnx")
        tok_path = os.path.join(self.model_dir, "tokenizer.json")
        if not (os.path.isfile(vision_path) and os.path.isfile(text_path) and os.path.isfile(tok_path)):
            raise FileNotFoundError(
                f"MobileCLIP-S0 ONNX files not found in {self.model_dir}"
            )

        self._tokenizer = Tokenizer.from_file(tok_path)
        self._tokenizer.enable_padding(length=77, pad_id=0)
        self._tokenizer.enable_truncation(max_length=77)
        self._vision_sess = ort.InferenceSession(vision_path, providers=["CPUExecutionProvider"])
        self._text_sess = ort.InferenceSession(text_path, providers=["CPUExecutionProvider"])

    def _embed_image(self, pil_img: Image.Image) -> np.ndarray:
        self._ensure_loaded()
        w, h = pil_img.size
        scale = 256.0 / min(w, h)
        nw, nh = int(round(w * scale)), int(round(h * scale))
        resized = pil_img.resize((nw, nh), Image.Resampling.BICUBIC)
        left, top = (nw - 256) // 2, (nh - 256) // 2
        cropped = resized.crop((left, top, left + 256, top + 256)).convert("RGB")
        arr = np.asarray(cropped, dtype=np.float32) / 255.0
        arr = np.transpose(arr, (2, 0, 1))[None, ...]
        emb = self._vision_sess.run(["image_embeds"], {"pixel_values": arr})[0]
        return emb / np.linalg.norm(emb, axis=-1, keepdims=True)

    def _embed_prompt_group(self, prompts: list[str]) -> np.ndarray:
        self._ensure_loaded()
        encs = self._tokenizer.encode_batch(prompts)
        ids = np.array([e.ids for e in encs], dtype=np.int64)
        emb = self._text_sess.run(["text_embeds"], {"input_ids": ids})[0]
        emb = emb / np.linalg.norm(emb, axis=-1, keepdims=True)
        mean_emb = emb.mean(axis=0, keepdims=True)
        return mean_emb / np.linalg.norm(mean_emb, axis=-1, keepdims=True)

    @staticmethod
    def _build_prompts(item_name: str, category: str, packaging_state: str) -> tuple[list[str], list[str], list[str]]:
        if packaging_state == "sealed_package" or category == "condiments_jars":
            return (
                [
                    f"a photo of a clean intact undamaged sealed {item_name} package",
                    f"a well-preserved {item_name} container in good condition",
                ],
                [
                    f"a photo of a slightly dented or worn {item_name} package",
                    f"an old dusty {item_name} bottle or carton",
                ],
                [
                    f"a photo of a swollen leaking damaged moldy {item_name} package",
                    f"a dirty spoiled broken {item_name} container",
                ],
            )
        if category == "leafy_greens":
            return (
                [
                    f"a close-up photo of fresh crisp vibrant green {item_name} leaves",
                    f"healthy hydrated fresh {item_name} greens",
                ],
                [
                    f"a photo of slightly wilted dull {item_name} leaves",
                    f"aging {item_name} starting to turn yellow",
                ],
                [
                    f"a photo of rotten slimy yellowed decaying {item_name}",
                    f"spoiled moldy brown {item_name} leaves",
                ],
            )
        if category in ("cooked_leftovers", "raw_meat_fish"):
            return (
                [
                    f"a photo of fresh clean well-preserved {item_name}",
                    f"fresh appetizing {item_name} safe to eat",
                ],
                [
                    f"a photo of leftover {item_name} starting to dry out",
                    f"day-old {item_name} losing freshness",
                ],
                [
                    f"a photo of spoiled moldy slimy rotten {item_name}",
                    f"decaying discolored {item_name} unsafe to eat",
                ],
            )
        return (
            [
                f"a close-up photo of fresh healthy firm {item_name}",
                f"fresh unblemished ripe {item_name} in good condition",
                f"clean crisp {item_name} ready to eat",
            ],
            [
                f"a photo of slightly old aging {item_name} losing freshness",
                f"slightly soft wrinkled or dull {item_name}",
            ],
            [
                f"a photo of rotten moldy bruised decaying {item_name}",
                f"spoiled {item_name} with dark rot spots or mold",
                f"shriveled decaying {item_name} unsafe to eat",
            ],
        )

    @staticmethod
    def _compute_opencv_physical_score(category: str, metrics: dict, blemish_severity: int) -> int:
        score = 94.0 - (blemish_severity * 4.5)
        yellow_ratio = metrics.get("yellow_ratio", 0.0)
        blemish_ratio = metrics.get("blemish_ratio", 0.0)

        if category == "leafy_greens":
            if yellow_ratio > 0.30:
                score -= min(30.0, (yellow_ratio - 0.30) * 65.0)
            if blemish_ratio > 0.15:
                score -= min(25.0, (blemish_ratio - 0.15) * 60.0)
        elif category in ("fruits", "firm_vegetables"):
            if blemish_ratio > 0.15:
                score -= min(25.0, (blemish_ratio - 0.15) * 60.0)
        else:
            if blemish_ratio > 0.25:
                score -= min(15.0, (blemish_ratio - 0.25) * 40.0)

        return max(1, min(100, round(score)))

    @staticmethod
    def _ocr_expiry_freshness(printed_expiry_date: str | None, today_dt: datetime) -> int | None:
        if not printed_expiry_date:
            return None
        try:
            parsed = datetime.strptime(printed_expiry_date, "%Y-%m-%d")
            days_left = (parsed.date() - today_dt.date()).days
            if days_left < -30 or days_left > 3650:
                return None
            if days_left <= 0:
                return 10
            if days_left <= 2:
                return 45 + (days_left * 10)
            if days_left <= 7:
                return 68 + ((days_left - 2) * 4)
            return min(98, 88 + min(10, days_left - 7))
        except ValueError:
            return None

    def predict(
        self,
        pil_img: Image.Image,
        item_name: str,
        category: str,
        packaging_state: str,
        metrics: dict,
        mold_or_rot_detected: bool,
        blemish_severity: int,
        printed_expiry_date: str | None,
        today_dt: datetime,
        learned_states: tuple[float, float, float] | None = None,
        learned_source: str = "",
    ) -> FreshnessPrediction:
        """Predict deterministic freshness score (1-100) using MobileCLIP-S0 + OpenCV CIELAB.

        learned_states: optional (p_fresh, p_aging, p_spoiled) from the trained fruit freshness model
        (fruit_freshness.py). When given, it replaces the zero-shot text-prompt probabilities; the
        OpenCV blend and the mold/blemish safety cap are applied exactly as before.
        """
        opencv_score = self._compute_opencv_physical_score(category, metrics, blemish_severity)

        # Sealed packages with valid printed EXP date use remaining days directly
        if packaging_state == "sealed_package":
            ocr_score = self._ocr_expiry_freshness(printed_expiry_date, today_dt)
            if ocr_score is not None:
                final = 10 if mold_or_rot_detected else ocr_score
                return FreshnessPrediction(
                    score=final,
                    neural_score=ocr_score,
                    opencv_score=opencv_score,
                    summary=f"OCR-calibrated sealed freshness ({final}%)",
                )

        if learned_states is not None:
            p_fresh, p_aging, p_spoiled = learned_states
            method = f"Learned fruit model[{learned_source}]"
        else:
            fresh_p, aging_p, spoiled_p = self._build_prompts(item_name, category, packaging_state)
            img_emb = self._embed_image(pil_img)
            proto = np.vstack([
                self._embed_prompt_group(fresh_p),
                self._embed_prompt_group(aging_p),
                self._embed_prompt_group(spoiled_p),
            ])
            sims = (img_emb @ proto.T)[0]
            logits = sims * LOGIT_SCALE
            probs = np.exp(logits - logits.max())
            probs /= probs.sum()
            p_fresh, p_aging, p_spoiled = float(probs[0]), float(probs[1]), float(probs[2])
            method = "MobileCLIP-S0 zero-shot"
        neural_score = round(p_fresh * 94.0 + p_aging * 58.0 + p_spoiled * 12.0)

        blended = (0.65 * neural_score) + (0.35 * opencv_score)
        if mold_or_rot_detected or blemish_severity >= 7:
            blended = min(blended, 20.0)
        # A trained model that is confident the fruit is spoiled counts as rot evidence too
        if learned_states is not None and p_spoiled >= 0.80:
            blended = min(blended, 20.0)

        final_score = max(1, min(100, round(blended)))
        return FreshnessPrediction(
            score=final_score,
            neural_score=max(1, min(100, neural_score)),
            opencv_score=opencv_score,
            summary=(
                f"{method}(fresh={p_fresh:.2f}, aging={p_aging:.2f}, spoiled={p_spoiled:.2f}) "
                f"+ OpenCV({opencv_score}%)"
            ),
        )


freshness_model = LocalFreshnessModel()
