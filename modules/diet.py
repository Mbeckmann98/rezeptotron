"""Decide "Ernährung" from the ingredient list alone.

The old code scanned the whole recipe text for keywords, so "veganes Hack",
"(veggie) Schinkenwürfel" and "Vegan McChicken" all came out as Fleisch, while
recipes with Joghurt, Honig or Cottage Cheese came out as Vegan. That was the
single most common import error.

Rules implemented here, in the order they are applied to each ingredient line:

1. Optional ingredients ("optional: Speck") do not count at all.
2. On alternatives ("X oder Y", "X (alternativ: Y)") only the FIRST named
   ingredient counts.
3. An explicit vegan marker in the line - including one written in front of the
   ingredient, "(veganes) Hack" - makes the whole line vegan.
4. A plant source directly in front of an animal word ("Soja-Skyr",
   "Hafer Joghurt") makes that word vegan.
5. What is left is matched against meat, fish and animal-product vocabularies.

The recipe name is never read. "Backhähnchen" from oyster mushrooms is vegan,
"Türkische Pasta mit Hackfleischsoße" from smoked tofu is vegan.
"""

import re
from dataclasses import dataclass, field

# Must match the select options of the Notion property exactly
DIET_VALUES = ("Fleisch", "Fisch", "Vegetarisch", "Vegan")

# Fewer ingredients than this is not a list we can judge
MIN_INGREDIENTS_FOR_VERDICT = 2


@dataclass
class DietResult:
    """`label` is "" when the list does not allow a decision."""
    label: str
    unklar: bool = False
    grund: str = ""
    belege: dict[str, str] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.label)


# -- Line preparation --------------------------------------------------------

# "optional: Speck", "Speck (optional)", "nach Belieben Parmesan"
_OPTIONAL_RE = re.compile(
    r"\boptional\b|\bnach\s+belieben\b|\bwer\s+mag\b|\bnach\s+wunsch\b|"
    r"\bzum\s+garnieren\b|\bzum\s+servieren\b|\bggf\.?\b|\bfalls\s+gewünscht\b",
    re.IGNORECASE,
)

# Everything from the first alternative marker on describes a substitute, not
# the ingredient the recipe is built on. The marker has to stand on its own -
# without the leading whitespace requirement "Sahne-Alternative" would be cut
# down to "Sahne" and a plant product would count as dairy.
_ALTERNATIVE_RE = re.compile(
    r"[\s(\[]+\s*(?:oder|alternativ\w*|ersatzweise|bzw\.?|statt|wahlweise|or)\b"
    r"|\s*/\s*(?=\w{4,})",
    re.IGNORECASE,
)

# An explicit vegan claim anywhere in the line - the vegan variant is the base.
# "Sahne-Alternative", "Eiersatz" and "Milchalternative" name plant products
# just as clearly as the word "vegan" does.
_VEGAN_MARKER_RE = re.compile(
    r"\bvegan\w*|\bveggie\w*|\bpflanzlich\w*|\bplant[\s-]?based\b|"
    r"\b\w{2,}[\s-]?ersatz\w*|\b\w{3,}[\s-]?alternative\b|"
    r"\bfleischfrei\w*|\bmilchfrei\w*|\bohne\s+tierische\b",
    re.IGNORECASE,
)

# Plant sources that make the word right after them vegan: "Soja-Skyr",
# "Hafer Joghurt", "Kokos Sahne". Written as one word ("Sojajoghurt") the
# animal pattern never matches anyway, because it is anchored on \b.
_PLANT_SOURCE = {
    "soja", "sojas", "hafer", "mandel", "mandeln", "cashew", "cashews", "kokos",
    "kokosnuss", "reis", "dinkel", "hanf", "lupinen", "erbsen", "erbsenprotein",
    "nuss", "nuesse", "nüsse", "hasel", "macadamia", "pflanzen", "gemuese", "gemüse",
}

# These break the link between a plant source and a later animal word:
# "Reis mit Hähnchen" must not read as vegan chicken.
_LINK_BREAKERS = {
    "mit", "und", "oder", "auf", "an", "zum", "zur", "für", "fuer", "in", "aus",
    "dazu", "sowie", "plus", "nach", "je", "auch",
}

_TOKEN_RE = re.compile(r"[a-zäöüß]+", re.IGNORECASE)


# -- Vocabularies ------------------------------------------------------------
#
# Anchored on word boundaries throughout. The old substring scan turned "zwei"
# into "ei", "Zitronenrinde" into "rind" and "Kokosmilch" into "milch".

