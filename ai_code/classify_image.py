"""Demo: classify food photos with the local model (no internet, no Gemini).

Usage:
  python3 classify_image.py photo.jpg [more.jpg ...]
  python3 classify_image.py some_folder/
  python3 classify_image.py --watch [folder]   # live: classify every new photo as it arrives
                                               # (default folder: ../esp_code/usb_captures, filled by usb_bridge.py)
"""
import os
import sys
import time

from PIL import Image

from food_classifier import food_classifier
from train_food_classifier import LOCAL_MIN_CONFIDENCE

EXTS = (".jpg", ".jpeg", ".png", ".webp", ".bmp")


def collect(args: list[str]) -> list[str]:
    paths = []
    for a in args:
        if os.path.isdir(a):
            paths += sorted(os.path.join(a, f) for f in os.listdir(a) if f.lower().endswith(EXTS))
        else:
            paths.append(a)
    return paths


def watch(folder: str):
    print(f"Local food model: {food_classifier.num_classes} foods | trust threshold {LOCAL_MIN_CONFIDENCE:.2f}")
    print(f"Watching {os.path.abspath(folder)} — press INPUT twice on the fridge. Ctrl+C to stop.\n", flush=True)
    seen = set(collect([folder]))
    while True:
        new = [p for p in collect([folder]) if p not in seen]
        for p in new:
            time.sleep(0.3)  # let the bridge finish writing the file
            seen.add(p)
            show(p)
        time.sleep(0.5)


def show(p: str):
    t = time.perf_counter()
    with Image.open(p) as im:
        pred = food_classifier.predict(im)
    ms = (time.perf_counter() - t) * 1000
    if pred.is_trusted(LOCAL_MIN_CONFIDENCE):
        verdict = "LOCAL ✓ (Gemini not needed)"
    elif not pred.is_familiar:
        verdict = "UNFAMILIAR → would ask Gemini"
    else:
        verdict = "LOW CONFIDENCE → would ask Gemini"
    print(f"{os.path.basename(p)}  [{ms:.0f} ms]")
    for i, (name, prob) in enumerate(pred.top3, 1):
        print(f"   {i}. {name:<36} {prob:6.1%}")
    print(f"   category: {pred.category} | similarity {pred.similarity:.2f} "
          f"(needs ≥ {pred.similarity_threshold:.2f}) | {verdict}\n", flush=True)


def main():
    if sys.argv[1:2] == ["--watch"]:
        default = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "esp_code", "usb_captures")
        try:
            watch(sys.argv[2] if len(sys.argv) > 2 else default)
        except KeyboardInterrupt:
            print("stopped")
        return
    paths = collect(sys.argv[1:])
    if not paths:
        print(__doc__)
        sys.exit(1)
    print(f"Local food model: {food_classifier.num_classes} foods | trust threshold {LOCAL_MIN_CONFIDENCE:.2f}\n")
    for p in paths:
        show(p)


if __name__ == "__main__":
    main()
