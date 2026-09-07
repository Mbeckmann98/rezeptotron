"""Find out whether a recipe is already in the database before importing it.

The import produced 25 duplicates in three shapes:
  * the same reel imported twice          -> identical source URL
  * the same dish from two sources        -> identical name
  * the same dish under two names         -> "Körnerbrötchen" / "Körner Quark Ecken"

An identical source URL blocks the import outright. A merely similar name is
not reliable enough for that, so the recipe is created and flagged with
Bereinigung = "Merge nötig" for the "Bereinigung" view.
"""

import difflib
import os
import re
import time
import unicodedata
from urllib.parse import parse_qsl, urlparse, urlunparse

# How similar two names have to be to count as the same dish.
#
# 0.72 keeps "Körnerbrötchen"/"Körner Quark Ecken" (0.73) and drops
# "Kartoffelsalat"/"Kartoffelsuppe" (0.71). Measured against the 221 cleaned
# entries this flags roughly one in seven imports, and a good part of those are
# near misses like "Kürbis Reis"/"Kürbis Rösti" (0.83) - by name alone they
# cannot be told apart from the real pair above. The flag only puts a recipe
# into the "Bereinigung" view, so a false one is cheap and a missed duplicate
# is not. DUPLICATE_TITLE_RATIO in notDB.env tightens it: 0.80 keeps the
# obvious duplicates and stays quiet on the rest.
TITLE_RATIO_DEFAULT = 0.72

# The existing entries change rarely; re-reading them per item of a bulk run
# would cost a Notion query each time.
CACHE_TTL_SECONDS = 600

_cache: dict[str, object] = {"ts": 0.0, "entries": []}


class DuplicateRecipeError(Exception):
    """The source link is already in the database, so nothing was imported."""

    def __init__(self, message: str, existing: dict | None = None):
        super().__init__(message)
        self.existing = existing or {}

    @property
    def page_url(self) -> str:
        return self.existing.get("page_url", "")


# -- URL normalization -------------------------------------------------------

# Campaign and session junk that makes the same reel look like two links
_TRACKING_PREFIXES = ("utm_", "mc_", "pk_")
_TRACKING_PARAMS = {
    "igshid", "igsh", "fbclid", "gclid", "si", "feature", "app", "is_from_webapp",
    "sender_device", "sender_web_id", "web_id", "share_app_id", "ref", "refsrc",
    "source", "spm", "_r", "_t", "img_index", "story_media_id",
}

_INSTAGRAM_RE = re.compile(r"/(reel|reels|p|tv)/([A-Za-z0-9_-]+)")
_TIKTOK_VIDEO_RE = re.compile(r"/video/(\d+)")
_YOUTUBE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def normalize_url(url: str) -> str:
    """Reduce a link to the identity of the content behind it.

    Two links to the same reel differ in tracking parameters, in "www.", in a
    trailing slash and in the account path in front of the reel id.
    """
    raw = (url or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw

    try:
        parts = urlparse(raw)
    except ValueError:
        return raw.lower()

    host = (parts.netloc or "").lower().split("@")[-1]
    host = re.sub(r"^(?:www|m|mobile|de|en)\.", "", host)
    path = (parts.path or "").rstrip("/")

    # Platform-specific identity: everything else in the link is decoration
    if "instagram.com" in host:
        # The shortcode is unique on its own; Instagram serves the same post
        # under /p/, /reel/ and /reels/, so the path type carries no identity.
        match = _INSTAGRAM_RE.search(path)
        if match:
            return f"instagram.com/{match.group(2)}"
    if "tiktok.com" in host:
        match = _TIKTOK_VIDEO_RE.search(path)
        if match:
            return f"tiktok.com/video/{match.group(1)}"
    if "youtu.be" in host:
        video_id = path.lstrip("/").split("/")[0]
        if _YOUTUBE_ID_RE.match(video_id):
            return f"youtube.com/watch/{video_id}"
    if "youtube.com" in host:
        video_id = dict(parse_qsl(parts.query)).get("v", "")
        if _YOUTUBE_ID_RE.match(video_id):
            return f"youtube.com/watch/{video_id}"
        match = re.search(r"/(?:shorts|embed|v)/([A-Za-z0-9_-]{11})", path)
        if match:
            return f"youtube.com/watch/{match.group(1)}"

    query = [
        (key, value) for key, value in parse_qsl(parts.query)
        if key.lower() not in _TRACKING_PARAMS
        and not key.lower().startswith(_TRACKING_PREFIXES)
    ]
    query.sort()
    cleaned = urlunparse(("", "", path, "", "&".join(f"{k}={v}" for k, v in query), ""))
    return f"{host}{cleaned}".lower()


# -- Title normalization -----------------------------------------------------

_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})

# Words that carry no identity of their own
_FILLER = {
    "mit", "und", "oder", "aus", "dem", "der", "die", "das", "den", "ein", "eine",
    "einer", "im", "in", "auf", "zum", "zur", "von", "fuer", "ohne", "als", "the",
    "rezept", "rezepte", "einfach", "einfache", "einfaches", "schnell", "schnelle",
    "schnelles", "beste", "bester", "bestes", "selbstgemacht", "selbstgemachte",
    "original", "omas", "super", "lecker", "leckere", "leckeres",
}


def _normalize_title(title: str) -> str:
    text = (title or "").lower().translate(_UMLAUTS)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(char for char in text if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9 ]+", " ", text)


