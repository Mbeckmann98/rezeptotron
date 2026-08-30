import json
import os
import re

import requests

from modules.recipe_tags import VALID_TAGS, canonical_tag

OLLAMA_HOST_DEFAULT = "http://localhost:11434"
OLLAMA_MODEL_DEFAULT = "qwen2.5:7b"

# Ollama silently truncates anything past num_ctx. The old code left it at the
# server default (4096), so long recipes pushed the rules out of the window and
# the model answered without ever seeing them.
NUM_CTX_DEFAULT = 8192
MAX_INPUT_CHARS_DEFAULT = 12_000

# German averages roughly 3 characters per token
_CHARS_PER_TOKEN = 3

DIET_VALUES = ("Fleisch", "Vegetarisch", "Vegan")
DIFFICULTY_VALUES = ("Easy", "Mittel", "Fuck")

SYSTEM_PROMPT = (
    "Du bist ein praeziser Kochrezept-Extraktor. "
    "Du antwortest ausschliesslich mit einem validen JSON-Objekt."
)

# -- JSON schemas handed to Ollama so the answer cannot drift off-format ------

_FULL_SCHEMA = {
    "type": "object",
    "properties": {
        "titel": {"type": "string"},
        "ernaehrung": {"type": "string", "enum": list(DIET_VALUES)},
        "tags": {"type": "array", "items": {"type": "string", "enum": VALID_TAGS}},
        "dauer": {"type": "integer"},
        "schwierigkeit": {"type": "string", "enum": list(DIFFICULTY_VALUES)},
        "zutaten": {"type": "array", "items": {"type": "string"}},
        "zubereitung_kurz": {"type": "array", "items": {"type": "string"}},
        "zubereitung_ausfuehrlich": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "titel", "ernaehrung", "tags", "dauer", "schwierigkeit",
        "zutaten", "zubereitung_kurz", "zubereitung_ausfuehrlich",
    ],
}

_CLASSIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "ernaehrung": {"type": "string", "enum": list(DIET_VALUES)},
        "tags": {"type": "array", "items": {"type": "string", "enum": VALID_TAGS}},
        "schwierigkeit": {"type": "string", "enum": list(DIFFICULTY_VALUES)},
        "zubereitung_kurz": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["ernaehrung", "tags", "schwierigkeit", "zubereitung_kurz"],
}

FULL_PROMPT_TEMPLATE = """\
Erstelle aus dem Text unten ein Rezept als JSON-Objekt.

WICHTIGSTE REGEL: Uebernimm Zutaten, Mengen und Schritte so, wie sie im Text stehen.
Erfinde keine Zutaten und keine Arbeitsschritte, die dort nicht vorkommen.
Nur wenn zu einer im Text genannten Zutat die Menge fehlt, ergaenze eine uebliche Menge.

Felder:

"titel": Name des Gerichts. Nur das Gericht, ohne Webseiten-Namen, ohne das Wort "Rezept".

"ernaehrung": genau einer dieser Werte
  - "Fleisch"      wenn Fleisch, Gefluegel, Fisch oder Meeresfruechte vorkommen
  - "Vegetarisch"  wenn kein Fleisch/Fisch, aber Milch, Kaese, Butter, Ei oder Honig
  - "Vegan"        wenn ausschliesslich pflanzliche Zutaten

"tags": nur Werte aus dieser Liste:
{valid_tags}
  Waehle nur Tags, die eindeutig zutreffen - im Regelfall ein bis drei.
  Lieber keinen Tag als einen unpassenden. Kein Tag ist auch eine gueltige Antwort.

"dauer": Gesamtzeit in Minuten als ganze Zahl.

"schwierigkeit": "Easy", "Mittel" oder "Fuck".

"zutaten": eine Zeile je Zutat, jeweils Menge + Einheit + Zutat, z.B. "400 g Rinderhack".
  Nur metrische Einheiten: g, kg, ml, l, EL, TL, Stueck, Prise, Bund, Scheibe.
  Rechne cups/oz/lbs/tbsp/tsp in metrische Einheiten um.

"zubereitung_kurz": 4 bis 6 knappe Stichpunkte, je eine konkrete Kochhandlung mit Zeit- oder
  Mengenangabe. Keine Nummerierung.

"zubereitung_ausfuehrlich": ein Array von Strings, gleiche Reihenfolge und gleiche Anzahl wie
  "zubereitung_kurz". Jeder String ist ein ausformulierter Absatz aus mindestens drei Saetzen
  mit Temperatur, Zeit und Konsistenz. Keine Stichpunkte.

Text:
{text}"""

