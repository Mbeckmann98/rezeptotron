"""The five classification properties of the Notion database.

Replaces the old single "Tags" multi-select, which mixed cuisine, dish type,
ingredients and diet goals into one bucket. Every list here must match the
options of its Notion property exactly - a name that differs only in casing
creates a second option instead of using the existing one.
"""

import re

# -- Küche (Select, exactly one) ---------------------------------------------

KUECHE = [
    "Deutsch", "Italienisch", "Französisch", "Amerikanisch", "Türkisch",
    "Griechisch", "Orientalisch", "Indisch", "Ostasiatisch", "Iberisch",
    "Lateinamerikanisch", "Afrikanisch", "Sonstige",
]
# Nothing is guessed: without a clear national cuisine the recipe is "Sonstige".
KUECHE_FALLBACK = "Sonstige"

# -- Gerichtstyp (Select, exactly one) ---------------------------------------

GERICHTSTYP = [
    "Hauptgericht", "Beilage", "Snack", "Dessert", "Backware", "Soße/Dip",
    "Salat", "Suppe", "Frühstück", "Grundrezept",
]
# Deliberately no fallback: an empty Gerichtstyp is what the "Ungeprüft" view
# in Notion filters on, so an unclear one stays empty and gets reviewed.

# -- Ernährungsziel (Multi-Select, may stay empty) ---------------------------

ERNAEHRUNGSZIEL = ["High Protein", "Low Carb", "Low Fat"]

# -- Hauptzutat (Multi-Select, 1-3) ------------------------------------------

HAUPTZUTAT = [
    "Kartoffeln", "Nudeln", "Reis", "Hülsenfrüchte", "Tofu/Soja", "Pilze",
    "Kürbis", "Gemüse", "Käse", "Brot/Teig",
]

# -- Zubereitungsart (Multi-Select, 1-3) -------------------------------------

ZUBEREITUNGSART = ["Ofen", "Pfanne", "Topf", "Airfryer", "Grill", "Kalt"]

MAX_MULTI = 3


# -- Fuzzy mapping onto the canonical names ----------------------------------

_UMLAUTS = str.maketrans({"ä": "a", "ö": "o", "ü": "u", "ß": "s", "é": "e", "è": "e"})


def _key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).strip().lower().translate(_UMLAUTS))


def _synonyms(canonical: list[str], extra: dict[str, str]) -> dict[str, str]:
    """Canonical names map to themselves; `extra` adds spellings and old tags."""
    table = {_key(name): name for name in canonical}
    table.update({_key(alias): target for alias, target in extra.items()})
    return table


_KUECHE_SYNONYMS = _synonyms(KUECHE, {
    "german": "Deutsch", "deutschland": "Deutsch", "hausmannskost": "Deutsch",
    "italian": "Italienisch", "italien": "Italienisch", "toskanisch": "Italienisch",
    "french": "Französisch", "frankreich": "Französisch",
    "american": "Amerikanisch", "usa": "Amerikanisch", "texmex": "Amerikanisch",
    "turkey": "Türkisch", "tuerkei": "Türkisch", "türkei": "Türkisch",
    "greek": "Griechisch", "griechenland": "Griechisch",
    "arabisch": "Orientalisch", "libanesisch": "Orientalisch",
    "marokkanisch": "Orientalisch", "persisch": "Orientalisch",
    "levantinisch": "Orientalisch", "israelisch": "Orientalisch",
    "indian": "Indisch", "indien": "Indisch", "pakistanisch": "Indisch",
    # "Chinesisch" is gone from the schema and folds into Ostasiatisch
    "chinesisch": "Ostasiatisch", "chinese": "Ostasiatisch", "china": "Ostasiatisch",
    "asiatisch": "Ostasiatisch", "japanisch": "Ostasiatisch", "koreanisch": "Ostasiatisch",
    "thailändisch": "Ostasiatisch", "thai": "Ostasiatisch", "vietnamesisch": "Ostasiatisch",
    "spanisch": "Iberisch", "portugiesisch": "Iberisch", "spanien": "Iberisch",
    "mexikanisch": "Lateinamerikanisch", "mexiko": "Lateinamerikanisch",
    "brasilianisch": "Lateinamerikanisch", "peruanisch": "Lateinamerikanisch",
    "äthiopisch": "Afrikanisch", "marokko": "Afrikanisch",
    "sonstiges": "Sonstige", "andere": "Sonstige", "international": "Sonstige",
})

