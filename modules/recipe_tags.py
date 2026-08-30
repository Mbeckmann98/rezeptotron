"""The canonical tag list plus fuzzy mapping onto it.

The names here must match the options of the "Tags" multi-select in the Notion
database exactly. The old code compared model output against this list with a
case-sensitive `in`, so "lowcarb" or "Low Carb" were silently dropped.
"""

import re

VALID_TAGS = [
    "LowCarb", "Amerikanisch", "Chinesisch", "Italienisch", "Deutsch",
    "Kartoffeln", "Nudeln", "High Protein", "Dessert", "Snacks",
    "Low Fat", "Indisch", "Grillen", "Orientalisch", "Basics",
    "Dips", "Salat", "Backen", "Französisch",
]

_UMLAUTS = str.maketrans({"ä": "a", "ö": "o", "ü": "u", "ß": "s", "é": "e", "è": "e"})


def _normalize(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.strip().lower().translate(_UMLAUTS))


# Synonym -> canonical tag. Keys are stored normalized.
_SYNONYMS = {
    "lowcarb": "LowCarb",
    "kohlenhydratarm": "LowCarb",
    "keto": "LowCarb",
    "highprotein": "High Protein",
    "proteinreich": "High Protein",
    "eiweissreich": "High Protein",
    "lowfat": "Low Fat",
    "fettarm": "Low Fat",
    "kalorienarm": "Low Fat",
    "nudeln": "Nudeln",
    "nudel": "Nudeln",
    "pasta": "Nudeln",
    "spaghetti": "Nudeln",
    "kartoffeln": "Kartoffeln",
    "kartoffel": "Kartoffeln",
    "potato": "Kartoffeln",
    "dessert": "Dessert",
    "desserts": "Dessert",
    "nachtisch": "Dessert",
    "susspeise": "Dessert",
    "eis": "Dessert",
    "snacks": "Snacks",
    "snack": "Snacks",
    "fingerfood": "Snacks",
    "vorspeise": "Snacks",
    "italienisch": "Italienisch",
    "italien": "Italienisch",
    "italian": "Italienisch",
    "amerikanisch": "Amerikanisch",
    "american": "Amerikanisch",
    "usa": "Amerikanisch",
    "chinesisch": "Chinesisch",
    "chinese": "Chinesisch",
    "china": "Chinesisch",
    "indisch": "Indisch",
    "indian": "Indisch",
    "indien": "Indisch",
    "franzosisch": "Französisch",
    "french": "Französisch",
    "frankreich": "Französisch",
    "deutsch": "Deutsch",
    "german": "Deutsch",
    "deutschland": "Deutsch",
    "hausmannskost": "Deutsch",
    "orientalisch": "Orientalisch",
    "orient": "Orientalisch",
    "turkisch": "Orientalisch",
    "arabisch": "Orientalisch",
    "libanesisch": "Orientalisch",
    "marokkanisch": "Orientalisch",
    "grillen": "Grillen",
    "gegrillt": "Grillen",
    "grill": "Grillen",
    "bbq": "Grillen",
    "barbecue": "Grillen",
    "backen": "Backen",
    "geback": "Backen",
    "kuchen": "Backen",
    "torte": "Backen",
    "brot": "Backen",
    "platzchen": "Backen",
    "muffins": "Backen",
    "salat": "Salat",
    "salate": "Salat",
    "salad": "Salat",
    "dips": "Dips",
    "dip": "Dips",
    "aufstrich": "Dips",
    "basics": "Basics",
    "basic": "Basics",
    "grundrezept": "Basics",
    "grundrezepte": "Basics",
}

# Canonical names map to themselves
_SYNONYMS.update({_normalize(tag): tag for tag in VALID_TAGS})

# Longer keys are safe to match inside compound keywords like "Kuchen & Gebäck"
_SUBSTRING_KEYS = sorted(
    (k for k in _SYNONYMS if len(k) >= 5),
    key=len,
    reverse=True,
)


def canonical_tag(raw: str) -> str | None:
    """Map arbitrary tag text onto a valid Notion tag, or None."""
    if not isinstance(raw, str):
        return None
    key = _normalize(raw)
    if not key:
        return None
    if key in _SYNONYMS:
        return _SYNONYMS[key]
    for candidate in _SUBSTRING_KEYS:
        if candidate in key:
            return _SYNONYMS[candidate]
    return None