CLASSIFY_PROMPT_TEMPLATE = """\
Unten steht ein bereits vollstaendig extrahiertes Rezept. Die Daten sind korrekt.
Deine Aufgabe ist nur die Einordnung und eine Kurzfassung der Zubereitung.

"ernaehrung": genau einer dieser Werte
  - "Fleisch"      wenn Fleisch, Gefluegel, Fisch oder Meeresfruechte in den Zutaten stehen
  - "Vegetarisch"  wenn kein Fleisch/Fisch, aber Milch, Kaese, Butter, Ei oder Honig
  - "Vegan"        wenn ausschliesslich pflanzliche Zutaten

"tags": nur Werte aus dieser Liste:
{valid_tags}
  Waehle nur Tags, die eindeutig zutreffen - im Regelfall ein bis drei.
  Lieber keinen Tag als einen unpassenden. Kein Tag ist auch eine gueltige Antwort.

"schwierigkeit": "Easy", "Mittel" oder "Fuck" - gemessen an Technik und Anzahl der Schritte.

"zubereitung_kurz": fasse die Zubereitungsschritte unten in hoechstens {max_kurz} knappen
  Stichpunkten zusammen. Jeder Stichpunkt eine konkrete Kochhandlung mit Zeit- oder
  Mengenangabe. Erfinde keine Schritte dazu. Keine Nummerierung.

Titel: {titel}

Zutaten:
{zutaten}

Zubereitung:
{schritte}"""


# -- Public API --------------------------------------------------------------

def extract_recipe(content: dict, source_url: str) -> dict:
    """Build a recipe dict from extracted page content.

    When the page carried schema.org/Recipe data, the hard facts are taken from
    there verbatim and the model is only asked to classify and summarize.
    """
    structured = content.get("structured")
    if structured and structured.get("zutaten") and structured.get("schritte"):
        print(f"[INFO] Strukturierte Rezeptdaten gefunden "
              f"({len(structured['zutaten'])} Zutaten, {len(structured['schritte'])} Schritte) "
              f"- KI wird nur fuer Einordnung genutzt.")
        recipe = _from_structured(structured)
    else:
        recipe = _from_freeform(content.get("text", ""))

    recipe["titel"] = clean_title(recipe.get("titel", "")) or "Unbenanntes Rezept"
    recipe["ernaehrung"] = verify_diet(recipe.get("zutaten", []), recipe.get("ernaehrung", ""))
    return recipe


# -- Path A: structured data present -----------------------------------------

def _from_structured(structured: dict) -> dict:
    zutaten = list(structured["zutaten"])
    schritte = list(structured["schritte"])

    # A summary should not have more bullets than the recipe has steps
    max_kurz = min(6, max(3, len(schritte)))

    prompt = CLASSIFY_PROMPT_TEMPLATE.format(
        valid_tags=", ".join(VALID_TAGS),
        max_kurz=max_kurz,
        titel=structured.get("titel", ""),
        zutaten="\n".join(f"- {z}" for z in zutaten),
        schritte="\n".join(f"{i}. {s}" for i, s in enumerate(schritte, 1)),
    )

    # The facts already come from the page. If the model is unavailable the
    # recipe is still complete, so degrade instead of failing the whole run.
    try:
        data = _ask_ollama_json(prompt, _CLASSIFY_SCHEMA) or {}
    except RuntimeError as e:
        print(f"[WARN] Einordnung ohne KI ({e}) - Tags und Kurzfassung werden abgeleitet.")
        data = {}

    # Small models routinely overshoot the bullet limit, so cap it here too
    kurz = _string_list(data.get("zubereitung_kurz"))[:max_kurz]
    if len(kurz) < 2:
        kurz = _condense_steps(schritte)

    # Without a model answer, seed with "Vegan" so the ingredient scan in
    # verify_diet decides on its own evidence instead of defaulting to meat.
    diet_seed = "Fleisch" if data else "Vegan"

    return {
        "titel": structured.get("titel", ""),
        "ernaehrung": _one_of(data.get("ernaehrung"), DIET_VALUES, diet_seed),
        "tags": _clean_tags(data.get("tags"), structured.get("stichworte")),
        "dauer": structured.get("dauer") or _one_int(data.get("dauer"), 30),
        "schwierigkeit": _one_of(data.get("schwierigkeit"), DIFFICULTY_VALUES, "Mittel"),
        "zutaten": zutaten,
        "zubereitung_kurz": kurz,
        "zubereitung_ausfuehrlich": schritte,
    }


