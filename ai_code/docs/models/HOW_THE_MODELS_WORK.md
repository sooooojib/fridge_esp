# How the Models in the Smart Fridge Work (simple explanation)

This document explains **every model and algorithm** the smart fridge uses, in plain language, with pictures.

**All pictures use real photos from the fridge camera and the real models.** Every number shown was computed, not invented.

---

## 0. The big picture

![Overview](img/m01_overview.png)

When you press INPUT, the camera takes a photo. On the laptop, five things happen in order:

| Step | Model / tool | Type | What it answers | Where it runs |
|---|---|---|---|---|
| 1 | **OpenCV** | Classic image processing (no learning) | "Is the photo sharp? Is there a barcode? What colours does it have?" | Laptop |
| 2 | **DINOv2-small + softmax classifier** | Machine learning (my trained model) | "Which of 135 foods is this?" | Laptop, ~30 ms |
| 3 | **Gemini** | Large AI model from Google | "What is this?" (only if step 2 is unsure), plus expiry-date reading and a mold check | Cloud |
| 4 | **MobileCLIP-S0 + OpenCV colour score** | Pretrained AI + rules | "How fresh is it?" (0–100) | Laptop |
| 5 | **Rules** | Simple formulas | "When will it expire?" | Laptop |

**The main idea:** use the cheap, fast, offline model first. Ask the expensive cloud AI only when necessary.

---

## 1. OpenCV: classic image processing

**What it is:** OpenCV is a free library of image-processing functions. It does **not learn**. It applies fixed mathematical rules to the pixels. Think of it as a ruler and a colour chart for photos.

![OpenCV steps](img/m02_opencv_steps.png)

The worker uses OpenCV for four jobs.

### 1a. Centre box
The camera usually has the food in the middle, with a wall or desk around it, so only the **centre 60 %** of the photo is measured.

### 1b. Blur gate (sharpness check)

![Blur gate](img/m03_blur_gate.png)

- The **Laplacian** is a filter that highlights edges, i.e. places where brightness changes quickly. A sharp photo has many strong edges; a blurry photo has almost none.
- The worker measures how much the edges vary (the **variance**).
- If the variance is below **0.8**, the photo is too blurry to use and is skipped. This saves a pointless Gemini call.

### 1c. Colour measurement (CIELAB)
Each pixel is converted from RGB into the **CIELAB colour space**, which matches how humans see colour:
- **L\*** = brightness
- **a\*** = green (−) ↔ red (+)
- **b\*** = blue (−) ↔ yellow (+)

The worker then counts three kinds of pixels:
- **green** pixels: fresh leaves, unripe fruit;
- **yellow** pixels: ripening, yellowing leaves;
- **dark spots**: pixels much darker than the item itself, which can be bruises or rot.

These counts feed the freshness score (section 6). They are also sent to Gemini as extra information.

### 1d. Barcode reader and CLAHE
- **Barcode:** OpenCV's `BarcodeDetector` reads EAN/UPC barcodes. The product is looked up in the free **Open Food Facts** database.
- **CLAHE** (Contrast Limited Adaptive Histogram Equalization) brightens dark areas and improves local contrast, followed by light sharpening. Fridge photos are dark, so this helps Gemini and MobileCLIP see details.

---

## 2. DINOv2-small: turning a photo into numbers

**What it is:** a pretrained **Vision Transformer** neural network made by Meta.
- It learned to "understand" images from **142 million photos** by **self-supervised learning**: no human labels, it learned by comparing different views of the same image.
- I **do not retrain it**. It is **frozen** and used as a feature extractor.

![DINOv2 embedding](img/m04_dinov2_embedding.png)

**How it works:**
1. The photo is resized and cropped to **224 × 224** pixels.
2. It is cut into **16 × 16 = 256 small patches** of 14 × 14 pixels, like a puzzle.
3. 12 **attention** layers let every patch "look at" every other patch to work out what the whole picture shows.
4. The output is **768 numbers**, called an **embedding**. It is like a fingerprint of the photo's content.

**Why this is useful:** photos that look alike get similar numbers. The map below shows each food's average embedding squeezed from 768 numbers down to 2 (using PCA). Fish, vegetables, fruits and cooked dishes form their own groups, **although the model was never told these groups**.

