import os

from notion_client import Client

from modules import taxonomy
from modules.images import fetch_image, is_ephemeral

MAX_BLOCK_TEXT = 1900
MAX_BLOCKS_PER_CALL = 100
MAX_TEXT_PROPERTY = 1800
PAGE_SIZE = 100

# Must match the select options of the Notion database exactly
DIET_OPTIONS = {
    "fleisch": "Fleisch",
    "fisch": "Fisch",
    "vegetarisch": "Vegetarisch",
    "vegan": "Vegan",
}
DIFFICULTY_OPTIONS = {"easy": "Easy", "mittel": "Mittel", "fuck": "Fuck"}

# Property names as they exist in the database. "Tags" is deliberately absent:
# it was the sammelbecken that Küche, Gerichtstyp, Ernährungsziel, Hauptzutat
# and Zubereitungsart replaced, and it is no longer written.
PROP_TITLE = "Rezept"
PROP_DIET = "Ernährung"
PROP_KUECHE = "Küche"
PROP_GERICHTSTYP = "Gerichtstyp"
PROP_ZIEL = "Ernährungsziel"
PROP_HAUPTZUTAT = "Hauptzutat"
PROP_ZUBEREITUNGSART = "Zubereitungsart"
PROP_DURATION = "Dauer gesamt (min)"
PROP_DIFFICULTY = "Schwierigkeit"
PROP_SOURCE = "Quellen"
PROP_SOURCE_NOTE = "Quellenhinweis"
PROP_TESTED = "Schon mal getestet?"
PROP_CLEANUP = "Bereinigung"

# A freshly imported recipe has not been cooked yet, so it cannot carry a
# rating. "Bewertung" is never written by the import.
TESTED_DEFAULT = "Nicht probiert"
CLEANUP_MERGE = "Merge nötig"

_parent_cache: dict[str, dict] = {}


