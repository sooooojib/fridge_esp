# Smart Fridge AI Vision & Freshness Estimation Pipeline
**Technical Architecture, Algorithms, and Mathematical Specification**

---

## 1. Executive Overview & Dual-Model Architecture

Rather than relying on a single large language model (LLM) to perform both object recognition and subjective numerical freshness guessing, this system separates **semantic identification** and **freshness quantification** into a **four-stage dual-model pipeline**:

![Dual-Model Pipeline Architecture](docs/pipeline_architecture.png)

### Why Separate Model 1 and Model 2?
1. **Eliminates LLM Numeric Drift:** General vision-language models often output inconsistent numerical scores on repeated captures of the same food. Offloading freshness scoring to a dedicated local model makes scoring deterministic and grounded in image embeddings and color science.
2. **Zero-Shot Produce Generalization:** Unlike fixed-class CNNs (which fail on unseen regional items like *Pointed Gourd*, *Bottle Gourd*, or *Pakora*), `MobileCLIP-S0` generates dynamic text prototypes for **any** food identified by Model 1.
3. **Token & Latency Efficiency:** Model 1 omits numeric freshness subscores from its JSON schema, reducing output tokens and API latency, while Model 2 executes locally on CPU via `onnxruntime` in ~0.13 seconds with zero API cost.

---

## 2. Stage 1 — OpenCV Optical Preprocessing & Feature Extraction

Implemented in `extract_optical_metrics()` and `build_enhanced_image()` inside `ai_code/gemini_food_vision_worker.py`.

### 2.1 Laplacian Sharpness (Blur Gate)
From the center 60% Region of Interest (ROI: `20%–80%` width and height), the frame is converted to grayscale and evaluated using Laplacian variance:

$$\text{Sharpness} = \operatorname{Var}\big(\nabla^2 I_{\text{gray}}\big)$$

Captures with $\text{Sharpness} < 0.8$ (`MIN_SHARPNESS`) are rejected locally before invoking cloud inference.

### 2.2 Foreground Segmentation (`_segment_foreground_mask`)
Because the camera can operate outside an enclosed refrigerator (with desk, wall, or room clutter in the background), foreground pixels are isolated using combined luminance and saturation thresholding in the center ROI:
- **Luminance mask:** OpenCV LAB $L \ge 28$ (0–255 scale)
- **Saturation mask:** HSV $S \ge 30$ (0–255 scale)
- **Morphological refinement:** $5 \times 5$ elliptical `MORPH_OPEN` followed by `MORPH_CLOSE` (falling back to the inner 40% box if `<5%` of pixels pass).

### 2.3 Perceptual CIELAB ($L^*a^*b^*$) Color & Adaptive Blemish Metrics
OpenCV's 8-bit `LAB` channels are converted to standard perceptual CIELAB over **foreground pixels only**:

$$L^* = \frac{L_{\text{cv}}}{255} \times 100, \qquad a^* = a_{\text{cv}} - 128, \qquad b^* = b_{\text{cv}} - 128$$

- **`green_ratio`:** Fraction of foreground pixels with $a^* < -8.0$ (healthy chlorophyll green).
- **`yellow_ratio`:** Fraction of foreground pixels with $b^* > 12.0$ and $a^* \ge -8.0$ (chlorosis / yellowing in leafy greens).
- **Adaptive `blemish_ratio`:** To prevent indoor shadows on healthy produce from triggering false rot scores, dark spots are detected relative to each item's own median foreground luminance:

$$\text{cutoff} = \max\big(12.0,\ 0.52 \times \operatorname{median}(L^*_{\text{fg}})\big)$$

$$\text{blemish\_ratio} = \frac{\left|\{p \in \text{fg} : L^*(p) < \text{cutoff} \;\land\; S(p) < 55.0\}\right|}{|\text{fg}|}$$

### 2.4 CLAHE Contrast Normalization & Unsharp Masking
`build_enhanced_image()` resizes the frame to a maximum width of `896 px`, applies **CLAHE** (`clipLimit = 1.8`, `8×8` tile grid) to the $L^*$ channel, and applies unsharp masking ($1.3 \times I_{\text{CLAHE}} - 0.3 \times I_{\text{GaussianBlur}}$) to improve `EXP` text legibility and surface defect visibility.

### 2.5 Visual Stage-by-Stage Transformation (Real ESP32-S3 Capture)

| Stage 0 — Raw OV3660 720p Capture | Stage 1 — CLAHE + Unsharp Masking |
| :---: | :---: |
| ![Raw ESP32-S3 Capture](docs/stage0_raw_capture.jpg) | ![CLAHE + Unsharp Enhanced Capture](docs/stage1_clahe_sharpened.jpg) |
| *Low indoor light ($L^* = 34.21$), washed shadows, `1280×720` raw JPEG.* | *Resized to `896 px`, normalized local contrast, sharpened surface texture.* |

