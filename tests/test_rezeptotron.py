"""Regression tests for the parts that used to fail silently.

No network, no Ollama, no Notion - everything here is pure logic.
Run with:  venv\\Scripts\\python -m pytest -q
"""

import json
import time
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from modules import images, notion_writer, recipe_schema  # noqa: E402
from modules.ai_processor import (  # noqa: E402
    _clean_tags,
    _condense_steps,
    _first_sentence,
    _is_complete,
    _one_int,
    _one_of,
    _string_list,
    clean_title,
    verify_diet,
)
from modules.recipe_tags import VALID_TAGS, canonical_tag  # noqa: E402


# -- Diet classification -----------------------------------------------------
# Every case below was wrong before: substring matching hit "zwei" -> "ei ",
# "Zitronenrinde" -> "rind" and "Kokosmilch" -> "milch".

@pytest.mark.parametrize("zutaten,model,expected", [
    (["zwei Zwiebeln", "400 g Kichererbsen", "2 EL Olivenöl"], "Vegan", "Vegan"),
    (["1 TL Zitronenrinde", "200 g Mehl", "100 g Zucker"], "Vegan", "Vegan"),
    (["400 ml Kokosmilch", "1 Dose Kichererbsen", "Currypaste"], "Vegan", "Vegan"),
    (["250 ml Hafermilch", "2 EL Erdnussbutter", "1 Banane"], "Vegan", "Vegan"),
    (["200 g veganes Hackfleisch", "1 Zwiebel", "Tomaten"], "Vegan", "Vegan"),
    (["400 g Tofu", "Sojasauce", "Reis"], "Vegan", "Vegan"),
    (["200 ml Kokossahne", "Currypaste", "Reis"], "Vegan", "Vegan"),
    (["400 g Rinderhackfleisch", "2 Zwiebeln"], "Vegan", "Fleisch"),
    (["200 g Lachsfilet", "1 Zitrone"], "Vegan", "Fleisch"),
    (["Rinderbrühe", "Nudeln"], "Vegan", "Fleisch"),
    (["3 Eier", "200 g Mehl", "100 ml Milch"], "Vegan", "Vegetarisch"),
    (["200 g Parmesan", "400 g Spaghetti"], "Vegan", "Vegetarisch"),
    (["1 Parmesanrinde zum Mitkochen"], "Vegetarisch", "Vegetarisch"),
    (["2 EL Honig", "Haferflocken"], "Vegan", "Vegetarisch"),
])
def test_verify_diet(zutaten, model, expected):
    assert verify_diet(zutaten, model) == expected


def test_verify_diet_corrects_the_model():
    """Real case: qwen2.5 called Carbonara vegetarian despite the pancetta."""
    assert verify_diet(["100 g Pancetta", "2 Ei(er)", "40 g Pecorino"], "Vegetarisch") == "Fleisch"


def test_verify_diet_trusts_model_without_evidence():
    assert verify_diet(["1 Portion Zauberpulver"], "Vegan") == "Vegan"


def test_verify_diet_without_ingredients():
    assert verify_diet([], "Vegan") == "Vegan"


# -- Titles ------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("Haselnusskuchen mit Nougatkern Rezept", "Haselnusskuchen mit Nougatkern"),
    ("Chili con Carne | Chefkoch.de", "Chili con Carne"),
    ("Lasagne - das Originalrezept", "Lasagne"),
    ("Kartoffelsalat - Omas Rezept", "Kartoffelsalat"),
    ("Bolognese – Rezept von Mario", "Bolognese"),
    ("🍝 Carbonara 🔥", "Carbonara"),
    ("  Pasta   Aglio e Olio  ", "Pasta Aglio e Olio"),
    ("Spaghetti Carbonara - schnell & einfach", "Spaghetti Carbonara - schnell & einfach"),
    ("Unbekanntes Rezept", ""),
    ("Rezept", ""),
    ("", ""),
])
def test_clean_title(raw, expected):
    assert clean_title(raw) == expected


