import os
import io
import json
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Literal
import cv2
import numpy as np
from PIL import Image
from supabase import create_client, Client
from google import genai
from google.genai import types
from pydantic import BaseModel, Field
from freshness_model import freshness_model, FreshnessPrediction
from food_classifier import food_classifier
from food_names import english_part, to_display
from fruit_freshness import fruit_freshness

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _load_env_files():
    """Load key=value pairs from .env in ai_code/ or project root if not already set."""
    candidates = [
        os.path.join(BASE_DIR, ".env"),
        os.path.join(os.path.dirname(BASE_DIR), ".env"),
    ]
    for path in candidates:
        if not os.path.isfile(path):
            continue
        with open(path, "r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value


_load_env_files()

# ================= CONFIGURATION =================
SUPABASE_URL = os.environ.get("SUPABASE_URL", "https://jwotitqnioaibeapqjgi.supabase.co")
SUPABASE_KEY = os.environ.get("SUPABASE_SERVICE_KEY") or os.environ.get("SUPABASE_KEY", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
TARGET_USER_EMAIL = os.environ.get("TARGET_USER_EMAIL", "")  # set TARGET_USER_EMAIL in ai_code/.env
TARGET_USER_ID = os.environ.get("TARGET_USER_ID", "")

STORAGE_BUCKET = "Photos"
LOGS_TABLE = "food_inventory_logs"
INVENTORY_TABLE = "current_fridge_inventory"
PROCESSED_LOG_FILE = os.path.join(BASE_DIR, "processed_photos.json")
BARCODE_CACHE_FILE = os.path.join(BASE_DIR, "barcode_cache.json")
POLL_INTERVAL_SEC = 3

MIN_SHARPNESS = 0.8
MIN_CONFIDENCE = 0.55
GEMINI_TIMEOUT_MS = 12_000

# Local food recognizer (train_food_classifier.py). Set USE_LOCAL_CLASSIFIER=0 to always use Gemini.
USE_LOCAL_CLASSIFIER = os.environ.get("USE_LOCAL_CLASSIFIER", "1").strip().lower() not in ("0", "false", "no")
LOCAL_MIN_CONFIDENCE = 0.90  # must match train_food_classifier.py (calibrated by its unknown-food test)
# Visible dark spots → let Gemini inspect for mold/rot (the local model only identifies the food)
LOCAL_MAX_BLEMISH_RATIO = 0.15
# Trained fruit freshness (train_fruit_freshness.py). OFF by default: 89 % on the Fruit Grade dataset,
# but inconsistent on fridge-camera photos (same banana bunch → spoiled / fresh / aging, 2026-12-06).
# Set USE_LEARNED_FRUIT_FRESHNESS=1 to enable once validated on labelled fridge photos.
USE_LEARNED_FRUIT_FRESHNESS = os.environ.get("USE_LEARNED_FRUIT_FRESHNESS", "0").strip().lower() not in ("0", "false", "no")

# Fast, reliable free-tier models first to conserve quota and avoid timeouts;
# automatically fails over across separate model quota buckets on 429/503.
MODEL_CASCADE = [
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.6-flash",
    "gemini-4-hydrogen",
    "gemini-3.7-flash",
    "gemma-4-26b-a4b-it",
]

BASE_SHELF_LIFE_DAYS = {
    "leafy_greens": 4,
    "firm_vegetables": 8,
    "fruits": 7,
    "dairy_opened": 4,
    "dairy_sealed": 14,
    "cooked_leftovers": 3,
    "raw_meat_fish": 2,
    "condiments_jars": 30,
    "other": 5,
}

CATEGORY_DISPLAY_LABELS = {
    "leafy_greens": "Leafy Greens",
    "firm_vegetables": "Vegetables",
    "fruits": "Fruits",
    "dairy_opened": "Dairy (Opened)",
    "dairy_sealed": "Dairy",
    "cooked_leftovers": "Leftovers",
    "raw_meat_fish": "Meat & Fish",
    "condiments_jars": "Condiments",
    "other": "General",
}

supabase: Client | None = None
gemini_client: genai.Client | None = None


def _resolve_target_user_id() -> str:
    """Resolve and verify the target Supabase Auth user UUID for TARGET_USER_EMAIL."""
    global TARGET_USER_ID
    if TARGET_USER_ID:
        return TARGET_USER_ID
    users = supabase.auth.admin.list_users()
    for user in users:
        if (user.email or "").strip().lower() == TARGET_USER_EMAIL.strip().lower():
            TARGET_USER_ID = str(user.id)
            return TARGET_USER_ID
    raise RuntimeError(f"Could not find Supabase user with email '{TARGET_USER_EMAIL}'")


def init_clients():
    """Validate required API keys and initialize Supabase and Gemini clients."""
    global supabase, gemini_client
    if not SUPABASE_KEY or not GEMINI_API_KEY:
        raise RuntimeError(
            "Missing SUPABASE_KEY (or SUPABASE_SERVICE_KEY) or GEMINI_API_KEY in environment/.env"
        )
    if supabase is None:
        supabase = create_client(SUPABASE_URL, SUPABASE_KEY)
    if gemini_client is None:
        gemini_client = genai.Client(
            api_key=GEMINI_API_KEY,
            http_options=types.HttpOptions(timeout=GEMINI_TIMEOUT_MS),
        )
    uid = _resolve_target_user_id()
    freshness_model._ensure_loaded()
    print(f"[AUTH] Routing all live fridge updates exclusively to {TARGET_USER_EMAIL} (uid={uid})")
    print("[MODEL 2] Local MobileCLIP-S0 ONNX freshness model loaded.")
    global USE_LOCAL_CLASSIFIER
    if USE_LOCAL_CLASSIFIER:
        if food_classifier.is_available():
            print(f"[LOCAL] Food recognizer loaded ({food_classifier.num_classes} foods); "
                  f"Gemini used below confidence {LOCAL_MIN_CONFIDENCE:.2f}.")
        else:
            USE_LOCAL_CLASSIFIER = False
            print("[LOCAL] Food recognizer not trained yet (run train_food_classifier.py); using Gemini only.")
    else:
        print("[LOCAL] Food recognizer disabled (USE_LOCAL_CLASSIFIER=0); using Gemini only.")


# ================= STRUCTURED OUTPUT SCHEMA =================
CategoryType = Literal[
    "leafy_greens",
    "firm_vegetables",
    "fruits",
    "dairy_opened",
    "dairy_sealed",
    "cooked_leftovers",
    "raw_meat_fish",
    "condiments_jars",
    "other",
]

PackagingStateType = Literal[
    "raw_produce",
    "sealed_package",
    "opened_package",
    "cooked_container",
]


class FoodAnalysisResult(BaseModel):
    # Reasoning & evidence fields come FIRST to anchor classification and scoring.
    visual_observation: str = Field(
        description="Concise factual description of the visible object, colors, surface texture, packaging, and any printed text before classifying"
    )
    is_food_detected: bool = Field(
        description="True if a recognizable food item or beverage is clearly visible; false for empty fridge, hand only, non-food object, or unreadable blur"
    )
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description="Identification confidence from 0.0 (uncertain) to 1.0 (certain)",
    )
    item_name: str = Field(
        description="Singular food name in Bangladeshi style 'Bangla (English)' (e.g., 'Begun (Eggplant)', 'Kacha Morich (Green Chili)', 'Dudh (Milk)', 'Ilish (Hilsa)'), Bangla-only for dishes (e.g., 'Buter Dal'), or 'Unknown' if not food"
    )
    estimated_quantity: int = Field(
        default=1,
        ge=1,
        le=20,
        description="Count of discrete food units/packages clearly visible in the frame (default 1)",
    )
    category: CategoryType = Field(
        description="Exact food shelf-life category"
    )
    packaging_state: PackagingStateType = Field(
        description="Packaging state of the item"
    )
    printed_expiry_date: str | None = Field(
        default=None,
        description="Printed EXP / Best Before / Use By date in YYYY-MM-DD format if clearly visible via OCR (ignore MFD/PKD manufacturing dates), else null",
    )
    mold_or_rot_detected: bool = Field(
        description="True if visible fuzzy mold, slimy decay, or active rot is present"
    )
    blemish_severity: int = Field(
        ge=0,
        le=10,
        description="Severity of bruising, dark spots, or spoilage blemishes from 0 (none) to 10 (severe)",
    )
    spoilage_signs: str = Field(
        description="Brief observation of skin condition, wilting, bruising, mold, or packaging integrity"
    )


# ================= OPENCV OPTICAL FEATURE EXTRACTION & ENHANCEMENT =================
def _segment_foreground_mask(roi_bgr: np.ndarray) -> np.ndarray:
    """Create a foreground mask in the center ROI excluding dark background surfaces."""
    hsv = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2HSV)
    lab = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2LAB)
    l_ch = lab[:, :, 0]
    s_ch = hsv[:, :, 1]

    # Foreground is either reasonably illuminated (L >= 28) or color-saturated (S >= 30)
    mask = ((l_ch >= 28) | (s_ch >= 30)).astype(np.uint8) * 255
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

    fg_pixels = int(np.count_nonzero(mask))
    total_pixels = mask.shape[0] * mask.shape[1]
    if fg_pixels < max(100, int(0.05 * total_pixels)):
        # Fallback to inner 40% box if object is very dark or low-contrast
        h, w = mask.shape
        mask.fill(0)
        mask[int(h * 0.25):int(h * 0.75), int(w * 0.25):int(w * 0.75)] = 255

    return mask > 0