#### OpenCV Foreground ROI & Laplacian Sharpness Heatmap
![OpenCV Center ROI and Laplacian Sharpness Map](docs/stage1_opencv_roi_laplacian.jpg)

<details>
<summary><strong>Click to inspect how Stage 1 isolates the produce from background clutter</strong></summary>

1. **Center 60% Crop (`ROI`):** Crops `20%–80%` vertically and horizontally to reduce shelf walls and camera vignetting.
2. **Dark Background Suppression (`_segment_foreground_mask`):** Retains pixels where OpenCV `LAB` luminance $L \ge 28$ or `HSV` saturation $S \ge 30$, followed by morphological opening and closing (`5×5` ellipse).
3. **Laplacian Map (`Var = 9.61`):** High-frequency energy concentrates along the produce contour and stem textures, confirming the frame is sharp enough for downstream scoring without requesting a recapture.

</details>

---

## 3. Stage 2 — Model 1: Semantic Identification & OCR

Implemented in `analyze_food_image()` using the `google-genai` SDK with a strict Pydantic structured output schema (`FoodAnalysisResult`).

### 3.1 Reasoning-First Structured Schema
Fields are ordered so the model records physical visual evidence **before** classifying:
1. `visual_observation` *(free-text factual description)*
2. `is_food_detected` *(boolean non-food gate)* & `confidence` *(0.0–1.0; gated at `MIN_CONFIDENCE = 0.55`)*
3. `item_name`, `estimated_quantity` *(1–20)*, `category` *(9 strict `Literal` classes)*, `packaging_state` *(4 strict `Literal` classes)*
4. `printed_expiry_date` *(OCR in `YYYY-MM-DD`, explicitly ignoring `MFD` / `PKD` manufacturing dates)*
5. `mold_or_rot_detected` *(boolean)*, `blemish_severity` *(0–10)*, `spoilage_signs`

### 3.2 Inventory Name Consistency & Resilient Cascade
- **Context Injection (`get_known_inventory_items`):** Queries the target user's previously logged items and instructs Gemini to reuse exact spellings for consistent tracking.
- **Model Cascade (`MODEL_CASCADE`):** Routes through `gemini-3.1-flash-lite` → `gemini-3.5-flash-lite` → `gemini-3.5-flash` → `gemini-3.6-flash` → `gemini-4-hydrogen` → `gemini-3.7-flash` → `gemma-4-26b-a4b-it` with a `12s` per-model timeout for high availability across separate model quota pools.

### 3.3 Non-Food Gate Demonstration (False-Positive Filtering)
Because an indoor fridge/desk test setup can accidentally trigger the IR/button capture on household objects, Model 1 acts as a semantic bouncer before any freshness scoring or database insertion occurs:

![Model 1 Non-Food Gate Demo](docs/non_food_rejection_demo.jpg)

<details>
<summary><strong>Click to view how non-food rejection works in practice</strong></summary>

- **Captured Object:** *Dior Parfum* glass bottle in front of the ESP32-S3 lens.
- **Stage 1 Foreground Mask (`blue = ignored bg`):** Separates the reflective dark glass bottle from the bright desk background.
- **Model 1 Decision (`is_food_detected = False`):** Gemini classifies it as a non-edible cosmetic bottle rather than forcing a beverage label, so Stage 3 (`MobileCLIP-S0`) and Supabase inventory writes are skipped cleanly.

</details>

---

## 4. Stage 3 — Model 2: Dedicated Local Freshness Engine

Implemented in `LocalFreshnessModel` (`ai_code/freshness_model.py`) running locally via **ONNX Runtime** (`CPUExecutionProvider`).

### 4.1 Path A — Sealed Packaged Goods (OCR-Driven)
If `packaging_state == "sealed_package"` and a valid `printed_expiry_date` is present (`-30 <= days_left <= 3650`), visual produce scoring is bypassed and freshness is mapped deterministically from remaining days until expiry (`<= 0` days → `10%`, `1–2` days → `55%–65%`, `3–7` days → `72%–88%`, `> 7` days → `88%–98%`), overridden to `10%` if `mold_or_rot_detected` is true.

### 4.2 Path B — Produce, Leftovers, Meat & Opened Items (`MobileCLIP-S0` + OpenCV)