_MEAT_PATTERNS = [
    r"\bh(?:ae|ä)hnchen\w*", r"\bh(?:ue|ü)hnchen\w*", r"\bhuhn\b", r"\bpoulet\w*",
    r"\brind(?!e\b|en\b|enst)\w*", r"\bschwein\w*", r"\bkalb\w*", r"\blamm\w*",
    r"\bpute\b", r"\bputen\w*", r"\bente\b", r"\bgans\b", r"\bwild\b", r"\bhirsch\w*",
    r"\bfleisch(?!ersatz|tomate|los|frei)\w*", r"\bhack(?!ersatz)\w*", r"\bgulasch\w*",
    r"\bsteak\w*", r"\bschnitzel\w*", r"\bfrikadelle\w*", r"\bgyros\w*", r"\bd(?:oe|ö)ner\w*",
    r"\bspeck\w*", r"\bbacon\b", r"\bschinken\w*", r"\bsalami\w*", r"\bwurst\w*",
    r"\bw(?:ue|ü)rstchen\w*", r"\bbratwurst\w*", r"\bchorizo\w*", r"\bprosciutto\w*",
    r"\bpancetta\w*", r"\bguanciale\w*", r"\bmortadella\w*", r"\bleberwurst\w*",
    r"\bschmalz\w*", r"\bgelatine\b", r"\bsp(?:e|é)ck\w*", r"\bcabanossi\b",
    r"\bchicken\b", r"\bbeef\b", r"\bpork\b", r"\bturkey\b", r"\bham\b", r"\bmeat\b",
]

_FISH_PATTERNS = [
    r"\bfisch(?!sauce\s*vegan)\w*", r"\blachs\w*", r"\bthunfisch\w*", r"\bforelle\w*",
    r"\bkabeljau\w*", r"\bdorsch\w*", r"\bseelachs\w*", r"\bmakrele\w*", r"\bhering\w*",
    r"\bsardine\w*", r"\bsardelle\w*", r"\banchovi\w*", r"\bgarnele\w*", r"\bshrimps?\b",
    r"\bscampi\b", r"\bmuschel\w*", r"\btintenfisch\w*", r"\bcalamari\b", r"\bkrabben\w*",
    r"\bhummer\w*", r"\bjakobsmuschel\w*", r"\baustern(?!seitling|pilz)\w*",
    r"\bsalmon\b", r"\btuna\b", r"\bshrimp\b", r"\bsurimi\b",
]

# Dairy, egg and honey. Everything the model likes to overlook when it calls a
# recipe vegan because the title says so.
_ANIMAL_PATTERNS = [
    r"\bei\b", r"\beier\b", r"\beigelb\w*", r"\beiwei(?:ss|ß)\w*", r"\beiklar\b",
    r"\bmilch\b", r"\bvollmilch\w*", r"\bbuttermilch\w*", r"\bkondensmilch\w*",
    r"\bfrischmilch\w*", r"\brohmilch\w*", r"\bh-?milch\b", r"\bkuhmilch\w*",
    r"\bsahne\b", r"\bschlagsahne\w*", r"\bschmand\b", r"\bcr(?:e|è)me\s+fra(?:i|î)che\b",
    r"\bcr(?:e|è)me\s+double\b", r"\bkaffeesahne\b",
    r"\bquark\w*", r"\bjoghurt\b", r"\bjogurt\b", r"\bnaturjoghurt\w*", r"\bskyr\b",
    r"\bmascarpone\b", r"\bcottage\s*cheese\b", r"\bh(?:ue|ü)ttenk(?:ae|ä)se\b",
    r"\bk(?:ae|ä)se\b", r"\bfrischk(?:ae|ä)se\w*", r"\bparmesan\w*", r"\bmozzarella\w*",
    r"\bgouda\b", r"\bfeta\b", r"\bricotta\b", r"\bemmentaler\w*", r"\bcheddar\w*",
    r"\bhalloumi\b", r"\bburrata\b", r"\bpecorino\b", r"\bgrana\s+padano\b",
    r"\bziegenk(?:ae|ä)se\w*", r"\bbergk(?:ae|ä)se\w*", r"\bbrie\b", r"\bcamembert\w*",
    r"\bmascarpone\b", r"\bcream\s*cheese\b",
    r"\bbutter\b", r"\bbutterschmalz\w*", r"\bghee\b", r"\bmolke\w*", r"\bmolkenprotein\w*",
    r"\bhonig\w*", r"\bmayonnaise\b", r"\bmayo\b", r"\bais\b",
]

