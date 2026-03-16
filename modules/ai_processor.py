import json
import os
import re

import requests

OLLAMA_HOST_DEFAULT = "http://localhost:11434"
OLLAMA_MODEL_DEFAULT = "llama3.2"

MAX_INPUT_CHARS = 6_000

VALID_TAGS = [
    "LowCarb", "Amerikanisch", "Chinesisch", "Italienisch", "Deutsch",
    "Kartoffeln", "Nudeln", "High Protein", "Dessert", "Snacks",
    "Low Fat", "Indisch", "Grillen", "Orientalisch", "Basics",
    "Dips", "Salat", "Backen", "Französisch",
]

# Keywords for post-processing diet classification
_MEAT_FISH_KW = [
    "hähnchen", "hühnchen", "huhn", "rind", "rindfleisch", "schwein", "schweinefleisch",
    "pute", "putenfleisch", "lamm", "lammfleisch", "lachs", "thunfisch", "garnelen",
    "shrimps", "fisch", "beef", "chicken", "pork", "turkey", "salmon", "shrimp",
    "fleisch", "speck", "wurst", "hackfleisch", "hack", "steak", "schnitzel",
    "salami", "bacon", "prosciutto", "schinken", "chorizo", "bratwurst", "gyros",
]
_DAIRY_EGG_KW = [
    "milch", "käse", "butter", "sahne", "joghurt", "ei ", "eier", "eigelb", "eiweiß",
    "quark", "creme fraiche", "crème fraîche", "frischkäse", "mozzarella", "parmesan",
    "ricotta", "feta", "gouda", "emmentaler", "schmand", "mascarpone",
]

SYSTEM_PROMPT = (
    "Du bist ein professioneller Kochrezept-Extraktor. "
    "Antworte AUSSCHLIESSLICH mit einem validen JSON-Objekt. "
    "Kein Text davor, kein Text danach, keine Markdown-Codeblöcke, keine Erklärungen."
)

