"""Cover image resolution: verify, fetch and rank candidate images.

Notion hot-links `external` covers instead of re-hosting them. Instagram and
TikTok thumbnails are signed CDN URLs that expire after hours or days, which is
why covers set from those sources silently turn blank later. Everything here
exists to hand the Notion writer real image bytes it can upload permanently.
"""

import os
import re
import urllib.parse

import requests

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0 Safari/537.36"
)

MAX_IMAGE_BYTES = 18 * 1024 * 1024  # Notion single-part upload limit is 20 MB
MIN_IMAGE_BYTES = 2 * 1024          # below this it is a spacer or a broken file

# Hosts whose URLs carry an expiry signature and go dead after a short while
_EPHEMERAL_HOST_HINTS = (
    "cdninstagram.com", "fbcdn.net", "tiktokcdn.com", "tiktokcdn-us.com",
    "muscdn.com", "ttwstatic.com", "byteoversea.com",
)
_EPHEMERAL_PARAM_HINTS = (
    "_nc_ohc", "oe=", "expires=", "x-amz-expires", "x-expires", "signature=",
)

_EXT_BY_TYPE = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/avif": ".avif",
}


def is_ephemeral(url: str) -> bool:
    """True if the URL looks like a signed CDN link that will expire."""
    lowered = url.lower()
    if any(host in lowered for host in _EPHEMERAL_HOST_HINTS):
        return True
    return any(hint in lowered for hint in _EPHEMERAL_PARAM_HINTS)


