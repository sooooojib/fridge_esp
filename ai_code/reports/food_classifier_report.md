# Local Food Recognizer — Evaluation Report
_Generated 2026-12-07 11:10 by `train_food_classifier.py`_

## Summary
- **Classes:** 135 foods · **Training images:** 48,774 (48,637 public + 137 own fridge-camera photos)
- **Public held-out accuracy:** 98.7% on 9,727 unseen photos
- **Own-photo accuracy (5-fold CV):** 98.5% — see limitations, this is optimistic
- **Trusted answers** (confidence ≥ 0.90 and familiar): 84.5% of photos, of which 100.0% correct. Everything else falls back to Gemini.

## Method
1. **Feature extraction (frozen):** each image → 768-d embedding (CLS + mean patch token) from the pretrained DINOv2 ViT-S/14 encoder (Meta, Apache 2.0; chosen by the comparison in `encoder_comparison.md`), run with ONNX on CPU.
2. **Classifier (trained):** class-balanced multinomial logistic regression (softmax) on the L2-normalised embeddings; logit scale 30, 400 full-batch gradient steps, weight decay 0.0001.
3. **Safety gate:** the local answer is used only if softmax confidence ≥ 0.90 **and** the image is *familiar*: its cosine similarity to one of the predicted class's prototypes (mean embedding per class and data source) reaches that prototype's threshold (1st percentile of its training images − 0.0, floor 0.7). Otherwise the worker falls back to Gemini.