_MIN_SENTENCE_LEN = 30

# A sentence ends at .!? followed by a capital letter - but not after a common
# German abbreviation, otherwise "Speck ca. 1 cm würfeln." breaks at "ca.".
_ABBREVIATIONS = [
    "s", "z", "B", "u", "ca", "Ca", "ggf", "evtl", "bzw", "Nr", "Min", "Std",
    "EL", "TL", "Pck", "etc", "usw", "mind", "max", "Abb", "vgl", "inkl", "Gr",
]
_SENTENCE_SPLIT_RE = re.compile(
    "".join(rf"(?<!\b{abbr}\.)" for abbr in _ABBREVIATIONS)
    + r"(?<=[.!?])\s+(?=[A-ZÄÖÜ])"
)


def _first_sentence(text: str) -> str:
    """First sentence of a step, abbreviation-aware."""
    buffer = ""
    for part in _SENTENCE_SPLIT_RE.split(text.strip()):
        buffer = f"{buffer} {part}".strip() if buffer else part.strip()
        if len(buffer) >= _MIN_SENTENCE_LEN:
            break
    return buffer


def _condense_steps(schritte: list[str]) -> list[str]:
    """Deterministic fallback: first sentence of each step, capped at 6."""
    out = []
    for step in schritte:
        first = _first_sentence(step)
        if first:
            out.append(first if len(first) <= 200 else first[:197] + "...")
    return out[:6]


# -- Path B: free text only --------------------------------------------------

MIN_INGREDIENTS = 4
MIN_STEPS = 3

_RETRY_HINT = """

Die vorige Antwort war unvollstaendig. Achte diesmal darauf:
- "zutaten" braucht mindestens {min_ingredients} Eintraege, jeder mit Menge und Einheit.
- "zubereitung_kurz" braucht mindestens {min_steps} Stichpunkte.
- "zubereitung_ausfuehrlich" braucht genauso viele Absaetze wie "zubereitung_kurz".
Nutze nur, was im Text steht."""


def _from_freeform(text: str) -> dict:
    max_chars = _env_int("MAX_INPUT_CHARS", MAX_INPUT_CHARS_DEFAULT)
    prompt = FULL_PROMPT_TEMPLATE.format(
        valid_tags=", ".join(VALID_TAGS),
        text=text[:max_chars],
    )

    recipe = _freeform_attempt(prompt)
    if recipe is not None and _is_complete(recipe):
        return recipe

    # One corrective pass - a thin recipe is worse than a slow one
    print("[WARN] Rezept war unvollstaendig, zweiter Versuch mit Korrekturhinweis.")
    retry = _freeform_attempt(
        prompt + _RETRY_HINT.format(min_ingredients=MIN_INGREDIENTS, min_steps=MIN_STEPS)
    )
    if retry is not None and _is_complete(retry):
        return retry

    best = _better_of(recipe, retry)
    if best is None:
        raise RuntimeError(
            "Die KI hat kein verwertbares Rezept geliefert. Pruefe im Terminal die "
            "Ollama-Ausgabe, oder nimm ein groesseres Modell (OLLAMA_MODEL=qwen2.5:14b)."
        )

    print(
        f"[WARN] Rezept bleibt duenn ({len(best['zutaten'])} Zutaten, "
        f"{len(best['zubereitung_kurz'])} Schritte) - bitte in der Vorschau ergaenzen."
    )
    return best


