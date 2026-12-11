# Smart Fridge — Local Food Recognition and Fruit Freshness Models

## 1. Problem
The smart fridge camera (ESP32-S3, OV3660) photographs each item placed in the fridge. Previously:
- every photo went to a cloud vision-language model (Gemini) to identify the food, which costs API quota, needs internet, and handles regional Bangladeshi foods and home-cooked dishes poorly;
- freshness came from a hand-tuned zero-shot method whose accuracy had never been measured.

**Goals:**
1. A local model that identifies common Bangladeshi foods on a CPU and sends hard cases to Gemini.
2. A *measured*, learned freshness model where labelled data exists.

## 2. Method: transfer learning with a safety gate
| Stage | What it does | Trained? |
|---|---|---|
| Feature extractor | Pretrained **DINOv2-small** (Meta, ViT-S/14, ONNX) turns each image into a 768-d embedding (CLS + mean patch token) | Frozen |
| Food classifier | **Class-balanced multinomial logistic regression** (softmax) on the L2-normalised embeddings, 135 foods | Trained (≈1 min on a laptop CPU) |
| Safety gate | Use the local answer only if confidence ≥ 0.90 **and** the image is *familiar* (cosine similarity to a prototype of the predicted food — one mean embedding per food and data source — above a calibrated threshold, floor 0.70). Otherwise fall back to Gemini. | Calibrated with an open-set test |
| Fruit freshness | Same embeddings → per-fruit softmax over **fresh / aging / spoiled** (7 fruits); replaces the zero-shot score inside the existing freshness blend | Trained |

**Choosing the feature extractor.** Three encoders were compared on the same 6,777-image subset with the same classifier (`reports/encoder_comparison.md`):

| Encoder | Overall | Carps only | Own photos | Speed (CPU) |
|---|---|---|---|---|
| MobileCLIP-S0 (original) | 96.1 % | 89.4 % | 99 % | 17 ms |
| MobileCLIP-S2 | 97.6 % | 90.7 % | 99 % | 54 ms |
| **DINOv2-small (chosen)** | **98.4 %** | **94.9 %** | **100 %** | **20 ms** |

DINOv2's self-supervised features are strongest on fine-grained differences (e.g. look-alike carps) at the same speed. It is licensed Apache 2.0.

**Why this design?** About 48k images are too few to train a deep network from scratch. A frozen embedding plus a linear classifier is fast, needs no GPU, and is hard to overfit (≈100k learned parameters). Gemini is still used for packaged items (expiry-date OCR), visible blemishes (mold check), unfamiliar images and low-confidence predictions.

## 3. Data: 48,768 images, 135 foods
| Source | Images | Content |
|---|---|---|
| Own fridge-camera photos (manual labels) | 131 | 8 home-cooked dishes + pomegranate (Bedana), flat bean (Shim), tomato, banana, milk |
| FreshWaterFishBD-28 | 31,606 | 28 fish species |
| Bangladeshi Fruit Dataset (raw images) | 5,470 | 7 fruits |
| Bangladeshi Vegetable Image Dataset | 4,319 | 12 vegetables |
| Bangladeshi Fruit Grade | 3,615 | 7 fruits × 3 quality grades (also used as freshness labels) |
| BanglaVegNet | 1,877 | 42 vegetables |
| BD-Food33 | 1,211 | 33 dishes |
| BanglaShak | 539 | 17 leafy greens |

All public datasets are from Mendeley Data under CC BY 4.0 or CC0 (full citations are in `reports/food_classifier_report.md`). Duplicate names were merged (e.g. Brinjal = Eggplant, Red Amaranth = Lal Shak). Every food is shown in Bangladeshi style, **"Bangla (English)"** (e.g. *Begun (Eggplant)*, *Ilish (Hilsa)*), via `food_names.py`. Gemini's answers go through the same name table, so a food always gets one inventory name.

## 4. Results — food recognition
| Evaluation | Result |
|---|---|
| Public held-out set (9,727 unseen images, 80/20 split) | **98.7 %** accuracy |
| Answers the gate accepts (85 % of images) | **100.0 %** correct (≥ 99.99 %); the other 15 % go to Gemini |
| Fish species (28 classes) | **98.3 %**. Remaining errors are between similar carps; fish is never confused with non-fish |
| Own fridge photos, 5-fold CV | own photos only: 98 % (2 confidently wrong) → with public data: **100 %** (0 wrong) |
| Foods never seen in training | 25-food sample: 16 % wrongly accepted before calibration → **3.9 %** after. Full test (**every** food hidden in turn): **7.5 %**; the rest go to Gemini |
| Non-food test images (4) | All rejected → Gemini |

## 5. Results — fruit freshness (learned vs original method, same 3,615 photos)
| | **Learned model** | Original zero-shot method |
|---|---|---|
| Accuracy (fresh / aging / spoiled; chance = 33 %) | **89.0 %** | 28.6 % |
| Fresh ↔ spoiled confusions | **0.2 %** | 20.8 % |
| Freshness score error (MAE, 0–100 scale) | **4.3 points** | 34.7 points |
| Spoiled fruit detected | **94.3 %** | 82.5 % |