def extract_optical_metrics(image_bytes: bytes) -> dict:
    """Extract sharpness and foreground-segmented CIELAB (L*a*b*), yellowing, and blemish ratio."""
    np_arr = np.frombuffer(image_bytes, np.uint8)
    bgr = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)
    if bgr is None:
        return {
            "sharpness": 0.0,
            "L_star": 0.0,
            "a_star": 0.0,
            "b_star": 0.0,
            "green_ratio": 0.0,
            "yellow_ratio": 0.0,
            "blemish_ratio": 0.0,
            "foreground_coverage": 0.0,
        }

    h, w, _ = bgr.shape
    roi = bgr[int(h * 0.2):int(h * 0.8), int(w * 0.2):int(w * 0.8)]
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())

    fg_mask = _segment_foreground_mask(roi)
    fg_count = max(1, int(np.count_nonzero(fg_mask)))
    fg_coverage = fg_count / float(roi.shape[0] * roi.shape[1])

    # OpenCV 8-bit LAB uses L in [0,255] and a,b shifted by +128; convert to standard CIELAB
    lab = cv2.cvtColor(roi, cv2.COLOR_BGR2LAB)
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)

    fg_l = lab[:, :, 0][fg_mask].astype(np.float32) * (100.0 / 255.0)
    fg_a = lab[:, :, 1][fg_mask].astype(np.float32) - 128.0
    fg_b = lab[:, :, 2][fg_mask].astype(np.float32) - 128.0
    fg_s = hsv[:, :, 1][fg_mask].astype(np.float32)

    median_l = float(np.median(fg_l))
    dark_spot_cutoff = max(12.0, median_l * 0.52)

    green_ratio = float(np.sum(fg_a < -8.0)) / fg_count
    yellow_ratio = float(np.sum((fg_b > 12.0) & (fg_a >= -8.0))) / fg_count
    # Dark spots relative to the item's own median brightness (ignores indoor shadows)
    blemish_ratio = float(np.sum((fg_l < dark_spot_cutoff) & (fg_s < 55.0))) / fg_count

    return {
        "sharpness": round(sharpness, 2),
        "L_star": round(float(np.mean(fg_l)), 2),
        "a_star": round(float(np.mean(fg_a)), 2),
        "b_star": round(float(np.mean(fg_b)), 2),
        "green_ratio": round(green_ratio, 4),
        "yellow_ratio": round(yellow_ratio, 4),
        "blemish_ratio": round(blemish_ratio, 4),
        "foreground_coverage": round(fg_coverage, 3),
    }


