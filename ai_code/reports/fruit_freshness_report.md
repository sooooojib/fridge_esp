# Learned Fruit Freshness — Evaluation Report
_Generated 2026-12-06 22:06 by `train_fruit_freshness.py`_

## Data and labels
[Bangladeshi Fruit Grade](https://data.mendeley.com/datasets/bp9fczshw5) (CC BY 4.0): 3,615 photos of 7 fruits. Grades are used as freshness states: **1st = fresh**, **2nd = aging** (spots, softening), **3rd = spoiled** (blackened, rotten, moldy).

## Method
Frozen dinov2_small image embedding → class-balanced softmax over fresh / aging / spoiled. One model per fruit; a shared model is kept for fruits without grade data if it generalizes (leave-one-fruit-out). Freshness score = 94·p(fresh) + 58·p(aging) + 12·p(spoiled), the same mapping the existing model uses; it is still blended with the OpenCV colour score and capped by Gemini's mold/rot check.

## Results: learned model vs current zero-shot method (same photos)
| Fruit | Photos | **Learned** accuracy | Current method accuracy | Learned: fresh↔spoiled confusions | Learned: score error (MAE, points) | Current: score error |
|---|---|---|---|---|---|---|
| Aam (Mango) | 618 | **89.6%** | 21.2% | 1.1% | 4.4 | 36.3 |
| Apel (Apple) | 482 | **90.5%** | 32.2% | 0.2% | 3.6 | 33.9 |
| Boroi (Jujube) | 463 | **97.2%** | 16.4% | 0.0% | 1.0 | 32.9 |
| Kola (Banana) | 470 | **89.6%** | 27.9% | 0.0% | 3.8 | 35.7 |
| Lotkon (Burmese Grape) | 630 | **79.5%** | 26.0% | 0.0% | 7.9 | 48.4 |
| Pepe (Papaya) | 450 | **92.7%** | 34.0% | 0.0% | 2.7 | 31.2 |
| Tomato | 502 | **87.1%** | 44.6% | 0.2% | 5.4 | 20.4 |
| **All** | 3615 | **89.0%** | 28.6% | 0.2% | 4.3 | 34.7 |

- Spoiled fruit correctly detected (recall): learned **94.3%** vs current 82.5%.
- Chance level for 3 states is 33%. Learned results use 5-fold cross-validation per fruit.

## Does one shared model work on fruits it never saw? (leave-one-fruit-out)
| Held-out fruit | Accuracy |
|---|---|
| Aam (Mango) | 43.7% |
| Apel (Apple) | 45.9% |
| Boroi (Jujube) | 63.5% |
| Kola (Banana) | 48.9% |
| Lotkon (Burmese Grape) | 44.0% |
| Pepe (Papaya) | 53.8% |
| Tomato | 68.1% |

Mean 52.5% → shared model is **not** used for other fruits (threshold 70.0%); fruits without grade data keep the zero-shot method.

## Limitations
1. **Background shortcut risk:** in this dataset, grades were often photographed on different backgrounds (white paper vs cardboard/wood). The model may partly use the background, which inflates accuracy. Testing on fridge-camera photos of ageing fruit is needed.
2. **Grades are coarse** (3 levels) and assigned per photo, not by days of storage.
3. **Only 7 fruits** have learned models; vegetables, greens, fish and cooked food keep the existing method. For cooked food and raw fish/meat, time-based safety caps remain essential, because spoilage is often invisible.

_Run time 359 s._