def _title_tokens(title: str) -> set[str]:
    return {
        word for word in _normalize_title(title).split()
        if len(word) > 2 and word not in _FILLER
    }


def _compact_title(title: str) -> str:
    return "".join(
        word for word in _normalize_title(title).split() if word not in _FILLER
    )


def title_similarity(a: str, b: str) -> float:
    """0.0 - 1.0. Combines a character ratio with a word-overlap ratio.

    Neither alone is enough: the character ratio misses "Vegane Bolognese" vs
    "Vegane Bolognese mit Linsen" being the same dish, and the word overlap
    misses "Körnerbrötchen" vs "Körner Quark Ecken", which shares no full word.
    """
    left, right = _compact_title(a), _compact_title(b)
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0

    ratio = difflib.SequenceMatcher(None, left, right).ratio()

    tokens_a, tokens_b = _title_tokens(a), _title_tokens(b)
    jaccard = 0.0
    if tokens_a and tokens_b:
        jaccard = len(tokens_a & tokens_b) / len(tokens_a | tokens_b)

    # One name contained in the other: "Vegane Bolognese" in "Vegane Bolognese
    # mit Linsen". Compared word by word, because on the compacted strings
    # "Frikadellen" also sits inside "Hirsefrikadellen". The shorter name has
    # to carry at least half the words of the longer one, otherwise a "Basilikum
    # Pesto" matches every dish that happens to use some pesto.
    containment = 0.0
    if tokens_a and tokens_b:
        smaller, bigger = sorted((tokens_a, tokens_b), key=len)
        if (
            len(min(left, right, key=len)) >= 8
            and smaller <= bigger
            and len(smaller) >= len(bigger) / 2
        ):
            containment = 1.0

    return max(ratio, jaccard, containment)


def _ratio_threshold() -> float:
    try:
        return float(os.getenv("DUPLICATE_TITLE_RATIO", "").strip() or TITLE_RATIO_DEFAULT)
    except ValueError:
        return TITLE_RATIO_DEFAULT


# -- Reading the existing entries --------------------------------------------

def _load_entries(force: bool = False) -> list[dict]:
    """All recipes already in the database as {titel, url, page_url}."""
    now = time.time()
    if not force and _cache["entries"] and now - float(_cache["ts"]) < CACHE_TTL_SECONDS:
        return _cache["entries"]  # type: ignore[return-value]

    from modules.notion_writer import iter_existing_recipes

    entries = list(iter_existing_recipes())
    _cache["entries"] = entries
    _cache["ts"] = now
    return entries


def invalidate_cache() -> None:
    """Call after creating a page so the next check sees it."""
    _cache["entries"] = []
    _cache["ts"] = 0.0


def remember(titel: str, source_url: str, page_url: str = "") -> None:
    """Add a freshly created page to the cache.

    Without this a bulk run would happily import the same reel twice, because
    the second check still reads the list from before the first import.
    """
    if not _cache["entries"]:
        return
    _cache["entries"].append({  # type: ignore[union-attr]
        "titel": titel or "",
        "url": source_url or "",
        "page_url": page_url or "",
    })


# -- The checks --------------------------------------------------------------

def find_by_url(source_url: str, entries: list[dict] | None = None) -> dict | None:
    """An entry with the same source link, or None."""
    key = normalize_url(source_url)
    if not key:
        return None
    for entry in entries if entries is not None else _load_entries():
        if entry.get("url") and normalize_url(entry["url"]) == key:
            return entry
    return None


def find_by_title(titel: str, entries: list[dict] | None = None) -> tuple[dict, float] | None:
    """The most similar existing entry above the threshold, or None."""
    if not (titel or "").strip():
        return None
    threshold = _ratio_threshold()
    best: tuple[dict, float] | None = None
    for entry in entries if entries is not None else _load_entries():
        score = title_similarity(titel, entry.get("titel", ""))
        if score >= threshold and (best is None or score > best[1]):
            best = (entry, score)
    return best


def enabled() -> bool:
    """DUPLICATE_CHECK=0 in notDB.env turns the Notion lookup off."""
    return os.getenv("DUPLICATE_CHECK", "1").strip().lower() not in ("0", "false", "nein")


def check(source_url: str, titel: str = "") -> dict:
    """Duplicate verdict for one recipe.

    Returns {"status": "neu"|"doppelt"|"aehnlich", "treffer": entry|None,
             "score": float, "hinweis": str}. A failing Notion query degrades
    to "neu" - a missing duplicate check must not block the import.
    """
    if not enabled():
        return {"status": "neu", "treffer": None, "score": 0.0, "hinweis": ""}

    try:
        entries = _load_entries()
    except Exception as e:
        print(f"[WARN] Dublettenpruefung nicht moeglich ({e}) - Import laeuft ungeprueft.")
        return {"status": "neu", "treffer": None, "score": 0.0, "hinweis": ""}

    same_url = find_by_url(source_url, entries)
    if same_url:
        return {
            "status": "doppelt",
            "treffer": same_url,
            "score": 1.0,
            "hinweis": f"Diese Quelle ist bereits importiert: {same_url.get('titel') or 'ohne Titel'}",
        }

    similar = find_by_title(titel, entries)
    if similar:
        entry, score = similar
        return {
            "status": "aehnlich",
            "treffer": entry,
            "score": score,
            "hinweis": f"Sehr aehnlicher Eintrag vorhanden: {entry.get('titel', '')}",
        }

    return {"status": "neu", "treffer": None, "score": 0.0, "hinweis": ""}
