import json
import os
import re

import requests

from modules import sanity, taxonomy
from modules.diet import classify_diet

OLLAMA_HOST_DEFAULT = "http://localhost:11434"
OLLAMA_MODEL_DEFAULT = "qwen2.5:7b"

# Ollama silently truncates anything past num_ctx. The old code left it at the
# server default (4096), so long recipes pushed the rules out of the window and
# the model answered without ever seeing them.
NUM_CTX_DEFAULT = 8192
MAX_INPUT_CHARS_DEFAULT = 12_000

# German averages roughly 3 characters per token
_CHARS_PER_TOKEN = 3

DIFFICULTY_VALUES = ("Easy", "Mittel", "Fuck")

SYSTEM_PROMPT = (
    "Du bist ein praeziser Kochrezept-Extraktor. "
    "Du antwortest ausschliesslich mit einem validen JSON-Objekt."
)

# -- JSON schemas handed to Ollama so the answer cannot drift off-format ------
#
# "ernaehrung" is deliberately NOT among the fields. The model read the recipe
# name and called "Vegan McChicken" meat and "Backhähnchen" from oyster
# mushrooms meat as well. That decision now comes from modules.diet, which
# reads nothing but the ingredient list.

_CLASSIFICATION_PROPERTIES = {
    "kueche": {"type": "string", "enum": taxonomy.KUECHE},
    "gerichtstyp": {"type": "string", "enum": taxonomy.GERICHTSTYP},
    "ernaehrungsziel": {
        "type": "array",
        "items": {"type": "string", "enum": taxonomy.ERNAEHRUNGSZIEL},
    },
    "hauptzutat": {
        "type": "array",
        "items": {"type": "string", "enum": taxonomy.HAUPTZUTAT},
    },
    "zubereitungsart": {
        "type": "array",
        "items": {"type": "string", "enum": taxonomy.ZUBEREITUNGSART},
    },
    "schwierigkeit": {"type": "string", "enum": list(DIFFICULTY_VALUES)},
}

_CLASSIFICATION_REQUIRED = [
    "kueche", "gerichtstyp", "ernaehrungsziel", "hauptzutat",
    "zubereitungsart", "schwierigkeit",
]

_FULL_SCHEMA = {
    "type": "object",
    "properties": {
        "titel": {"type": "string"},
        "dauer": {"type": "integer"},
        "zutaten": {"type": "array", "items": {"type": "string"}},
        "zubereitung_kurz": {"type": "array", "items": {"type": "string"}},
        "zubereitung_ausfuehrlich": {"type": "array", "items": {"type": "string"}},
        **_CLASSIFICATION_PROPERTIES,
    },
    "required": [
        "titel", "dauer", "zutaten", "zubereitung_kurz", "zubereitung_ausfuehrlich",
        *_CLASSIFICATION_REQUIRED,
    ],
}

_CLASSIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "zubereitung_kurz": {"type": "array", "items": {"type": "string"}},
        **_CLASSIFICATION_PROPERTIES,
    },
    "required": ["zubereitung_kurz", *_CLASSIFICATION_REQUIRED],
}

# The classification rules are identical in both prompts, so they live once.
CLASSIFICATION_RULES = """\
"kueche": genau ein Wert aus dieser Liste:
{kueche}
  Nimm "Sonstige", wenn sich keine eindeutige Landeskueche zuordnen laesst.
  Rate nicht. Es gibt kein "Chinesisch" mehr - das ist "Ostasiatisch".

"gerichtstyp": genau ein Wert aus dieser Liste:
{gerichtstyp}
  "Grundrezept" fuer Basiszubereitungen, die man weiterverwendet
  (Pesto, Gnocchi-Teig, veganes Hack, Roestoel).

"ernaehrungsziel": eine Liste, darf leer bleiben. Erlaubt:
{ziel}
  Setze einen Wert nur, wenn die Zutaten es rechtfertigen. Ein Rezept auf
  Kartoffel-, Nudel- oder Mehlbasis ist NIE "Low Carb", egal was in der Quelle
  steht. Im Zweifel leere Liste.

"hauptzutat": ein bis drei Werte aus dieser Liste:
{hauptzutat}
  Nur die praegenden Zutaten, nicht jede Zutat der Liste.

"zubereitungsart": ein bis drei Werte aus dieser Liste:
{zubereitungsart}
  Alle tatsaechlich verwendeten Methoden. Nennt das Rezept Ofen UND Pfanne,
  kommen beide rein. "Kalt" nur fuer Rezepte ganz ohne Hitze.

"schwierigkeit": "Easy", "Mittel" oder "Fuck"."""

