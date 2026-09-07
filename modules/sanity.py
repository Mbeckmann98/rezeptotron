"""Plausibility checks that run after extraction, before the preview.

Two findings from the manual cleanup:
  * "Dauer gesamt (min)" held values like 1200 for a bread whose own recipe
    says 8-14 h pre-dough plus 2.5 h - the upper bound of every span was
    summed up.
  * At least one recipe named seven ingredients in the preparation text that
    never made it into the ingredient list.
"""

import re

# Rest, rise and freezing times count, so a day is a legitimate total. Beyond
# that the number is an artefact rather than a recipe.
MAX_PLAUSIBLE_MINUTES = 24 * 60

# Above this a total is possible (sourdough, marinades) but worth a warning
LONG_DURATION_MINUTES = 12 * 60

_RANGE_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(?:-|–|—|bis)\s*(\d+(?:[.,]\d+)?)\s*"
    r"(min\w*|std\w*|stunden?|h\b|tage?n?\b)",
    re.IGNORECASE,
)
_SINGLE_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(min\w*|std\w*|stunden?|h\b|tage?n?\b)",
    re.IGNORECASE,
)

_UNIT_MINUTES = {"min": 1, "std": 60, "stunde": 60, "stunden": 60, "h": 60, "tag": 1440, "tage": 1440, "tagen": 1440}


def _unit_factor(unit: str) -> int:
    unit = unit.lower()
    for prefix, factor in (("min", 1), ("std", 60), ("stunde", 60), ("h", 60), ("tag", 1440)):
        if unit.startswith(prefix):
            return factor
    return 1


def _number(text: str) -> float:
    try:
        return float(text.replace(",", "."))
    except ValueError:
        return 0.0


def sum_durations(text: str) -> int:
    """Total minutes named in a text, taking the LOWER bound of every span.

    "8-14 Stunden Vorteig, dann 2,5 Stunden Teigführung" is 630 minutes, not
    the 990 that summing the upper bounds produces.
    """
    if not text:
        return 0

    total = 0.0
    consumed: list[tuple[int, int]] = []

    for match in _RANGE_RE.finditer(text):
        total += _number(match.group(1)) * _unit_factor(match.group(3))
        consumed.append(match.span())

    for match in _SINGLE_RE.finditer(text):
        # Skip the numbers already counted as part of a span
        if any(start <= match.start() < end for start, end in consumed):
            continue
        total += _number(match.group(1)) * _unit_factor(match.group(2))

    return int(round(total))


def plausible_duration(minutes, text: str = "") -> tuple[int, str]:
    """Clamp a total duration into a believable range.

    Returns (minutes, warning). A value beyond a day is replaced by the sum of
    the times actually named in the recipe, if that is more sensible.
    """
    try:
        value = int(float(minutes))
    except (TypeError, ValueError):
        value = 0

    if value <= 0:
        return 0, ""

    if value > MAX_PLAUSIBLE_MINUTES:
        from_text = sum_durations(text)
        if 0 < from_text <= MAX_PLAUSIBLE_MINUTES:
            return from_text, (
                f"Dauer {value} min war unplausibel und wurde auf {from_text} min "
                f"korrigiert (Summe der im Rezept genannten Zeiten)."
            )
        return MAX_PLAUSIBLE_MINUTES, (
            f"Dauer {value} min war unplausibel und wurde auf "
            f"{MAX_PLAUSIBLE_MINUTES} min gekappt - bitte pruefen."
        )

    if value > LONG_DURATION_MINUTES:
        return value, (
            f"Dauer {value} min ({value // 60} h) ist sehr lang - bitte pruefen, "
            f"ob Ruhe- und Gehzeiten doppelt gezaehlt wurden."
        )

    return value, ""


# -- Ingredients named in the steps but missing from the list ----------------