def test_clean_title_caps_length():
    assert len(clean_title("Sehr langes Gericht " * 20)) <= 120


# -- Step condensing ---------------------------------------------------------

def test_first_sentence_survives_abbreviations():
    assert _first_sentence("Speck ca. 0,5-1 cm groß würfeln. Dann anbraten.") == \
        "Speck ca. 0,5-1 cm groß würfeln."
    assert _first_sentence("Den Speck erhitzen. Ca. 2 Minuten braten, bis er knusprig ist.") == \
        "Den Speck erhitzen. Ca. 2 Minuten braten, bis er knusprig ist."


def test_condense_steps_caps_at_six():
    steps = [f"Schritt Nummer {i} wird hier ausführlich beschrieben." for i in range(10)]
    assert len(_condense_steps(steps)) == 6


# -- Tags --------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("low carb", "LowCarb"), ("LOWCARB", "LowCarb"), ("Low-Carb", "LowCarb"),
    ("pasta", "Nudeln"), ("Kuchen & Gebäck", "Backen"), ("italian", "Italienisch"),
    ("proteinreich", "High Protein"), ("Fingerfood", "Snacks"), ("Türkisch", "Orientalisch"),
    ("Rezepte", None), ("", None), ("qwertz", None),
])
def test_canonical_tag(raw, expected):
    assert canonical_tag(raw) == expected


def test_every_valid_tag_maps_to_itself():
    for tag in VALID_TAGS:
        assert canonical_tag(tag) == tag


def test_model_tags_beat_page_keywords():
    assert _clean_tags(["Italienisch", "Nudeln"], ["Dessert", "Deutsch"]) == ["Italienisch", "Nudeln"]


def test_keywords_used_only_as_fallback():
    assert _clean_tags([], ["Kuchen & Gebäck", "Rezepte"]) == ["Backen"]


def test_tags_are_capped():
    many = ["Italienisch", "Nudeln", "Dessert", "Backen", "Salat", "Dips", "Basics"]
    assert len(_clean_tags(many, None)) == 4


# -- Small normalizers -------------------------------------------------------

def test_string_list_strips_numbering_and_junk():
    assert _string_list(["1. Zwiebeln hacken", "Schritt 2: Anbraten", "", "  "]) == \
        ["Zwiebeln hacken", "Anbraten"]


def test_string_list_accepts_dict_from_model():
    assert _string_list({"a": "Erster Schritt", "b": "Zweiter Schritt"}) == \
        ["Erster Schritt", "Zweiter Schritt"]


@pytest.mark.parametrize("value,expected", [
    (30, 30), ("45", 45), (30.0, 30), (0, 30), (-5, 30), (99999, 30), (None, 30), ("abc", 30),
])
def test_one_int_rejects_nonsense(value, expected):
    assert _one_int(value, 30) == expected


def test_one_of_is_case_insensitive():
    assert _one_of("vegetarisch", ("Fleisch", "Vegetarisch", "Vegan"), "Fleisch") == "Vegetarisch"
    assert _one_of("quatsch", ("Fleisch", "Vegetarisch", "Vegan"), "Fleisch") == "Fleisch"


def test_is_complete():
    thin = {"zutaten": ["a", "b"], "zubereitung_kurz": ["x"], "zubereitung_ausfuehrlich": ["x"]}
    full = {"zutaten": list("abcd"), "zubereitung_kurz": list("xyz"),
            "zubereitung_ausfuehrlich": list("xyz")}
    assert not _is_complete(thin)
    assert _is_complete(full)


# -- schema.org parsing ------------------------------------------------------

def _page(payload) -> str:
    return f'<html><head><script type="application/ld+json">{json.dumps(payload)}</script></head></html>'