def _freeform_attempt(prompt: str) -> dict | None:
    data = _ask_ollama_json(prompt, _FULL_SCHEMA)
    if data is None:
        return None

    kurz = _string_list(data.get("zubereitung_kurz"))
    ausfuehrlich = _string_list(data.get("zubereitung_ausfuehrlich"))
    # Either list alone is enough to fill the other
    if not ausfuehrlich:
        ausfuehrlich = kurz
    if not kurz:
        kurz = _condense_steps(ausfuehrlich)

    return {
        "titel": str(data.get("titel") or ""),
        "ernaehrung": _one_of(data.get("ernaehrung"), DIET_VALUES, "Fleisch"),
        "tags": _clean_tags(data.get("tags"), None),
        "dauer": _one_int(data.get("dauer"), 30),
        "schwierigkeit": _one_of(data.get("schwierigkeit"), DIFFICULTY_VALUES, "Mittel"),
        "zutaten": _string_list(data.get("zutaten")),
        "zubereitung_kurz": kurz,
        "zubereitung_ausfuehrlich": ausfuehrlich,
    }


def _is_complete(recipe: dict) -> bool:
    return (
        len(recipe.get("zutaten", [])) >= MIN_INGREDIENTS
        and len(recipe.get("zubereitung_kurz", [])) >= MIN_STEPS
        and bool(recipe.get("zubereitung_ausfuehrlich"))
    )


def _score(recipe: dict | None) -> int:
    if not recipe:
        return -1
    return len(recipe.get("zutaten", [])) + len(recipe.get("zubereitung_kurz", []))


def _better_of(a: dict | None, b: dict | None) -> dict | None:
    best = a if _score(a) >= _score(b) else b
    return best if _score(best) > 0 else None


# -- Ollama ------------------------------------------------------------------

def _ask_ollama_json(prompt: str, schema: dict) -> dict | None:
    """Call Ollama with a constrained JSON schema; retry once loosely."""
    response = _call_ollama(prompt, response_format=schema)
    data = _parse_json(response)
    if data is not None:
        return data

    print("[WARN] Antwort war kein valides JSON - zweiter Versuch mit format=json.")
    response = _call_ollama(prompt, response_format="json")
    return _parse_json(response)


def _call_ollama(user_prompt: str, response_format) -> str:
    host = os.getenv("OLLAMA_HOST", OLLAMA_HOST_DEFAULT).rstrip("/")
    model = os.getenv("OLLAMA_MODEL", OLLAMA_MODEL_DEFAULT)
    num_ctx = _env_int("OLLAMA_NUM_CTX", NUM_CTX_DEFAULT)

    _warn_if_context_too_small(user_prompt, num_ctx, model)

    payload = {
        "model": model,
        "stream": False,
        "format": response_format,
        "options": {
            # Extraction is not a creative task - sampling only adds mistakes.
            "temperature": 0,
            "top_p": 0.9,
            "num_ctx": num_ctx,
        },
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
    }

    try:
        r = requests.post(f"{host}/api/chat", json=payload, timeout=600)
    except requests.exceptions.ConnectionError:
        raise RuntimeError(
            f"Ollama ist nicht erreichbar ({host}). Starte Ollama: ollama serve"
        ) from None
    except requests.exceptions.Timeout:
        raise RuntimeError(
            f"Ollama-Modell '{model}' hat nach 10 Minuten nicht geantwortet."
        ) from None

    if r.status_code == 404:
        raise RuntimeError(
            f"Ollama kennt das Modell '{model}' nicht. Hole es mit: ollama pull {model}"
        )
    if r.status_code >= 400:
        raise RuntimeError(f"Ollama-Fehler {r.status_code}: {r.text[:300]}")

    content = r.json().get("message", {}).get("content", "")
    print(f"[DEBUG] Ollama-Antwort ({len(content)} Zeichen): {content[:300] or '(LEER)'}")
    return content


def _warn_if_context_too_small(prompt: str, num_ctx: int, model: str) -> None:
    estimated = len(prompt) // _CHARS_PER_TOKEN + 600  # + room for the answer
    if estimated > num_ctx:
        print(
            f"[WARN] Prompt braucht geschaetzt {estimated} Token, num_ctx ist {num_ctx}. "
            f"Ollama schneidet still ab und '{model}' sieht dann nicht das ganze Rezept. "
            f"Setze OLLAMA_NUM_CTX hoeher (z.B. {max(16384, estimated + 1024)})."
        )


