"""Bangladeshi display names for foods: "Bangla (English)", e.g. "Begun (Eggplant)".

One name per food, used by both the local recognizer and Gemini so the same food
never ends up as two inventory items. Foods whose Bangla name is the everyday name
(home-cooked dishes, fish, shak) keep it; English is added where it helps.

to_display() maps any known alias (English name, Bangla name, either part of the
display name, case-insensitive) to the display name; unknown names pass through.
"""
import re

# Canonical (dataset / English) name -> display name
DISPLAY_NAMES = {
    # ---- Vegetables ----
    "Arum Lobe": "Kochu Mukhi (Arum Lobe)",
    "Ash Gourd": "Chalkumra (Ash Gourd)",
    "Beetroot": "Beet (Beetroot)",
    "Bitter Melon": "Korola (Bitter Gourd)",
    "Bottle Gourd": "Lau (Bottle Gourd)",
    "Broccoli": "Broccoli",
    "Cabbage": "Bandhakopi (Cabbage)",
    "Capsicum": "Capsicum",
    "Carrot": "Gajor (Carrot)",
    "Cauliflower": "Fulkopi (Cauliflower)",
    "Chili": "Kacha Morich (Green Chili)",
    "Cucumber": "Shosha (Cucumber)",
    "Eggplant": "Begun (Eggplant)",
    "Elephant Foot Yam": "Ol Kochu (Elephant Foot Yam)",
    "Flat Bean": "Shim (Flat Bean)",
    "Garlic": "Roshun (Garlic)",
    "Ginger": "Ada (Ginger)",
    "Green Papaya": "Kacha Pepe (Green Papaya)",
    "Jicama": "Shakalu (Jicama)",
    "Kohlrabi": "Olkopi (Kohlrabi)",
    "Malabar Spinach Seed": "Pui Bichi (Malabar Spinach Seed)",
    "Okra": "Dherosh (Okra)",
    "Onion": "Peyaj (Onion)",
    "Plantain": "Kacha Kola (Plantain)",
    "Pointed Gourd": "Potol (Pointed Gourd)",
    "Potato": "Alu (Potato)",
    "Pumpkin": "Mishti Kumra (Pumpkin)",
    "Radish": "Mula (Radish)",
    "Shaluk": "Shaluk (Water Lily Root)",
    "Snake Gourd": "Chichinga (Snake Gourd)",
    "Taro": "Kochu (Taro)",
    "Tomato": "Tomato",
    "Yardlong Bean": "Borboti (Yardlong Bean)",
    "Zucchini": "Zucchini",
    # ---- Leafy greens (shak) ----
    "Alu Shak": "Alu Shak (Potato Leaves)",
    "Bilati Dhone Pata": "Bilati Dhone Pata (Culantro)",
    "Chives Onion": "Peyaj Pata (Spring Onion)",
    "Chukai Pata Shak": "Chukai Shak (Roselle Leaves)",
    "Coriander": "Dhone Pata (Coriander)",
    "Data Shak": "Data Shak (Amaranth Stem)",
    "Dheki Shak": "Dheki Shak (Fiddlehead Fern)",
    "Helencha Shak": "Helencha Shak (Buffalo Spinach)",
    "Kochu Shak": "Kochu Shak (Taro Leaves)",
    "Kolmi Shak": "Kolmi Shak (Water Spinach)",
    "Kumro Shak": "Kumro Shak (Pumpkin Leaves)",
    "Lal Shak": "Lal Shak (Red Amaranth)",
    "Lau Shak": "Lau Shak (Bottle Gourd Leaves)",
    "Mula Shak": "Mula Shak (Radish Leaves)",
    "Pat Shak": "Pat Shak (Jute Leaves)",
    "Pui Shak": "Pui Shak (Malabar Spinach)",
    "Shapla Pata Shak": "Shapla Pata (Water Lily Leaves)",
    "Spinach": "Palong Shak (Spinach)",
    "Thankuni Shak": "Thankuni Pata (Gotu Kola)",
    # ---- Fruits ----
    "Apple": "Apel (Apple)",
    "Banana": "Kola (Banana)",
    "Burmese Grape": "Lotkon (Burmese Grape)",
    "Coconut": "Narikel (Coconut)",
    "Date": "Khejur (Date)",
    "Gooseberry": "Amloki (Gooseberry)",
    "Grape": "Angur (Grape)",
    "Guava": "Peyara (Guava)",
    "Jujube": "Boroi (Jujube)",
    "Lime": "Lebu (Lime)",
    "Mango": "Aam (Mango)",
    "Orange": "Komola (Orange)",
    "Papaya": "Pepe (Papaya)",
    # ---- Fish ----
    "Aair": "Aair (Long-whiskered Catfish)",
    "Black Roi": "Kalo Rui (Black Rohu)",
    "Boal": "Boal (Wallago Catfish)",
    "Chapila": "Chapila (River Shad)",
    "Common Carp": "Carpio (Common Carp)",
    "Deshi Puti": "Deshi Puti (Olive Barb)",
    "Foli": "Foli (Bronze Featherback)",
    "Grass Carp": "Grass Carp",
    "Ilish": "Ilish (Hilsa)",
    "Kal Baush": "Kalibaus (Orange-fin Labeo)",
    "Katla": "Katla (Catla)",
    "Koi": "Koi (Climbing Perch)",
    "Magur": "Magur (Walking Catfish)",
    "Mirror Carp": "Mirror Carp",
    "Mrigel": "Mrigel (Mrigal Carp)",
    "Nile Tilapia": "Nilotica (Nile Tilapia)",
    "Pabda": "Pabda (Pabda Catfish)",
    "Pangas": "Pangas (Pangasius)",
    "Puti": "Puti (Pool Barb)",
    "Rui": "Rui (Rohu)",
    "Shing": "Shing (Stinging Catfish)",
    "Shol": "Shol (Snakehead)",
    "Shorputi": "Shorputi (Silver Barb)",
    "Silver Carp": "Silver Carp",
    "Taki": "Taki (Spotted Snakehead)",
    "Tarabaim": "Tarabaim (Spiny Eel)",
    "Tengra": "Tengra (Mystus Catfish)",
    "Tilapia": "Telapia (Tilapia)",
    # ---- Dishes, snacks, drinks ----
    "Alu Vorta": "Alu Bhorta (Mashed Potato)",
    "Bhapa": "Bhapa Pitha",
    "Chicken": "Murgir Mangsho (Chicken Curry)",
    "Chingri Vuna": "Chingri Bhuna (Prawn Curry)",
    "Dal": "Dal (Lentils)",
    "Egg Curry": "Dim Bhuna (Egg Curry)",
    "Jalebi": "Jilapi (Jalebi)",
    "Rice": "Bhat (Rice)",
    "Rupchanda Fry": "Rupchanda Fry (Pomfret)",
    "Shorshe Ilish": "Shorshe Ilish (Hilsa in Mustard)",
    "Tea": "Cha (Tea)",
    "Milk": "Dudh (Milk)",
    # Not in the local model (no training photos yet) but common in fridges; keeps Gemini names consistent
    "Yogurt": "Doi (Yogurt)",
    "Egg": "Dim (Egg)",
    # Fruits from the freshness datasets
    "Pineapple": "Anaros (Pineapple)",
    "Pomegranate": "Dalim (Pomegranate)",
    "Watermelon": "Tormuj (Watermelon)",
    "Litchi": "Lichu (Litchi)",
    "Pear": "Nashpati (Pear)",
    "Dates": "Khejur (Dates)",
}

