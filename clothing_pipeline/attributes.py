"""Product attribute extraction and try-on suitability scoring.

Everything here is derived from text already present in the retailer feed, plus
optional image measurements. Nothing is invented: an unknown attribute stays
None and the UI shows "not stated" rather than a guess.

`tryon_quality` exists to solve a real problem: the prettiest product photo is
often unusable for garment-conditioned diffusion (busy background, cropped hem,
model occluding the garment, multiple garments). Scoring lets the UI sort by
"likely to work" instead of letting the user discover it after a 30 s render.
"""
from __future__ import annotations

import re

# ── Colour families ──────────────────────────────────────────────────────────
# Longest names first so "off white" wins over "white", "navy blue" over "blue".
COLOR_FAMILIES: dict[str, tuple[str, ...]] = {
    "black": ("black", "jet black", "onyx", "charcoal", "ebony"),
    "white": ("white", "ivory", "off white", "off-white", "ecru", "cream", "chalk"),
    "grey": ("grey", "gray", "ash", "slate", "graphite", "silver", "stone"),
    "beige": ("beige", "sand", "taupe", "khaki", "camel", "nude", "oatmeal"),
    "brown": ("brown", "tan", "chocolate", "coffee", "mocha", "walnut", "rust"),
    "red": ("red", "crimson", "scarlet", "cherry", "ruby", "maroon", "burgundy",
            "wine", "coral"),
    "pink": ("pink", "rose", "blush", "fuchsia", "peach pink", "baby pink"),
    "orange": ("orange", "peach", "apricot", "tangerine", "amber", "mustard"),
    "yellow": ("yellow", "gold", "lemon", "butter", "canary", "saffron"),
    "green": ("green", "olive", "emerald", "sage", "mint", "forest", "teal",
              "sea green", "lime", "fern", "pista"),
    "blue": ("blue", "navy", "indigo", "cobalt", "azure", "sky", "denim",
             "cerulean", "royal blue", "midnight"),
    "purple": ("purple", "violet", "lavender", "lilac", "plum", "mauve", "magenta"),
}
# `multi` is a fallback, never a competitor: a garment described as "navy blue
# printed" is blue, not multicolour. It only wins when no concrete colour exists.
MULTI_WORDS = ("multi", "multicolour", "multicolor", "multi-colour", "multi-color",
               "tie dye", "ombre", "assorted")
_COLOR_LOOKUP = sorted(
    ((word, family) for family, words in COLOR_FAMILIES.items() for word in words),
    key=lambda pair: len(pair[0]), reverse=True)

# ── Patterns ─────────────────────────────────────────────────────────────────
PATTERNS = {
    "solid": ("solid", "plain", "self design", "tonal"),
    "striped": ("stripe", "striped", "pinstripe", "linen stripe"),
    "checked": ("check", "checked", "plaid", "gingham", "tartan", "windowpane"),
    "floral": ("floral", "flower", "rose print", "botanical", "ditsy"),
    "printed": ("print", "printed", "graphic", "typography", "motif", "abstract",
                "geometric", "paisley", "bandhani", "block print", "ajrakh", "kalamkari"),
    "embroidered": ("embroider", "embroidered", "chikankari", "zari", "sequin",
                    "sequins", "beaded", "thread work", "mirror work", "gotapatti"),
    "textured": ("textured", "cable", "rib", "waffle", "quilted", "cord", "corduroy",
                 "seersucker", "crinkle", "pleated"),
    "tie-dye": ("tie dye", "tie-dye", "bandhani", "shibori", "ombre"),
}

# ── Fabric ───────────────────────────────────────────────────────────────────
FABRICS = ("cotton", "linen", "silk", "satin", "chiffon", "georgette", "crepe",
           "viscose", "rayon", "modal", "polyester", "nylon", "wool", "cashmere",
           "denim", "corduroy", "velvet", "organza", "tulle", "lace", "net",
           "khadi", "chanderi", "muslin", "jersey", "terry", "fleece", "leather",
           "suede", "lyocell", "tencel", "elastane", "spandex", "bamboo")