Per fruit (5-fold CV): Boroi 97 %, Pepe 93 %, Apel 91 %, Aam 90 %, Kola 90 %, Tomato 87 %, Lotkon 80 %. A single shared model did **not** generalise to unseen fruits (leave-one-fruit-out 52.5 %), so other fruits keep the original method. Details: `reports/fruit_freshness_report.md`.

**Real-camera check, now disabled by default.** Three fridge-camera photos of the *same* banana bunch, taken within one minute, received three different confident verdicts (spoiled 0.90 / fresh 1.00 / aging 1.00; the human label is aging). The dataset result therefore does not transfer to the fridge camera yet, most likely because of the background shortcut and the lighting gap. The worker now uses the original method by default (`USE_LEARNED_FRUIT_FRESHNESS=1` re-enables the learned model) until it is validated on labelled fridge photos. In the same test, the recognizer rejected 3/3 non-food photos. It ranked the bananas correctly (top-1) but sent them to Gemini as unfamiliar, so it was too cautious but never wrong.

**More data and a cross-dataset test (v3, `reports/freshness_multi_report.md`).** Three freshness datasets were merged: Fruit Grade, AgriFreshNET and Fresh & Rotten Fruits, giving 14,015 photos and **16 fruits and vegetables**. Photos were normalized (white balance + auto-contrast) and training added simulated fridge-camera views.

| Test | Result |
|---|---|
| 5-fold CV, clean photos | **94.7 %** (spoiled vs not: 98.4 %) |
| 5-fold CV, simulated fridge camera, with abstain rule | **91.6 %** on the 74 % of photos it answers |
| **Cross-dataset** (train on other datasets, test on an unseen one) | spoiled vs not: **75.9 %** (vs 98.5 % within the same dataset) |
| Fresh market apples called spoiled | v1 82 / 150 → v3 24 / 150 |
| Fridge photos of the same banana bunch | now consistent (3 × "fresh"), but the human label is "aging" |

The key lesson: within-dataset accuracy (≈ 98 %) overstates real-world accuracy (≈ 76 % on a new photographer's photos). The model partly learns each dataset's look, and each dataset defines "aging" differently. The learned freshness model therefore stays **off by default**. The fridge uses the original method plus time-based limits until the model is validated on labelled fridge photos.

## 6. Key findings
1. **Public data alone fails on fridge photos** (domain gap: colour cast, close-up framing). A small set of own photos is essential. Adding public data removes confidently-wrong answers on own photos.
2. **The encoder matters.** DINOv2-small beat MobileCLIP-S0/S2, especially on fine-grained fish.
3. **Safety needs its own test.** An open-set evaluation showed the first gate accepted 16 % of never-seen foods. Recalibration reduced this to 3.9 % on that sample (7.5 % when every food is hidden in turn).
4. **The original freshness score was at chance level** on graded fruit photos. A learned model reaches 89 % where labels exist.

## 7. Limitations
- **Own-photo accuracy is optimistic.** Each dish was photographed in a single session, so the CV folds share the same container and lighting. A different-day test set is needed.
- **The random split on public data** may be inflated by several shots of the same item.
- **Fruit-grade photos** were often taken on different backgrounds per grade, so the freshness model may partly use the background. It is not yet validated on fridge photos of ageing fruit.
- **Fish data shows whole market fish**, not cut pieces or cooked curry.
- **Freshness of cooked food and raw fish/meat** is often invisible. Time-based safety caps (3 days / 2 days) remain in force.

## 8. Next steps
1. Collect fridge-camera photos on different days (≥ 20 per food) and keep a fixed held-out test day.
2. **Freshness from more than the photo.** Combine (a) days since the item was added (the fridge already records it) with typical shelf life, (b) the camera, and (c) a gas sensor (MQ-135/MQ-3 on the ESP32), which detects spoilage gases before damage is visible.
3. Fridge time-lapse photos (one photo per day until spoiled) as self-labelled freshness data from the real camera.
4. Add a "not food" class from rejected captures.

## 9. Reproduce
```bash
cd ai_code
python3 compare_encoders.py               # encoder comparison (~15 min)
python3 train_food_classifier.py          # food recognizer: evaluate + report + save model
python3 train_fruit_freshness.py          # fruit freshness: evaluate vs original + save model
python3 classify_image.py some_photo.jpg  # live demo: top-3 foods + gate decision (~20 ms/image)
```
The worker uses the food recognizer automatically. Switches: `USE_LOCAL_CLASSIFIER=0` (Gemini only), `USE_LEARNED_FRUIT_FRESHNESS=1` (enable the learned fruit freshness model; off by default). The previous MobileCLIP-S0 recognizer is kept as `models/food_classifier/food_classifier_mobileclip_s0_backup.npz`.
