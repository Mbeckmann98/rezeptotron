import os

from notion_client import Client

MAX_BLOCK_TEXT = 1900
MAX_BLOCKS_PER_CALL = 100

# Diet and difficulty option sets for auto-detection
_DIET_OPTIONS = {"fleisch", "vegetarisch", "vegan"}
_DIFF_OPTIONS = {"easy", "mittel", "fuck"}


def _detect_property_map(db_properties: dict) -> dict:
    """
    Inspect the database schema or a page's properties and return a map:
      {role: actual_property_name}
    Roles: title, url, number, diet_select, diff_select, multi_select
    """
    mapping = {}
    selects = []  # collect select fields to assign diet/diff after

    for name, prop in db_properties.items():
        ptype = prop.get("type")

        if ptype == "title" and "title" not in mapping:
            mapping["title"] = name

        elif ptype == "url" and "url" not in mapping:
            mapping["url"] = name

        elif ptype == "number" and "number" not in mapping:
            mapping["number"] = name

        elif ptype == "select":
            # Try options list (database schema)
            options = {
                o["name"].lower()
                for o in prop.get("select", {}).get("options", [])
            }
            # Try current value (page entry)
            current = prop.get("select") or {}
            if isinstance(current, dict) and current.get("name"):
                options.add(current["name"].lower())

            if options & _DIET_OPTIONS and "diet_select" not in mapping:
                mapping["diet_select"] = name
            elif options & _DIFF_OPTIONS and "diff_select" not in mapping:
                mapping["diff_select"] = name
            else:
                selects.append(name)

        elif ptype == "multi_select" and "multi_select" not in mapping:
            mapping["multi_select"] = name

    # Assign unmatched selects by position if roles still missing
    for name in selects:
        if "diet_select" not in mapping:
            mapping["diet_select"] = name
        elif "diff_select" not in mapping:
            mapping["diff_select"] = name

    return mapping


def _build_properties(recipe: dict, source_url: str) -> dict:
    return {
        "Rezept": {
            "title": [{"text": {"content": recipe.get("titel", "Unbekanntes Rezept")}}]
        },
        "Ernährung": {
            "select": {"name": recipe.get("ernaehrung", "Fleisch")}
        },
        "Quellen": {
            "url": source_url or None
        },
        "Tags": {
            "multi_select": [{"name": tag} for tag in recipe.get("tags", [])]
        },
        "Dauer in min.": {
            "number": recipe.get("dauer", 0)
        },
        "Schwierigkeit": {
            "select": {"name": recipe.get("schwierigkeit", "Mittel")}
        },
    }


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
    return {
        "object": "block",
        "type": "embed",
        "embed": {"url": url},
    }


def _chunk_text(text: str, max_len: int = MAX_BLOCK_TEXT) -> list[str]:
    return [text[i:i + max_len] for i in range(0, len(text), max_len)] if text else [""]


def _build_top_level_blocks(source_url: str) -> list[dict]:
    """Top-level blocks for pages.create() – no nested children."""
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


def create_recipe_page(recipe: dict, thumbnail_url: str, source_url: str) -> str:
    notion_api_key = os.getenv("NOTION_API_KEY", "")
    notion_database_id = os.getenv("NOTION_DATABASE_ID", "")
    client = Client(auth=notion_api_key)

    properties = _build_properties(recipe, source_url)
    top_blocks = _build_top_level_blocks(source_url)

    page = client.pages.create(
        parent={"database_id": notion_database_id},
        properties=properties,
        children=top_blocks,
    )
    page_id = page["id"]

    # Retrieve the IDs of the 3 toggle heading blocks just created
    created_blocks = client.blocks.children.list(block_id=page_id).get("results", [])
    heading_blocks = [b for b in created_blocks if b.get("type") == "heading_1"]

    # Append content children into each toggle
    zutaten_blocks, kurz_blocks, ausfuehrlich_blocks = _build_section_children(recipe)
    for heading_block, children in zip(heading_blocks, [zutaten_blocks, kurz_blocks, ausfuehrlich_blocks]):
        if children:
            for i in range(0, len(children), MAX_BLOCKS_PER_CALL):
                client.blocks.children.append(
                    block_id=heading_block["id"],
                    children=children[i:i + MAX_BLOCKS_PER_CALL],
                )

    if thumbnail_url:
        try:
            client.pages.update(
                page_id=page_id,
                cover={"type": "external", "external": {"url": thumbnail_url}},
            )
        except Exception:
            pass

    return page.get("url", f"https://notion.so/{page_id.replace('-', '')}")