def build_enhanced_image(image_bytes: bytes, max_width: int = 896) -> Image.Image:
    """Create a single resized, CLAHE-enhanced & sharpened frame to cut image tokens by >50%."""
    np_arr = np.frombuffer(image_bytes, np.uint8)
    bgr = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)
    if bgr is None:
        return Image.open(io.BytesIO(image_bytes))

    h, w, _ = bgr.shape
    if w > max_width:
        scale = max_width / float(w)
        bgr = cv2.resize(bgr, (max_width, int(h * scale)), interpolation=cv2.INTER_AREA)

    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=1.8, tileGridSize=(8, 8))
    cl = clahe.apply(l_ch)
    enhanced_bgr = cv2.cvtColor(cv2.merge((cl, a_ch, b_ch)), cv2.COLOR_LAB2BGR)

    blurred = cv2.GaussianBlur(enhanced_bgr, (0, 0), sigmaX=1.1)
    sharpened_bgr = cv2.addWeighted(enhanced_bgr, 1.3, blurred, -0.3, 0)
    rgb = cv2.cvtColor(sharpened_bgr, cv2.COLOR_BGR2RGB)
    return Image.fromarray(rgb)


# ================= BARCODE DECODING & OPEN FOOD FACTS LOOKUP =================
_BARCODE_DETECTOR = cv2.barcode.BarcodeDetector() if hasattr(cv2, "barcode") else None


def decode_barcode(image_bytes: bytes) -> dict | None:
    """Decode EAN_13/UPC_A/etc. locally on CPU using OpenCV's BarcodeDetector."""
    if _BARCODE_DETECTOR is None:
        return None
    np_arr = np.frombuffer(image_bytes, np.uint8)
    bgr = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)
    if bgr is None:
        return None

    # Try original orientation and 90-degree rotation (vertical barcodes on jars/bottles)
    candidates = [bgr, cv2.rotate(bgr, cv2.ROTATE_90_CLOCKWISE)]
    for frame in candidates:
        ok, decoded_info, decoded_type, _ = _BARCODE_DETECTOR.detectAndDecodeWithType(frame)
        if not ok or not decoded_info:
            continue
        for idx, code in enumerate(decoded_info):
            code_clean = (code or "").strip()
            if code_clean:
                fmt = (decoded_type[idx] if idx < len(decoded_type) else "") or "UNKNOWN"
                return {"barcode": code_clean, "format": fmt}
    return None