FULL_PROMPT_TEMPLATE = """\
Erstelle aus dem Text unten ein Rezept als JSON-Objekt.

WICHTIGSTE REGEL: Uebernimm Zutaten, Mengen und Schritte so, wie sie im Text stehen.
Erfinde keine Zutaten und keine Arbeitsschritte, die dort nicht vorkommen.
Nur wenn zu einer im Text genannten Zutat die Menge fehlt, ergaenze eine uebliche Menge.

Felder:

"titel": Name des Gerichts. Nur das Gericht, ohne Webseiten-Namen, ohne das Wort "Rezept".

"dauer": Gesamtzeit in Minuten als ganze Zahl. Ruhe-, Geh- und Gefrierzeiten zaehlen mit.
  Bei Zeitspannen ("8-14 Stunden gehen lassen") nimm die UNTERE Grenze.
  Zaehle keine Zeit doppelt.

"zutaten": eine Zeile je Zutat, jeweils Menge + Einheit + Zutat, z.B. "400 g Rinderhack".
  Nur metrische Einheiten: g, kg, ml, l, EL, TL, Stueck, Prise, Bund, Scheibe.
  Rechne cups/oz/lbs/tbsp/tsp in metrische Einheiten um.
  WICHTIG: Jede Zutat, die im Zubereitungstext vorkommt, muss auch hier stehen.
  Gehe die Schritte am Ende noch einmal durch und ergaenze Vergessenes.

"zubereitung_kurz": 4 bis 6 knappe Stichpunkte, je eine konkrete Kochhandlung mit Zeit- oder
  Mengenangabe. Keine Nummerierung.

"zubereitung_ausfuehrlich": ein Array von Strings, gleiche Reihenfolge und gleiche Anzahl wie
  "zubereitung_kurz". Jeder String ist ein ausformulierter Absatz aus mindestens drei Saetzen
  mit Temperatur, Zeit und Konsistenz. Keine Stichpunkte.

{classification_rules}

Text:
{text}"""

CLASSIFY_PROMPT_TEMPLATE = """\
Unten steht ein bereits vollstaendig extrahiertes Rezept. Die Daten sind korrekt.
Deine Aufgabe ist nur die Einordnung und eine Kurzfassung der Zubereitung.

"zubereitung_kurz": fasse die Zubereitungsschritte unten in hoechstens {max_kurz} knappen
  Stichpunkten zusammen. Jeder Stichpunkt eine konkrete Kochhandlung mit Zeit- oder
  Mengenangabe. Erfinde keine Schritte dazu. Keine Nummerierung.

{classification_rules}

Titel: {titel}

Zutaten:
{zutaten}

Zubereitung:
{schritte}"""


def _classification_rules() -> str:
    return CLASSIFICATION_RULES.format(
        kueche=", ".join(taxonomy.KUECHE),
        gerichtstyp=", ".join(taxonomy.GERICHTSTYP),
        ziel=", ".join(taxonomy.ERNAEHRUNGSZIEL),
        hauptzutat=", ".join(taxonomy.HAUPTZUTAT),
        zubereitungsart=", ".join(taxonomy.ZUBEREITUNGSART),
    )


# -- Public API --------------------------------------------------------------

def extract_recipe(content: dict, source_url: str) -> dict:
    """Build a recipe dict from extracted page content.

    When the page carried schema.org/Recipe data, the hard facts are taken from
    there verbatim and the model is only asked to classify and summarize.
    Everything the model proposes is then checked against the recipe itself in
    `_finalize` - the model's own judgement never has the last word.
    """
    structured = content.get("structured")
    if structured and structured.get("zutaten") and structured.get("schritte"):
        print(f"[INFO] Strukturierte Rezeptdaten gefunden "
              f"({len(structured['zutaten'])} Zutaten, {len(structured['schritte'])} Schritte) "
              f"- KI wird nur fuer Einordnung genutzt.")
        recipe = _from_structured(structured)
    else:
        recipe = _from_freeform(content.get("text", ""))

    return _finalize(recipe, content.get("text", ""))


