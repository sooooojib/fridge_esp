# Fruit & Vegetable Freshness from Multiple Datasets (v3) — Evaluation Report
_Generated 2026-12-07 00:21 by `train_freshness_multi.py`_

## Data
| Dataset | Licence |
|---|---|
| [Bangladeshi Fruit Grade](https://data.mendeley.com/datasets/bp9fczshw5) | CC BY 4.0 |
| [AgriFreshNET](https://data.mendeley.com/datasets/42m5tb7yv9) | CC BY 4.0 |
| [Fresh and Rotten Fruits Dataset](https://data.mendeley.com/datasets/bdd69gyhv8) | CC BY 4.0 |

14,015 photos, **16 foods with their own freshness model**. States: fresh / aging / spoiled (2-state datasets contribute fresh and spoiled only). Every (dataset, state) cell of a food gets equal weight.

## Method
Frozen DINOv2-small embeddings of normalized photos (white balance + auto-contrast), 4 training views per photo (full, fruit crop, simulated fridge camera, simulated close-up) → softmax per food. Logit scale 5 (lowest cross-validated log-loss). At runtime 2–3 views are averaged; the model abstains if views disagree or confidence < 60%, and the original method is used.

## Results: 5-fold CV per food (merged data)
| Test | Accuracy (3 states) | Spoiled vs not | Fresh↔spoiled | Answers given | Accuracy on answers |
|---|---|---|---|---|---|
| Clean photos | 94.7% | 98.4% | 0.3% | 100% | — |
| Simulated fridge camera | 84.9% | 93.5% | 2.2% | 74.2% | 91.6% |

| Food | Photos | Datasets | fresh/aging/spoiled photos | Clean acc | Camera-sim acc | Camera-sim with abstain (answers) |
|---|---|---|---|---|---|---|
| Aam (Mango) | 618 | fruitgrade | 251/250/117 | 90.3% | 84.0% | 88.2% (75.4%) |
| Anaros (Pineapple) | 900 | agrifreshnet | 300/300/300 | 97.3% | 86.4% | 91.6% (73.9%) |
| Angur (Grape) | 400 | freshrotten16 | 200/0/200 | 99.0% | 93.8% | 97.6% (84.0%) |
| Apel (Apple) | 882 | freshrotten16, fruitgrade | 398/172/312 | 94.9% | 88.2% | 93.2% (77.1%) |
| Begun (Eggplant) | 900 | agrifreshnet | 300/300/300 | 91.9% | 81.9% | 89.1% (69.1%) |
| Boroi (Jujube) | 863 | freshrotten16, fruitgrade | 349/164/350 | 99.0% | 89.6% | 96.0% (77.4%) |
| Dalim (Pomegranate) | 400 | freshrotten16 | 200/0/200 | 98.2% | 95.0% | 98.0% (86.0%) |
| Kola (Banana) | 1770 | agrifreshnet, freshrotten16, fruitgrade | 656/485/629 | 93.6% | 83.8% | 90.8% (77.1%) |
| Komola (Orange) | 1300 | agrifreshnet, freshrotten16 | 500/300/500 | 97.3% | 87.3% | 93.7% (74.1%) |
| Korola (Bitter Gourd) | 900 | agrifreshnet | 300/300/300 | 97.9% | 85.9% | 91.6% (72.7%) |
| Lotkon (Burmese Grape) | 630 | fruitgrade | 308/157/165 | 82.1% | 69.2% | 77.1% (62.4%) |
| Pepe (Papaya) | 1350 | agrifreshnet, fruitgrade | 451/447/452 | 94.1% | 79.9% | 88.9% (67.5%) |
| Peyara (Guava) | 400 | freshrotten16 | 200/0/200 | 99.8% | 99.0% | 100.0% (94.5%) |
| Shosha (Cucumber) | 900 | agrifreshnet | 300/300/300 | 97.6% | 87.0% | 93.1% (75.2%) |
| Strawberry | 400 | freshrotten16 | 200/0/200 | 100.0% | 97.0% | 99.4% (90.2%) |
| Tomato | 1402 | agrifreshnet, fruitgrade | 445/531/426 | 90.4% | 77.3% | 85.8% (65.6%) |

## Cross-dataset test: does it work on photos from a *different* dataset?
For each food in 2+ datasets: train without dataset X, test on X. "Within" = the CV result on the same photos when X's other photos *were* in training. A large drop means the model had learned that dataset's look, not freshness.

| Food | Test dataset | Trained on | Spoiled vs not: within | **Spoiled vs not: cross** | 3-state cross | True f/a/s | Predicted f/a/s |
|---|---|---|---|---|---|---|---|
| Apel (Apple) | freshrotten16 | fruitgrade | 99.5% | **67.8%** | 42.2% | 200/0/200 | 70/191/139 |
| Apel (Apple) | fruitgrade | freshrotten16 | 99.2% | **37.6%** | 25.3% | 198/172/112 | 73/0/409 |
| Boroi (Jujube) | freshrotten16 | fruitgrade | 99.2% | **81.0%** | 53.0% | 200/0/200 | 89/183/128 |
| Boroi (Jujube) | fruitgrade | freshrotten16 | 100.0% | **81.4%** | 64.6% | 149/164/150 | 227/0/236 |
| Kola (Banana) | agrifreshnet | freshrotten16, fruitgrade | 97.7% | **62.9%** | 56.4% | 300/300/300 | 205/61/634 |
| Kola (Banana) | freshrotten16 | agrifreshnet, fruitgrade | 99.5% | **64.2%** | 52.5% | 200/0/200 | 167/176/57 |
| Kola (Banana) | fruitgrade | agrifreshnet, freshrotten16 | 100.0% | **100.0%** | 60.6% | 156/185/129 | 341/0/129 |
| Komola (Orange) | agrifreshnet | freshrotten16 | 99.3% | **94.2%** | 62.7% | 300/300/300 | 600/0/300 |
| Komola (Orange) | freshrotten16 | agrifreshnet | 98.8% | **67.5%** | 65.8% | 200/0/200 | 282/22/96 |
| Pepe (Papaya) | agrifreshnet | fruitgrade | 99.6% | **74.3%** | 49.2% | 300/300/300 | 502/329/69 |
| Pepe (Papaya) | fruitgrade | agrifreshnet | 99.3% | **96.4%** | 66.7% | 151/147/152 | 213/69/168 |
| Tomato | agrifreshnet | fruitgrade | 97.0% | **85.4%** | 55.1% | 300/300/300 | 69/610/221 |
| Tomato | fruitgrade | agrifreshnet | 91.6% | **73.3%** | 53.8% | 145/231/126 | 125/147/230 |

Mean spoiled-vs-not: within 98.5% → cross-dataset **75.9%**.

## One shared model for foods without their own model (leave-one-food-out)
| Unseen food | Spoiled vs not | 3-state |
|---|---|---|
| Aam (Mango) | 82.4% | 46.0% |
| Anaros (Pineapple) | 62.1% | 57.2% |
| Angur (Grape) | 59.5% | 59.5% |
| Apel (Apple) | 92.9% | 81.0% |
| Begun (Eggplant) | 65.6% | 36.8% |
| Boroi (Jujube) | 92.2% | 79.8% |
| Dalim (Pomegranate) | 84.8% | 80.5% |
| Kola (Banana) | 62.5% | 47.9% |
| Komola (Orange) | 91.8% | 72.2% |
| Korola (Bitter Gourd) | 63.8% | 57.1% |
| Lotkon (Burmese Grape) | 58.7% | 33.3% |
| Pepe (Papaya) | 78.9% | 47.9% |
| Peyara (Guava) | 93.8% | 93.8% |
| Shosha (Cucumber) | 63.7% | 42.0% |
| Strawberry | 77.8% | 71.8% |
| Tomato | 46.6% | 44.4% |

Mean spoiled-vs-not 73.6% → shared model is **not** used for other produce (threshold 75.0%).

## External check: fresh market fruit (Bangladeshi Fruit Dataset; calling these spoiled is an error)
| Fruit | Photos | Predicted fresh/aging/spoiled | After abstain rule (answers given) |
|---|---|---|---|
| Angur (Grape) | 150 | 133/0/17 | 128/0/15 (95.3%) |
| Apel (Apple) | 150 | 125/1/24 | 108/0/11 (79.3%) |
| Kola (Banana) | 150 | 66/82/2 | 37/53/0 (60.0%) |
| Komola (Orange) | 150 | 122/2/26 | 99/0/6 (70.0%) |
| Pepe (Papaya) | 150 | 62/88/0 | 45/33/0 (52.0%) |
| Peyara (Guava) | 150 | 26/0/124 | 17/0/97 (76.0%) |

## Real fridge-camera photos (banana bunch, human label: aging)
| Photo | fresh / aging / spoiled | Decision |
|---|---|---|
| same_20261206_213443_da16.jpg | 0.92 / 0.05 / 0.03 | fresh |
| same_20261206_213500_983c.jpg | 0.70 / 0.18 / 0.12 | fresh |
| same_20261206_213528_fffb.jpg | 0.71 / 0.21 / 0.08 | fresh |

## Limitations
- Public photos are mostly single fruits in good light; fridge photos are darker close-ups. The camera simulation narrows but does not close this gap; labelled fridge photos are the real test.
- "Aging" is defined differently by each dataset (2nd grade vs semi-fresh); fresh/rotten datasets have no aging class.

_Run time 1270 s._