def _load_barcode_cache() -> dict:
    if os.path.exists(BARCODE_CACHE_FILE):
        try:
            with open(BARCODE_CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except Exception:
            pass
    return {}


def _save_barcode_cache(cache: dict):
    with open(BARCODE_CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache, f, indent=2, ensure_ascii=False, sort_keys=True)


def remember_barcode_identity(barcode_info: dict | None, analysis: "FoodAnalysisResult"):
    """Persist Gemini-identified food name to local barcode cache when public DB had no entry."""
    if not barcode_info or barcode_info.get("found"):
        return
    if not (analysis.is_food_detected and analysis.confidence >= MIN_CONFIDENCE):
        return
    code = barcode_info.get("barcode")
    if not code:
        return
    cache = _load_barcode_cache()
    cache[code] = {
        "barcode": code,
        "format": barcode_info.get("format", "UNKNOWN"),
        "found": True,
        "product_name": analysis.item_name,
        "category": analysis.category,
        "packaging_state": analysis.packaging_state,
        "brand": barcode_info.get("brand"),
        "packaging_size": barcode_info.get("packaging_size"),
        "source": "gemini_vision",
    }
    _save_barcode_cache(cache)
    print(f"[BARCODE] Learned {code} -> '{analysis.item_name}' in {os.path.basename(BARCODE_CACHE_FILE)}")


def lookup_barcode_openfoodfacts(barcode_hit: dict | None, timeout_sec: float = 4.0) -> dict | None:
    """Check local barcode cache first, then query Open Food Facts API v2."""
    if not barcode_hit:
        return None
    code = barcode_hit["barcode"]
    cache = _load_barcode_cache()
    cached = cache.get(code)
    if isinstance(cached, dict) and cached.get("found"):
        return {**cached, "source": "local_cache"}

    info = {
        "barcode": code,
        "format": barcode_hit.get("format", "UNKNOWN"),
        "found": False,
        "product_name": None,
        "brand": None,
        "packaging_size": None,
        "source": "openfoodfacts",
    }
    url = (
        f"https://world.openfoodfacts.org/api/v2/product/{code}.json"
        "?fields=product_name,product_name_en,brands,quantity,categories_tags"
    )
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "SmartFridgeVision/1.0 (https://github.com/sooooojib/fridge_esp)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        if payload.get("status") == 1 and isinstance(payload.get("product"), dict):
            prod = payload["product"]
            name = (prod.get("product_name_en") or prod.get("product_name") or "").strip()
            brand = (prod.get("brands") or "").strip()
            size = (prod.get("quantity") or "").strip()
            if name or brand:
                info["found"] = True
                info["product_name"] = name or None
                info["brand"] = brand or None
                info["packaging_size"] = size or None
                cache[code] = info
                _save_barcode_cache(cache)
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            print(f"[BARCODE] Open Food Facts HTTP {exc.code} for {code}")
    except Exception as exc:
        print(f"[BARCODE] Lookup skipped for {code}: {exc}")

    return info


# ================= INVENTORY CONTEXT HELPERS =================
def get_known_inventory_items() -> list[str]:
    """Fetch existing item names belonging to TARGET_USER_ID so Gemini reuses exact names."""
    uid = _resolve_target_user_id()
    names: dict[str, str] = {}
    try:
        res = (
            supabase.table(LOGS_TABLE)
            .select("detected_items, notes")
            .eq("has_food", True)
            .order("created_at", desc=True)
            .limit(100)
            .execute()
        )
        for row in (res.data or []):
            notes = row.get("notes") or ""
            row_owned_by_target = f"[uid:{uid}]" in notes
            for item in (row.get("detected_items") or []):
                if not isinstance(item, dict):
                    continue
                item_uid = item.get("user_id")
                if item_uid != uid and not (item_uid is None and row_owned_by_target):
                    continue
                name = (item.get("name") or "").strip()
                if name:
                    names.setdefault(name.lower(), name)
    except Exception:
        pass

    return sorted(names.values())


# ================= GEMINI VISION + SHELF-LIFE ENGINE =================
def analyze_food_image(
    image_bytes: bytes,
    optical_metrics: dict,
    today_str: str,
    known_items: list[str],
    barcode_info: dict | None = None,
) -> FoodAnalysisResult:
    """Run Gemini Vision on a single enhanced, token-efficient image with model fallback cascade."""
    enhanced_pil = build_enhanced_image(image_bytes)
    contents: list = [enhanced_pil]

    known_hint = (
        f"Existing items tracked in this fridge: {json.dumps(known_items)}. "
        "If the photo shows one of these items, reuse its EXACT spelling as item_name. "
        if known_items
        else ""
    )

    barcode_hint = ""
    if barcode_info:
        if barcode_info.get("found"):
            barcode_hint = (
                f"Decoded Barcode ({barcode_info['format']}: {barcode_info['barcode']}) matched in Open Food Facts: "
                f"product_name='{barcode_info.get('product_name')}', brand='{barcode_info.get('brand')}', "
                f"packaging_size='{barcode_info.get('packaging_size')}'. "
                "Prefer this verified product identity unless clearly mismatched.\n"
            )
        else:
            barcode_hint = (
                f"Decoded Barcode ({barcode_info['format']}: {barcode_info['barcode']}) was detected locally "
                "(not found in Open Food Facts catalog); inspect label/packaging text and contents closely.\n"
            )

    prompt = (
        f"You are analyzing a close-range contrast-enhanced photo taken on {today_str} by a smart fridge camera mounted outside the fridge. "
        "Ignore any background desk, wall, paper, or room clutter—focus strictly on the primary food item held in the foreground center. "
        f"Foreground-segmented OpenCV metrics (standard CIELAB: L* 0-100, a* negative=green/positive=red, b* positive=yellow): "
        f"{json.dumps(optical_metrics)}. "
        f"{known_hint}"
        f"{barcode_hint}"
        "Rules:\n"
        "1) Fill visual_observation first by describing what is physically visible.\n"
        "2) Set is_food_detected=false if no food/beverage is clearly visible (e.g., empty space, hand only, non-food bottle/object, or unreadable blur).\n"
        "3) Name foods the Bangladeshi way as 'Bangla name (English name)' in Latin letters, singular "
        "(e.g., 'Begun (Eggplant)', 'Kacha Morich (Green Chili)', 'Dhone Pata (Coriander)', 'Palong Shak (Spinach)', "
        "'Potol (Pointed Gourd)', 'Korola (Bitter Gourd)', 'Lau (Bottle Gourd)', 'Alu (Potato)', 'Peyaj (Onion)', "
        "'Ilish (Hilsa)', 'Rui (Rohu)', 'Dudh (Milk)', 'Doi (Yogurt)', 'Dim (Egg)'). Use just the Bangla name for "
        "Bangladeshi dishes (e.g., 'Katol Mach Bhaji', 'Buter Dal', 'Pakora'), and the plain name when English is "
        "the everyday word (e.g., 'Tomato', 'Malta', 'Burger', or a packaged product's brand name).\n"
        "4) Set estimated_quantity to the count of visible discrete units (e.g., 3 tomatoes -> 3, 1 bottle -> 1).\n"
        "5) Check closely for printed EXP / Best Before / Use By dates via OCR (ignore MFD / PKD manufacturing dates).\n"
        "6) Report mold_or_rot_detected, blemish_severity (0-10), and brief spoilage_signs (freshness scoring itself is computed by a separate local neural model)."
    )
    contents.append(prompt)

    last_exc: Exception | None = None
    for model_name in MODEL_CASCADE:
        try:
            response = gemini_client.models.generate_content(
                model=model_name,
                contents=contents,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=FoodAnalysisResult,
                    temperature=0.1,
                ),
            )
            result = FoodAnalysisResult.model_validate_json(response.text)
            # Same naming as the local recognizer, e.g. 'Brinjal' / 'Begun' -> 'Begun (Eggplant)'
            result.item_name = to_display(result.item_name)
            return result
        except Exception as exc:
            last_exc = exc
            print(f"[WARN] Model '{model_name}' failed: {exc}")

    raise RuntimeError(f"All Gemini models failed: {last_exc}")