![Embedding map](img/m05_embedding_map.png)

**Why DINOv2?** I compared three feature extractors with the same data and the same classifier. DINOv2-small was the most accurate, especially for look-alike carp fish, and just as fast (~20–30 ms per photo on a laptop CPU).

![Encoder comparison](../presentation/img/05_encoder_comparison.png)

---

## 3. Softmax classifier + safety gate: "which food is it?"

This is **the part I trained**.

**What it is:** **multinomial logistic regression**, also called a **softmax classifier**.
- For each of the 135 foods, it has 768 weights.
- It multiplies the 768 embedding numbers by each food's weights and adds them up, giving a "score" per food.
- **Softmax** turns the 135 scores into **probabilities that add up to 100 %**.

**Training:**
- Data: 48,768 labelled photos, including 131 of my own photos and 7 public Bangladeshi datasets.
- Method: **gradient descent** minimizing **cross-entropy loss**, i.e. "how wrong were the probabilities?".
- Rare foods get extra weight (**class-balanced**), so the model doesn't ignore them.
- About 103,000 learned numbers, and about 1 minute of training on a laptop CPU.

**Safety gate:** the local answer is used only if **both** checks pass:
1. **Confidence ≥ 90 %:** the top food's probability.
2. **Similarity ≥ threshold (≥ 0.70):** the photo's embedding must be close to the average embedding of that food's training photos (**cosine similarity**). This catches photos that are unlike anything the model was trained on. The thresholds were calibrated with an unknown-food test.

![Softmax and gate](img/m06_softmax_gate.png)

- **Left:** my own Buter Dal photo gets 100 % confidence and 0.95 similarity, so it's answered locally with no internet needed.
- **Right:** a banana from the fridge camera. "Banana" is the top guess (correct), but only at 66 %. The gate says "not sure", so the photo is sent to Gemini.
  - Before I added 6 of my own banana photos to training, the same photo got only 25 % and similarity 0.47. Now the similarity passes (0.78), so a few more photos per food make the model much more confident on the real camera.

The model never guesses; when in doubt it asks.

![Recognition results](../presentation/img/06_recognition_results.png)

**Results:**
- **98.7 %** correct on 9,727 unseen test photos.
- When the gate accepts a photo (85 % of photos), the answer is ~100 % correct.
- Foods it was never trained on are wrongly accepted **7.5 %** of the time (tested by hiding every food in turn); the rest go to Gemini.

---

## 4. Gemini: the cloud "expert"

**What it is:** a large **vision-language model** from Google. It looks at the image and reads text instructions. It is used only when the local model is unsure, when there is a barcode (packaged food), or when OpenCV sees possible dark spots.

![Gemini](img/m09_gemini.png)

**What the worker sends:**
- the **CLAHE-enhanced** photo, at most 896 px wide (smaller = fewer tokens = cheaper);
- a prompt with:
  - the OpenCV colour numbers,
  - the barcode result,
  - the foods already in the fridge (so names stay consistent),
  - naming rules ("Bangla (English)", e.g. *Kola (Banana)*).

**What it returns:** a **structured JSON answer**, checked against a fixed schema:
- is it food?
- name, quantity and category;
- packaging;
- the **printed expiry date** (read by OCR);
- whether **mold/rot** is visible, and a blemish score.

**Model cascade:** if one Gemini model is busy or times out (like the `504 DEADLINE_EXCEEDED` in the log), the next model in the list is tried automatically.

---

## 5. MobileCLIP-S0: freshness by comparing with sentences

**What it is:** a small **CLIP** model from Apple.
- CLIP models are trained on hundreds of millions of image + caption pairs.
- They turn **both images and sentences** into embeddings (512 numbers) in the *same* space.
- A photo is therefore "close" to a sentence that describes it.

**Zero-shot** means no freshness training: the model compares the photo with descriptions.

![MobileCLIP zero-shot](img/m07_mobileclip_zero_shot.png)

1. The worker writes 2–3 sentences each for **fresh**, **aging** and **spoiled**, tailored to the food type: leafy greens, packaged foods, cooked food or fish, or fruit and vegetables.
2. It measures the **cosine similarity** between the photo and each group of sentences.
3. It multiplies the similarities by 85 and applies **softmax**, giving a probability for fresh, aging and spoiled.