# Foods that two datasets name differently: merge into one class (applied before display names)
MERGE = {"Red Amaranth": "Lal Shak", "Radish Leaves": "Mula Shak"}

# Extra spellings Gemini or people commonly use
EXTRA_ALIASES = {
    "Bitter Gourd": "Bitter Melon", "Karela": "Bitter Melon", "Green Chili": "Chili", "Green Chilli": "Chili",
    "Chilli": "Chili", "Brinjal": "Eggplant", "Aubergine": "Eggplant", "Ladies Finger": "Okra",
    "Lady Finger": "Okra", "Lady's Finger": "Okra", "Spring Onion": "Chives Onion", "Scallion": "Chives Onion",
    "Cilantro": "Coriander", "Lentils": "Dal", "Lentil": "Dal", "Lentil Soup": "Dal", "Hilsa": "Ilish",
    "Rohu": "Rui", "Catla": "Katla", "Mrigal": "Mrigel", "Pangasius": "Pangas", "Water Spinach": "Kolmi Shak",
    "Malabar Spinach": "Pui Shak", "Jute Leaves": "Pat Shak", "Red Amaranth": "Lal Shak",
    "Radish Leaves": "Mula Shak", "Bell Pepper": "Capsicum", "Sweet Pumpkin": "Pumpkin",
    "Lemon": "Lime", "Pomfret": "Rupchanda Fry", "Mashed Potato": "Alu Vorta", "Plain Rice": "Rice",
    "Cooked Rice": "Rice", "Jilapi": "Jalebi", "Chickpea Dal": "Buter Dal",
    "Eggs": "Egg", "Curd": "Yogurt", "Dahi": "Yogurt",
    "Bittermelon": "Bitter Melon", "Grapes": "Grape", "Lychee": "Litchi", "Date": "Dates", "Bedana": "Pomegranate", "Anar": "Pomegranate",
}


def _key(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _build_aliases() -> dict[str, str]:
    aliases: dict[str, str] = {}

    def add(alias: str, display: str):
        aliases.setdefault(_key(alias), display)

    for canon, disp in DISPLAY_NAMES.items():
        add(disp, disp)
        add(canon, disp)
        m = re.match(r"^(.*?)\s*\((.*)\)$", disp)
        if m:
            add(m.group(1), disp)  # Bangla part
            add(m.group(2), disp)  # English part
    for alias, canon in EXTRA_ALIASES.items():
        canon = MERGE.get(canon, canon)
        if canon in DISPLAY_NAMES:
            add(alias, DISPLAY_NAMES[canon])
    for src, dst in MERGE.items():
        add(src, DISPLAY_NAMES[dst])
    return aliases


_ALIASES = _build_aliases()


def to_display(name: str) -> str:
    """Return the "Bangla (English)" display name for any known alias; unknown names pass through."""
    if not name:
        return name
    return _ALIASES.get(_key(name), name.strip())


def english_part(name: str) -> str:
    """English name for text prompts (e.g. CLIP freshness prompts): "Begun (Eggplant)" -> "Eggplant"."""
    m = re.match(r"^.*?\((.*)\)$", name or "")
    return m.group(1) if m else name