def try_local_classification(
    image_bytes: bytes,
    metrics: dict,
    barcode_info: dict | None,
) -> FoodAnalysisResult | None:
    """Identify the food with the local recognizer; return None when Gemini should decide instead.

    Gemini is still used for: packaged/barcoded items (expiry-date OCR), visible blemishes
    (mold/rot inspection), low-confidence predictions and unfamiliar images.
    """
    if not USE_LOCAL_CLASSIFIER:
        return None
    if barcode_info:
        print("[LOCAL] Barcode present → Gemini (packaged item, needs label/expiry reading)")
        return None
    try:
        with Image.open(io.BytesIO(image_bytes)) as im:
            pred = food_classifier.predict(im)
    except Exception as exc:
        print(f"[LOCAL] Recognizer error → Gemini: {exc}")
        return None

    print(f"[LOCAL] {pred.describe()}")
    if not pred.is_familiar:
        print("[LOCAL] Image unlike any trained food → Gemini")
        return None
    if pred.confidence < LOCAL_MIN_CONFIDENCE:
        print(f"[LOCAL] Confidence below {LOCAL_MIN_CONFIDENCE:.2f} → Gemini")
        return None
    blemish = float(metrics.get("blemish_ratio", 0.0))
    if blemish > LOCAL_MAX_BLEMISH_RATIO:
        print(f"[LOCAL] Blemish ratio {blemish:.2f} > {LOCAL_MAX_BLEMISH_RATIO} → Gemini spoilage check")
        return None

    alts = ", ".join(f"{n} {p:.2f}" for n, p in pred.top3)
    return FoodAnalysisResult(
        visual_observation=f"Identified by local food recognizer (top-3: {alts})",
        is_food_detected=True,
        confidence=round(pred.confidence, 3),
        item_name=pred.label,
        estimated_quantity=1,
        category=pred.category,
        packaging_state=pred.packaging_state,
        printed_expiry_date=None,
        mold_or_rot_detected=False,
        blemish_severity=min(10, round(blemish * 40)),
        spoilage_signs=f"No Gemini inspection; OpenCV blemish ratio {blemish:.2f} (below review threshold)",
    )


