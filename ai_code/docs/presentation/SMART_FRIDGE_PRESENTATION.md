# Smart Fridge with On-Device Food Recognition and Freshness Estimation

**An ESP32-S3 camera fridge that recognizes Bangladeshi foods, estimates freshness and predicts expiry dates.**

---

## 1. The Problem

- People forget what is in the fridge, and food spoils unnoticed.
- The first version sent **every photo to a cloud AI (Gemini)**:
  - it costs API quota and needs internet;
  - it handles **regional Bangladeshi foods** (shak, local fish, home-cooked dishes) poorly.
- Its freshness score was a hand-tuned method whose accuracy had **never been measured**.

**Goals**
1. A **local ML model** that recognizes common Bangladeshi foods on a normal CPU.
2. **Measure** freshness properly, and improve it where data allows.
3. Stay **safe**: when unsure, ask the cloud model rather than guess.

---

## 2. System Architecture

![System architecture](img/01_architecture.png)

| Part | Technology |
|---|---|
| Hardware | ESP32-S3, OV3660 camera (1280×720 JPEG), 2 buttons (INPUT / OUTPUT), LCD, buzzer, LED |
| Cloud | Supabase: Storage bucket for photos, Postgres tables for inventory and logs |
| AI worker | Python on a laptop: OpenCV, ONNX Runtime (CPU), NumPy, Gemini API |
| App | Flutter: shows inventory, freshness and expiry dates |

**Photo upload in today's demo: USB.** The ESP32 sends each photo over the USB cable to a small bridge program on the laptop (`esp_code/usb_bridge.py`), which uploads it to Supabase. The storage, AI worker and app are unchanged.
- **Why:** campus Wi-Fi is unreliable for the board, so USB keeps the live demo dependable.
- **Normal operation:** the board uploads directly over Wi-Fi. The firmware tries USB first and falls back to Wi-Fi automatically when no laptop answers.

---

## 3. What Happens to Each Photo

![Worker flow](img/02_worker_flow.png)

**Key idea: a cascade.** The cheap, fast, offline local model runs first. The expensive cloud model is used only for hard cases:
- packaged items (reading printed expiry dates),
- visible blemishes (mold check),
- unfamiliar or low-confidence images.

---

## 4. Example Run (an item the cloud model handled)

| Raw photo from the fridge camera | Identification (structured output) |
|---|---|
| ![Raw capture](../stage0_raw_capture.jpg) | ![Identification](../stage2_gemini_identification.png) |

![Freshness scorecard](../stage3_freshness_scorecard.png)

![Shelf life](../stage4_shelf_life_output.png)

---

## 5. ML Model 1: Food Recognizer

![Recognizer model](img/03_recognizer_model.png)

**Algorithm: transfer learning + linear classifier (linear probe)**
1. **Feature extractor:** DINOv2-small (Vision Transformer, Meta). It was pretrained by **self-supervised learning** on 142 M images. It is **frozen**: I don't change it.
2. Each photo → a **768-number embedding** (CLS token + mean patch token), L2-normalized.
3. **Classifier:** **multinomial logistic regression (softmax)** over 135 foods.
   - p(food | photo) = softmax(W·x + b)
   - Trained by minimizing **cross-entropy loss** with **gradient descent** (400 steps, learning rate 1.0, weight decay 10⁻⁴).
   - **Class-balanced**, so rare foods count as much as common ones.
4. **Safety gate:** answer locally only if confidence ≥ 0.90 **and** the photo is similar enough to that food's training photos (cosine similarity ≥ a calibrated threshold). Otherwise → Gemini.

Size: ≈103,000 learned parameters, 900 KB, **~20 ms per photo on a laptop CPU**, no GPU.

---

## 6. Training Data: 48,768 Images, 135 Foods

![Datasets](img/04_datasets.png)

- **131 own photos** from the fridge camera, labelled by hand (8 home-cooked dishes + pomegranate, flat bean, tomato, banana, milk).
- **7 public Bangladeshi datasets** (Mendeley Data, CC BY 4.0 / CC0): fish, fruits, vegetables, leafy greens (shak), dishes.
- Duplicate names merged (Brinjal = Eggplant, Red Amaranth = Lal Shak).
- All foods use **"Bangla (English)"** names, e.g. *Begun (Eggplant)*, *Ilish (Hilsa)*, *Lal Shak*. Gemini's answers go through the same name table, so the inventory stays consistent.

---

## 7. Choosing the Feature Extractor

![Encoder comparison](img/05_encoder_comparison.png)

Same data, same classifier; only the feature extractor changes. **DINOv2-small** won, especially on look-alike carps (Rui / Mrigel / Katla), at the same speed.

---

## 8. Recognition Results

![Recognition results](img/06_recognition_results.png)

| Own fridge photos (5-fold CV) | 28 fish species (unseen test photos) |
|---|---|
| ![Confusion own photos](img/07_confusion_own_photos.png) | ![Confusion fish](img/07_confusion_fish.png) |