**Honest result:**
- Here, the banana (human label: *aging*) was judged **93 % spoiled**, because the dark spots look like "rot" to the model.
- When I measured this method on 3,615 graded fruit photos, it reached only **28.6 %**, below the 33 % you would get by guessing.
- This is why I built and tested a learned freshness model (section 7), and why the food-safety rules below are important.

---

## 6. From freshness to an expiry date

![Freshness to expiry](img/m08_freshness_to_expiry.png)

1. **AI score** = fresh % × 94 + aging % × 58 + spoiled % × 12.
2. **Colour score (OpenCV)** = 94, minus penalties when there are many dark spots (or a lot of yellow on leafy greens).
3. **Freshness** = 65 % × AI score + 35 % × colour score.
   - If Gemini sees mold, freshness is capped at 20.
4. **Expiry date** = typical shelf life for the category × freshness.
   - Typical shelf life: fruit 7 days, vegetables 8, leafy greens 4, sealed dairy 14, and so on.
   - **Safety limits:** raw fish/meat at most 2 days, cooked food at most 3 days, visible mold → expires today.
   - For **sealed packages**, the **printed date** that Gemini read is used instead.

---

## 7. The learned freshness model (built and tested, currently OFF)

To improve freshness, I trained another softmax classifier on DINOv2 embeddings. It predicts fresh, aging or spoiled using **14,015 labelled photos of 16 fruits and vegetables**. Before training:
- photos are **normalized** (white balance + auto-contrast);
- the fruit is **cropped** with OpenCV **k-means** colour clustering;
- the training set includes **simulated fridge-camera photos** (dark, colour cast, noise, close-up).

![Normalization](../presentation/img/10_normalization.png)

![Freshness results](../presentation/img/11_freshness_results.png)

- **Within the same datasets:** 98.5 % (spoiled vs not spoiled).
- **On a new, unseen dataset:** 75.9 %. The model partly learned each dataset's background and lighting.
- **Decision:** it stays **off** until it is tested on labelled photos from my own fridge camera. The safety rules above remain active.

---

## 8. Words you might be asked about

| Term | Simple meaning |
|---|---|
| **Embedding** | A list of numbers describing an image (or sentence); similar things get similar numbers |
| **Transfer learning** | Reusing a model trained on a huge dataset (DINOv2) and only training a small part for my task |
| **Frozen** | The pretrained model's weights are not changed during my training |
| **Linear probe** | A simple linear classifier (here softmax) trained on top of frozen embeddings |
| **Softmax** | Turns scores into probabilities that add up to 100 % |
| **Cross-entropy loss** | The training "penalty": large when the model gives the correct food a low probability |
| **Cosine similarity** | How close two embeddings point in the same direction (1 = identical, 0 = unrelated) |
| **Zero-shot** | Using a model for a task it was never trained on, by comparing with text descriptions |
| **Self-supervised learning** | Learning from images without human labels (DINOv2) |
| **Domain shift** | Training photos look different from real photos (lighting, background), so accuracy drops |
| **Laplacian** | An edge-detecting filter; low variance = blurry |
| **CIELAB** | A colour space with brightness (L\*), green–red (a\*) and blue–yellow (b\*) |
| **CLAHE** | Contrast enhancement that works on small tiles of the image |
| **OCR** | Reading printed text (expiry dates) from an image |
| **Cascade** | Trying the cheap method first and the expensive one only when needed |

---

## 9. Files

| File | Contains |
|---|---|
| `ai_code/gemini_food_vision_worker.py` | Main worker: OpenCV, gate, Gemini, freshness, expiry, database |
| `ai_code/image_encoders.py` | DINOv2-small (ONNX) feature extractor |
| `ai_code/food_classifier.py` | Softmax classifier + safety gate |
| `ai_code/train_food_classifier.py` | Training and evaluation of the recognizer |
| `ai_code/freshness_model.py` | MobileCLIP-S0 zero-shot + OpenCV freshness score |
| `ai_code/fruit_freshness.py`, `train_freshness_multi.py` | Learned freshness model (off) |
| `ai_code/docs/models/make_model_figures.py` | Regenerates the pictures in this document |