def predict_freshness_local(
    image_bytes: bytes,
    result: FoodAnalysisResult,
    metrics: dict,
    today_dt: datetime,
) -> FreshnessPrediction:
    """Model 2: Run local MobileCLIP-S0 ONNX + OpenCV CIELAB freshness predictor.

    For fruits with a trained freshness model (fruit_freshness.py) its fresh/aging/spoiled
    probabilities replace the zero-shot prompt score. It sees the original photo, like in training.
    """
    enhanced_pil = build_enhanced_image(image_bytes)
    learned = None
    if USE_LEARNED_FRUIT_FRESHNESS:
        try:
            with Image.open(io.BytesIO(image_bytes)) as raw:
                learned = fruit_freshness.predict(raw, result.item_name, result.category)
        except Exception as exc:
            print(f"[FRESHNESS] Learned fruit model error, using zero-shot method: {exc}")
    return freshness_model.predict(
        pil_img=enhanced_pil,
        item_name=english_part(result.item_name),  # CLIP text prompts work best in English
        category=result.category,
        packaging_state=result.packaging_state,
        metrics=metrics,
        mold_or_rot_detected=result.mold_or_rot_detected,
        blemish_severity=result.blemish_severity,
        printed_expiry_date=result.printed_expiry_date,
        today_dt=today_dt,
        learned_states=(learned.p_fresh, learned.p_aging, learned.p_spoiled) if learned else None,
        learned_source=learned.source if learned else "",
    )


def compute_expiry_date(
    result: FoodAnalysisResult,
    calibrated_freshness: int,
    today_dt: datetime,
) -> str:
    """Use validated OCR expiry for sealed packages, or hybrid shelf-life with safety caps."""
    if result.mold_or_rot_detected:
        return today_dt.strftime("%Y-%m-%d")

    if result.printed_expiry_date and result.packaging_state == "sealed_package":
        try:
            parsed = datetime.strptime(result.printed_expiry_date, "%Y-%m-%d")
            delta_days = (parsed.date() - today_dt.date()).days
            if -30 <= delta_days <= 3650:
                return parsed.strftime("%Y-%m-%d")
            print(f"[WARN] Ignoring implausible OCR expiry '{result.printed_expiry_date}', using hybrid estimate")
        except ValueError:
            pass

    base_days = BASE_SHELF_LIFE_DAYS.get(result.category, 5)
    if result.packaging_state == "opened_package" and result.category.startswith("dairy"):
        base_days = BASE_SHELF_LIFE_DAYS["dairy_opened"]

    predicted_days = max(1, round(base_days * (calibrated_freshness / 100.0)))

    # Strict food-safety shelf-life caps for high-risk categories
    if result.category == "raw_meat_fish":
        predicted_days = min(predicted_days, 2)
    elif result.category == "cooked_leftovers":
        predicted_days = min(predicted_days, 3)

    expiry_dt = today_dt + timedelta(days=predicted_days)
    return expiry_dt.strftime("%Y-%m-%d")


# ================= SUPABASE INVENTORY SYNC =================
def _already_logged_in_db(filename: str) -> bool:
    try:
        res = (
            supabase.table(LOGS_TABLE)
            .select("id")
            .eq("filename", filename)
            .limit(1)
            .execute()
        )
        return bool(res.data)
    except Exception:
        return False