# ── Sleeves ──────────────────────────────────────────────────────────────────
SLEEVES = {
    "sleeveless": ("sleeveless", "no sleeve", "tank", "strappy", "halter neck top"),
    "cap": ("cap sleeve", "cap-sleeve", "flutter sleeve"),
    "short": ("short sleeve", "short-sleeve", "half sleeve", "tee"),
    "three-quarter": ("three quarter", "3/4 sleeve", "three-quarter", "elbow sleeve"),
    "long": ("long sleeve", "long-sleeve", "full sleeve", "full-sleeve"),
    "puff": ("puff sleeve", "balloon sleeve", "bishop sleeve", "lantern sleeve"),
}

# ── Necklines ────────────────────────────────────────────────────────────────
NECKLINES = ("round neck", "crew neck", "v neck", "v-neck", "square neck",
             "sweetheart", "boat neck", "halter", "off shoulder", "off-shoulder",
             "one shoulder", "collared", "mandarin collar", "shirt collar",
             "polo collar", "turtle neck", "turtleneck", "high neck",
             "scoop neck", "keyhole", "strapless", "bandeau")

FIT_WORDS = ("slim fit", "regular fit", "relaxed fit", "oversized", "loose fit",
             "bodycon", "a-line", "flared", "straight fit", "bootcut", "skinny")

GENDER_RULES = (
    ("women", r"\b(?:women'?s?|womens|ladies|female|girl'?s?|her)\b"),
    ("men", r"\b(?:men'?s?|mens|male|boy'?s?|his)\b"),
    ("unisex", r"\bunisex\b"),
    ("kids", r"\b(?:kid'?s?|children'?s?|boys?|girls?|infant|toddler|baby)\b"),
)


def _text(*parts) -> str:
    return " ".join(str(p or "") for p in parts).casefold()


def color_family(title="", color="", tags="") -> str | None:
    """First colour family found, preferring the explicit colour field."""
    for field in (color, title, tags):
        hay = _text(field)
        if not hay:
            continue
        for word, family in _COLOR_LOOKUP:
            if re.search(r"\b" + re.escape(word) + r"\b", hay):
                return family
        if any(re.search(r"\b" + re.escape(w) + r"\b", hay) for w in MULTI_WORDS):
            return "multi"
    return None


def pattern(*parts) -> str | None:
    hay = _text(*parts)
    for name, words in PATTERNS.items():
        if any(re.search(r"\b" + re.escape(w) + r"\b", hay) for w in words):
            return name
    return None


def fabric(*parts) -> str | None:
    """Name the fabric a product leads with.

    "Linen Cotton Blend" is a linen-led blend, so the earliest match wins rather
    than the longest word. Matching longest-first made every blend report cotton.
    """
    hay = _text(*parts)
    best: tuple[int, int, str] | None = None
    for name in FABRICS:
        match = re.search(r"\b" + re.escape(name) + r"\b", hay)
        if not match:
            continue
        # Position first, then longest name, so "cotton" does not beat a leading "linen".
        candidate = (match.start(), -len(name), name)
        if best is None or candidate < best:
            best = candidate
    return best[2] if best else None


def sleeve(*parts) -> str | None:
    hay = _text(*parts)
    for name, words in SLEEVES.items():
        if any(re.search(r"\b" + re.escape(w) + r"\b", hay) for w in words):
            return name
    return None


def neckline(*parts) -> str | None:
    hay = _text(*parts)
    for name in sorted(NECKLINES, key=len, reverse=True):
        if re.search(r"\b" + re.escape(name) + r"\b", hay):
            return name
    return None


def fit(*parts) -> str | None:
    hay = _text(*parts)
    for name in sorted(FIT_WORDS, key=len, reverse=True):
        if re.search(r"\b" + re.escape(name) + r"\b", hay):
            return name
    return None


def gender(*parts) -> str | None:
    hay = _text(*parts)
    for name, rx in GENDER_RULES:
        if re.search(rx, hay):
            return name
    return None


def discount_percent(compare_at, price) -> float | None:
    try:
        compare_at, price = float(compare_at), float(price)
        if compare_at <= price or compare_at <= 0:
            return None
        return round((compare_at - price) / compare_at * 100, 1)
    except (TypeError, ValueError):
        return None