BASE_RECIPE = {
    "@context": "https://schema.org",
    "@type": "Recipe",
    "name": "Spaghetti Carbonara Rezept",
    "recipeIngredient": ["100 g Pancetta", "240 g Spaghetti", "2 Eier", "40 g Pecorino"],
    "recipeInstructions": [
        {"@type": "HowToStep", "text": "Speck würfeln und anbraten."},
        {"@type": "HowToStep", "text": "Pasta kochen."},
    ],
    "totalTime": "PT25M",
    "image": "https://example.com/carbonara.jpg",
    "recipeYield": "2 Portionen",
    "keywords": "Italienisch, Pasta",
}


def test_jsonld_basic():
    r = recipe_schema.extract_schema_recipe(_page(BASE_RECIPE))
    assert r["titel"] == "Spaghetti Carbonara Rezept"
    assert len(r["zutaten"]) == 4
    assert r["schritte"] == ["Speck würfeln und anbraten.", "Pasta kochen."]
    assert r["dauer"] == 25
    assert r["bild"] == "https://example.com/carbonara.jpg"
    assert r["stichworte"] == ["Italienisch", "Pasta"]


def test_jsonld_inside_graph_and_list():
    payload = {"@context": "https://schema.org",
               "@graph": [{"@type": "WebPage", "name": "egal"}, BASE_RECIPE]}
    assert recipe_schema.extract_schema_recipe(_page(payload))["dauer"] == 25
    assert recipe_schema.extract_schema_recipe(_page([{"@type": "Organization"}, BASE_RECIPE]))


def test_jsonld_type_as_list():
    payload = {**BASE_RECIPE, "@type": ["Recipe", "NewsArticle"]}
    assert recipe_schema.extract_schema_recipe(_page(payload)) is not None


def test_jsonld_howto_sections_are_flattened():
    payload = {**BASE_RECIPE, "recipeInstructions": [{
        "@type": "HowToSection",
        "name": "Teig",
        "itemListElement": [
            {"@type": "HowToStep", "text": "Mehl abwiegen."},
            {"@type": "HowToStep", "text": "Wasser zugeben."},
        ],
    }]}
    assert recipe_schema.extract_schema_recipe(_page(payload))["schritte"] == \
        ["Mehl abwiegen.", "Wasser zugeben."]


def test_jsonld_strips_html_and_entities():
    payload = {**BASE_RECIPE,
               "recipeInstructions": ["<p>Zwiebeln &amp; Knoblauch hacken.</p>"]}
    assert recipe_schema.extract_schema_recipe(_page(payload))["schritte"] == \
        ["Zwiebeln & Knoblauch hacken."]


def test_jsonld_falls_back_to_prep_plus_cook():
    payload = {k: v for k, v in BASE_RECIPE.items() if k != "totalTime"}
    payload.update({"prepTime": "PT15M", "cookTime": "PT1H"})
    assert recipe_schema.extract_schema_recipe(_page(payload))["dauer"] == 75


def test_jsonld_image_object_and_list():
    payload = {**BASE_RECIPE, "image": [{"@type": "ImageObject", "url": "https://x.test/a.jpg"}]}
    assert recipe_schema.extract_schema_recipe(_page(payload))["bild"] == "https://x.test/a.jpg"


def test_jsonld_resolves_image_reference_by_id():
    """Chefkoch points "image" at "...#primaryimage", a node ref, not a file."""
    payload = {"@context": "https://schema.org", "@graph": [
        {**BASE_RECIPE, "image": {"@id": "https://x.test/rezept#primaryimage"}},
        {"@type": "ImageObject", "@id": "https://x.test/rezept#primaryimage",
         "url": "https://cdn.x.test/foto.jpg"},
    ]}
    assert recipe_schema.extract_schema_recipe(_page(payload))["bild"] == \
        "https://cdn.x.test/foto.jpg"


def test_jsonld_ignores_unresolvable_anchor_reference():
    payload = {**BASE_RECIPE, "image": "https://x.test/rezept.html#primaryimage"}
    assert recipe_schema.extract_schema_recipe(_page(payload))["bild"] == ""


