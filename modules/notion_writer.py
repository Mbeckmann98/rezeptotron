import os

from notion_client import Client

from modules.images import fetch_image, is_ephemeral

MAX_BLOCK_TEXT = 1900
MAX_BLOCKS_PER_CALL = 100

# Must match the select options of the Notion database exactly
DIET_OPTIONS = {"fleisch": "Fleisch", "vegetarisch": "Vegetarisch", "vegan": "Vegan"}
DIFFICULTY_OPTIONS = {"easy": "Easy", "mittel": "Mittel", "fuck": "Fuck"}

_parent_cache: dict[str, dict] = {}


def _client() -> Client:
    api_key = os.getenv("NOTION_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("NOTION_API_KEY fehlt in notDB.env.")
    return Client(auth=api_key)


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


# -- Properties --------------------------------------------------------------

def _select(value: str, options: dict[str, str], default: str) -> dict:
    """Map a value onto an existing select option, case-insensitively.

    Sending "vegetarisch" when the database option is "Vegetarisch" creates a
    duplicate option instead of using the existing one.
    """
    return {"name": options.get(str(value).strip().lower(), default)}


def _build_properties(recipe: dict, source_url: str) -> dict:
    return {
        "Rezept": {
            "title": [{"text": {"content": (recipe.get("titel") or "Unbenanntes Rezept")[:200]}}]
        },
        "Ernährung": {
            "select": _select(recipe.get("ernaehrung", ""), DIET_OPTIONS, "Fleisch")
        },
        "Quellen": {
            "url": source_url or None
        },
        "Tags": {
            "multi_select": [{"name": tag} for tag in recipe.get("tags", []) if tag]
        },
        "Dauer in min.": {
            "number": recipe.get("dauer") or None
        },
        "Schwierigkeit": {
            "select": _select(recipe.get("schwierigkeit", ""), DIFFICULTY_OPTIONS, "Mittel")
        },
    }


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
    if source_url:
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

def create_recipe_page(recipe: dict, cover, source_url: str) -> str:
    """Create one recipe page. `cover` is a URL or loaded image bytes."""
    database_id = os.getenv("NOTION_DATABASE_ID", "").strip()
    if not database_id:
        raise RuntimeError("NOTION_DATABASE_ID fehlt in notDB.env.")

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

    return page.get("url", f"https://notion.so/{page_id.replace('-', '')}")