_GERICHTSTYP_SYNONYMS = _synonyms(GERICHTSTYP, {
    "hauptspeise": "Hauptgericht", "main": "Hauptgericht", "abendessen": "Hauptgericht",
    "mittagessen": "Hauptgericht", "auflauf": "Hauptgericht", "eintopf": "Hauptgericht",
    "side": "Beilage", "beilagen": "Beilage",
    "snacks": "Snack", "fingerfood": "Snack", "vorspeise": "Snack", "aperitif": "Snack",
    "nachtisch": "Dessert", "süßspeise": "Dessert", "eis": "Dessert", "desserts": "Dessert",
    "backen": "Backware", "gebäck": "Backware", "kuchen": "Backware", "torte": "Backware",
    "brot": "Backware", "brötchen": "Backware", "plätzchen": "Backware",
    "muffins": "Backware", "waffeln": "Backware",
    "soße": "Soße/Dip", "sauce": "Soße/Dip", "dip": "Soße/Dip", "dips": "Soße/Dip",
    "aufstrich": "Soße/Dip", "pesto": "Soße/Dip", "dressing": "Soße/Dip",
    "salate": "Salat", "salad": "Salat",
    "suppen": "Suppe", "soup": "Suppe",
    "frühstück": "Frühstück", "breakfast": "Frühstück", "brunch": "Frühstück",
    "basics": "Grundrezept", "basic": "Grundrezept", "grundrezepte": "Grundrezept",
    "grundlage": "Grundrezept", "teig": "Grundrezept",
})

_ZIEL_SYNONYMS = _synonyms(ERNAEHRUNGSZIEL, {
    "highprotein": "High Protein", "proteinreich": "High Protein",
    "eiweißreich": "High Protein", "protein": "High Protein",
    "lowcarb": "Low Carb", "kohlenhydratarm": "Low Carb", "keto": "Low Carb",
    "lowfat": "Low Fat", "fettarm": "Low Fat", "kalorienarm": "Low Fat",
})

_HAUPTZUTAT_SYNONYMS = _synonyms(HAUPTZUTAT, {
    "kartoffel": "Kartoffeln", "potato": "Kartoffeln", "süßkartoffel": "Kartoffeln",
    "nudel": "Nudeln", "pasta": "Nudeln", "spaghetti": "Nudeln", "spätzle": "Nudeln",
    "gnocchi": "Nudeln", "lasagne": "Nudeln",
    "rice": "Reis", "risotto": "Reis",
    "linsen": "Hülsenfrüchte", "bohnen": "Hülsenfrüchte",
    "kichererbsen": "Hülsenfrüchte", "erbsen": "Hülsenfrüchte",
    "tofu": "Tofu/Soja", "soja": "Tofu/Soja", "tempeh": "Tofu/Soja",
    "sojahack": "Tofu/Soja", "seitan": "Tofu/Soja",
    "pilz": "Pilze", "champignons": "Pilze", "austernpilze": "Pilze",
    "hokkaido": "Kürbis",
    "vegetables": "Gemüse", "zucchini": "Gemüse",
    "aubergine": "Gemüse", "brokkoli": "Gemüse", "blumenkohl": "Gemüse",
    "feta": "Käse", "halloumi": "Käse", "mozzarella": "Käse",
    "brot": "Brot/Teig", "teig": "Brot/Teig", "brotteig": "Brot/Teig",
    "blätterteig": "Brot/Teig", "pizza": "Brot/Teig", "wrap": "Brot/Teig",
    "mehl": "Brot/Teig",
})

_ZUBEREITUNG_SYNONYMS = _synonyms(ZUBEREITUNGSART, {
    "backofen": "Ofen", "oven": "Ofen", "gebacken": "Ofen", "überbacken": "Ofen",
    "braten": "Pfanne", "anbraten": "Pfanne", "pan": "Pfanne", "wok": "Pfanne",
    "kochen": "Topf", "töpfe": "Topf", "pot": "Topf", "kochtopf": "Topf",
    "heißluftfritteuse": "Airfryer", "luftfritteuse": "Airfryer", "fritteuse": "Airfryer",
    "grillen": "Grill", "gegrillt": "Grill", "bbq": "Grill", "barbecue": "Grill",
    "rohkost": "Kalt", "ungekocht": "Kalt", "nobake": "Kalt", "kalte": "Kalt",
})


# Models are inconsistent about umlauts and answer "Tuerkisch" as readily as
# "Türkisch". Folding the transliterations onto the same key catches both.
_TRANSLITERATIONS = (("ue", "u"), ("oe", "o"), ("ae", "a"), ("ss", "s"))