1. **Neural Visual Scorer (`MobileCLIP-S0` ONNX):**
   - Uses Apple's `MobileCLIP-S0` (`vision_model.onnx`, `43 MB` + `text_model.onnx`, `162 MB`, 512-D L2-normalized embeddings, `256×256` bicubic center crop).
   - Dynamically constructs 3 category- and item-aware prompt ensembles (**Fresh**, **Aging**, **Spoiled**) conditioned on `item_name`, `category`, and `packaging_state` (e.g., yellowing/wilting descriptors for `leafy_greens`, bruising/rot descriptors for `firm_vegetables`/`fruits`).
   - Averages and normalizes each group into prototype vectors $\mathbf{p}_{\text{fresh}}, \mathbf{p}_{\text{aging}}, \mathbf{p}_{\text{spoiled}}$ and computes temperature-scaled softmax (`LOGIT_SCALE = 85.0`):

$$P_k = \frac{\exp\big((\mathbf{v}_{\text{img}} \cdot \mathbf{p}_k) \times 85.0\big)}{\sum_{j \in \{\text{fresh, aging, spoiled}\}} \exp\big((\mathbf{v}_{\text{img}} \cdot \mathbf{p}_j) \times 85.0\big)}$$

$$\text{Neural Score} = 94 P_{\text{fresh}} + 58 P_{\text{aging}} + 12 P_{\text{spoiled}}$$

2. **OpenCV Physical Score (`_compute_opencv_physical_score`):**
   - Base score: $94.0 - 4.5 \times \text{blemish\_severity}$.
   - Category-specific penalties:
     - `leafy_greens`: subtracts up to `30` pts when `yellow_ratio > 0.30` and up to `25` pts when `blemish_ratio > 0.15`.
     - `fruits` / `firm_vegetables`: subtracts up to `25` pts when `blemish_ratio > 0.15`.
     - Other categories: subtracts up to `15` pts when `blemish_ratio > 0.25`.

3. **Hybrid Fusion & Biological Safety Cap:**

$$\text{Final Freshness} = \operatorname{clamp}\Big(\operatorname{round}\big(0.65 \times \text{Neural Score} + 0.35 \times \text{OpenCV Score}\big),\ 1,\ 100\Big)$$

   - **Hard Safety Override:** If `mold_or_rot_detected == True` or `blemish_severity >= 7`, the final freshness score is capped at **$\le 20\%$**.

---

## 5. Stage 4 — Hybrid Shelf-Life Engine & Database Sync

Implemented in `compute_expiry_date()` and `update_inventory()` in `ai_code/gemini_food_vision_worker.py`.

| Food Category | Base Refrigerated Shelf Life (4 °C) | Hard Safety Override |
| :--- | :--- | :--- |
| `raw_meat_fish` | 2 days | Capped at **$\le 2$ days** |
| `cooked_leftovers` | 3 days | Capped at **$\le 3$ days** |
| `leafy_greens` | 4 days | — |
| `dairy_opened` | 4 days | — |
| `other` | 5 days | — |
| `fruits` | 7 days | — |
| `firm_vegetables` | 8 days | — |
| `dairy_sealed` | 14 days | Uses OCR `EXP` date directly if readable |
| `condiments_jars` | 30 days | — |

- **Formula (for non-OCR items):**

$$\text{Predicted Days} = \max\left(1,\ \operatorname{round}\left(\text{Base Days} \times \frac{\text{Final Freshness}}{100}\right)\right)$$

- **Mold Override:** If `mold_or_rot_detected == True`, predicted expiry is set to **today** (`0` days remaining).
- **Per-User Isolation:** Every logged row embeds the target `user_id` inside `detected_items` and `[uid:<user_id>]` inside `notes` so multi-account Flutter clients only display items belonging to the signed-in user.

---

## 6. Observed Live Telemetry Example

Tested on an ESP32-S3 OV3660 720p capture (`input_20261129_214141_bc1f.jpg`):
- **Stage 1 (OpenCV):** `sharpness = 9.61`, $L^* = 34.21$, $a^* = -6.66$, $b^* = 9.81$, `green_ratio = 0.3756`, `blemish_ratio = 0.0138`
- **Stage 2 (Model 1 — Gemini):** `item_name = "Pointed Gourd"`, `category = "firm_vegetables"`, `confidence = 1.0`, `mold_or_rot_detected = False`, `blemish_severity = 1`
- **Stage 3 (Model 2 — Local):** `MobileCLIP-S0(fresh=0.11, aging=0.41, spoiled=0.48) + OpenCV(90%)` → **`58%`** (`0.13s` CPU inference)

![Dual-Model Freshness Scorecard](docs/stage3_freshness_scorecard.png)

<details>
<summary><strong>Click to walk through the exact arithmetic behind the 58% / 5-day prediction</strong></summary>

