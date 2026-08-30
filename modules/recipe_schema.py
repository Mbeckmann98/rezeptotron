"""Extract schema.org/Recipe data embedded in a web page.

Most recipe sites (Chefkoch, Lecker, Essen & Trinken, AllRecipes, ...) ship the
full recipe as JSON-LD. Reading it directly gives exact ingredients, steps,
title and image without asking a language model to guess.
"""

import html
import json
import re

_DURATION_RE = re.compile(
    r"^P(?:(?P<days>\d+(?:\.\d+)?)D)?"
    r"(?:T(?:(?P<hours>\d+(?:\.\d+)?)H)?"
    r"(?:(?P<minutes>\d+(?:\.\d+)?)M)?"
    r"(?:(?P<seconds>\d+(?:\.\d+)?)S)?)?$",
    re.IGNORECASE,
)

_JSONLD_RE = re.compile(
    r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
    re.DOTALL | re.IGNORECASE,
)

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")

# Ingredient lines shorter than this are almost always artefacts ("", "-", "n.B.")
_MIN_INGREDIENT_LEN = 2


def extract_schema_recipe(html_text: str) -> dict | None:
    """Return a normalized recipe dict from a page's structured data, or None."""
    nodes = list(_iter_jsonld_nodes(html_text))
    # Sites often put the photo in a separate ImageObject node and reference it
    # by @id, so the recipe's "image" is a bare anchor like "...#primaryimage".
    by_id = {node["@id"]: node for node in nodes if isinstance(node.get("@id"), str)}

    for node in nodes:
        if _is_recipe(node):
            recipe = _normalize(node, by_id)
            if recipe:
                return recipe

    return _from_microdata(html_text)


# -- JSON-LD -----------------------------------------------------------------

def _iter_jsonld_nodes(html_text: str):
    """Yield every dict inside every ld+json script tag, graphs unwrapped."""
    for match in _JSONLD_RE.finditer(html_text):
        data = _loads_lenient(match.group(1).strip())
        if data is None:
            continue
        yield from _flatten(data)


def _loads_lenient(raw: str):
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    # Some sites emit raw control characters or HTML-escaped payloads
    cleaned = html.unescape(raw)
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", cleaned)
    cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)  # trailing commas
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        return None


def _flatten(data):
    """Walk lists and @graph containers, yielding plain dicts."""
    if isinstance(data, list):
        for item in data:
            yield from _flatten(item)
    elif isinstance(data, dict):
        graph = data.get("@graph")
        if isinstance(graph, (list, dict)):
            yield from _flatten(graph)
        yield data


def _is_recipe(node: dict) -> bool:
    types = node.get("@type") or node.get("type") or []
    if isinstance(types, str):
        types = [types]
    return any(str(t).lower() == "recipe" for t in types)


# -- Normalization -----------------------------------------------------------

def _normalize(node: dict, by_id: dict | None = None) -> dict | None:
    zutaten = _ingredients(node)
    schritte = _instructions(node)
    if len(zutaten) < 2 or not schritte:
        return None

    return {
        "titel": _clean(_first_str(node.get("name"))),
        "zutaten": zutaten,
        "schritte": schritte,
        "dauer": _total_minutes(node),
        "bild": _image_url(node, by_id or {}),
        "portionen": _clean(_first_str(node.get("recipeYield"))),
        "beschreibung": _clean(_first_str(node.get("description"))),
        "stichworte": _keywords(node),
    }


def _clean(value) -> str:
    if not isinstance(value, str):
        return ""
    text = html.unescape(value)
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)
    return _WS_RE.sub(" ", text).strip()