def attributes(title="", product_type="", tags="", color="") -> dict:
    """Full derived attribute block for a product row."""
    return {
        "color_family": color_family(title, color, tags),
        "pattern": pattern(title, product_type, tags),
        "fabric": fabric(title, product_type, tags),
        "sleeve": sleeve(title, product_type, tags),
        "neckline": neckline(title, product_type, tags),
        "fit": fit(title, product_type, tags),
        "gender": gender(title, product_type, tags),
    }


# ── Try-on suitability ───────────────────────────────────────────────────────
def image_quality(image) -> dict:
    """Measure a PIL image for background cleanliness and framing.

    Cheap heuristics on a thumbnail. They describe the *photo*, not the garment's
    aesthetic value, and never claim a guaranteed good result.
    """
    if image is None:
        return {"background": None, "coverage": None, "edge_crop": None,
                "contrast": None, "score": 0.0}
    import numpy as np
    small = image.convert("RGB").copy()
    small.thumbnail((160, 220))
    arr = np.asarray(small, dtype=np.float32)
    h, w = arr.shape[:2]
    if h < 24 or w < 24:
        return {"background": None, "coverage": None, "edge_crop": None,
                "contrast": None, "score": 0.0}

    # Background: sample the 6px border ring. A product cut-out on white or near-
    # uniform background gives a low spread, which is what segmentation wants.
    ring = np.concatenate([
        arr[:6].reshape(-1, 3), arr[-6:].reshape(-1, 3),
        arr[:, :6].reshape(-1, 3), arr[:, -6:].reshape(-1, 3)])
    bg_std = float(ring.std())
    bg_mean = float(ring.mean())
    background = max(0.0, 1.0 - min(1.0, bg_std / 60.0))
    whiteish = 1.0 if bg_mean > 225 else 0.55 if bg_mean > 195 else 0.2

    # Foreground coverage: pixels differing enough from the background median.
    bg_med = np.median(ring, axis=0)
    diff = np.abs(arr - bg_med).sum(axis=2)
    fg = diff > 42
    coverage = float(fg.mean())
    # Ideal try-on garment occupies roughly 18%..72% of the frame.
    if coverage < 0.06:
        cover_score = 0.15
    elif coverage < 0.18:
        cover_score = 0.55 + (coverage - 0.06) / 0.12 * 0.35
    elif coverage <= 0.72:
        cover_score = 1.0
    else:
        cover_score = max(0.4, 1.0 - (coverage - 0.72) * 1.6)

    # Edge crop: garment running into the frame edge means a cut-off hem/sleeve.
    edge = np.concatenate([fg[0], fg[-1], fg[:, 0], fg[:, -1]])
    edge_crop = float(edge.mean())
    edge_score = max(0.0, 1.0 - edge_crop * 2.2)

    contrast = min(1.0, float(arr.std()) / 55.0)

    score = (0.40 * cover_score + 0.28 * background + 0.16 * whiteish
             + 0.16 * edge_score)
    return {"background": round(background, 3), "coverage": round(coverage, 3),
            "edge_crop": round(edge_crop, 3), "contrast": round(contrast, 3),
            "score": round(max(0.0, min(1.0, score)), 3)}


# Category weight: a dress replaces more area, so its photos are held to a
# slightly higher bar than a t-shirt before we call them "good for try-on".
CATEGORY_PENALTY = {"dress": 0.06, "gown": 0.08, "saree": 0.12, "lehenga": 0.14,
                    "kurta": 0.04, "blazer": 0.03}


def tryon_quality(image, category=None, notes=None) -> float:
    """0..1 suitability score, category-adjusted. Purely advisory."""
    q = image_quality(image)["score"]
    if category:
        q -= CATEGORY_PENALTY.get(str(category).casefold(), 0.0)
    if notes:
        bad = ("model", "worn", "lifestyle", "group", "multi")
        if any(word in str(notes).casefold() for word in bad):
            q -= 0.08
    return round(max(0.0, min(1.0, q)), 3)


def quality_label(score: float | None) -> str:
    if score is None:
        return "unscored"
    if score >= 0.78:
        return "excellent"
    if score >= 0.62:
        return "good"
    if score >= 0.45:
        return "fair"
    return "poor"
