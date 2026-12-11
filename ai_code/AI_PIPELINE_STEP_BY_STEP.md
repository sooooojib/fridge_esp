# How the Smart Fridge AI Works — Step-by-Step Visual Guide

> **In simple words:** One AI (**Gemini**) acts as the eyes to name the food and read printed expiry labels, while a second local AI (**MobileCLIP-S0 + OpenCV**) scores how fresh it is and calculates a safe expiry date.

---

## Big Picture Overview

Every time you press the fridge **IN** button, one real photo travels through 5 simple steps in about **1–2 seconds total** (`0.13s` locally on CPU for freshness scoring):

![Smart Fridge Dual-Model Architecture](docs/pipeline_architecture.png)

*(If you press **OUT** instead, the filename starts with `output_`, so the worker logs the photo as a visual takeout event with **zero AI calls**.)*

---

## Step 0 — Camera Takes the Photo (ESP32-S3 OV3660)

When you hold an item in front of the ESP32-S3 camera and press **IN**, it wakes the camera sensor, captures a `1280×720` JPEG image, and uploads it to Supabase Storage (`Photos/input_20261129_214141_bc1f.jpg`).

![Step 0 Raw Camera Capture](docs/stage0_raw_capture.jpg)

- **What goes in:** A dim indoor photo of a *Pointed Gourd* (`Potol`) with dark shadows in the background.
- **Why we don't send it straight to AI:** It is slightly dark, full `1280×720` resolution uses extra API tokens, and we haven't checked if the photo is blurry yet.

---

## Step 1A — Check Focus & Ignore the Background (OpenCV)

Before calling any cloud AI, `gemini_food_vision_worker.py` runs fast local computer vision (**OpenCV**) on the middle `60%` of the image:

![Step 1A OpenCV ROI and Laplacian Sharpness Map](docs/stage1_opencv_roi_laplacian.jpg)

**What is happening here:**
1. **Focus Check (Right image — Laplacian Map):** Measures sharp edges (`Var = 9.61`). Since `9.61 >= 0.8`, the photo passes the blur test. Blurry photos are stopped here before wasting cloud AI quota.
2. **Background Mask (Left image — Green box):** Separates the green vegetable in the center from dark room shadows using **CIELAB** brightness (`L`) and color saturation (`S`), so room walls don't confuse the color scores (`green_ratio = 0.3756`, `blemish_ratio = 0.0138`).

---

## Step 1B — Brighten & Sharpen the Image (CLAHE)

Next, OpenCV shrinks the image to `896 px` wide, boosts lighting contrast evenly using **CLAHE** (without distorting natural food colors), and sharpens fine edges:

| Before (Raw Camera Photo) | After (CLAHE Contrast + Sharpening) |
| :---: | :---: |
| ![Raw Camera Photo](docs/stage0_raw_capture.jpg) | ![Enhanced CLAHE Photo](docs/stage1_clahe_sharpened.jpg) |

- **Why this helps:** Surface textures, spots, and printed `EXP` text on bottles/cartons become much clearer, while resizing cuts image API cost by over half.

---

## Step 2 — Identify Food, Read Labels & Block Non-Food Objects (Model 1: Gemini)

The cleaned photo is sent to **Gemini Vision**, which answers: *"What is this, does it have a printed expiry date, and does it have mold?"*

![Step 2 Gemini Food Identification Card](docs/stage2_gemini_identification.png)

### What Happens If You Hold Up Something That Is NOT Food?
Gemini also acts as a **bouncer**. For example, when an ESP32-S3 test photo captured a *Dior Parfum* bottle, Gemini immediately marked `is_food_detected = False`, so the system ignored it without adding a perfume bottle to your fridge inventory:

![Step 2 Non-Food Gate Filtering Dior Parfum](docs/non_food_rejection_demo.jpg)

---

## Step 3 — Measure Freshness Locally (Model 2: MobileCLIP-S0 + OpenCV)

Notice we **never** ask Gemini to guess a freshness percentage. Instead, a dedicated local AI model (**MobileCLIP-S0** via ONNX) + **OpenCV Color Score** runs on your computer in **`0.13 seconds`**:

![Step 3 Dual-Model Freshness Scorecard](docs/stage3_freshness_scorecard.png)

**How this score (`58%`) is calculated in plain language:**
- **Part A — Sealed Package Shortcut:** If Gemini reads a valid `EXP` date on a sealed carton/jar, freshness is calculated directly from how many days remain until that date.
- **Part B — Fresh Produce / Leftovers (Shown Above):**
  1. **Neural Visual Comparison (`65%` weight):** `MobileCLIP-S0` compares the photo against 3 custom descriptions generated specifically for that food: *"fresh Pointed Gourd"* (`11%`), *"aging Pointed Gourd"* (`41%`), and *"spoiled Pointed Gourd"* (`48%`), producing a neural score of **`40%`** (mottled gourd skin naturally looks slightly textured to zero-shot CLIP).
  2. **OpenCV Physical Color Score (`35%` weight):** Because Step 1 found healthy green (`37.56%`), very few dark spots (`1.38%`), and Gemini saw no mold (`blemish_severity = 1/10`), OpenCV gives it **`90%`**.
  3. **Blended Score:** `(0.65 × 40%) + (0.35 × 90%)` = **`58%`** — preventing false spoilage alarms!

---

## Step 4 — Calculate Safe Expiry Date & Save to App

Finally, `compute_expiry_date()` turns the `58%` score into a real calendar date based on standard $4^\circ\text{C}$ refrigerator storage times and syncs it to your Flutter app:

![Step 4 Shelf-Life Calculator and Food-Safety Rules](docs/stage4_shelf_life_output.png)

**How the final date (`2026-12-04`) is chosen:**
- A `firm_vegetables` item starts with a normal fridge life of **`8 days`**.
- Scaling by its `58%` freshness gives **`round(8 × 0.58) = 5 days`** → **Expires `2026-12-04`**.
- **Built-in Food Safety Caps:** Even if raw meat or cooked leftovers look fresh on camera, internal bacteria cannot be seen visually—so the system always caps **raw meat/fish at `<= 2 days`**, **cooked leftovers at `<= 3 days`**, and forces expiry to **today** if visible mold is detected.