def _client() -> Client:
    api_key = os.getenv("NOTION_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("NOTION_API_KEY fehlt in notDB.env.")
    return Client(auth=api_key)


def _database_id() -> str:
    database_id = os.getenv("NOTION_DATABASE_ID", "").strip()
    if not database_id:
        raise RuntimeError("NOTION_DATABASE_ID fehlt in notDB.env.")
    return database_id


# -- Parent resolution -------------------------------------------------------

def _page_parent(client: Client, database_id: str) -> dict:
    """Return the parent object for pages.create().

    Notion API version 2025-09-03 addresses rows through a data source. A
    database with exactly one data source still accepts `database_id`, but
    naming the data source is the supported path.
    """
    if database_id in _parent_cache:
        return _parent_cache[database_id]

    parent = {"database_id": database_id}
    try:
        database = client.databases.retrieve(database_id=database_id)
        sources = database.get("data_sources") or []
        if len(sources) == 1 and sources[0].get("id"):
            parent = {"type": "data_source_id", "data_source_id": sources[0]["id"]}
    except Exception as e:
        print(f"[WARN] Datenquelle nicht ermittelbar, nutze database_id: {e}")

    _parent_cache[database_id] = parent
    return parent


def _data_source_id(client: Client, database_id: str) -> str:
    parent = _page_parent(client, database_id)
    return parent.get("data_source_id", "")


# -- Reading what is already there -------------------------------------------

def _plain_text(rich) -> str:
    if not isinstance(rich, list):
        return ""
    return "".join(part.get("plain_text", "") for part in rich).strip()


def iter_existing_recipes():
    """Yield {titel, url, page_url} for every recipe already in the database.

    Used by the duplicate check, so it only reads the two properties that
    identify a recipe.
    """
    client = _client()
    database_id = _database_id()
    source_id = _data_source_id(client, database_id)
    if not source_id:
        raise RuntimeError("Datenquelle der Datenbank nicht ermittelbar.")

    cursor = None
    while True:
        payload = {"data_source_id": source_id, "page_size": PAGE_SIZE}
        if cursor:
            payload["start_cursor"] = cursor
        response = client.data_sources.query(**payload)

        for page in response.get("results", []):
            properties = page.get("properties", {})
            yield {
                "titel": _plain_text(properties.get(PROP_TITLE, {}).get("title")),
                "url": (properties.get(PROP_SOURCE, {}) or {}).get("url") or "",
                "page_url": page.get("url", ""),
            }

        if not response.get("has_more"):
            return
        cursor = response.get("next_cursor")
        if not cursor:
            return


# -- Properties --------------------------------------------------------------

def _select(value: str, options: dict[str, str], default: str) -> dict:
    """Map a value onto an existing select option, case-insensitively.

    Sending "vegetarisch" when the database option is "Vegetarisch" creates a
    duplicate option instead of using the existing one.
    """
    return {"name": options.get(str(value).strip().lower(), default)}


def _multi(names: list[str]) -> dict:
    return {"multi_select": [{"name": name} for name in names if name]}


def _rich_text(text: str) -> dict:
    text = (text or "").strip()
    if not text:
        return {"rich_text": []}
    return {"rich_text": [{"type": "text", "text": {"content": text[:MAX_TEXT_PROPERTY]}}]}


def _is_url(value: str) -> bool:
    """Only real links belong in the URL property.

    Free text like "Bild im Anhang" or "Eigene Idee" used to land here and
    turned the column into a mix of links and notes.
    """
    return str(value or "").strip().lower().startswith(("http://", "https://"))


def split_source(source: str) -> tuple[str, str]:
    """Return (url, hinweis) - free text never goes into the URL property."""
    text = (source or "").strip()
    if not text:
        return "", ""
    if _is_url(text):
        return text, ""
    return "", text


def _build_properties(recipe: dict, source_url: str) -> dict:
    url, hinweis_from_source = split_source(source_url)
    hinweis = " ".join(
        part for part in (hinweis_from_source, (recipe.get("quellenhinweis") or "").strip())
        if part
    ).strip()

    properties: dict = {
        PROP_TITLE: {
            "title": [{"text": {"content": (recipe.get("titel") or "Unbenanntes Rezept")[:200]}}]
        },
        PROP_SOURCE: {"url": url or None},
        PROP_SOURCE_NOTE: _rich_text(hinweis),
        PROP_DURATION: {"number": recipe.get("dauer") or None},
        PROP_DIFFICULTY: {
            "select": _select(recipe.get("schwierigkeit", ""), DIFFICULTY_OPTIONS, "Mittel")
        },
        # An import has never been cooked, so it starts out untested and
        # without a rating - a rating without "Probiert" is a contradiction.
        PROP_TESTED: {"status": {"name": TESTED_DEFAULT}},
        PROP_ZIEL: _multi(taxonomy.clean_ziele(recipe.get("ernaehrungsziel"))),
        PROP_HAUPTZUTAT: _multi(taxonomy.clean_hauptzutaten(recipe.get("hauptzutat"))),
        PROP_ZUBEREITUNGSART: _multi(taxonomy.clean_zubereitungsarten(recipe.get("zubereitungsart"))),
    }

    # An unclear diet stays empty rather than being guessed - that guess was
    # the most frequent error of the old import.
    diet = str(recipe.get("ernaehrung") or "").strip()
    if diet:
        properties[PROP_DIET] = {"select": _select(diet, DIET_OPTIONS, "Fleisch")}

    kueche = taxonomy.canonical_kueche(recipe.get("kueche"))
    if kueche:
        properties[PROP_KUECHE] = {"select": {"name": kueche}}

    gerichtstyp = taxonomy.canonical_gerichtstyp(recipe.get("gerichtstyp"))
    if gerichtstyp:
        properties[PROP_GERICHTSTYP] = {"select": {"name": gerichtstyp}}

    cleanup = (recipe.get("bereinigung") or "").strip()
    if cleanup:
        properties[PROP_CLEANUP] = {"select": {"name": cleanup}}

    return properties


# -- Blocks ------------------------------------------------------------------

def _paragraph_block(text: str) -> dict:
    return {
        "object": "block",
        "type": "paragraph",
        "paragraph": {
            "rich_text": [{"type": "text", "text": {"content": text[:MAX_BLOCK_TEXT]}}],
            "color": "yellow_background",
        },
    }


def _bullet_block(text: str) -> dict:
    return {
        "object": "block",
        "type": "bulleted_list_item",
        "bulleted_list_item": {
            "rich_text": [{"type": "text", "text": {"content": text[:MAX_BLOCK_TEXT]}}],
            "color": "yellow_background",
        },
    }


def _toggle_heading1_block(title: str) -> dict:
    return {
        "object": "block",
        "type": "heading_1",
        "heading_1": {
            "rich_text": [{"type": "text", "text": {"content": title}}],
            "is_toggleable": True,
        },
    }


def _embed_block(url: str) -> dict:
    return {"object": "block", "type": "embed", "embed": {"url": url}}


def _chunk_text(text: str, max_len: int = MAX_BLOCK_TEXT) -> list[str]:
    return [text[i:i + max_len] for i in range(0, len(text), max_len)] if text else [""]


def _build_top_level_blocks(source_url: str) -> list[dict]:
    """Top-level blocks for pages.create() - no nested children."""
    blocks = [
        _toggle_heading1_block("Zutaten"),
        _toggle_heading1_block("Zubereitung (kurz)"),
        _toggle_heading1_block("Zubereitung (ausführlich)"),
    ]
    if _is_url(source_url):
        blocks.append(_embed_block(source_url))
    return blocks


def _build_section_children(recipe: dict) -> tuple[list, list, list]:
    """Returns (zutaten_blocks, kurz_blocks, ausfuehrlich_blocks)."""
    zutaten = [_bullet_block(z) for z in recipe.get("zutaten", []) if z.strip()]
    kurz = [_bullet_block(s) for s in recipe.get("zubereitung_kurz", []) if s.strip()]
    ausfuehrlich = [
        _paragraph_block(chunk)
        for p in recipe.get("zubereitung_ausfuehrlich", [])
        for chunk in _chunk_text(p)
        if chunk.strip()
    ]
    return zutaten, kurz, ausfuehrlich


# -- Cover -------------------------------------------------------------------

def _upload_cover(client: Client, image: dict) -> str | None:
    """Upload image bytes to Notion and return the file_upload id."""
    try:
        upload = client.file_uploads.create(
            filename=image["filename"],
            content_type=image["content_type"],
        )
        client.file_uploads.send(
            file_upload_id=upload["id"],
            file=(image["filename"], image["data"], image["content_type"]),
        )
        return upload["id"]
    except Exception as e:
        print(f"[WARN] Notion-Upload des Covers fehlgeschlagen: {e}")
        return None


def set_cover(client: Client, page_id: str, cover) -> str:
    """Attach a cover image to a page. Returns a short status for the caller.

    `cover` is either a URL to fetch or already-loaded image bytes as
    {data, content_type, filename} - the latter for covers the user uploaded
    in the preview.

    Notion hot-links `external` covers rather than re-hosting them, so signed
    CDN URLs from Instagram and TikTok go blank once they expire. Uploading the
    bytes makes the cover permanent.
    """
    if not cover:
        return "kein Bild"

    if isinstance(cover, dict):
        upload_id = _upload_cover(client, cover)
        if not upload_id:
            return "Upload fehlgeschlagen"
        try:
            client.pages.update(
                page_id=page_id,
                cover={"type": "file_upload", "file_upload": {"id": upload_id}},
            )
            return "hochgeladen"
        except Exception as e:
            print(f"[WARN] Cover konnte nicht gesetzt werden: {e}")
            return "fehlgeschlagen"

    thumbnail_url = str(cover)
    image = fetch_image(thumbnail_url)
    if image is None:
        print(f"[WARN] Bild nicht ladbar oder kein echtes Bild: {thumbnail_url[:120]}")
        return "Bild nicht ladbar"

    upload_id = _upload_cover(client, image)
    if upload_id:
        try:
            client.pages.update(
                page_id=page_id,
                cover={"type": "file_upload", "file_upload": {"id": upload_id}},
            )
            return "hochgeladen"
        except Exception as e:
            print(f"[WARN] Cover konnte nicht gesetzt werden: {e}")

    # Fall back to hot-linking, which is better than no cover at all
    try:
        client.pages.update(
            page_id=page_id,
            cover={"type": "external", "external": {"url": thumbnail_url}},
        )
        if is_ephemeral(thumbnail_url):
            print("[WARN] Cover als externer Link gesetzt, die URL laeuft aber ab "
                  "(Instagram/TikTok-CDN) und wird spaeter leer.")
            return "extern verlinkt (laeuft ab)"
        return "extern verlinkt"
    except Exception as e:
        print(f"[WARN] Auch der externe Cover-Link schlug fehl: {e}")
        return "fehlgeschlagen"


# -- Page creation -----------------------------------------------------------

def create_recipe_page(recipe: dict, cover, source_url: str, skip_duplicate_check: bool = False) -> str:
    """Create one recipe page. `cover` is a URL or loaded image bytes.

    Raises DuplicateRecipeError when the source link is already in the
    database. A merely similar name does not block the import; the page is
    created with Bereinigung = "Merge nötig" instead.
    """
    from modules import duplicates

    database_id = _database_id()
    recipe = dict(recipe)

    if not skip_duplicate_check:
        verdict = duplicates.check(source_url, recipe.get("titel", ""))
        if verdict["status"] == "doppelt":
            raise duplicates.DuplicateRecipeError(
                verdict["hinweis"], existing=verdict["treffer"]
            )
        if verdict["status"] == "aehnlich" and not recipe.get("bereinigung"):
            recipe["bereinigung"] = CLEANUP_MERGE
            print(f"[INFO] {verdict['hinweis']} - Bereinigung auf '{CLEANUP_MERGE}' gesetzt.")

    client = _client()
    properties = _build_properties(recipe, source_url)
    top_blocks = _build_top_level_blocks(source_url)

    parent = _page_parent(client, database_id)
    try:
        page = client.pages.create(parent=parent, properties=properties, children=top_blocks)
    except Exception:
        if "data_source_id" not in parent:
            raise
        # Older API versions only understand database_id
        _parent_cache[database_id] = {"database_id": database_id}
        page = client.pages.create(
            parent={"database_id": database_id},
            properties=properties,
            children=top_blocks,
        )

    page_id = page["id"]

    # Retrieve the IDs of the 3 toggle heading blocks just created
    created_blocks = client.blocks.children.list(block_id=page_id).get("results", [])
    heading_blocks = [b for b in created_blocks if b.get("type") == "heading_1"]

    zutaten_blocks, kurz_blocks, ausfuehrlich_blocks = _build_section_children(recipe)
    for heading_block, children in zip(
        heading_blocks, [zutaten_blocks, kurz_blocks, ausfuehrlich_blocks]
    ):
        if children:
            for i in range(0, len(children), MAX_BLOCKS_PER_CALL):
                client.blocks.children.append(
                    block_id=heading_block["id"],
                    children=children[i:i + MAX_BLOCKS_PER_CALL],
                )

    status = set_cover(client, page_id, cover)
    print(f"[INFO] Cover: {status}")

    page_url = page.get("url", f"https://notion.so/{page_id.replace('-', '')}")
    # A bulk run checks the next item against this list, so the page just
    # created has to be in it - otherwise the same reel imports twice.
    duplicates.remember(recipe.get("titel", ""), source_url, page_url)

    return page_url