def _parse_json(response: str) -> dict | None:
    if not response:
        return None
    cleaned = re.sub(r"```(?:json)?", "", response).strip().strip("`").strip()

    try:
        data = json.loads(cleaned)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        pass

    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            data = json.loads(cleaned[start:end + 1])
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            pass
    return None


# -- Normalization helpers ---------------------------------------------------

def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


def _one_of(value, allowed: tuple[str, ...], default: str) -> str:
    if isinstance(value, str):
        for option in allowed:
            if value.strip().lower() == option.lower():
                return option
    return default


def _one_int(value, default: int) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return default
    return number if 0 < number <= 24 * 60 else default


def _string_list(value) -> list[str]:
    if isinstance(value, dict):
        value = list(value.values())
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        text = item if isinstance(item, str) else str(item.get("text", "")) if isinstance(item, dict) else ""
        text = re.sub(r"\s+", " ", text).strip()
        text = re.sub(r"^(?:Schritt\s*)?\d+[.):]\s*", "", text)
        if text:
            out.append(text)
    return out


MAX_TAGS = 4


def _map_tags(source) -> list[str]:
    out: list[str] = []
    if not isinstance(source, list):
        return out
    for raw in source:
        tag = canonical_tag(raw) if isinstance(raw, str) else None
        if tag and tag not in out:
            out.append(tag)
    return out


def _clean_tags(model_tags, keywords) -> list[str]:
    """Map tags onto the canonical Notion list.

    Page keywords are only a fallback. Mixing both sources produced five or six
    tags per recipe, several of them off-target.
    """
    tags = _map_tags(model_tags)
    if not tags:
        tags = _map_tags(keywords)
    return tags[:MAX_TAGS]


TITLE_JUNK_RE = re.compile(
    # " - das Originalrezept", " – Omas Rezept", " - Rezept von ..."
    r"\s*[|–—-]\s*(?:das|die|der|ein|eine|einfaches?|omas?|schnelles?)?\s*\w*rezepte?\b.*$"
    # everything after a pipe is the site name
    r"|\s*\|\s*.*$"
    # trailing standalone "Rezept"
    r"|\s+rezepte?$",
    re.IGNORECASE,
)
_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0000FE0F\U00002190-\U000021FF]"
)
_PLACEHOLDER_TITLES = {"", "rezept", "unbekanntes rezept", "unbenanntes rezept", "gericht", "titel"}


def clean_title(title: str) -> str:
    """Strip site names, trailing 'Rezept' and emoji from a recipe title."""
    text = _EMOJI_RE.sub("", str(title or ""))
    text = re.sub(r"\s+", " ", text).strip()
    if text.lower() in _PLACEHOLDER_TITLES:
        return ""

    stripped = TITLE_JUNK_RE.sub("", text).strip(" -–—|:,.")
    stripped = re.sub(r"\s+", " ", stripped).strip()
    # Never let cleanup eat the whole title
    if not stripped or stripped.lower() in _PLACEHOLDER_TITLES:
        return "" if text.lower() in _PLACEHOLDER_TITLES else text[:120]
    return stripped[:120]


# -- Diet verification -------------------------------------------------------
#
# Matching is anchored on word boundaries. The old substring scan produced
# "zwei" -> "ei ", "Zitronenrinde" -> "rind" and "Kokosmilch" -> "milch",
# which mislabelled a large share of recipes.

_SUBSTITUTE_RE = re.compile(
    r"vegan\w*\s+\S+"
    r"|pflanzlich\w*\s+\S+"
    r"|\b(?:soja|hafer|mandel|reis|dinkel|cashew|kokos|erbsen|lupinen|nuss)"
    r"(?:milch|sahne|joghurt|drink|creme|kaese|käse|butter|hack|granulat)\w*"
    r"|\b(?:seiden|räucher|natur)?tofu\w*"
    r"|\bseitan\w*|\btempeh\w*|\bhefeflocken\w*|\bfleischersatz\w*"
    r"|\berdnussbutter\w*|\bkakaobutter\w*|\bsheabutter\w*|\bnussbutter\w*"
    r"|\bkichererbsen\w*|\bkokosnuss\w*",
    re.IGNORECASE,
)