USER_PROMPT_TEMPLATE = """\
Deine Aufgabe: Erstelle ein vollständiges, kochbares Rezept als JSON-Objekt.

Vorgehen:
- Entnimm alle Informationen aus dem Text unten, soweit vorhanden.
- Wo der Text unvollständig ist, ergänze fehlende Details mit deinem Kochwissen (typische Mengen, übliche Schritte für dieses Gericht).
- Das Ergebnis MUSS ein vollständiges, nachkochbares Rezept sein – kein Skelett, kein Platzhalter.

JSON-Schema (Pflichtfelder, alle müssen befüllt sein):
{{
  "titel": "Vollständiger Rezeptname",
  "ernaehrung": "Fleisch",
  "tags": ["Tag1", "Tag2"],
  "dauer": 30,
  "schwierigkeit": "Easy",
  "zutaten": [
    "400g Rinderhackfleisch",
    "2 Zwiebeln (mittelgroß)",
    "3 Knoblauchzehen",
    "400ml passierte Tomaten",
    "2 EL Olivenöl",
    "1 TL Salz",
    "0,5 TL schwarzer Pfeffer",
    "1 TL Paprikapulver"
  ],
  "zubereitung_kurz": [
    "Zwiebeln und Knoblauch fein hacken.",
    "Hackfleisch in Olivenöl bei starker Hitze 5 Min. krümelig anbraten.",
    "Zwiebeln und Knoblauch dazugeben und 3 Min. mitbraten.",
    "Tomaten und Gewürze hinzufügen, 15 Min. bei niedriger Hitze köcheln.",
    "Mit Salz und Pfeffer abschmecken und anrichten."
  ],
  "zubereitung_ausfuehrlich": [
    "Die Zwiebeln schälen und in feine Würfel schneiden. Den Knoblauch ebenfalls schälen und fein hacken oder durch eine Presse drücken. Das Gemüse beiseitelegen.",
    "Eine große Pfanne bei mittlerer bis hoher Hitze erhitzen und das Olivenöl hineingeben. Sobald das Öl heiß ist, das Hackfleisch hineingeben und unter gelegentlichem Rühren krümelig anbraten, bis es vollständig durchgegart und leicht gebräunt ist – das dauert etwa 5 Minuten.",
    "Die Hitze auf mittlere Stufe reduzieren. Zwiebeln und Knoblauch zum Hackfleisch geben und weitere 3–4 Minuten mitbraten, bis die Zwiebeln weich und glasig sind.",
    "Die passierten Tomaten, Salz, Pfeffer und Paprikapulver dazugeben. Alles gut verrühren und die Sauce bei niedriger Hitze 15 Minuten ohne Deckel köcheln lassen, damit sie etwas eindickt.",
    "Die Sauce nochmals abschmecken und nach Bedarf nachwürzen. Heiß servieren – passt gut zu Pasta, Reis oder Brot."
  ]
}}

REGELN:

1. "ernaehrung":
   - "Fleisch" wenn Fleisch, Geflügel, Fisch oder Meeresfrüchte enthalten
   - "vegetarisch" wenn kein Fleisch/Fisch, aber Milch, Käse, Butter oder Eier enthalten
   - "Vegan" wenn ausschließlich pflanzliche Zutaten

2. "tags": Nur aus dieser Liste – wähle alle passenden:
   {valid_tags}

3. "dauer": Gesamtzeit in Minuten als ganze Zahl. Schätze wenn nicht angegeben.

4. "schwierigkeit": "Easy", "Mittel" oder "Fuck"

5. "zutaten": VOLLSTÄNDIGE Liste – mindestens 6 Einträge.
   JEDE Zeile MUSS Menge + Einheit + Zutat enthalten. Niemals nur "Salz" oder "Zwiebeln".
   Nur metrische Maße: g, kg, ml, l, EL, TL, Stück, Prise, Bund, Scheibe, cm.
   VERBOTEN: cups, oz, lbs, tbsp, tsp, fl oz.
   Mengen schätzen wenn nicht explizit im Text: z.B. "1 TL Salz", "2 EL Öl", "200g Mehl".

6. "zubereitung_kurz": Genau 4–6 Stichpunkte. Jeder Punkt beschreibt EINE konkrete Kochhandlung
   mit Zeitangabe oder Mengenangabe. NICHT: "Servieren." – SONDERN: "Auf Tellern anrichten und mit
   frischen Kräutern garnieren." Kein "Schritt 1".

7. "zubereitung_ausfuehrlich": MUSS ein JSON-Array aus Strings sein – KEIN Objekt, KEINE Keys.
   Die Reihenfolge entspricht EXAKT den Punkten aus "zubereitung_kurz".
   Jeder String ist ein zusammenhängender Absatz in ausformulierten, vollständigen Sätzen.
   KEIN Aufzählungsstil, KEINE Stichpunkte, KEINE Imperative wie "Zwiebeln schneiden." –
   SONDERN ausformuliert: "Die Zwiebeln werden geschält und in feine Würfel geschnitten."
   Jeder Absatz erklärt den Schritt ausführlich mit Temperatur, Zeit, Konsistenz und Technik.
   Mindestens 3 vollständige Sätze pro Absatz.
   Beispiel-Struktur: ["Absatz zu Schritt 1...", "Absatz zu Schritt 2...", ...]

Quelle: {source_url}

Text:
{text}"""


def extract_recipe(content: dict, source_url: str) -> dict:
    text = content.get("text", "")[:MAX_INPUT_CHARS]
    prompt = USER_PROMPT_TEMPLATE.format(
        valid_tags=json.dumps(VALID_TAGS, ensure_ascii=False),
        source_url=source_url,
        text=text,
    )

    response = _call_ollama(prompt)
    print(f"[DEBUG] Ollama raw response ({len(response)} Zeichen):")
    print(response[:500] or "(LEER)")
    recipe = _parse_recipe_json(response)
    print(f"[DEBUG] JSON parsed: {'OK' if recipe else 'FEHLER'}")

    if recipe is None:
        retry_prompt = prompt + "\n\nWICHTIG: Antworte jetzt wirklich NUR mit dem JSON-Objekt:"
        response = _call_ollama(retry_prompt)
        print(f"[DEBUG] Retry Ollama response: {response[:300] or '(LEER)'}")
        recipe = _parse_recipe_json(response)

    if recipe is None:
        recipe = {}

    recipe = _normalize_recipe(recipe, source_url)
    recipe["ernaehrung"] = _verify_diet(recipe)
    return recipe


