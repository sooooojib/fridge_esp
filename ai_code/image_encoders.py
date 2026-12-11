"""Image feature extractors (encoders) shared by training, comparison and the live worker.

Using one implementation everywhere guarantees that photos are preprocessed exactly the
same way at training time and at prediction time.
"""
import os

import numpy as np
import onnxruntime as ort
from PIL import Image

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENC_DIR = os.path.join(BASE_DIR, "models", "encoders")

ENCODERS = {
    "mobileclip_s0": {"repo": None, "local": os.path.join(BASE_DIR, "models", "mobileclip_s0", "onnx", "vision_model.onnx"),
                      "file": "onnx/vision_model.onnx", "size": 256, "crop": 256, "mean": None, "std": None,
                      "kind": "clip", "license": "Apple ML Research"},
    "mobileclip_s2": {"repo": "Xenova/mobileclip_s2", "file": "onnx/vision_model.onnx",
                      "size": 256, "crop": 256, "mean": None, "std": None, "kind": "clip", "license": "Apple ML Research"},
    "dinov2_small": {"repo": "Xenova/dinov2-small", "file": "onnx/model.onnx",
                     "size": 256, "crop": 224, "mean": [0.485, 0.456, 0.406], "std": [0.229, 0.224, 0.225],
                     "kind": "dino", "license": "Apache 2.0"},
}


class Encoder:
    def __init__(self, name: str):
        if name not in ENCODERS:
            raise ValueError(f"Unknown encoder '{name}'. Options: {list(ENCODERS)}")
        self.name = name
        self.cfg = c = ENCODERS[name]
        path = c.get("local") or os.path.join(ENC_DIR, name, c["file"])
        if not os.path.isfile(path):  # download once; afterwards works fully offline
            from huggingface_hub import hf_hub_download
            path = hf_hub_download(c["repo"], c["file"], local_dir=os.path.join(ENC_DIR, name))
        self.sess = ort.InferenceSession(path, providers=["CPUExecutionProvider"])
        self.input = self.sess.get_inputs()[0].name
        self.outputs = [o.name for o in self.sess.get_outputs()]

    def preprocess(self, im: Image.Image) -> np.ndarray:
        c = self.cfg
        if im.format == "JPEG":
            im.draft("RGB", (c["size"] * 2, c["size"] * 2))  # fast JPEG decode at reduced size
        im = im.convert("RGB")
        w, h = im.size
        s = c["size"] / min(w, h)
        im = im.resize((max(1, round(w * s)), max(1, round(h * s))), Image.Resampling.BICUBIC)
        w, h = im.size
        left, top = (w - c["crop"]) // 2, (h - c["crop"]) // 2
        arr = np.asarray(im.crop((left, top, left + c["crop"], top + c["crop"])), dtype=np.float32) / 255.0
        if c["mean"]:
            arr = (arr - np.array(c["mean"], np.float32)) / np.array(c["std"], np.float32)
        return np.transpose(arr, (2, 0, 1))[None]

    def embed_array(self, x: np.ndarray) -> np.ndarray:
        if self.cfg["kind"] == "clip":
            out = self.sess.run(["image_embeds"], {self.input: x})[0][0]
        else:  # DINOv2: CLS token + mean patch token (standard linear-probe features)
            hidden = self.sess.run([self.outputs[0]], {self.input: x})[0][0]
            out = np.concatenate([hidden[0], hidden[1:].mean(0)])
        return (out / np.linalg.norm(out)).astype(np.float32)

    def embed_image(self, im: Image.Image) -> np.ndarray:
        return self.embed_array(self.preprocess(im))

    def embed_path(self, path: str) -> np.ndarray:
        with Image.open(path) as im:
            return self.embed_image(im)


_cache: dict[str, Encoder] = {}


def get_encoder(name: str) -> Encoder:
    if name not in _cache:
        _cache[name] = Encoder(name)
    return _cache[name]