def _sync_inventory_table(
    action: str,
    result: FoodAnalysisResult,
    calibrated_freshness: int,
    expiry_date: str,
    image_url: str,
    now_iso: str,
):
    """Best-effort upsert to current_fridge_inventory if it is a writable table (no-op if SQL view)."""
    qty_delta = max(1, result.estimated_quantity)
    try:
        existing = (
            supabase.table(INVENTORY_TABLE)
            .select("*")
            .ilike("item_name", result.item_name)
            .execute()
        )
        rows = existing.data or []

        if action == "input":
            if rows:
                row = rows[0]
                new_qty = int(row.get("quantity", 0)) + qty_delta
                supabase.table(INVENTORY_TABLE).update({
                    "quantity": new_qty,
                    "freshness_score": calibrated_freshness,
                    "predicted_expiry_date": expiry_date,
                    "last_image_url": image_url,
                    "updated_at": now_iso,
                }).eq("id", row["id"]).execute()
            else:
                supabase.table(INVENTORY_TABLE).insert({
                    "item_name": result.item_name,
                    "category": result.category,
                    "quantity": qty_delta,
                    "freshness_score": calibrated_freshness,
                    "predicted_expiry_date": expiry_date,
                    "last_image_url": image_url,
                    "created_at": now_iso,
                    "updated_at": now_iso,
                }).execute()
        elif action == "output":
            if not rows:
                print(f"[WARN] [OUTPUT] '{result.item_name}' not found in {INVENTORY_TABLE}")
                return
            row = rows[0]
            new_qty = int(row.get("quantity", 1)) - qty_delta
            if new_qty <= 0:
                supabase.table(INVENTORY_TABLE).delete().eq("id", row["id"]).execute()
            else:
                supabase.table(INVENTORY_TABLE).update({
                    "quantity": new_qty,
                    "last_image_url": image_url,
                    "updated_at": now_iso,
                }).eq("id", row["id"]).execute()
    except Exception as exc:
        print(f"[INFO] Skipped direct {INVENTORY_TABLE} write ({exc})")


def update_inventory(
    filename: str,
    action: str,
    result: FoodAnalysisResult,
    calibrated_freshness: int,
    expiry_date: str,
    image_url: str,
    now_iso: str,
    barcode_info: dict | None = None,
    recognition_source: str = "gemini",
):
    """Log capture to food_inventory_logs for the Flutter app and sync inventory table if writable."""
    has_food = result.is_food_detected and result.confidence >= MIN_CONFIDENCE
    display_category = CATEGORY_DISPLAY_LABELS.get(result.category, result.category)
    qty = max(1, result.estimated_quantity)

    uid = _resolve_target_user_id()

    if not _already_logged_in_db(filename):
        detected_payload = []
        if has_food:
            item_entry = {
                "name": result.item_name,
                "user_id": uid,
                "category": display_category,
                "shelf_life_category": result.category,
                "packaging_state": result.packaging_state,
                "quantity": qty,
                "expiry_date": expiry_date,
                "predicted_expiry_date": expiry_date,
                "freshness_score": calibrated_freshness,
                "spoilage_signs": result.spoilage_signs,
                "visual_observation": result.visual_observation,
                "mold_or_rot_detected": result.mold_or_rot_detected,
                "confidence": round(result.confidence, 3),
                "recognition_source": recognition_source,
                "unit": "pcs",
                "source_filename": filename,
                "photo_filename": filename,
                "image_url": image_url,
            }
            if barcode_info:
                item_entry["barcode"] = barcode_info.get("barcode")
                item_entry["barcode_format"] = barcode_info.get("format")
                if barcode_info.get("brand"):
                    item_entry["brand"] = barcode_info["brand"]
                if barcode_info.get("packaging_size"):
                    item_entry["packaging_size"] = barcode_info["packaging_size"]
            detected_payload.append(item_entry)

        notes = (
            f"Freshness: {calibrated_freshness}% | Qty: {qty} | Recognized by: {recognition_source} | "
            f"{result.spoilage_signs} [uid:{uid}]"
            if has_food
            else f"No food detected (confidence={result.confidence:.2f}): {result.visual_observation} [uid:{uid}]"
        )

        supabase.table(LOGS_TABLE).insert({
            "filename": filename,
            "action_type": action,
            "has_food": has_food,
            "item_count": qty if has_food else 0,
            "detected_items": detected_payload,
            "notes": notes,
            "created_at": now_iso,
        }).execute()

    if has_food:
        _sync_inventory_table(action, result, calibrated_freshness, expiry_date, image_url, now_iso)
        print(
            f"[{action.upper()}] '{result.item_name}' x{qty} ({display_category}) | via {recognition_source} | "
            f"Conf: {result.confidence:.2f} | Freshness: {calibrated_freshness}% | Expiry: {expiry_date}"
        )
    else:
        print(f"[{action.upper()}] Skipped inventory update for '{filename}' (no food / low confidence)")