def _verify_diet(recipe: dict) -> str:
    """Cross-check diet classification against actual ingredients."""
    ingredients_text = " ".join(recipe.get("zutaten", [])).lower()
    if not ingredients_text:
        return recipe.get("ernaehrung", "Fleisch")

    for kw in _MEAT_FISH_KW:
        if kw in ingredients_text:
            return "Fleisch"

    for kw in _DAIRY_EGG_KW:
        if kw in ingredients_text:
            return "vegetarisch"

    return "Vegan"


def _call_ollama(user_prompt: str) -> str:
    ollama_host = os.getenv("OLLAMA_HOST", OLLAMA_HOST_DEFAULT)
    ollama_model = os.getenv("OLLAMA_MODEL", OLLAMA_MODEL_DEFAULT)
    payload = {
        "model": ollama_model,
        "stream": False,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
    }
    try:
        r = requests.post(
            f"{ollama_host}/api/chat",
            json=payload,
            timeout=300,
        )
        r.raise_for_status()
        data = r.json()
        return data.get("message", {}).get("content", "")
    except requests.exceptions.ConnectionError:
        raise RuntimeError(
            f"Ollama ist nicht erreichbar ({ollama_host}). "
            "Stelle sicher, dass Ollama läuft: ollama serve"
        ) from None
    except requests.exceptions.Timeout:
        raise RuntimeError(
            f"Ollama-Modell '{ollama_model}' hat nach 5 Minuten nicht geantwortet. "
            "Das Modell läuft möglicherweise noch an – kurz warten und nochmal versuchen."
        ) from None
    except Exception as e:
        raise RuntimeError(f"Ollama-Fehler: {e}") from e


def _parse_recipe_json(response: str) -> dict | None:
    # Strip markdown code fences
    cleaned = re.sub(r"```(?:json)?\s*", "", response).strip()
    cleaned = cleaned.rstrip("`").strip()

    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass

    # Extract outermost {...} block
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            return json.loads(cleaned[start:end + 1])
        except json.JSONDecodeError:
            pass

    return None


def _normalize_recipe(recipe: dict, source_url: str) -> dict:
    valid_ernaehrung = {"Fleisch", "vegetarisch", "Vegan"}
    valid_schwierigkeit = {"Easy", "Mittel", "Fuck"}

    ernaehrung = recipe.get("ernaehrung", "Fleisch")
    if ernaehrung not in valid_ernaehrung:
        ernaehrung = "Fleisch"

    schwierigkeit = recipe.get("schwierigkeit", "Mittel")
    if schwierigkeit not in valid_schwierigkeit:
        schwierigkeit = "Mittel"

    tags = [t for t in recipe.get("tags", []) if t in VALID_TAGS]

    try:
        dauer = int(recipe.get("dauer", 30))
    except (ValueError, TypeError):
        dauer = 30

    ausfuehrlich = recipe.get("zubereitung_ausfuehrlich", [])
    if isinstance(ausfuehrlich, dict):
        ausfuehrlich = list(ausfuehrlich.values())

    return {
        "titel": recipe.get("titel", "Unbekanntes Rezept"),
        "ernaehrung": ernaehrung,
        "tags": tags,
        "dauer": dauer,
        "schwierigkeit": schwierigkeit,
        "zutaten": recipe.get("zutaten", []),
        "zubereitung_kurz": recipe.get("zubereitung_kurz", []),
        "zubereitung_ausfuehrlich": ausfuehrlich,
    }