def _first_str(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        for item in value:
            if isinstance(item, str) and item.strip():
                return item
            if isinstance(item, dict):
                for key in ("name", "text", "@value"):
                    if isinstance(item.get(key), str):
                        return item[key]
    if isinstance(value, dict):
        for key in ("name", "text", "@value"):
            if isinstance(value.get(key), str):
                return value[key]
    if isinstance(value, (int, float)):
        return str(value)
    return ""


def _ingredients(node: dict) -> list[str]:
    raw = node.get("recipeIngredient") or node.get("ingredients") or []
    if isinstance(raw, str):
        raw = raw.splitlines()
    out = []
    for item in raw if isinstance(raw, list) else []:
        text = _clean(item if isinstance(item, str) else _first_str(item))
        if len(text) >= _MIN_INGREDIENT_LEN and text not in out:
            out.append(text)
    return out


def _instructions(node: dict) -> list[str]:
    steps: list[str] = []
    _collect_steps(node.get("recipeInstructions"), steps)
    # A single blob: split it into paragraphs so each step becomes its own block
    if len(steps) == 1 and len(steps[0]) > 400:
        parts = [p.strip() for p in re.split(r"\n+|(?<=\.)\s{2,}", steps[0]) if p.strip()]
        if len(parts) > 1:
            steps = parts
    return [s for s in steps if len(s) > 3]


def _collect_steps(raw, out: list[str]) -> None:
    if isinstance(raw, str):
        for line in re.split(r"\r?\n", raw):
            text = _clean(line)
            if text:
                out.append(text)
    elif isinstance(raw, list):
        for item in raw:
            _collect_steps(item, out)
    elif isinstance(raw, dict):
        types = raw.get("@type") or ""
        if isinstance(types, list):
            types = " ".join(str(t) for t in types)
        if "HowToSection" in str(types):
            _collect_steps(raw.get("itemListElement"), out)
            return
        text = _clean(raw.get("text") or raw.get("name") or "")
        if text:
            out.append(text)
        elif raw.get("itemListElement"):
            _collect_steps(raw["itemListElement"], out)


def _total_minutes(node: dict) -> int:
    total = _iso_minutes(node.get("totalTime"))
    if total:
        return total
    return _iso_minutes(node.get("prepTime")) + _iso_minutes(node.get("cookTime"))


def _iso_minutes(value) -> int:
    text = _first_str(value).strip()
    if not text:
        return 0
    match = _DURATION_RE.match(text)
    if not match:
        digits = re.findall(r"\d+", text)
        return int(digits[0]) if digits else 0
    parts = {k: float(v) if v else 0.0 for k, v in match.groupdict().items()}
    minutes = (
        parts["days"] * 1440
        + parts["hours"] * 60
        + parts["minutes"]
        + parts["seconds"] / 60
    )
    return int(round(minutes))


_IMAGE_EXT_RE = re.compile(r"\.(?:jpe?g|png|webp|gif|avif)(?:$|[?#])", re.IGNORECASE)


def _image_url(node: dict, by_id: dict | None = None) -> str:
    by_id = by_id or {}
    value = node.get("image") or node.get("thumbnailUrl") or ""
    for item in value if isinstance(value, list) else [value]:
        url = _resolve_image_item(item, by_id)
        if url:
            return url
    return ""


def _resolve_image_item(item, by_id: dict, _depth: int = 0) -> str:
    if _depth > 2:
        return ""

    if isinstance(item, str):
        if not item.startswith("http"):
            return ""
        # A bare "#primaryimage" style reference points at another node, not
        # at a file - follow it rather than handing back a page URL.
        if item in by_id:
            return _resolve_image_item(by_id[item], by_id, _depth + 1)
        return item.strip() if _looks_like_image_url(item) else ""

    if isinstance(item, dict):
        for key in ("url", "contentUrl"):
            url = item.get(key)
            if isinstance(url, str) and url.startswith("http"):
                return url.strip()
        ref = item.get("@id")
        if isinstance(ref, str) and ref in by_id and by_id[ref] is not item:
            return _resolve_image_item(by_id[ref], by_id, _depth + 1)
    return ""


def _looks_like_image_url(url: str) -> bool:
    """Page URLs with an anchor are references, not photos."""
    if "#" in url and not _IMAGE_EXT_RE.search(url):
        return False
    return True


def _keywords(node: dict) -> list[str]:
    words: list[str] = []
    seen: set[str] = set()
    for key in ("keywords", "recipeCuisine", "recipeCategory"):
        value = node.get(key)
        for item in value if isinstance(value, list) else [value]:
            text = _clean(item if isinstance(item, str) else _first_str(item))
            for part in text.split(","):
                part = part.strip()
                if part and part.lower() not in seen:
                    seen.add(part.lower())
                    words.append(part)
    return words[:20]


# -- Microdata fallback ------------------------------------------------------

def _from_microdata(html_text: str) -> dict | None:
    """Light itemprop fallback for pages that ship microdata instead of JSON-LD."""
    if "recipeIngredient" not in html_text and "recipeInstructions" not in html_text:
        return None
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        return None

    soup = BeautifulSoup(html_text, "lxml")

    zutaten = [
        _clean(el.get("content") or el.get_text())
        for el in soup.find_all(attrs={"itemprop": ["recipeIngredient", "ingredients"]})
    ]
    zutaten = [z for z in zutaten if len(z) >= _MIN_INGREDIENT_LEN]

    schritte = [
        _clean(el.get("content") or el.get_text())
        for el in soup.find_all(attrs={"itemprop": "recipeInstructions"})
    ]
    schritte = [s for s in schritte if len(s) > 3]
    if len(schritte) == 1:
        split = [p.strip() for p in re.split(r"\n+", schritte[0]) if len(p.strip()) > 3]
        schritte = split or schritte

    if len(zutaten) < 2 or not schritte:
        return None

    name_el = soup.find(attrs={"itemprop": "name"})
    time_el = soup.find(attrs={"itemprop": "totalTime"})
    img_el = soup.find(attrs={"itemprop": ["image", "photo"]})

    image = ""
    if img_el:
        image = img_el.get("content") or img_el.get("src") or img_el.get("href") or ""

    dauer = 0
    if time_el:
        dauer = _iso_minutes(time_el.get("datetime") or time_el.get("content") or "")

    return {
        "titel": _clean(name_el.get_text()) if name_el else "",
        "zutaten": zutaten,
        "schritte": schritte,
        "dauer": dauer,
        "bild": image if isinstance(image, str) and image.startswith("http") else "",
        "portionen": "",
        "beschreibung": "",
        "stichworte": [],
    }