- **98.7 %** on 9,727 unseen test photos; **98.3 %** on fish (remaining errors only between similar carps).
- The gate answers **85 %** of photos locally, with **~100 %** correct; the rest go to Gemini.
- **Unknown-food test:** 25 foods hidden from training, one at a time. Before calibration the gate wrongly accepted 16 % of them; after, **3.9 %**. With **every** food hidden in turn (the stricter test): **7.5 %**.

---

## 9. Real Fridge-Camera Test

![Camera test](img/08_camera_test.png)

- **Non-food** (sticky note, pipe, empty frame): all **rejected** ✅
- **Bananas:** top guess **correct** each time, but similarity 0.47–0.67 is below the 0.70 threshold, so they were sent to Gemini.
- **Lesson:** public photos (bright, single fruit, white background) look very different from fridge photos (dark, greenish, close-up). This is called **domain shift**. The model is *safe* (no wrong answers) but *too cautious*. **Fix:** more photos from my own camera, taken on different days.

---

## 10. ML Model 2: Freshness (fresh / aging / spoiled)

**Step 1: measure the original method.** MobileCLIP zero-shot text prompts + OpenCV colour score.
→ **28.6 %** on 3,615 graded fruit photos, which is **below chance level (33 %)**.

**Step 2: learn it from labelled data.** Same embeddings + softmax over 3 states. I then merged **3 public freshness datasets**: 14,015 photos, **16 fruits and vegetables**.

![Freshness data](img/09_freshness_data.png)

**A hidden shortcut:** in one dataset, fresh and spoiled fruit were often photographed on **different backgrounds**, so a model can "cheat" by looking at the background instead of the fruit.

---

## 11. Making Freshness Robust

![Normalization](img/10_normalization.png)

- **Normalize** every photo (white balance + auto-contrast) so dark fridge photos look normal.
- **Crop to the fruit** so the background can't decide.
- **Train on simulated fridge-camera photos** (dark, colour cast, noise, close-up).
- **Calibrate confidence**, and **abstain** when different crops of the same photo disagree. In that case the original method is used.

![Freshness results](img/11_freshness_results.png)

**Cross-dataset test:** train on 2 datasets, test on the 3rd (a new photographer, background and light).
- Within the same datasets: **98.5 %** (spoiled vs not).
- On a new dataset: **75.9 %**.

**Decision:** the learned freshness model stays **off** in the live fridge until it is validated on labelled photos from my own camera. Safety rules still apply: mold → expires today, raw fish/meat ≤ 2 days, leftovers ≤ 3 days.

---

## 12. What I Learned

1. **Public data alone fails on my camera** (domain shift). A small set of my own photos is essential.
2. **The feature extractor matters:** DINOv2 beat MobileCLIP, especially on fine-grained fish.
3. **Safety needs its own test:** the unknown-food test showed the first gate was too loose (16 % → 3.9 % on a sample; 7.5 % with every food hidden).
4. **A high accuracy number can mislead.** Freshness reached 98 % within datasets but 76 % on a new one, so testing on *different* data is essential.
5. **Measure the baseline:** the original freshness method was at chance level, and nobody knew until it was measured.

**Limitations:** my own photos are few and each dish was shot in one session, so 100 % on them is optimistic. The local model gives one label per photo. Public photos show whole market fish, not cut pieces or curry.

---

## 13. Future Work

![Future design](img/12_future_design.png)

1. **Collect fridge-camera photos on different days** (≥ 20 per food) with a fixed test day → retrain.
2. **Freshness from several signals:** time in the fridge (already recorded) + typical shelf life + camera + a cheap **gas sensor** (MQ-135) that detects spoilage before it is visible.
3. **Time-lapse data:** photograph items daily until they spoil, so each photo is labelled automatically by its day number.
4. **Object detection** (e.g. YOLO) for photos with several foods.
5. A **"not food"** class trained on rejected photos.

---

## 14. Summary

| | Result |
|---|---|
| Foods recognized | **135** Bangladeshi foods ("Bangla (English)" names) |
| Training data | **48,768** images (131 own + 7 public datasets) |
| Model | Frozen **DINOv2-small** + **softmax regression** + calibrated safety gate |
| Test accuracy | **98.7 %** (fish **98.3 %**) |
| Answered locally | **85 %**, ~**100 %** correct; rest → Gemini |
| Unknown foods wrongly accepted | **7.5 %** (every food hidden in turn; 25-food sample: 16 % → 3.9 %) |
| Speed | **~20 ms/photo**, laptop CPU, works offline |
| Freshness | original method 28.6 % (chance level) → learned 94.7 % within datasets / 76 % cross-dataset → kept off until validated |

**Reproduce:**
```bash
cd ai_code
python3 train_food_classifier.py          # train + evaluate the recognizer (reports/)
python3 compare_encoders.py               # feature extractor comparison
python3 train_freshness_multi.py          # freshness: 3 datasets + cross-dataset test
python3 classify_image.py photo.jpg       # live demo: top-3 foods + gate decision
```

Detailed reports: `ai_code/reports/` · One-page summary: `ai_code/ML_MODEL_SUMMARY.md`