## Data
| Dataset | Images | License |
|---|---|---|
| Own fridge-camera photos (Supabase `training_dataset_logs`) | 137 | own |
| [A Comprehensive Image Dataset of Vegetables Grown in Bangladesh (BanglaVegNet)](https://data.mendeley.com/datasets/rtx9ngb68j) | 1,877 | CC BY 4.0 |
| [BanglaShak: A Bangladeshi Leafy Vegetable Image Dataset](https://data.mendeley.com/datasets/f8v5skgdkt) | 539 | CC BY 4.0 |
| [BD-Food33: A 1.2K Image Dataset of 33 Bangladeshi Local Food Categories](https://data.mendeley.com/datasets/8wt48bjmx3) | 1,211 | CC0 1.0 |
| [Vegetable Image Dataset for Classification Models: A Bangladeshi Perspective](https://data.mendeley.com/datasets/b9rvg4f2st) | 4,319 | CC BY 4.0 |
| [Bangladeshi Fruit Dataset: Seven Native Species (raw images only)](https://data.mendeley.com/datasets/rtxr9djhhg) | 5,470 | CC BY 4.0 |
| [Bangladeshi Fruit Grade classification](https://data.mendeley.com/datasets/bp9fczshw5) | 3,615 | CC BY 4.0 |
| [FreshWaterFishBD-28: A Dataset of 28 Freshwater Fish Species in Bangladesh](https://data.mendeley.com/datasets/97vrvc5bf2) | 31,606 | CC BY 4.0 |

## Results
### 1. Own fridge-camera photos — effect of adding public data (5-fold CV)
| Training data | Accuracy | Confident (≥0.90) | Accuracy when confident | Confident but wrong | Handled locally (confident + familiar) | Wrong among local |
|---|---|---|---|---|---|---|
| Own photos only | 99.3% | 98.5% | 99.3% | 1 | 78.1% | 0 |
| Own + public (without fish) | 98.5% | 90.5% | 100.0% | 0 | 78.1% | 0 |
| Own + all public datasets | 98.5% | 89.1% | 100.0% | 0 | 76.6% | 0 |

Remaining errors (all public data): Kola (Banana) → Kacha Kola (Plantain) (1), Kola (Banana) → Olkopi (Kohlrabi) (1)

![Own photo confusion matrix](confusion_own_photos.png)

### 2. Public datasets — 80/20 held-out split
| Dataset | Held-out accuracy |
|---|---|
| banglavegnet | 98.4% |
| banglashak | 97.5% |
| bdfood33 | 99.0% |
| bdveg12 | 100.0% |
| bdfruit7 | 100.0% |
| fruitgrade | 99.5% |
| freshwaterfishbd28 | 98.3% |

- Confident answers: 91.3% of photos, 100.0% correct
- Weakest classes: Bandhakopi (Cabbage) 66.7% (n=6), Bhapa Pitha 85.7% (n=7), Kolmi Shak (Water Spinach) 90.0% (n=10), Rui (Rohu) 91.7% (n=687), Pui Shak (Malabar Spinach) 92.3% (n=13), Shami Kabab 92.3% (n=13), Grass Carp 94.0% (n=67), Mrigel (Mrigal Carp) 96.0% (n=446), Taki (Spotted Snakehead) 97.7% (n=440), Carpio (Common Carp) 98.2% (n=113)
- Most common confusions: Rui (Rohu) → Kalibaus (Orange-fin Labeo) (19), Rui (Rohu) → Grass Carp (16), Mrigel (Mrigal Carp) → Grass Carp (14), Rui (Rohu) → Mrigel (Mrigal Carp) (8), Rui (Rohu) → Carpio (Common Carp) (7), Taki (Spotted Snakehead) → Shol (Snakehead) (6), Katla (Catla) → Taki (Spotted Snakehead) (5), Rui (Rohu) → Taki (Spotted Snakehead) (4), Mrigel (Mrigal Carp) → Rui (Rohu) (2), Rui (Rohu) → Boal (Wallago Catfish) (2)

### 3. Fish (FreshWaterFishBD-28)
- Species accuracy: **98.3%**
- Fish mistaken for non-fish: 0.0%; non-fish mistaken for fish: 0.0% → even when the species is wrong, the shelf-life category is right.
- Weakest species: Rui (Rohu) 91.7%, Grass Carp 94.0%, Mrigel (Mrigal Carp) 96.0%, Taki (Spotted Snakehead) 97.7%, Carpio (Common Carp) 98.2%, Katla (Catla) 98.4%

![Fish confusion matrix](confusion_fish.png)

### 4. Fruit quality grade (1st / 2nd / 3rd) — first evidence for learned freshness
Separate per-fruit classifier, 5-fold CV. Chance level = 33%.

| Fruit | Grade accuracy | 1st↔3rd confusions | Images |
|---|---|---|---|
| Aam (Mango) | 90.3% | 0.6% | 618 |
| Apel (Apple) | 91.5% | 0.2% | 482 |
| Boroi (Jujube) | 97.2% | 0.0% | 463 |
| Kola (Banana) | 89.8% | 0.0% | 470 |
| Lotkon (Burmese Grape) | 87.1% | 0.0% | 630 |
| Pepe (Papaya) | 92.9% | 0.0% | 450 |
| Tomato | 85.1% | 0.6% | 502 |

### 5. Non-food images (safety gate)
| Image | Top guess | Confidence | Used locally? |
|---|---|---|---|
| non_food_rejection_demo.jpg | Dal (Lentils) | 0.50 | no → Gemini |
| pipeline_architecture.png | Pui Shak (Malabar Spinach) | 0.10 | no → Gemini |
| stage3_freshness_scorecard.png | Mrigel (Mrigal Carp) | 0.05 | no → Gemini |
| stage4_shelf_life_output.png | Pui Shak (Malabar Spinach) | 0.09 | no → Gemini |

### 6. Foods the model has never seen (open-set safety test)
Each of 25 randomly chosen foods was removed from training, then its 1,328 photos were classified. Ideally none should be accepted locally (they should go to Gemini).

- **Wrongly accepted:** 9.3% of never-seen photos (gate: confidence ≥ 0.90, similarity floor 0.7); the rest go to Gemini.
- Hardest cases (hidden food → accepted as): Potol (Pointed Gourd) → Shosha (Cucumber) (52.5%), Shakalu (Jicama) → Alu (Potato) (41.2%), Chicken Roast → Mutton Leg Roast (40.0%), Shol (Snakehead) → Taki (Spotted Snakehead) (26.2%), Murgir Mangsho (Chicken Curry) → Dim Bhuna (Egg Curry) (10.5%), Deshi Puti (Olive Barb) → Puti (Pool Barb) (10.0%)
- The threshold values were chosen with this test: at confidence 0.80 / floor 0.55, about 16% of never-seen photos were accepted.

## Limitations (honest assessment)
1. **Own photos are near-duplicates.** Each home-cooked dish was photographed in one session, so cross-validation folds share the same container and lighting. A test on photos from a *different day* is needed for a trustworthy own-photo accuracy.
2. **Domain gap.** Public datasets are market/plate photos; the fridge camera has a green-yellow cast and close-up framing. A model trained on public data alone performs poorly on fridge photos — own photos are essential.
3. **Public held-out split is random.** Datasets often contain several shots of the same item, which can inflate held-out accuracy.
4. **Fish datasets show whole raw fish**, not cut pieces or cooked curry.
5. **No 'not food' class yet;** the familiarity gate is the current safeguard.
6. **Freshness labels:** the `freshness_score` column in `training_dataset_logs` is produced by the existing heuristic model, not by humans, so it is not used as ground truth.

## Next steps
- Collect own photos of each food on different days (target ≥ 20 per food) and a held-out test day.
- Add a 'not food' class from rejected captures in the `Photos` bucket.
- Train a learned freshness head (fruit-grade results above suggest it is feasible).

_Evaluation took 156 s._