def test_jsonld_keeps_image_url_with_anchor_but_real_extension():
    payload = {**BASE_RECIPE, "image": "https://x.test/foto.jpg#main"}
    assert recipe_schema.extract_schema_recipe(_page(payload))["bild"] == \
        "https://x.test/foto.jpg#main"


def test_jsonld_rejects_incomplete_recipe():
    payload = {**BASE_RECIPE, "recipeIngredient": ["Salz"], "recipeInstructions": []}
    assert recipe_schema.extract_schema_recipe(_page(payload)) is None


def test_no_structured_data_returns_none():
    assert recipe_schema.extract_schema_recipe("<html><body>nur Text</body></html>") is None


def test_jsonld_survives_trailing_commas():
    broken = ('<script type="application/ld+json">'
              '{"@type":"Recipe","name":"Test","recipeIngredient":["1 g A","2 g B",],'
              '"recipeInstructions":["Machen.",],}</script>')
    assert recipe_schema.extract_schema_recipe(broken)["titel"] == "Test"


@pytest.mark.parametrize("iso,minutes", [
    ("PT25M", 25), ("PT1H", 60), ("PT1H30M", 90), ("P0DT0H45M", 45), ("", 0), ("nonsense", 0),
])
def test_iso_durations(iso, minutes):
    assert recipe_schema._iso_minutes(iso) == minutes


# -- Images ------------------------------------------------------------------

def test_youtube_candidate_order():
    urls = images.youtube_thumbnail_candidates("abc123")
    assert [u.rsplit("/", 1)[-1] for u in urls] == \
        ["maxresdefault.jpg", "sddefault.jpg", "hqdefault.jpg"]
    assert images.youtube_thumbnail_candidates("") == []


@pytest.mark.parametrize("url,ephemeral", [
    ("https://scontent.cdninstagram.com/v/t51.jpg?_nc_ohc=abc&oe=6620AB", True),
    ("https://p16.tiktokcdn.com/img/x.jpeg", True),
    ("https://cdn.test/x.jpg?X-Amz-Expires=900&Signature=abc", True),
    ("https://img.chefkoch-cdn.de/rezepte/1/bilder/2/crop-960x540/x.jpg", False),
    ("https://img.youtube.com/vi/abc/hqdefault.jpg", False),
])
def test_is_ephemeral(url, ephemeral):
    assert images.is_ephemeral(url) is ephemeral


@pytest.mark.parametrize("data,ok", [
    (b"\xff\xd8\xff\xe0" + b"0" * 20, True),
    (b"\x89PNG\r\n\x1a\n" + b"0" * 20, True),
    (b"GIF89a" + b"0" * 20, True),
    (b"RIFF\x00\x00\x00\x00WEBP" + b"0" * 20, True),
    (b"<!DOCTYPE html><html>404</html>", False),
    (b"", False),
])
def test_looks_like_image(data, ok):
    assert images.looks_like_image(data) is ok


def test_filename_keeps_extension_of_content_type():
    assert images._filename_for("https://x.test/a/photo", "image/png") == "photo.png"
    assert images._filename_for("https://x.test/", "image/jpeg") == "cover.jpg"


def test_usable_images_respects_attempt_cap(monkeypatch):
    calls = []

    def never_works(url, timeout=20):
        calls.append(url)
        return None

    monkeypatch.setattr(images, "fetch_image", never_works)
    assert images.usable_image_urls([f"https://x.test/{i}.jpg" for i in range(50)],
                                    limit=4, max_attempts=6) == []
    assert len(calls) == 6


def test_usable_images_skips_broken_and_keeps_order(monkeypatch):
    def only_good(url, timeout=20):
        if "good" not in url:
            return None
        return {"data": b"x", "content_type": "image/jpeg", "filename": "a.jpg"}

    monkeypatch.setattr(images, "fetch_image", only_good)
    urls = ["https://x.test/bad1.jpg", "https://x.test/good1.jpg",
            "https://x.test/bad2.jpg", "https://x.test/good2.jpg"]
    assert images.usable_image_urls(urls, limit=4) == \
        ["https://x.test/good1.jpg", "https://x.test/good2.jpg"]