def _fold(key: str) -> str:
    for written, folded in _TRANSLITERATIONS:
        key = key.replace(written, folded)
    return key


def _canonical(raw, table: dict[str, str]) -> str | None:
    """Look the value up directly, then again with transliterations folded.

    The table's keys already have their umlauts stripped ("Türkisch" ->
    "turkisch"), so only the incoming spelling needs folding.
    """
    if not isinstance(raw, str):
        return None
    key = _key(raw)
    if not key:
        return None
    return table.get(key) or table.get(_fold(key))


def canonical_kueche(raw) -> str | None:
    return _canonical(raw, _KUECHE_SYNONYMS)


def canonical_gerichtstyp(raw) -> str | None:
    return _canonical(raw, _GERICHTSTYP_SYNONYMS)


def canonical_ziel(raw) -> str | None:
    return _canonical(raw, _ZIEL_SYNONYMS)


def canonical_hauptzutat(raw) -> str | None:
    return _canonical(raw, _HAUPTZUTAT_SYNONYMS)


def canonical_zubereitungsart(raw) -> str | None:
    return _canonical(raw, _ZUBEREITUNG_SYNONYMS)


def _clean_multi(values, mapper, limit: int) -> list[str]:
    out: list[str] = []
    for raw in values if isinstance(values, list) else []:
        name = mapper(raw)
        if name and name not in out:
            out.append(name)
    return out[:limit]


def clean_ziele(values) -> list[str]:
    return _clean_multi(values, canonical_ziel, limit=len(ERNAEHRUNGSZIEL))


def clean_hauptzutaten(values) -> list[str]:
    return _clean_multi(values, canonical_hauptzutat, limit=MAX_MULTI)


def clean_zubereitungsarten(values) -> list[str]:
    return _clean_multi(values, canonical_zubereitungsart, limit=MAX_MULTI)


# -- Deterministic derivation from the recipe itself -------------------------
#
# The model proposes, these functions dispose. Everything below reads only the
# ingredient list and the preparation steps, never the recipe name.

_METHOD_EVIDENCE = [
    ("Airfryer", r"airfryer|hei(?:ß|ss)luftfritteuse|luftfritteuse|air\s?fry"),
    ("Ofen", r"\bofen\b|backofen|vorheiz|umluft|ober-?\s?/?\s?unterhitze|"
             r"\bbacken\b|\bbackt\b|\bgebacken\b|überbacken|\bblech\b|auflaufform"),
    ("Grill", r"\bgrill\w*|\bbbq\b|barbecue|holzkohle"),
    ("Pfanne", r"\bpfanne\w*|anbraten|\bbraten\b|\bbrate\b|\bbrät\b|scharf\s+anbr|"
               r"\bwok\b|sautier|\bangebraten\b"),
    ("Topf", r"\btopf\b|\btöpfe\w*|kochtopf|\bkoche\w*\b|\bkochen\b|\bkocht\b|"
             r"aufkochen|köcheln|\bsieden\b|\bblanchier\w*|\bdünsten\b|\bdünste\b"),
]

# Any of these means heat was applied even if no vessel is named, so "Kalt"
# must not be claimed.
_HEAT_EVIDENCE = re.compile(
    r"\bofen\b|backofen|\bbacken\b|\bbraten\b|\bkochen\b|\bkocht\b|\bgrill\w*|"
    r"\berhitz\w*|\bköchel\w*|\bdämpf\w*|\bfrittier\w*|\bgrad\b|\b°\s?c\b|"
    r"\bmikrowelle\b|\btoaster\b|\bwaffeleisen\b|\bsieden\b|\bschmelz\w*",
    re.IGNORECASE,
)

_METHOD_RE = [(name, re.compile(pattern, re.IGNORECASE)) for name, pattern in _METHOD_EVIDENCE]


def derive_zubereitungsarten(schritte: list[str], zutaten: list[str] | None = None) -> list[str]:
    """Every cooking method the steps actually mention, in schema order.

    A recipe that names oven AND pan gets both - the old single-tag scheme
    forced a choice that was wrong half the time.
    """
    text = " ".join(schritte or [])
    if zutaten:
        text += " " + " ".join(zutaten)
    if not text.strip():
        return []

    found = [name for name, pattern in _METHOD_RE if pattern.search(text)]
    # Preserve the schema's own order so the property reads consistently
    ordered = [name for name in ZUBEREITUNGSART if name in found]
    if not ordered:
        return [] if _HEAT_EVIDENCE.search(text) else ["Kalt"]
    return ordered[:MAX_MULTI]


