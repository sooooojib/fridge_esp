# Feature Extractor Comparison

Same subset for every encoder: 6,677 public images (127 foods; up to 120 per fish species, 35 per other food) + 100 own photos. Public test set: 1,318 images (stratified 20%). Own photos: 5-fold CV. Same classifier; logit scale tuned per encoder on a validation split of the training data.

| Encoder | Overall | Fish (28) | Carps only | Non-fish | Own photos | Confident answers (≥0.80) | Correct when confident | Speed (ms/image, CPU) | Feature size | License |
|---|---|---|---|---|---|---|---|---|---|---|
| mobileclip_s0 | **96.1%** | 95.3% | 89.4% | 96.7% | 99.0% | 89.2% | 99.4% | 17.0 | 512 | Apple ML Research (same as current) |
| mobileclip_s2 | **97.6%** | 96.3% | 90.7% | 98.8% | 99.0% | 91.4% | 99.8% | 54.0 | 512 | Apple ML Research |
| dinov2_small | **98.4%** | 98.0% | 94.9% | 98.8% | 100.0% | 95.0% | 99.7% | 19.5 | 768 | Apache 2.0 |

- mobileclip_s0 own-photo errors: Jhol Murgi → Lau Chingri (1)
- mobileclip_s2 own-photo errors: Buter Dal → Dal (Lentils) (1)

_Total run time 752 s. Note: subset accuracies are not directly comparable to the full-data report (fewer training images per class)._