def test_query_ladder_simplifies_german_dish_names():
    ladder = images._query_ladder("Ofen-Feta mit Tomaten", images._keywords_of("Ofen-Feta mit Tomaten"))
    assert ladder[0] == "Ofen-Feta mit Tomaten"
    assert "Ofen Feta Tomaten" in ladder
    assert "Feta Tomaten" in ladder       # both APIs only answer to short queries
    assert "Ofen Feta" in ladder
    assert len(ladder) == len(set(ladder))


def test_keywords_drop_filler_words():
    assert images._keywords_of("Die beste Lasagne mit Béchamel Rezept") == ["Lasagne", "Béchamel"]
    assert images._keywords_of("Ofen-Feta mit Tomaten") == ["Ofen", "Feta", "Tomaten"]


@pytest.mark.parametrize("url,relevant", [
    # The actual junk Wikimedia returned for "Ofen-Feta mit Tomaten"
    ("https://upload.wikimedia.org/.../Abendpost_1898-08-17-_Vol_10.jpg", False),
    ("https://upload.wikimedia.org/.../1280px-Feta_Cheese.jpg", True),
    ("https://upload.wikimedia.org/.../Tomaten_Salat.jpg", True),
    # Photo hosts use opaque IDs, so there is nothing to match against
    ("https://live.staticflickr.com/113/309823464_712225e4e8_b.jpg", True),
    ("https://cdn.test/12345678.jpg", True),
])
def test_relevance_filter(url, relevant):
    assert images._is_relevant(url, ["Ofen", "Feta", "Tomaten"]) is relevant


def test_relevance_filter_without_keywords_keeps_everything():
    assert images._is_relevant("https://x.test/Abendpost_1898.jpg", []) is True


def test_search_stops_once_enough_relevant_hits(monkeypatch):
    calls = []

    def openverse(q):
        calls.append(q)
        return ["https://live.staticflickr.com/1.jpg", "https://live.staticflickr.com/2.jpg",
                "https://live.staticflickr.com/3.jpg"]

    monkeypatch.setattr(images, "_search_openverse", openverse)
    monkeypatch.setattr(images, "_search_wikimedia",
                        lambda q: pytest.fail("darf nicht mehr aufgerufen werden"))
    assert len(images.search_food_image("Spaghetti Carbonara")) == 3
    assert calls == ["Spaghetti Carbonara"]   # ladder stops at the first hit


def test_search_falls_through_to_next_source(monkeypatch):
    """A dead source must not end the search - DuckDuckGo has been dead for a while."""
    monkeypatch.setattr(images, "_search_openverse",
                        lambda q: (_ for _ in ()).throw(ValueError("kein JSON")))
    monkeypatch.setattr(images, "_search_wikimedia", lambda q: ["https://ok.test/a.jpg"])
    monkeypatch.setattr(images, "_search_duckduckgo", lambda q: [])
    assert images.search_food_image("Carbonara") == ["https://ok.test/a.jpg"]


def test_search_deduplicates_across_sources(monkeypatch):
    monkeypatch.setattr(images, "_search_openverse", lambda q: ["https://a.test/1.jpg"])
    monkeypatch.setattr(images, "_search_wikimedia",
                        lambda q: ["https://a.test/1.jpg", "https://a.test/2.jpg"])
    monkeypatch.setattr(images, "_search_duckduckgo", lambda q: [])
    assert images.search_food_image("X") == ["https://a.test/1.jpg", "https://a.test/2.jpg"]


def test_search_with_empty_query_hits_no_network(monkeypatch):
    def boom(q):
        raise AssertionError("darf nicht aufgerufen werden")

    monkeypatch.setattr(images, "_search_openverse", boom)
    assert images.search_food_image("  ") == []