# Deliberately a closed vocabulary. Guessing nouns out of free text produced
# more noise than findings; these are the words that actually went missing.
_KNOWN_INGREDIENTS = [
    "Zwiebel", "Knoblauch", "Schalotte", "Lauch", "Frühlingszwiebel", "Ingwer",
    "Karotte", "Möhre", "Sellerie", "Paprika", "Tomate", "Tomatenmark", "Passierte Tomaten",
    "Zucchini", "Aubergine", "Kartoffel", "Süßkartoffel", "Kürbis", "Brokkoli",
    "Blumenkohl", "Spinat", "Champignon", "Pilz", "Austernpilz", "Erbsen", "Mais",
    "Gurke", "Rucola", "Salat", "Avocado", "Oliven", "Kapern", "Chili", "Jalapeño",
    "Nudeln", "Pasta", "Spaghetti", "Reis", "Couscous", "Bulgur", "Quinoa", "Linsen",
    "Kichererbsen", "Bohnen", "Mehl", "Grieß", "Haferflocken", "Semmelbrösel",
    "Paniermehl", "Hefe", "Backpulver", "Natron", "Speisestärke", "Zucker",
    "Puderzucker", "Vanillezucker", "Honig", "Ahornsirup", "Agavendicksaft",
    "Salz", "Pfeffer", "Paprikapulver", "Kreuzkümmel", "Kurkuma", "Curry",
    "Oregano", "Basilikum", "Thymian", "Rosmarin", "Petersilie", "Koriander",
    "Dill", "Schnittlauch", "Muskat", "Zimt", "Lorbeerblatt", "Chiliflocken",
    "Olivenöl", "Rapsöl", "Sesamöl", "Butter", "Margarine", "Essig", "Balsamico",
    "Zitrone", "Limette", "Orange", "Apfel", "Banane", "Beeren",
    "Sojasauce", "Sojasoße", "Senf", "Ketchup", "Mayonnaise", "Tahini", "Miso",
    "Gemüsebrühe", "Brühe", "Kokosmilch", "Sahne", "Milch", "Hafermilch",
    "Joghurt", "Skyr", "Quark", "Frischkäse", "Schmand", "Crème fraîche",
    "Käse", "Parmesan", "Mozzarella", "Feta", "Hefeflocken", "Ei", "Eier",
    "Tofu", "Räuchertofu", "Tempeh", "Seitan", "Hack", "Hackfleisch",
    "Nüsse", "Walnüsse", "Mandeln", "Cashews", "Pinienkerne", "Sesam",
    "Sonnenblumenkerne", "Kürbiskerne", "Schokolade", "Kakao", "Vanille",
    "Rotwein", "Weißwein", "Wasser",
]

_UMLAUTS = str.maketrans({"ä": "a", "ö": "o", "ü": "u", "ß": "s"})


def _fold(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]", " ", text.lower().translate(_UMLAUTS))


def _stem(word: str) -> str:
    """Crude German singular stem so "Zwiebeln" finds "Zwiebel"."""
    folded = _fold(word).strip()
    for suffix in ("en", "er", "n", "e", "s"):
        if len(folded) > 4 and folded.endswith(suffix):
            return folded[: -len(suffix)]
    return folded


_INGREDIENT_STEMS = [(name, _stem(name)) for name in _KNOWN_INGREDIENTS]


def missing_ingredients(zutaten: list[str], schritte: list[str]) -> list[str]:
    """Ingredients the preparation text names that the list does not have.

    Matching is anchored on word starts and the longest name wins, otherwise
    German compounds report nonsense: "Lauch" inside "Knoblauch" and "Oliven"
    inside "Olivenöl".
    """
    steps_text = " " + _fold(" ".join(schritte or [])) + " "
    list_text = " " + _fold(" ".join(zutaten or [])) + " "
    if not steps_text.strip() or not list_text.strip():
        return []

    found: list[str] = []
    claimed: list[tuple[int, int]] = []

    for name, stem in sorted(_INGREDIENT_STEMS, key=lambda pair: -len(pair[1])):
        if not stem or len(stem) < 4:
            continue
        pattern = re.compile(r"\b" + re.escape(stem))

        hits = [
            match for match in pattern.finditer(steps_text)
            if not any(start <= match.start() < end for start, end in claimed)
        ]
        if not hits:
            continue
        claimed.extend((match.start(), match.end()) for match in hits)

        # On the list side a plain substring is right: "Austernpilze" covers
        # the "Pilze" of the steps, and reporting it as missing would be noise.
        if stem in list_text:
            continue
        if name not in found:
            found.append(name)

    # A long list of "missing" items means the matching is off, not that the
    # recipe forgot fifteen ingredients - stay quiet rather than spam.
    return found[:8]


MISSING_SUFFIX = "(im Text genannt, Menge pruefen)"


def merge_missing_ingredients(zutaten: list[str], schritte: list[str]) -> tuple[list[str], list[str]]:
    """Append what the steps name but the list lacks. Returns (list, added)."""
    missing = missing_ingredients(zutaten, schritte)
    if not missing:
        return list(zutaten or []), []
    merged = list(zutaten or [])
    merged.extend(f"{name} {MISSING_SUFFIX}" for name in missing)
    return merged, missing