def _finalize(recipe: dict, raw_text: str = "") -> dict:
    """Apply every rule that must not depend on the model.

    Collects human-readable findings in "warnungen" so the preview can show
    what was corrected instead of changing things behind the user's back.
    """
    warnungen: list[str] = list(recipe.get("warnungen") or [])

    recipe["titel"] = clean_title(recipe.get("titel", "")) or "Unbenanntes Rezept"

    schritte = recipe.get("zubereitung_ausfuehrlich") or recipe.get("zubereitung_kurz") or []

    # 1. Ingredients named in the steps but missing from the list
    zutaten, ergaenzt = sanity.merge_missing_ingredients(recipe.get("zutaten", []), schritte)
    recipe["zutaten"] = zutaten
    if ergaenzt:
        warnungen.append(
            "Aus dem Zubereitungstext ergaenzt (Menge pruefen): " + ", ".join(ergaenzt)
        )

    # 2. Diet strictly from the finished ingredient list, never from the name
    verdict = classify_diet(recipe["zutaten"])
    recipe["ernaehrung"] = verdict.label
    recipe["ernaehrung_grund"] = verdict.grund
    if verdict.unklar:
        warnungen.append(f"Ernaehrung offen gelassen: {verdict.grund}")

    # 3. Duration: rest and rise times count, absurd totals do not
    dauer, dauer_warnung = sanity.plausible_duration(
        recipe.get("dauer"), " ".join(schritte) + " " + (raw_text or "")
    )
    recipe["dauer"] = dauer
    if dauer_warnung:
        warnungen.append(dauer_warnung)

    # 4. The five classification properties
    # Küche has an explicit bucket for "not assignable", so it always gets one.
    recipe["kueche"] = taxonomy.canonical_kueche(recipe.get("kueche")) or taxonomy.KUECHE_FALLBACK

    # Gerichtstyp has none. Leaving it empty is what feeds the "Ungeprüft" view
    # in Notion, so an unusable answer stays empty instead of becoming a guessed
    # "Hauptgericht".
    gerichtstyp = taxonomy.canonical_gerichtstyp(recipe.get("gerichtstyp"))
    recipe["gerichtstyp"] = gerichtstyp or ""
    if not gerichtstyp:
        warnungen.append("Gerichtstyp offen gelassen - der Eintrag taucht im View \"Ungeprüft\" auf.")

    ziele = taxonomy.clean_ziele(recipe.get("ernaehrungsziel"))
    gepruefte_ziele = taxonomy.enforce_ernaehrungsziel(ziele, recipe["zutaten"])
    if "Low Carb" in ziele and "Low Carb" not in gepruefte_ziele:
        warnungen.append(
            "\"Low Carb\" entfernt - das Rezept baut auf Kartoffeln, Nudeln, Reis oder Mehl auf."
        )
    recipe["ernaehrungsziel"] = gepruefte_ziele

    hauptzutat = taxonomy.clean_hauptzutaten(recipe.get("hauptzutat"))
    recipe["hauptzutat"] = hauptzutat or taxonomy.derive_hauptzutaten(recipe["zutaten"])

    # The steps are the only reliable witness for how it was cooked
    recipe["zubereitungsart"] = (
        taxonomy.derive_zubereitungsarten(schritte, recipe["zutaten"])
        or taxonomy.clean_zubereitungsarten(recipe.get("zubereitungsart"))
    )

    recipe.setdefault("quellenhinweis", "")
    recipe["warnungen"] = warnungen
    return recipe


# -- Path A: structured data present -----------------------------------------

def _from_structured(structured: dict) -> dict:
    zutaten = list(structured["zutaten"])
    schritte = list(structured["schritte"])

    # A summary should not have more bullets than the recipe has steps
    max_kurz = min(6, max(3, len(schritte)))

    prompt = CLASSIFY_PROMPT_TEMPLATE.format(
        classification_rules=_classification_rules(),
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
        print(f"[WARN] Einordnung ohne KI ({e}) - Einordnung und Kurzfassung werden abgeleitet.")
        data = {}

    # Small models routinely overshoot the bullet limit, so cap it here too
    kurz = _string_list(data.get("zubereitung_kurz"))[:max_kurz]
    if len(kurz) < 2:
        kurz = _condense_steps(schritte)

    recipe = {
        "titel": structured.get("titel", ""),
        "dauer": structured.get("dauer") or _one_int(data.get("dauer"), 30),
        "zutaten": zutaten,
        "zubereitung_kurz": kurz,
        "zubereitung_ausfuehrlich": schritte,
    }
    recipe.update(_classification_fields(data, structured.get("stichworte")))
    return recipe


def _classification_fields(data: dict, keywords=None) -> dict:
    """The five classification properties plus difficulty, as the model gave them.

    Page keywords only fill in what the model left empty; mixing both sources
    was what produced five or six half-fitting tags per recipe before.
    """
    keywords = keywords if isinstance(keywords, list) else []

    kueche = taxonomy.canonical_kueche(data.get("kueche"))
    gerichtstyp = taxonomy.canonical_gerichtstyp(data.get("gerichtstyp"))
    if not kueche:
        kueche = next((k for k in map(taxonomy.canonical_kueche, keywords) if k), None)
    if not gerichtstyp:
        gerichtstyp = next((g for g in map(taxonomy.canonical_gerichtstyp, keywords) if g), None)

    return {
        "kueche": kueche or "",
        "gerichtstyp": gerichtstyp or "",
        "ernaehrungsziel": taxonomy.clean_ziele(data.get("ernaehrungsziel")),
        "hauptzutat": taxonomy.clean_hauptzutaten(data.get("hauptzutat")),
        "zubereitungsart": taxonomy.clean_zubereitungsarten(data.get("zubereitungsart")),
        "schwierigkeit": _one_of(data.get("schwierigkeit"), DIFFICULTY_VALUES, "Mittel"),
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
        classification_rules=_classification_rules(),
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

    recipe = {
        "titel": str(data.get("titel") or ""),
        "dauer": _one_int(data.get("dauer"), 30),
        "zutaten": _string_list(data.get("zutaten")),
        "zubereitung_kurz": kurz,
        "zubereitung_ausfuehrlich": ausfuehrlich,
    }
    recipe.update(_classification_fields(data))
    return recipe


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