# -- Cookie health check -----------------------------------------------------
# Cookie VALUES are never read by the module; these fixtures use dummy values.

from modules import cookies as cookie_mod  # noqa: E402

_HEADER = "# Netscape HTTP Cookie File\n"


def _cookie_file(tmp_path, *rows) -> str:
    path = tmp_path / "cookies.txt"
    path.write_text(_HEADER + "".join(rows), encoding="utf-8")
    return str(path)


def _row(domain: str, expiry) -> str:
    return f".{domain}\tTRUE\t/\tTRUE\t{expiry}\tname\tDUMMY\n"


@pytest.fixture(autouse=True)
def _clear_cookie_env(monkeypatch):
    monkeypatch.delenv("YTDLP_COOKIES_FILE", raising=False)
    monkeypatch.delenv("YTDLP_COOKIES_BROWSER", raising=False)


def test_cookies_disabled_when_nothing_configured():
    assert cookie_mod.cookie_status()["state"] == cookie_mod.STATE_DISABLED


def test_cookies_browser_source(monkeypatch):
    monkeypatch.setenv("YTDLP_COOKIES_BROWSER", "firefox")
    status = cookie_mod.cookie_status()
    assert status["ok"] and "firefox" in status["message"]


def test_cookies_missing_file(monkeypatch, tmp_path):
    monkeypatch.setenv("YTDLP_COOKIES_FILE", str(tmp_path / "gibtsnicht.txt"))
    assert cookie_mod.cookie_status()["state"] == cookie_mod.STATE_MISSING


def test_cookies_valid(monkeypatch, tmp_path):
    future = int(time.time()) + 86400
    monkeypatch.setenv("YTDLP_COOKIES_FILE",
                       _cookie_file(tmp_path, _row("instagram.com", future),
                                    _row("tiktok.com", future)))
    status = cookie_mod.cookie_status()
    assert status["ok"]
    assert status["domains"] == ["instagram.com", "tiktok.com"]


def test_cookies_session_cookie_counts_as_valid(monkeypatch, tmp_path):
    monkeypatch.setenv("YTDLP_COOKIES_FILE", _cookie_file(tmp_path, _row("instagram.com", 0)))
    assert cookie_mod.cookie_status()["ok"]


def test_cookies_expired(monkeypatch, tmp_path):
    past = int(time.time()) - 86400
    monkeypatch.setenv("YTDLP_COOKIES_FILE", _cookie_file(tmp_path, _row("instagram.com", past)))
    status = cookie_mod.cookie_status()
    assert status["state"] == cookie_mod.STATE_EXPIRED
    assert not status["ok"]


def test_cookies_without_relevant_domains(monkeypatch, tmp_path):
    future = int(time.time()) + 86400
    monkeypatch.setenv("YTDLP_COOKIES_FILE", _cookie_file(tmp_path, _row("example.com", future)))
    assert cookie_mod.cookie_status()["state"] == cookie_mod.STATE_EMPTY


def test_cookies_malformed(monkeypatch, tmp_path):
    path = tmp_path / "junk.txt"
    path.write_text("das ist keine cookie datei\n", encoding="utf-8")
    monkeypatch.setenv("YTDLP_COOKIES_FILE", str(path))
    assert cookie_mod.cookie_status()["state"] == cookie_mod.STATE_MALFORMED


def test_cookie_hint_only_for_login_platforms(monkeypatch, tmp_path):
    monkeypatch.setenv("YTDLP_COOKIES_FILE", str(tmp_path / "weg.txt"))
    assert cookie_mod.cookie_hint_for("website") == ""
    assert cookie_mod.cookie_hint_for("youtube") == ""
    assert "Cookie-Problem" in cookie_mod.cookie_hint_for("instagram")


