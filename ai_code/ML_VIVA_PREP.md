# ML Model — Viva Preparation (questions and answers)

Read section 1 until you can say it from memory. The rest is a question bank: short answers first, with a simple example where it helps.

---

## 1. The 30-second explanation (say this first)

> "My fridge camera takes a photo. A pretrained vision model called **DINOv2** turns the photo into **768 numbers** that describe what it looks like. Then my trained classifier, **softmax (multinomial logistic) regression**, maps those numbers to one of **134 Bangladeshi foods**. I trained it on **48,737 labelled images**. If the model is not confident, or the photo looks unfamiliar, it asks Gemini instead. It gets **98.7 %** right on test photos it never saw during training."

**The analogy:** "DINOv2 is like an experienced eye that already knows how to see shapes, colours and textures. My classifier is like teaching that eye the *names* of Bangladeshi foods."

**Whiteboard diagram:**
```
 Photo ──► DINOv2 (frozen, pretrained) ──► 768 numbers ──► Softmax classifier (trained by me)
                                                                  │
                                                     "Ilish (Hilsa) 96 %"
                                                                  │
                                  confident and familiar? ── yes ──► save to fridge inventory
                                                          └─ no ──► ask Gemini
```

---

## 2. The algorithms, named exactly

| Part | Algorithm / technique | One-line meaning |
|---|---|---|
| Overall approach | **Transfer learning** (feature extraction / "linear probe") | Reuse a model trained on another big task; train only a small new part |
| Feature extractor | **DINOv2-small**, a **Vision Transformer (ViT-S/14)** from Meta (2023), ~21 million parameters, used **frozen** (not changed) | Turns an image into a 768-number "fingerprint" |
| How DINOv2 was pretrained (by Meta) | **Self-supervised learning** (self-distillation, no labels) on 142 million images | It learned to see without anyone labelling the images |
| Classifier | **Multinomial logistic regression** = **softmax regression** (a linear classifier) | One weight vector per food; highest score wins |
| Loss function | **Cross-entropy loss** | Punishes low probability on the correct food |
| Optimiser | **Full-batch gradient descent**, 400 steps, learning rate 1.0 | Repeatedly nudges the weights to reduce the loss |
| Regularisation | **L2 weight decay** (1e-4) | Keeps weights small to avoid overfitting |
| Imbalanced data | **Class-balanced sample weighting** (weight = 1 / class size) | Milk (3 photos) counts as much as Rui (3,240 photos) |
| Pre-processing | Resize → centre crop 224×224 → ImageNet normalisation → **L2-normalise** the embedding | Same input format DINOv2 was trained on |
| Safety gate | **Confidence threshold** (≥ 0.90) + **nearest-prototype cosine similarity** (prototype = average embedding per food and source) | Rejects unsure or unfamiliar photos and sends them to Gemini |
| Evaluation | **Hold-out test split (80/20)**, **5-fold cross-validation**, **confusion matrix**, **ablation study**, **open-set test** | How I proved it works |
| Fruit freshness | Same embedding + **softmax regression** over 3 classes (fresh / aging / spoiled), one model per fruit | Learned freshness instead of guessed |

**Type of ML problem:** **supervised learning**, **multi-class classification** (135 classes). It is not regression or clustering.

---

## 3. Basic questions ("what is…?")

**Q: What is machine learning?**
A: Instead of writing rules by hand ("if green and long, it's a chili"), the computer **learns the rules from examples**. I give it thousands of labelled photos, and it finds the patterns itself.

**Q: What is a model?**
A: The learned result: a file of numbers (weights) plus the formula that uses them. Mine is a 900 KB file containing 768 × 135 weights + 135 biases.

**Q: What is training?**
A: Showing the model labelled examples and adjusting its weights until its answers match the labels as closely as possible.

**Q: What is a label?**
A: The correct answer for an example. In the public datasets it comes from the folder name (e.g. `Ilish/photo1.jpg` → "Ilish"); for my own photos I typed it in.

**Q: What is a dataset?**
A: The collection of examples. Mine has **48,768 images of 135 foods**: 131 of my own photos plus 7 public Bangladeshi datasets (fish, fruits, vegetables, leafy greens, dishes).