def fetch_image(url: str, timeout: int = 20) -> dict | None:
    """Download an image and return {data, content_type, filename}, or None.

    Streams the body so an oversized or non-image response is dropped early.
    """
    if not url or not url.lower().startswith(("http://", "https://")):
        return None

    try:
        with requests.get(
            url,
            headers={"User-Agent": USER_AGENT, "Accept": "image/*,*/*"},
            timeout=timeout,
            stream=True,
        ) as response:
            if response.status_code != 200:
                return None

            content_type = (response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if not content_type.startswith("image/"):
                return None

            chunks = []
            size = 0
            for chunk in response.iter_content(64 * 1024):
                size += len(chunk)
                if size > MAX_IMAGE_BYTES:
                    return None
                chunks.append(chunk)
    except requests.RequestException:
        return None

    data = b"".join(chunks)
    if len(data) < MIN_IMAGE_BYTES or not looks_like_image(data):
        return None

    return {
        "data": data,
        "content_type": content_type,
        "filename": _filename_for(url, content_type),
    }


def looks_like_image(data: bytes) -> bool:
    """Check magic bytes so an HTML error page served as image/* is rejected."""
    return (
        data.startswith(b"\xff\xd8\xff")                      # JPEG
        or data.startswith(b"\x89PNG\r\n\x1a\n")              # PNG
        or data.startswith(b"GIF8")                           # GIF
        or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")    # WebP
        or data[4:12] in (b"ftypavif", b"ftypavis")           # AVIF
    )


def _filename_for(url: str, content_type: str) -> str:
    path = urllib.parse.urlparse(url).path
    base = os.path.basename(path) or "cover"
    base = re.sub(r"[^A-Za-z0-9._-]", "_", base)[:60] or "cover"
    ext = _EXT_BY_TYPE.get(content_type, ".jpg")
    if not base.lower().endswith(ext):
        base = os.path.splitext(base)[0] + ext
    return base


def youtube_thumbnail_candidates(video_id: str) -> list[str]:
    """Thumbnail URLs from best to worst.

    `maxresdefault.jpg` does not exist for every video, which is why the old
    hard-coded URL produced broken covers.
    """
    if not video_id:
        return []
    base = f"https://img.youtube.com/vi/{video_id}"
    return [
        f"{base}/maxresdefault.jpg",
        f"{base}/sddefault.jpg",
        f"{base}/hqdefault.jpg",
    ]


def first_usable_image(candidates) -> dict | None:
    """Fetch the first candidate URL that yields real image bytes."""
    for image in iter_usable_images(candidates, limit=1):
        return image
    return None


def iter_usable_images(candidates, limit: int = 4, max_attempts: int = 10):
    """Yield up to `limit` candidates that actually return image bytes."""
    seen = set()
    attempts = 0
    found = 0
    for url in candidates or []:
        if not url or url in seen:
            continue
        seen.add(url)
        attempts += 1
        if attempts > max_attempts:
            return
        image = fetch_image(url)
        if image:
            image["source_url"] = url
            found += 1
            yield image
            if found >= limit:
                return


def usable_image_urls(candidates, limit: int = 4, max_attempts: int = 10) -> list[str]:
    """The subset of candidate URLs that really resolve to an image."""
    return [img["source_url"] for img in iter_usable_images(candidates, limit, max_attempts)]


# -- Fallback image search ---------------------------------------------------

def search_food_image(query: str) -> list[str]:
    """Return candidate photo URLs for a dish name, best guess first.

    Openverse and Wikimedia are documented APIs that need no key. DuckDuckGo's
    undocumented image endpoint is kept only as a last resort - it has been
    returning non-JSON for a while, which the old code swallowed silently.
    """
    query = (query or "").strip()
    if not query:
        return []

    keywords = _keywords_of(query)
    urls: list[str] = []

    for source in (_search_openverse, _search_wikimedia, _search_duckduckgo):
        for attempt in _query_ladder(query, keywords):
            try:
                found = source(attempt)
            except (requests.RequestException, ValueError, KeyError) as e:
                print(f"[WARN] Bildersuche via {source.__name__} fehlgeschlagen: {e}")
                break
            for url in found:
                # A full-text hit is not automatically a picture of the dish -
                # Wikimedia happily returns 19th century newspaper scans.
                if url.startswith("http") and url not in urls and _is_relevant(url, keywords):
                    urls.append(url)
            if len(urls) >= 3:
                break
        if len(urls) >= 3:
            break

    if not urls:
        print(f"[WARN] Keine Bildersuche lieferte passende Treffer fuer {query!r}.")
    return urls


def _query_ladder(query: str, keywords: list[str]) -> list[str]:
    """Progressively simpler search terms.

    Both APIs return nothing for long German dish names but plenty for two
    words, and German compounds put the dish type sometimes first
    ("Haselnusskuchen mit Nougatkern") and sometimes last ("Ofen-Feta mit
    Tomaten"), so both ends get a turn.
    """
    ladder = [query]
    if keywords:
        ladder.append(" ".join(keywords))
        if len(keywords) > 2:
            ladder.append(" ".join(keywords[-2:]))
            ladder.append(" ".join(keywords[:2]))
        ladder.extend(sorted(keywords, key=len, reverse=True))

    seen, out = set(), []
    for item in ladder:
        key = item.strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(item.strip())
    return out


_STOPWORDS = {
    "mit", "und", "oder", "der", "die", "das", "den", "dem", "ein", "eine", "einer",
    "im", "in", "auf", "aus", "von", "vom", "zum", "zur", "fuer", "für", "ohne",
    "rezept", "rezepte", "einfach", "einfache", "schnell", "schnelle", "beste",
    "the", "and", "with", "for",
}


def _keywords_of(query: str) -> list[str]:
    """Significant words of a dish name, used for querying and for relevance.

    Splits on non-letters the Unicode way - an explicit German umlaut class
    would cut "Béchamel" into "B" and "chamel".
    """
    words = re.split(r"[\W\d_]+", query, flags=re.UNICODE)
    return [w for w in words if len(w) >= 4 and w.lower() not in _STOPWORDS]


def _is_relevant(url: str, keywords: list[str]) -> bool:
    """Keep a result only if its filename echoes part of the dish name."""
    if not keywords:
        return True
    name = urllib.parse.unquote(url).lower()
    # Photo hosts use opaque filenames; only filter where the name is meaningful
    if not re.search(r"[a-zäöüß]{4,}", name.rsplit("/", 1)[-1]):
        return True
    if any(host in name for host in ("staticflickr.com", "live.staticflickr")):
        return True
    return any(word.lower() in name for word in keywords)


def _search_openverse(query: str) -> list[str]:
    response = requests.get(
        "https://api.openverse.org/v1/images/",
        params={"q": query, "page_size": 8, "license_type": "all"},
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        timeout=15,
    )
    response.raise_for_status()
    return [item.get("url", "") for item in response.json().get("results", [])]


def _search_wikimedia(query: str) -> list[str]:
    response = requests.get(
        "https://commons.wikimedia.org/w/api.php",
        params={
            "action": "query",
            "generator": "search",
            "gsrsearch": query,
            "gsrnamespace": 6,          # File:
            "gsrlimit": 8,
            "prop": "imageinfo",
            "iiprop": "url",
            "iiurlwidth": 1200,
            "format": "json",
        },
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        timeout=15,
    )
    response.raise_for_status()
    pages = (response.json().get("query") or {}).get("pages", {})
    urls = []
    for page in pages.values():
        info = (page.get("imageinfo") or [{}])[0]
        url = info.get("thumburl") or info.get("url") or ""
        if url:
            urls.append(url)
    return urls


def _search_duckduckgo(query: str) -> list[str]:
    session = requests.Session()
    headers = {"User-Agent": USER_AGENT}
    landing = session.get(
        "https://duckduckgo.com/",
        params={"q": f"{query} Rezept", "iax": "images", "ia": "images"},
        headers=headers,
        timeout=15,
    )
    vqd = _extract_vqd(landing.text)
    if not vqd:
        return []

    response = session.get(
        "https://duckduckgo.com/i.js",
        params={
            "l": "de-de", "o": "json", "q": f"{query} Rezept Gericht",
            "vqd": vqd, "f": ",,,,,", "p": "1",
        },
        headers={**headers, "Referer": "https://duckduckgo.com/", "Accept": "application/json"},
        timeout=15,
    )
    return [item.get("image", "") for item in response.json().get("results", [])[:8]]


def _extract_vqd(page: str) -> str:
    for pattern in (r'vqd=["\']([^"\']+)["\']', r'vqd=([0-9-]+)&', r'"vqd":\s*"([^"]+)"'):
        match = re.search(pattern, page)
        if match:
            return match.group(1)
    return ""