def test_cookie_summary_ignores_values(tmp_path):
    """The parser must never surface cookie values."""
    future = int(time.time()) + 86400
    path = tmp_path / "c.txt"
    path.write_text(_HEADER + f".instagram.com\tTRUE\t/\tTRUE\t{future}\tsessionid\tGEHEIM123\n",
                    encoding="utf-8")
    status = cookie_mod.cookie_status()  # not configured -> disabled
    assert "GEHEIM123" not in str(status)
    summary = cookie_mod._summarize(path.read_text(encoding="utf-8").splitlines(keepends=True))
    assert "GEHEIM123" not in str(summary)
    assert summary["live_domains"] == {"instagram.com"}


# -- Notion writer -----------------------------------------------------------

def test_select_matches_existing_option_casing():
    """The database option is "Vegetarisch"; sending "vegetarisch" made a duplicate."""
    assert notion_writer._select("vegetarisch", notion_writer.DIET_OPTIONS, "Fleisch") == \
        {"name": "Vegetarisch"}
    assert notion_writer._select("VEGAN", notion_writer.DIET_OPTIONS, "Fleisch") == {"name": "Vegan"}
    assert notion_writer._select("quatsch", notion_writer.DIET_OPTIONS, "Fleisch") == \
        {"name": "Fleisch"}


def test_build_properties_shape():
    props = notion_writer._build_properties(
        {"titel": "Test", "ernaehrung": "vegan", "tags": ["Nudeln"], "dauer": 25,
         "schwierigkeit": "easy"},
        "https://example.com",
    )
    assert props["Rezept"]["title"][0]["text"]["content"] == "Test"
    assert props["Ernährung"]["select"]["name"] == "Vegan"
    assert props["Schwierigkeit"]["select"]["name"] == "Easy"
    assert props["Tags"]["multi_select"] == [{"name": "Nudeln"}]
    assert props["Dauer in min."]["number"] == 25


def test_build_properties_without_source_url():
    props = notion_writer._build_properties({"titel": "T"}, "")
    assert props["Quellen"]["url"] is None


def test_long_paragraphs_are_chunked():
    chunks = notion_writer._chunk_text("x" * 5000)
    assert len(chunks) == 3
    assert all(len(c) <= notion_writer.MAX_BLOCK_TEXT for c in chunks)


# -- App wiring --------------------------------------------------------------

def test_cover_ref_roundtrip():
    import app

    image = {"data": b"\xff\xd8\xff", "content_type": "image/jpeg", "filename": "a.jpg"}
    ref = app._cover_put(image)
    assert ref.startswith(app.COVER_REF_PREFIX)
    assert app._resolve_cover(ref) == image
    assert app._resolve_cover("https://x.test/a.jpg") == "https://x.test/a.jpg"
    assert app._resolve_cover(app.COVER_REF_PREFIX + "unbekannt") == ""
    assert app._resolve_cover("") == ""


def test_preview_token_survives_reload():
    import app

    app._store_put("tok", {"recipe": {}})
    assert app._store_get("tok") is not None
    assert app._store_get("tok") is not None   # reloading must not consume it
    assert app._store_pop("tok") is not None
    assert app._store_get("tok") is None


def test_shutdown_requires_token():
    import app

    client = app.app.test_client()
    assert client.post("/shutdown", data={"token": "falsch"}).status_code == 403
    assert client.post("/shutdown").status_code == 403


def test_recipe_info_returns_title_for_bulk_list():
    import app

    app._store_put("bulk-tok", {
        "recipe": {"titel": "Ofengemüse"},
        "thumbnail_url": "https://x.test/a.jpg",
        "source_url": "https://x.test/rezept",
    })
    client = app.app.test_client()

    res = client.get("/recipe-info?token=bulk-tok")
    assert res.status_code == 200
    assert res.get_json()["titel"] == "Ofengemüse"
    # Reading the info must leave the recipe available for the later approval
    assert app._store_get("bulk-tok") is not None

    assert client.get("/recipe-info?token=gibtsnicht").status_code == 404