_MEAT_PATTERNS = [
    r"\bh(?:ae|ä)hnchen\w*", r"\bh(?:ue|ü)hnchen\w*", r"\bhuhn\b", r"\bpoulet\w*",
    r"\brind(?!e\b|en\b|enst)\w*", r"\bschwein\w*", r"\bkalb\w*", r"\blamm\w*",
    r"\bpute\b", r"\bputen\w*", r"\bente\b", r"\bgans\b", r"\bwild\b",
    r"\bfleisch(?!ersatz|tomate|los)\w*", r"\bhack(?!alternativ)\w*", r"\bgulasch\w*",
    r"\bsteak\w*", r"\bschnitzel\w*", r"\bfrikadelle\w*", r"\bgyros\w*",
    r"\bspeck\w*", r"\bbacon\b", r"\bschinken\w*", r"\bsalami\w*", r"\bwurst\w*",
    r"\bbratwurst\w*", r"\bchorizo\w*", r"\bprosciutto\w*", r"\bpancetta\w*",
    r"\bguanciale\w*", r"\bschmalz\w*", r"\bgelatine\w*",
    r"\bfisch\w*", r"\blachs\w*", r"\bthunfisch\w*", r"\bforelle\w*", r"\bkabeljau\w*",
    r"\bgarnele\w*", r"\bshrimps?\b", r"\bscampi\b", r"\bmuschel\w*", r"\btintenfisch\w*",
    r"\bcalamari\b", r"\bsardelle\w*", r"\banchovi\w*", r"\bkrabben\w*",
    r"\bchicken\b", r"\bbeef\b", r"\bpork\b", r"\bturkey\b", r"\bsalmon\b", r"\bshrimp\b",
]

_ANIMAL_PATTERNS = [
    r"\bei\b", r"\beier\b", r"\beigelb\w*", r"\beiwei(?:ss|ß)\w*", r"\beiklar\b",
    r"\bmilch\b", r"\bvollmilch\w*", r"\bbuttermilch\w*", r"\bkondensmilch\w*",
    r"\bfrischmilch\w*", r"\brohmilch\w*",
    r"\bsahne\b", r"\bschlagsahne\w*", r"\bschmand\b", r"\bcr(?:e|è)me\s+fra(?:i|î)che\b",
    r"\bquark\w*", r"\bjoghurt\b", r"\bnaturjoghurt\w*", r"\bskyr\b", r"\bmascarpone\b",
    r"\bk(?:ae|ä)se\b", r"\bfrischk(?:ae|ä)se\w*", r"\bparmesan\w*", r"\bmozzarella\w*",
    r"\bgouda\b", r"\bfeta\b", r"\bricotta\b", r"\bemmentaler\w*", r"\bcheddar\w*",
    r"\bhalloumi\b", r"\bburrata\b", r"\bpecorino\b", r"\bziegenk(?:ae|ä)se\w*",
    r"\bbergk(?:ae|ä)se\w*", r"\bbrie\b", r"\bcamembert\w*",
    r"\bbutter\b", r"\bbutterschmalz\w*", r"\bghee\b",
    r"\bhonig\w*", r"\bmayonnaise\b",
]

_MEAT_RE = re.compile("|".join(_MEAT_PATTERNS), re.IGNORECASE)
_ANIMAL_RE = re.compile("|".join(_ANIMAL_PATTERNS), re.IGNORECASE)


def verify_diet(zutaten: list[str], model_verdict: str) -> str:
    """Cross-check the model's diet label against the ingredient list.

    Keyword evidence can only make the label stricter. Without evidence the
    model's own judgement wins, since it saw the whole text.
    """
    verdict = _one_of(model_verdict, DIET_VALUES, "Fleisch")
    text = " ".join(zutaten)
    if not text.strip():
        return verdict

    # Drop vegan substitutes first: "veganes Hack", "Hafermilch", "Räuchertofu"
    scrubbed = _SUBSTITUTE_RE.sub(" ", text)

    if _MEAT_RE.search(scrubbed):
        return "Fleisch"
    if _ANIMAL_RE.search(scrubbed):
        return "Fleisch" if verdict == "Fleisch" else "Vegetarisch"
    return verdict