def log_takeout_capture(filename: str, now_iso: str):
    """Log visual-only output_ capture for app_code takeout screen without calling Gemini."""
    uid = _resolve_target_user_id()
    if not _already_logged_in_db(filename):
        supabase.table(LOGS_TABLE).insert({
            "filename": filename,
            "action_type": "output",
            "has_food": True,
            "item_count": 1,
            "detected_items": [],
            "notes": f"ESP32 takeout capture ready for visual confirmation [uid:{uid}]",
            "created_at": now_iso,
        }).execute()
    print(f"[OUTPUT] Logged '{filename}' for visual takeout confirmation (uid={uid}, 0 AI tokens used)")


def load_processed() -> set:
    if os.path.exists(PROCESSED_LOG_FILE):
        with open(PROCESSED_LOG_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
    return set()


def save_processed(processed: set):
    with open(PROCESSED_LOG_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(processed), f, indent=2)


# ================= WORKER POLLING LOOP =================
def main():
    init_clients()
    processed = load_processed()
    tz_dhaka = timezone(timedelta(hours=6))
    print("[WORKER] Smart Fridge Gemini Vision Worker started...")

    while True:
        try:
            files = supabase.storage.from_(STORAGE_BUCKET).list(
                options={
                    "limit": 100,
                    "sortBy": {"column": "created_at", "order": "desc"},
                }
            )
            for obj in reversed(files):
                name = obj.get("name", "")
                if not name.endswith(".jpg") or name in processed:
                    continue
                if not (name.startswith("input_") or name.startswith("output_")):
                    continue

                try:
                    action = "input" if name.startswith("input_") else "output"
                    now_dt = datetime.now(tz_dhaka)

                    # App takeout flow is visual-only; skip Gemini to save 50% of API quota
                    if action == "output":
                        log_takeout_capture(name, now_dt.isoformat())
                        processed.add(name)
                        save_processed(processed)
                        continue

                    img_bytes = supabase.storage.from_(STORAGE_BUCKET).download(name)
                    public_url = supabase.storage.from_(STORAGE_BUCKET).get_public_url(name)
                    metrics = extract_optical_metrics(img_bytes)

                    if metrics["sharpness"] < MIN_SHARPNESS:
                        print(f"[SKIP] '{name}' rejected by blur gate (sharpness={metrics['sharpness']})")
                        uid = _resolve_target_user_id()
                        if not _already_logged_in_db(name):
                            supabase.table(LOGS_TABLE).insert({
                                "filename": name,
                                "action_type": action,
                                "has_food": False,
                                "item_count": 0,
                                "detected_items": [],
                                "notes": f"Rejected by sharpness gate (sharpness={metrics['sharpness']} < {MIN_SHARPNESS}) [uid:{uid}]",
                                "created_at": now_dt.isoformat(),
                            }).execute()
                        processed.add(name)
                        save_processed(processed)
                        continue

                    known_items = get_known_inventory_items()
                    barcode_hit = decode_barcode(img_bytes)
                    barcode_info = lookup_barcode_openfoodfacts(barcode_hit)
                    if barcode_info:
                        if barcode_info.get("found"):
                            src = barcode_info.get("source", "catalog")
                            print(
                                f"[BARCODE:{src}] {barcode_info['format']}:{barcode_info['barcode']} -> "
                                f"{barcode_info.get('product_name')} | {barcode_info.get('brand')} | {barcode_info.get('packaging_size')}"
                            )
                        else:
                            print(f"[BARCODE] Detected {barcode_info['format']}:{barcode_info['barcode']} (not in Open Food Facts; will learn from Gemini)")

                    analysis = try_local_classification(img_bytes, metrics, barcode_info)
                    recognition_source = "local_model"
                    if analysis is None:
                        recognition_source = "gemini"
                        analysis = analyze_food_image(
                            img_bytes,
                            metrics,
                            now_dt.strftime("%Y-%m-%d"),
                            known_items,
                            barcode_info=barcode_info,
                        )
                        remember_barcode_identity(barcode_info, analysis)
                    freshness_pred = predict_freshness_local(img_bytes, analysis, metrics, now_dt)
                    print(f"[MODEL 2] {freshness_pred.summary} -> {freshness_pred.score}%")
                    expiry_str = compute_expiry_date(analysis, freshness_pred.score, now_dt)

                    update_inventory(
                        name,
                        action,
                        analysis,
                        freshness_pred.score,
                        expiry_str,
                        public_url,
                        now_dt.isoformat(),
                        barcode_info=barcode_info,
                        recognition_source=recognition_source,
                    )
                    processed.add(name)
                    save_processed(processed)
                except Exception as item_exc:
                    print(f"[ERROR] Failed processing '{name}': {item_exc}")

        except Exception as exc:
            print(f"[ERROR] Worker cycle exception: {exc}")

        time.sleep(POLL_INTERVAL_SEC)


if __name__ == "__main__":
    main()
