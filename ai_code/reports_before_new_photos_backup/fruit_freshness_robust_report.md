# Robust Fruit Freshness (v2) — Evaluation Report
_Generated 2026-12-06 23:25 by `train_fruit_freshness_robust.py`_

## Why a v2
v1 scored 89 % on the Fruit Grade dataset, but three fridge-camera photos of the same banana bunch got three different confident answers. Fridge photos are dark, colour-cast close-ups of several fruits; the dataset shows bright single fruits, often on a different background per grade.

## What changed
1. Every photo is normalized (white balance + auto-contrast) before the model sees it.
2. Training uses 4 views per photo: full, fruit crop, simulated fridge-camera photo, simulated close-up.
3. Confidence calibrated: logit scale chosen by cross-validated log-loss (5: 0.251, 10: 0.619, 20: 1.463, 30: 1.940 → **5**; v1 used 30).
4. At runtime 2–3 views are scored; if they disagree or confidence < 60%, the learned model abstains and the original method is used.

## Results (5-fold CV per fruit, 3,615 photos; chance = 33 %)
| Test | Model | Accuracy | Fresh↔spoiled | Score error (MAE) | Mean confidence | Answers given |
|---|---|---|---|---|---|---|
| Clean dataset photos | v1 | 89.0% | 0.2% | 4.3 | 99.6% | 100.0% |
| Clean dataset photos | v2 | 89.6% | 0.2% | 5.8 | 89.5% | 100.0% |
| Simulated fridge camera | v1 | 71.3% | 3.2% | 12.6 | 99.2% | 100.0% |
| Simulated fridge camera | v2 (no abstain) | 80.7% | 1.0% | 10.7 | 81.0% | 100.0% |
| Simulated fridge camera | **v2 (abstain rule)** | 87.3% | 0.5% | 10.7 | 81.0% | 72.8% |

_Accuracy for the abstain rule is on the answers it gives; the rest fall back to the original method._

**Abstain threshold trade-off (simulated fridge camera):**

| Min confidence | Answers given | Accuracy on answers | Fresh↔spoiled on answers |
|---|---|---|---|
| 0% | 74.2% | 86.7% | 0.6% |
| 50% | 74.1% | 86.7% | 0.5% |
| 60% | 72.8% | 87.3% | 0.5% |
| 70% | 67.3% | 89.3% | 0.4% |

**Per fruit (accuracy):**

| Fruit | Photos | v1 clean | v2 clean | v1 camera-sim | v2 camera-sim | v2 camera-sim with abstain (answers given) |
|---|---|---|---|---|---|---|
| Aam (Mango) | 618 | 89.6% | 90.3% | 66.8% | 84.0% | 88.2% (75.4%) |
| Apel (Apple) | 482 | 90.5% | 91.7% | 73.9% | 85.7% | 89.6% (78.0%) |
| Boroi (Jujube) | 463 | 97.2% | 99.8% | 86.4% | 92.9% | 96.4% (78.6%) |
| Kola (Banana) | 470 | 89.6% | 85.7% | 67.7% | 73.6% | 82.4% (71.5%) |
| Lotkon (Burmese Grape) | 630 | 79.5% | 82.1% | 71.6% | 69.2% | 77.1% (62.4%) |
| Pepe (Papaya) | 450 | 92.7% | 93.1% | 77.1% | 85.3% | 91.3% (76.4%) |
| Tomato | 502 | 87.1% | 87.3% | 58.6% | 77.7% | 86.1% (70.1%) |

## External check: fresh market fruit from another dataset
Bangladeshi Fruit Dataset (different photographer, white background, mostly fresh fruit). Predictions as fresh / aging / spoiled counts; calling these *spoiled* is an error.

| Fruit | Photos | v1 | v2 | v2 answers after abstain rule (answers given) |
|---|---|---|---|---|
| Apel (Apple) | 150 | 66 / 2 / 82 | 81 / 10 / 59 | 59 / 0 / 25 (56.0%) |
| Kola (Banana) | 150 | 50 / 85 / 15 | 78 / 72 / 0 | 51 / 41 / 0 (61.3%) |
| Pepe (Papaya) | 150 | 28 / 122 / 0 | 106 / 44 / 0 | 37 / 13 / 0 (33.3%) |

## Real fridge-camera photos (Kola (Banana), same bunch, human label: aging)
| Photo | v1 (fresh / aging / spoiled) | v2 averaged | v2 decision |
|---|---|---|---|
| same_20261206_213443_da16.jpg | 0.10 / 0.00 / 0.90 | 0.61 / 0.13 / 0.26 | abstain → original method |
| same_20261206_213500_983c.jpg | 1.00 / 0.00 / 0.00 | 0.23 / 0.53 / 0.24 | abstain → original method |
| same_20261206_213528_fffb.jpg | 0.00 / 1.00 / 0.00 | 0.36 / 0.57 / 0.07 | abstain → original method |

## Limitations
- The camera simulation is an approximation; only 3 real fridge photos (one bunch) were available. A proper validation needs labelled fridge photos of several fruits at different ages.
- Grades are coarse (3 levels) and the dataset background still differs by grade; cropping to the fruit reduces but does not remove this shortcut.

_Run time 1122 s._