# A dish built on any of these is never Low Carb, whatever the source claims.
_CARB_BASE_RE = re.compile(
    r"\bkartoffel\w*|\bnudel\w*|\bpasta\b|\bspaghetti\w*|\bpenne\b|\bfusilli\b|"
    r"\btagliatelle\b|\blasagne\w*|\bspätzle\b|\bgnocchi\b|\breis\b|\brisotto\w*|"
    r"\bmehl\b|\bweizenmehl\w*|\bdinkelmehl\w*|\bbrot\b|\bbrötchen\w*|\bbaguette\b|"
    r"\btoast\w*|\bbrezel\w*|\bcouscous\b|\bbulgur\b|\bpolenta\b|\bgrie(?:ß|ss)\b|"
    r"\bhaferflocken\w*|\bzucker\b|\bpizzateig\w*|\bblätterteig\w*|\bfilotei\w*|"
    r"\bwrap\w*|\btortilla\w*|\bsemmelbrösel\w*|\bpaniermehl\b|\bknödel\w*",
    re.IGNORECASE,
)


def enforce_ernaehrungsziel(ziele: list[str], zutaten: list[str]) -> list[str]:
    """Drop "Low Carb" from anything built on potatoes, pasta, rice or flour."""
    if "Low Carb" not in ziele:
        return ziele
    if _CARB_BASE_RE.search(" ".join(zutaten or [])):
        return [ziel for ziel in ziele if ziel != "Low Carb"]
    return ziele


_HAUPTZUTAT_EVIDENCE = [
    ("Kartoffeln", r"\bkartoffel\w*|\bsü(?:ß|ss)kartoffel\w*|\bdrillinge\b"),
    ("Nudeln", r"\bnudel\w*|\bpasta\b|\bspaghetti\w*|\bpenne\b|\bfusilli\b|\brigatoni\b|"
               r"\btagliatelle\b|\blasagne\w*|\bspätzle\b|\bgnocchi\b|\bramen\b|"
               r"\budon\b|\bglasnudel\w*|\breisnudel\w*"),
    ("Reis", r"\breis\b|\brisotto\w*|\bbasmati\w*|\bjasminreis\w*|\bmilchreis\w*"),
    ("Hülsenfrüchte", r"\blinsen\w*|\bkichererbsen\w*|\bbohnen\w*|\bkidneybohnen\w*|"
                      r"\berbsen\w*|\bedamame\b"),
    ("Tofu/Soja", r"\btofu\w*|\bsojahack\w*|\bsoja\w*granulat\w*|\btempeh\b|\bseitan\w*|"
                  r"\bsojaschnetzel\w*|\bsojagranulat\b"),
    ("Pilze", r"\bpilz\w*|\bchampignon\w*|\baustern(?:seitling|pilz)\w*|\bshiitake\w*|"
              r"\bkräuterseitling\w*|\bsteinpilz\w*"),
    ("Kürbis", r"\bkürbis\w*|\bhokkaido\w*|\bbutternut\w*"),
    ("Käse", r"\bkäse\b|\bfeta\b|\bhalloumi\b|\bmozzarella\b|\bparmesan\w*|\bgouda\b|"
             r"\bcheddar\w*|\bricotta\b|\bburrata\b"),
    ("Brot/Teig", r"\bbrot\b|\bbrötchen\w*|\bbaguette\b|\btoast\w*|\bmehl\b|\bteig\b|"
                  r"\bblätterteig\w*|\bpizzateig\w*|\bhefe\b|\bwrap\w*|\btortilla\w*"),
    ("Gemüse", r"\bzucchini\b|\baubergine\w*|\bbrokkoli\b|\bblumenkohl\b|\bpaprika\b|"
               r"\bmöhre\w*|\bkarotte\w*|\bspinat\b|\bkohl\w*|\blauch\b|\bfenchel\b|"
               r"\bspargel\b|\bgemüse\b"),
]

_HAUPTZUTAT_RE = [(name, re.compile(pattern, re.IGNORECASE)) for name, pattern in _HAUPTZUTAT_EVIDENCE]


def derive_hauptzutaten(zutaten: list[str]) -> list[str]:
    """Fallback when the model names none: the first matches in schema order.

    Deliberately ordered so a specific base (potatoes, pasta) outranks the
    catch-all "Gemüse", which would otherwise match nearly every recipe.
    """
    text = " ".join(zutaten or [])
    if not text.strip():
        return []
    found = [name for name, pattern in _HAUPTZUTAT_RE if pattern.search(text)]
    return found[:MAX_MULTI]
