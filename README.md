# Smart Fridge Visual Recognition & Inventory System

End-to-end IoT, multimodal computer vision, and Flutter inventory management system built around an **ESP32-S3-WROOM-1-N16R8** with an **OV3660 720p camera**, **Supabase**, **Gemini Vision**, **OpenCV**, and a local **MobileCLIP-S0 ONNX** freshness model.

## Repository Structure

- **`esp_code/smart_fridge_esp32/`** — Arduino firmware (`smart_fridge_esp32.ino`) for ESP32-S3-WROOM-1-N16R8:
  - Tactile **INPUT** (`GPIO 21`) & **OUTPUT** (`GPIO 14`) two-step triggers with 50 ms debounce and piezo buzzer (`GPIO 3`) cues.
  - 5V white straw-hat LED flash (`GPIO 41` via 2N2222 NPN switch), 16×2 I²C LCD (`GPIO 1` SDA / `GPIO 40` SCL), and Wi-Fi status LED (`GPIO 42`).
  - OV3660 1280×720 JPEG capture with PSRAM caching, local HTTP preview server (`/` and `/photo.jpg`), idle power-saving (`esp_camera_deinit()` + Wi-Fi modem sleep), and HTTPS upload to Supabase `Photos` bucket.
- **`ai_code/`** — Dual-model Python backend worker:
  - `gemini_food_vision_worker.py` — OpenCV optical preprocessing (Laplacian blur gate, foreground segmentation, perceptual CIELAB $L^*a^*b^*$ & relative blemish detection, CLAHE + unsharp masking) + Model 1 (Gemini Vision structured ID, OCR `EXP` date parsing, mold/blemish detection) + Supabase `food_inventory_logs` sync.
  - `freshness_model.py` — Model 2: local `MobileCLIP-S0` (ONNX Runtime) 3-tier freshness scorer (`fresh` / `aging` / `spoiled`) fused with OpenCV CIELAB metrics and deterministic food-safety shelf-life caps.
- **`app_code/`** — Cross-platform Flutter client (`food_management`, Riverpod + GoRouter + `supabase_flutter`) with pending hardware intake/takeout review, AI freshness & predicted expiry display, live Supabase inventory sync, and zero-waste recipe suggestions.

## Quick Setup

### 1. ESP32-S3 Firmware (`esp_code/`)
1. Copy `esp_code/smart_fridge_esp32/secrets.example.h` to `esp_code/smart_fridge_esp32/secrets.h` and fill in your Wi-Fi & Supabase credentials.
2. Compile and flash for `ESP32S3 Dev Module` (`PSRAM: OPI PSRAM`, `Flash Size: 16MB (128Mb)`).

### 2. Python AI Worker (`ai_code/`)
1. Copy `ai_code/.env.example` to `ai_code/.env` and fill in `SUPABASE_URL`, `SUPABASE_SERVICE_KEY`, `GEMINI_API_KEY`, and `TARGET_USER_EMAIL`.
2. Install dependencies (`pip install -r ai_code/requirements.txt`) and run:
   ```bash
   python -u ai_code/gemini_food_vision_worker.py
   ```
   *(The `MobileCLIP-S0` ONNX weights download automatically into `ai_code/models/mobileclip_s0/` on first setup or via Hugging Face `Xenova/mobileclip_s0`.)*

### 3. Flutter App (`app_code/`)
```bash
cd app_code
flutter pub get
flutter run
```