1. **Neural Score (`MobileCLIP-S0`):** $94(0.11) + 58(0.41) + 12(0.48) \approx \mathbf{40\%}$ *(mottled green skin lowers raw zero-shot CLIP confidence)*
2. **OpenCV CIELAB Score:** $94.0 - 4.5 \times 1 \approx \mathbf{90\%}$ *(minimal dark blemish pixels `1.38%`, no mold, healthy green channel `37.56%`)*
3. **Hybrid Fusion:** $\operatorname{round}(0.65 \times 40 + 0.35 \times 90) = \mathbf{58\%}$ *(physically grounded correction prevents false spoilage panic)*
4. **Shelf-Life Conversion (`firm_vegetables` = 8 base days):** $\operatorname{round}\left(8 \times \frac{58}{100}\right) = \mathbf{5\text{ days}}$ → **Exp: `2026-12-04`**

</details>

---

## 7. Known Limitations & Future Improvements

1. **Visual-Only Scope:** Surface vision and OCR cannot detect internal bacterial spoilage or odor inside opaque/sealed containers once past safe storage windows—mitigated by strict 2–3 day caps on raw meat and cooked leftovers.
2. **Domain Sensitivity in Zero-Shot CLIP:** Naturally mottled skins (e.g., *Pointed Gourd*) can lower `MobileCLIP-S0`'s raw fresh probability compared to smooth produce; fine-tuning a lightweight LoRA/linear probe on 50–100 captures from the exact OV3660 LED setup would sharpen calibration further.
3. **Time-Decay Recalculation:** Computing elapsed storage time (`now() - created_at`) dynamically in the client view keeps freshness scores decaying smoothly over multi-day storage without re-scanning.

---

## 8. Interactive Professor Q&A (Defense Walkthrough)

<details>
<summary><strong>Q1: Why use a Dual-Model architecture instead of asking Gemini directly for the freshness % and expiry date?</strong></summary>

Pure generative VLMs excel at **semantic recognition** (naming *Pointed Gourd* vs *Cucumber* or reading small `EXP` typography), but they have two major weaknesses when predicting scalar freshness:
- **Stochastic Drift:** Asking an LLM for a percentage can fluctuate wildly across identical captures.
- **High Cloud Latency & Opacity:** There is no mathematically inspectable intermediate signal.

By separating responsibilities—**Gemini for open-vocabulary ID + OCR**, and **OpenCV CIELAB + MobileCLIP-S0 ONNX for freshness**—our freshness engine runs in **`0.13s` locally**, works identically across runs, and exposes inspectable physical metrics ($L^*, a^*, b^*$, `blemish_ratio`, and softmax probabilities $P_{\text{fresh}}, P_{\text{aging}}, P_{\text{spoiled}}$).

</details>

<details>
<summary><strong>Q2: Why convert images to CIELAB color space instead of computing color features in RGB?</strong></summary>

In standard `RGB`, illumination changes inside a refrigerator (door opening/closing, warm kitchen light vs cool fridge LED) shift all three color channels ($R, G, B$) simultaneously. **CIELAB** separates **luminance ($L^*$)** from **chrominance ($a^*$ green–red axis, $b^*$ blue–yellow axis)**. That allows our detector to measure yellowing (`b*` shift) and chlorophyll loss independently of brightness, while applying CLAHE strictly to $L^*$ without distorting produce hue.

</details>

<details>
<summary><strong>Q3: Why MobileCLIP-S0 Zero-Shot + OpenCV instead of training a ResNet/YOLO classifier on Kaggle produce datasets?</strong></summary>

Public freshness datasets (e.g., Kaggle fresh/rotten apples, bananas, tomatoes) fail in real Bangladeshi/South Asian and household kitchens for two reasons:
1. **Closed Class Set:** A fixed 6-class CNN cannot score *Pointed Gourd (Potol)*, leftovers in Tupperware, or opened milk cartons.
2. **Studio Lighting Bias:** Studio datasets do not match an `OV3660` lens under indoor ambient lighting.

`MobileCLIP-S0` generates **text-conditioned visual prototypes on the fly** for *any* `item_name` identified by Gemini, and fusing it (`0.65 / 0.35`) with deterministic OpenCV color/blemish heuristics prevents zero-shot texture confusion while preserving universal coverage.

</details>

<details>
<summary><strong>Q4: How does the system prevent unsafe food recommendations (e.g., spoiled meat getting a high score)?</strong></summary>

Two deterministic biological guardrails override neural scores:
1. **Hard Mold / High-Blemish Cap:** Any `mold_or_rot_detected == True` or `blemish_severity >= 7` forces freshness **$\le 20\%$** and sets predicted expiry to **today (`0` days)** if mold is present.
2. **Perishability Clamping:** Regardless of pristine visual appearance, `raw_meat_fish` is hard-capped at **$\le 2$ days** and `cooked_leftovers` at **$\le 3$ days** under standard $4^\circ\text{C}$ refrigeration.

</details>