# Genuinely undecidable without looking at the jar: these carry fish or meat
# often enough that guessing "Vegan" would repeat the old mistake.
_AMBIGUOUS_PATTERNS = [
    r"\bworcester\w*", r"\bkimchi\b", r"\bcaesar[\s-]?dressing\b", r"\bcaesar[\s-]?sauce\b",
]

_MEAT_RE = re.compile("|".join(_MEAT_PATTERNS), re.IGNORECASE)
_FISH_RE = re.compile("|".join(_FISH_PATTERNS), re.IGNORECASE)
_ANIMAL_RE = re.compile("|".join(_ANIMAL_PATTERNS), re.IGNORECASE)
_AMBIGUOUS_RE = re.compile("|".join(_AMBIGUOUS_PATTERNS), re.IGNORECASE)


# -- Per-line classification -------------------------------------------------

def _first_alternative(line: str) -> str:
    """Keep only what stands before the first "oder"/"alternativ" marker."""
    match = _ALTERNATIVE_RE.search(line)
    return line[:match.start()] if match else line


def _mask_plant_compounds(line: str) -> str:
    """Blank out an animal word that a plant source stands directly in front of.

    "Soja-Skyr" and "Hafer Joghurt" become "Soja-" and "Hafer", so the animal
    patterns below no longer see them. A linking word cancels the effect, so
    "Reis mit Hähnchen" keeps its chicken.
    """
    tokens = list(_TOKEN_RE.finditer(line))
    out = line
    for index, token in enumerate(tokens[:-1]):
        if token.group(0).lower() not in _PLANT_SOURCE:
            continue
        following = tokens[index + 1]
        if following.group(0).lower() in _LINK_BREAKERS:
            continue
        out = out[:following.start()] + " " * (following.end() - following.start()) + out[following.end():]
    return out


def classify_line(line: str) -> str:
    """One of "fleisch", "fisch", "tierisch", "unklar", "pflanzlich", "egal".

    "egal" means the line was skipped (optional ingredient or empty).
    """
    text = (line or "").strip()
    if not text:
        return "egal"
    if _OPTIONAL_RE.search(text):
        return "egal"

    head = _first_alternative(text)
    if not head.strip():
        return "egal"

    # An explicit vegan claim settles the line, wherever in it it stands
    if _VEGAN_MARKER_RE.search(head):
        return "pflanzlich"

    masked = _mask_plant_compounds(head)

    if _MEAT_RE.search(masked):
        return "fleisch"
    if _FISH_RE.search(masked):
        return "fisch"
    if _ANIMAL_RE.search(masked):
        return "tierisch"
    if _AMBIGUOUS_RE.search(masked):
        return "unklar"
    return "pflanzlich"


# -- Whole-recipe verdict ----------------------------------------------------

def classify_diet(zutaten: list[str]) -> DietResult:
    """Decide the diet label from the ingredient list, or report uncertainty."""
    lines = [z for z in (zutaten or []) if isinstance(z, str) and z.strip()]
    if len(lines) < MIN_INGREDIENTS_FOR_VERDICT:
        return DietResult(
            "", unklar=True,
            grund="Zu wenige Zutaten für eine Einordnung - bitte prüfen.",
        )

    belege: dict[str, str] = {}
    for line in lines:
        verdict = classify_line(line)
        if verdict in ("egal", "pflanzlich"):
            continue
        belege.setdefault(verdict, line.strip())

    if "fleisch" in belege:
        return DietResult("Fleisch", grund=f"Fleisch laut Zutat: {belege['fleisch']}", belege=belege)
    if "fisch" in belege:
        return DietResult("Fisch", grund=f"Fisch laut Zutat: {belege['fisch']}", belege=belege)

    # An unclear ingredient can still hide fish or meat, so it outranks a
    # "Vegetarisch"/"Vegan" verdict rather than being quietly ignored.
    if "unklar" in belege:
        return DietResult(
            "", unklar=True, belege=belege,
            grund=f"Zutat nicht eindeutig einzuordnen: {belege['unklar']} - bitte prüfen.",
        )

    if "tierisch" in belege:
        return DietResult("Vegetarisch", grund=f"Tierisches Produkt: {belege['tierisch']}", belege=belege)

    return DietResult("Vegan", grund="Keine tierische Zutat in der Liste gefunden.", belege=belege)


def verify_diet(zutaten: list[str], model_verdict: str = "") -> str:
    """Backwards-compatible wrapper returning just the label.

    The model's own verdict is no longer consulted: it read the recipe name and
    that is exactly what produced the wrong labels. An empty string means the
    ingredient list did not allow a decision.
    """
    return classify_diet(zutaten).label