**Q: Supervised or unsupervised?**
A: **Supervised**: every training image has a correct label. (DINOv2 itself was pretrained *self-supervised* by Meta, but that's their step, not mine.)

**Q: Classification or regression?**
A: **Classification**: the output is a category (a food name), not a number.

**Q: What is a feature / embedding?**
A: A list of numbers describing an image. DINOv2 gives 768 numbers per photo. Similar-looking foods get similar numbers, so the classifier can separate them.

**Q: What is transfer learning?**
A: Reusing knowledge from one task for another. DINOv2 learned general vision from 142 million images; I reuse it and only train the last step for my foods. It's like a doctor who already knows anatomy learning one new specialty instead of starting medical school again.

**Q: What is a neural network? Is your model deep learning?**
A: A neural network is layers of simple maths units that learn from data. **DINOv2 is a deep neural network (a transformer)**, so yes, deep learning is used, but I keep it frozen. The part I train is a single linear layer with softmax: effectively a one-layer neural network.

**Q: What is a Vision Transformer?**
A: It cuts the image into small patches (14×14 pixels, so a 224×224 image gives 256 patches), treats them like words in a sentence, and uses **attention** to learn how the patches relate to each other. I take the summary token (CLS) and the average of the patch tokens: 384 + 384 = 768 numbers.

**Q: What is softmax?**
A: A function that turns raw scores into probabilities that add up to 100 %. Example: scores for (Ilish, Rui, Tomato) → 96 %, 3 %, 1 %.

**Q: What is a loss function?**
A: A number that measures how wrong the model is. I use **cross-entropy**: if the correct food gets 96 % probability the loss is small; if it gets 5 %, the loss is large.

**Q: What is gradient descent?**
A: The method for reducing the loss. It calculates which direction to change each weight to make the loss smaller, takes a small step, and repeats (I do 400 steps). It's like walking downhill in fog by always stepping in the steepest downward direction.

**Q: What are epochs and learning rate?**
A: One epoch = one pass over all training data. I use full-batch gradient descent, so each of the 400 steps uses all the data. The learning rate (1.0) is the step size.

**Q: What are parameters vs hyperparameters?**
A: **Parameters** are learned during training: my ~103,000 weights (768 × 135 + 135). **Hyperparameters** are chosen by me before training: learning rate 1.0, 400 steps, weight decay 0.0001, temperature/logit scale 30, confidence threshold 0.90.

---

## 4. Questions about your choices ("why…?")

**Q: Why didn't you train a CNN from scratch?**
A: Training a deep network from scratch needs millions of images and a GPU, and would overfit on my ~48k images. Transfer learning gives better accuracy with far less data and trains in about 1 minute on a laptop CPU.

**Q: Why DINOv2 and not something else?**
A: I **tested three models** on the same data: MobileCLIP-S0 (96.1 %), MobileCLIP-S2 (97.6 %) and DINOv2-small (**98.4 %**). DINOv2 was the most accurate, especially on look-alike fish (94.9 % vs 89.4 %), and just as fast (20 ms per photo). It's also Apache-2.0 licensed. (`reports/encoder_comparison.md`)

**Q: Why logistic regression and not SVM, random forest or KNN?**
A: On good embeddings, a linear classifier works very well and is simple, fast and gives **probabilities**, which I need for the confidence threshold. SVMs don't give calibrated probabilities directly; KNN is slower at prediction time and needs all training data stored; random forests work poorly on 768-dimensional embeddings.

**Q: Why class balancing?**
A: Fish make up 65 % of the data (Rui alone has 3,240 photos; Milk has 3). Without balancing, the model would favour big classes. Weighting each photo by 1 / (photos in its class) gives every food equal influence.

**Q: Why the 0.90 threshold?**
A: I **measured** it. I hid 25 foods from training one at a time and checked how often their photos were wrongly accepted. At 0.80 it was 16 %; at 0.90 with a similarity floor of 0.70 it is **3.9 %** on that sample, and **7.5 %** when every food is hidden in turn, and accepted answers are ≈100 % correct.

**Q: Why still use Gemini?**
A: Gemini handles what my model can't: foods it never saw, packaged items (reading expiry dates), and spoilage checks. My model handles about 85 % of photos locally, so Gemini is only a fallback.

**Q: Why public datasets? Why your own photos?**
A: Public datasets give volume and variety (48,637 images). My own photos teach the model what food looks like **through my camera** (colour cast, close-ups, containers). A model trained only on public data got my dishes wrong (it called Buter Dal "Roshmalai").

---

## 5. Questions about results ("how do you know it works?")

**Q: How did you test it?**
A: Three ways:
1. **Hold-out test set:** 20 % of public images (9,727) were kept out of training and used only for testing → **98.7 %**.
2. **5-fold cross-validation** on my own photos: split into 5 parts, train on 4 and test on the 5th, repeat 5 times → **100 %**.
3. **Open-set test:** foods hidden from training → only **7.5 %** wrongly accepted (every food hidden in turn).

**Q: What is accuracy?**
A: Correct predictions ÷ total predictions. 98.7 % means about 13 mistakes per 1,000 test photos.

**Q: What is a confusion matrix?**
A: A table with true foods as rows and predicted foods as columns. The diagonal shows correct answers; anything off the diagonal shows which foods get mixed up. Mine shows the main confusions are between similar carps (Rui ↔ Mrigel ↔ Grass Carp). (`reports/confusion_fish.png`)

**Q: What are precision and recall?**
A: **Precision**: of the photos the model *called* X, how many really were X. **Recall**: of the photos that really *were* X, how many the model found. Example from the freshness model: **spoiled recall is 94.3 %**, so it catches 94 of every 100 spoiled fruits.

**Q: What is overfitting? How did you avoid it?**
A: Overfitting means memorising the training data and failing on new data. I avoided it by:
- keeping the big model frozen and training only ~103k parameters;
- using weight decay;
- testing only on data the model never saw.
The test accuracy (98.7 %) is close to the training accuracy, which shows it isn't just memorising.

**Q: What is underfitting?**
A: The model is too simple to learn the patterns, so it's bad even on training data. Not the case here: training and test accuracy are both high.

**Q: Why not 100 %?**
A: Some foods genuinely look alike (Rui vs Mrigel are both carps), and some classes have very few photos (Bandhakopi has only 6 test images). Even people confuse those carps.

**Q: What is an ablation study? Did you do one?**
A: Removing one part to see how much it matters. I trained (a) with my photos only, (b) plus public data without fish, (c) with all data. Adding public data removed every confidently-wrong answer on my photos.

---

## 6. Hard / tricky questions (answer honestly)

**Q: Didn't you just use someone else's model? What did *you* do?**
A: I used a pretrained feature extractor, which is standard practice (like using a library). My work:
- collected and merged **48,768 images** from 8 sources, with Bangladeshi names;
- **trained the classifier** for 135 foods;
- **compared 3 feature extractors** and picked the best;
- designed and **calibrated the safety gate** with an open-set test;
- built a **learned freshness model** and showed the old method was at chance level;
- integrated everything into the live fridge system.

**Q: Is 100 % on your own photos real?**
A: It's **optimistic**. Each dish was photographed in one session, so training and test photos look very similar (this is called **data leakage**). A fair test needs photos taken on a different day. That's my next step.

**Q: Could the test accuracy be inflated?**
A: Possibly a little. Public datasets often contain several photos of the same item, and the 80/20 split was random, so near-duplicates can end up on both sides.

**Q: What happens with a food it has never seen, like Malta?**
A: The safety gate checks familiarity. The malta photo was guessed as "Papaya 93 %" but its similarity to papaya photos was too low (0.63 < 0.70), so it was sent to Gemini. When every food is hidden from training in turn, only 7.5 % slip through.

**Q: What about non-food, like a hand or an empty frame?**
A: Same gate: all 4 non-food test images were rejected. There is no explicit "not food" class yet; adding one is future work.

**Q: How does freshness work? Is it ML?**
A: For **7 fruits** it is now learned: the same embedding plus softmax over fresh / aging / spoiled, trained on the Bangladeshi Fruit Grade dataset → **89 %** accuracy. The original rule-based method scored **28.6 %**, about chance level (33 %) on the same photos. Other foods still use the original method. **But** when I tested it on my own fridge camera, three photos of the *same* banana bunch got three different answers (spoiled / fresh / aging), each nearly 100 % sure. So I **switched it off by default** until I have labelled fridge photos to validate it. A high dataset score doesn't guarantee real-world performance; you have to test on your own deployment data. Cooked food and raw fish use time-based safety limits (3 days / 2 days), because spoilage is often invisible.

**Q: Did you try to improve freshness?**
A: Yes. I merged 3 public freshness datasets (14,015 photos, 16 fruits and vegetables) and trained on normalized photos plus simulated fridge-camera photos. Within a dataset it scores **94.7 %** (98 % for spoiled vs not). Then I ran a **cross-dataset test**: train on some datasets and test on one the model has never seen. Accuracy drops to **76 %**. So the model partly learns each dataset's photo style, not just freshness. That's why I keep it switched off until I validate it on my own fridge photos.

**Q: What is a cross-dataset test and why does it matter?**
A: You test on data from a different source (another photographer, background or camera) than the training data. It's the best estimate of how the model will do on *new* photos, like my fridge camera. Normal cross-validation only mixes photos from the same sources, so it's optimistic.

**Q: What would be a better way to judge freshness?**
A: Combine signals: **time in the fridge** (the system already records when an item was added) with typical shelf life, the **camera**, and a cheap **gas sensor** on the ESP32 that smells spoilage before you can see it. And collect a time-lapse of my own fridge photos as training data.

**Q: What are the limitations?**
A:
1. Own-photo test is optimistic (same session).
2. Public data looks different from my camera (domain gap).
3. Fish photos are whole market fish, not cut pieces or curry.
4. Freshness labels exist for only 7 fruits, and those photos were often taken on different backgrounds per grade, so the model might partly use the background. The camera test confirmed this risk, so it is switched off for now.

**Q: How would you improve it?**
A:
1. Photograph each food on different days and keep a fixed test day.
2. Run daily photo series of ageing food with human labels, to extend learned freshness.
3. Add a "not food" class.
4. Try a larger encoder (DINOv2-base) or fine-tuning.

**Q: Where does it run? How fast? Does it need internet?**
A: On a normal laptop CPU, about **20 ms per photo**, **no internet needed** for local answers. No GPU. Training takes about 1 minute.

**Q: Is the data legal to use?**
A: Yes. All public datasets are CC BY 4.0 or CC0 (free with credit), DINOv2 is Apache 2.0, and the datasets are credited in the report.

---

## 7. Numbers to remember

| What | Number |
|---|---|
| Foods (classes) | **135** |
| Training images | **48,768** (131 own + 48,637 public, 7 datasets) |
| Embedding size | **768** (DINOv2-small) |
| Learned parameters | **≈103,000** |
| Test accuracy (9,727 unseen photos) | **98.7 %** |
| Fish accuracy (28 species) | **98.3 %** |
| Answered locally / correct when local | **85 %** / **≈100 %** |
| Never-seen foods wrongly accepted | **7.5 %** with every food hidden in turn (25-food sample: 16 % → 3.9 % after calibration) |
| Encoder comparison | S0 96.1 % · S2 97.6 % · **DINOv2 98.4 %** |
| Fruit freshness: learned vs original | **89.0 %** vs 28.6 % (on dataset; disabled in the fridge until validated on camera photos) |
| Freshness v3 (3 datasets, 16 foods) | **94.7 %** within dataset → **76 %** cross-dataset (still off by default) |
| Real camera test (6 photos) | 3/3 non-food rejected; 3/3 bananas top-1 correct but sent to Gemini (too cautious, no wrong answers) |
| Speed | **~20 ms/photo**, CPU only |
| Training time | **~1 minute** |

## 8. If you get stuck
- **Don't know?** Say: "I haven't measured that yet, but here is how I would test it…" Professors value that more than guessing.
- **Show, don't tell:** run `python3 classify_image.py <photo>` and open `reports/confusion_fish.png`.
- **Bring the conversation back** to what you measured: test accuracy, the encoder comparison, the open-set test, and the freshness comparison.
