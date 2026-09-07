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

from modules import (  # noqa: E402
    duplicates,
    images,
    notion_writer,
    recipe_schema,
    sanity,
    taxonomy,
)
from modules.ai_processor import (  # noqa: E402
    _classification_fields,
    _condense_steps,
    _finalize,
    _first_sentence,
    _is_complete,
    _one_int,
    _one_of,
    _string_list,
    clean_title,
)
from modules.diet import classify_diet, verify_diet  # noqa: E402


# -- Diet classification -----------------------------------------------------
# Only the ingredient list decides. The recipe name is never read: it was what
# made "Vegan McChicken" meat and "veganes Hack" meat as well.

@pytest.mark.parametrize("zutaten,expected", [
    # Word boundaries: the old substring scan hit "zwei" -> "ei",
    # "Zitronenrinde" -> "rind" and "Kokosmilch" -> "milch".
    (["zwei Zwiebeln", "400 g Kichererbsen", "2 EL Olivenöl"], "Vegan"),
    (["1 TL Zitronenrinde", "200 g Mehl", "100 g Zucker"], "Vegan"),
    (["400 ml Kokosmilch", "1 Dose Kichererbsen", "Currypaste"], "Vegan"),
    (["250 ml Hafermilch", "2 EL Erdnussbutter", "1 Banane"], "Vegan"),
    (["400 g Tofu", "Sojasauce", "Reis"], "Vegan"),
    (["200 ml Kokossahne", "Currypaste", "Reis"], "Vegan"),
    # Rule 3: the vegan variant stands in front of the ingredient
    (["200 g veganes Hackfleisch", "1 Zwiebel", "Tomaten"], "Vegan"),
    (["300 g (veganes) Hack", "1 Dose Tomaten", "Zwiebel"], "Vegan"),
    (["100 g (veggie) Schinkenwürfel", "250 g Nudeln", "Sahne-Alternative"], "Vegan"),
    # Rule 2: on alternatives the first named ingredient counts
    (["400 g Rinderhack (alternativ: Soja-Hack)", "2 Zwiebeln"], "Fleisch"),
    (["1 EL Chiasamen oder 1 Ei", "200 g Mehl"], "Vegan"),
    # Rule 4: an optional ingredient does not decide anything
    (["200 g Nudeln", "optional: Speck", "2 EL Olivenöl"], "Vegan"),
    # Rule 5: hidden non-vegan ingredients
    (["3 Eier", "200 g Mehl", "100 ml Milch"], "Vegetarisch"),
    (["200 g Parmesan", "400 g Spaghetti"], "Vegetarisch"),
    (["1 Parmesanrinde zum Mitkochen", "Gemüsebrühe"], "Vegetarisch"),
    (["2 EL Honig", "Haferflocken"], "Vegetarisch"),
    (["200 g Cottage Cheese", "2 Scheiben Brot"], "Vegetarisch"),
    (["500 g Kartoffeln", "1 Becher Joghurt"], "Vegetarisch"),
    (["200 g Skyr", "Haferflocken"], "Vegetarisch"),
    # ... and their plant counterparts, written apart and as one word
    (["200 g Soja-Skyr", "Haferflocken"], "Vegan"),
    (["500 g Kartoffeln", "1 Becher Sojajoghurt"], "Vegan"),
    (["200 g Hefeflocken", "vegane Sahne", "Nudeln"], "Vegan"),
    # Meat and fish are separate options in the database
    (["400 g Rinderhackfleisch", "2 Zwiebeln"], "Fleisch"),
    (["Rinderbrühe", "Nudeln"], "Fleisch"),
    (["200 g Lachsfilet", "1 Zitrone"], "Fisch"),
    (["300 g Garnelen", "3 Zehen Knoblauch"], "Fisch"),
    # A plant source only covers the word right after it
    (["Reis mit Hähnchen", "Sojasauce"], "Fleisch"),
    # Rule 6: the name is no signal - these are all plant-based
    (["250 g Räuchertofu", "Nudeln", "Tomatenmark"], "Vegan"),
    (["400 g Austernpilze", "Paniermehl", "Sojamilch"], "Vegan"),
    (["4 Austernseitlinge", "Mehl", "Paprikapulver"], "Vegan"),
])
def test_classify_diet(zutaten, expected):
    assert classify_diet(zutaten).label == expected


def test_diet_corrects_what_the_model_used_to_get_wrong():
    """Real case: qwen2.5 called Carbonara vegetarian despite the pancetta."""
    assert verify_diet(["100 g Pancetta", "2 Ei(er)", "40 g Pecorino"]) == "Fleisch"


def test_diet_stays_empty_when_undecidable():
    """Guessing was the old behaviour and the most frequent error."""
    result = classify_diet(["2 EL Worcestersauce", "400 g Nudeln", "Tomaten"])
    assert result.label == ""
    assert result.unklar
    assert "Worcester" in result.grund


def test_diet_without_enough_ingredients():
    assert classify_diet([]).label == ""
    assert classify_diet(["1 Portion Zauberpulver"]).unklar


def test_diet_reports_its_evidence():
    """The preview shows why a label was chosen, so it can be checked."""
    assert "Speck" in classify_diet(["200 g Speck", "Nudeln"]).grund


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


# -- Taxonomy: the five properties that replaced "Tags" -----------------------

@pytest.mark.parametrize("raw,expected", [
    ("Chinesisch", "Ostasiatisch"), ("china", "Ostasiatisch"), ("thai", "Ostasiatisch"),
    ("italian", "Italienisch"), ("Türkisch", "Türkisch"), ("marokkanisch", "Orientalisch"),
    ("mexikanisch", "Lateinamerikanisch"), ("qwertz", None), ("", None),
])
def test_canonical_kueche(raw, expected):
    assert taxonomy.canonical_kueche(raw) == expected


@pytest.mark.parametrize("raw,expected", [
    ("Pesto", "Soße/Dip"), ("Kuchen", "Backware"), ("nachtisch", "Dessert"),
    ("grundrezept", "Grundrezept"), ("Basics", "Grundrezept"), ("qwertz", None),
])
def test_canonical_gerichtstyp(raw, expected):
    assert taxonomy.canonical_gerichtstyp(raw) == expected


def test_every_option_maps_to_itself():
    """A name that differs only in casing creates a second Notion option."""
    for name in taxonomy.KUECHE:
        assert taxonomy.canonical_kueche(name) == name
    for name in taxonomy.GERICHTSTYP:
        assert taxonomy.canonical_gerichtstyp(name) == name
    for name in taxonomy.ERNAEHRUNGSZIEL:
        assert taxonomy.canonical_ziel(name) == name
    for name in taxonomy.HAUPTZUTAT:
        assert taxonomy.canonical_hauptzutat(name) == name
    for name in taxonomy.ZUBEREITUNGSART:
        assert taxonomy.canonical_zubereitungsart(name) == name


def test_multi_selects_are_capped_and_deduplicated():
    many = ["Kartoffeln", "Nudeln", "Reis", "Pilze", "Kartoffeln"]
    assert taxonomy.clean_hauptzutaten(many) == ["Kartoffeln", "Nudeln", "Reis"]


def test_unknown_values_are_dropped_not_invented():
    assert taxonomy.clean_hauptzutaten(["Einhornfleisch", "Nudeln"]) == ["Nudeln"]


# -- Zubereitungsart: every method used, not just one -------------------------

def test_oven_and_pan_both_count():
    schritte = ["Backofen auf 200 Grad vorheizen.", "Zwiebeln in der Pfanne anbraten."]
    assert taxonomy.derive_zubereitungsarten(schritte) == ["Ofen", "Pfanne"]


def test_kalt_only_without_any_heat():
    assert taxonomy.derive_zubereitungsarten(["Alles im Mixer cremig rühren, kalt stellen."]) == ["Kalt"]
    # Heat without a named vessel must not become "Kalt"
    assert "Kalt" not in taxonomy.derive_zubereitungsarten(["Bei 180 Grad erhitzen."])


def test_airfryer_beats_generic_oven_words():
    assert "Airfryer" in taxonomy.derive_zubereitungsarten(["15 Min. in die Heißluftfritteuse geben."])


# -- Ernährungsziel: Low Carb is vetoed by the ingredients ---------------------

@pytest.mark.parametrize("zutat", [
    "500 g Kartoffeln", "250 g Nudeln", "200 g Reis", "300 g Weizenmehl",
    "4 Scheiben Brot", "200 g Couscous",
])
def test_low_carb_removed_on_carb_base(zutat):
    assert taxonomy.enforce_ernaehrungsziel(["Low Carb"], [zutat]) == []


def test_low_carb_survives_without_carb_base():
    assert taxonomy.enforce_ernaehrungsziel(
        ["Low Carb"], ["400 g Blumenkohl", "3 Eier"]
    ) == ["Low Carb"]


def test_other_goals_are_untouched():
    assert taxonomy.enforce_ernaehrungsziel(
        ["High Protein", "Low Carb"], ["500 g Kartoffeln"]
    ) == ["High Protein"]


def test_hauptzutat_falls_back_to_the_ingredients():
    assert taxonomy.derive_hauptzutaten(["400 g Spaghetti", "200 g Parmesan"]) == ["Nudeln", "Käse"]


def test_classification_fields_use_keywords_only_as_fallback():
    fields = _classification_fields({"kueche": "Italienisch"}, ["Indisch", "Dessert"])
    assert fields["kueche"] == "Italienisch"
    assert fields["gerichtstyp"] == "Dessert"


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
    assert notion_writer._select("fisch", notion_writer.DIET_OPTIONS, "Fleisch") == {"name": "Fisch"}


def test_build_properties_shape():
    props = notion_writer._build_properties(
        {"titel": "Test", "ernaehrung": "vegan", "dauer": 25, "schwierigkeit": "easy",
         "kueche": "Italienisch", "gerichtstyp": "Hauptgericht",
         "ernaehrungsziel": ["High Protein"], "hauptzutat": ["Nudeln"],
         "zubereitungsart": ["Topf", "Pfanne"]},
        "https://example.com",
    )
    assert props["Rezept"]["title"][0]["text"]["content"] == "Test"
    assert props["Ernährung"]["select"]["name"] == "Vegan"
    assert props["Schwierigkeit"]["select"]["name"] == "Easy"
    assert props["Küche"]["select"]["name"] == "Italienisch"
    assert props["Gerichtstyp"]["select"]["name"] == "Hauptgericht"
    assert props["Ernährungsziel"]["multi_select"] == [{"name": "High Protein"}]
    assert props["Hauptzutat"]["multi_select"] == [{"name": "Nudeln"}]
    assert props["Zubereitungsart"]["multi_select"] == [{"name": "Topf"}, {"name": "Pfanne"}]
    assert props["Dauer gesamt (min)"]["number"] == 25


def test_tags_and_bewertung_are_never_written():
    """"Tags" is being retired; a rating without "Probiert" is a contradiction."""
    props = notion_writer._build_properties({"titel": "T"}, "https://example.com")
    assert "Tags" not in props
    assert "Bewertung" not in props
    assert props["Schon mal getestet?"]["status"]["name"] == "Nicht probiert"


def test_unclear_diet_is_left_empty_instead_of_guessed():
    props = notion_writer._build_properties({"titel": "T", "ernaehrung": ""}, "")
    assert "Ernährung" not in props


def test_free_text_never_lands_in_the_url_property():
    """"Bild im Anhang" and "Eigene Idee" belong in Quellenhinweis."""
    props = notion_writer._build_properties({"titel": "T"}, "Bild im Anhang")
    assert props["Quellen"]["url"] is None
    assert props["Quellenhinweis"]["rich_text"][0]["text"]["content"] == "Bild im Anhang"

    assert notion_writer.split_source("https://x.test/a") == ("https://x.test/a", "")
    assert notion_writer.split_source("Eigene Idee") == ("", "Eigene Idee")


def test_build_properties_without_source_url():
    props = notion_writer._build_properties({"titel": "T"}, "")
    assert props["Quellen"]["url"] is None
    assert props["Quellenhinweis"]["rich_text"] == []


def test_cleanup_flag_only_when_set():
    assert "Bereinigung" not in notion_writer._build_properties({"titel": "T"}, "")
    flagged = notion_writer._build_properties(
        {"titel": "T", "bereinigung": notion_writer.CLEANUP_MERGE}, ""
    )
    assert flagged["Bereinigung"]["select"]["name"] == "Merge nötig"


def test_long_paragraphs_are_chunked():
    chunks = notion_writer._chunk_text("x" * 5000)
    assert len(chunks) == 3
    assert all(len(c) <= notion_writer.MAX_BLOCK_TEXT for c in chunks)


# -- Duplicate detection -------------------------------------------------------

@pytest.mark.parametrize("a,b", [
    # The same reel twice - tracking parameters and "www." differ
    ("https://www.instagram.com/reel/Cx1y2z3/?igshid=abc",
     "https://instagram.com/reel/Cx1y2z3"),
    # Instagram serves the same post under /p/ and /reel/
    ("https://www.instagram.com/p/Cx1y2z3/", "https://instagram.com/reel/Cx1y2z3/"),
    ("https://www.tiktok.com/@koch/video/7231?is_from_webapp=1",
     "https://vm.tiktok.com/@anderer/video/7231"),
    ("https://youtu.be/dQw4w9WgXcQ?si=xyz",
     "https://www.youtube.com/watch?v=dQw4w9WgXcQ&feature=share"),
    ("https://www.chefkoch.de/rezepte/1/Pasta.html",
     "https://chefkoch.de/rezepte/1/Pasta.html?utm_medium=mail"),
])
def test_same_source_normalizes_equal(a, b):
    assert duplicates.normalize_url(a) == duplicates.normalize_url(b)


def test_different_sources_stay_different():
    assert duplicates.normalize_url("https://chefkoch.de/rezepte/1/Pasta.html") != \
        duplicates.normalize_url("https://chefkoch.de/rezepte/2/Pizza.html")
    assert duplicates.normalize_url("https://instagram.com/reel/AAA") != \
        duplicates.normalize_url("https://instagram.com/reel/BBB")


@pytest.mark.parametrize("a,b", [
    ("Pekingsuppe", "Pekingsuppe"),                     # same dish, two sources
    ("Veganer Bacon", "Veganer Bacon aus Reispapier"),
    ("Körnerbrötchen", "Körner Quark Ecken"),           # same dish, two names
    ("Vegane Bolognese", "Vegane Bolognese mit Linsen"),
])
def test_similar_titles_are_flagged(a, b):
    assert duplicates.title_similarity(a, b) >= duplicates.TITLE_RATIO_DEFAULT


@pytest.mark.parametrize("a,b", [
    ("Kartoffelsalat", "Kartoffelsuppe"),
    ("Linsensuppe", "Kürbissuppe"),
    ("Schokokuchen", "Bananenbrot"),
    ("Pesto", "Bärlauchpesto"),        # too short to be evidence
])
def test_merely_related_titles_are_not_flagged(a, b):
    assert duplicates.title_similarity(a, b) < duplicates.TITLE_RATIO_DEFAULT


def test_filler_words_do_not_make_titles_similar():
    assert duplicates.title_similarity("Einfaches schnelles Rezept", "Beste Omas Rezepte") < \
        duplicates.TITLE_RATIO_DEFAULT


def test_duplicate_lookup_uses_the_normalized_url():
    entries = [{"titel": "Pekingsuppe", "url": "https://instagram.com/reel/ABC", "page_url": "n/1"}]
    assert duplicates.find_by_url("https://www.instagram.com/reel/ABC/?igshid=1", entries) == entries[0]
    assert duplicates.find_by_url("https://instagram.com/reel/XYZ", entries) is None
    assert duplicates.find_by_url("", entries) is None


def test_similar_title_lookup_returns_the_best_match():
    entries = [
        {"titel": "Kürbissuppe", "url": "", "page_url": "n/1"},
        {"titel": "Pekingsuppe", "url": "", "page_url": "n/2"},
    ]
    hit = duplicates.find_by_title("Pekingsuppe", entries)
    assert hit is not None and hit[0]["page_url"] == "n/2"
    assert duplicates.find_by_title("Schokokuchen", entries) is None


# -- Plausibility checks -------------------------------------------------------

def test_duration_uses_the_lower_bound_of_a_span():
    """Real case: 1200 min for 8-14 h pre-dough plus 2.5 h dough."""
    text = "Vorteig 8-14 Stunden gehen lassen. Danach 2,5 Stunden Teigführung. 45 Min. backen."
    assert sanity.sum_durations(text) == 8 * 60 + 150 + 45


def test_absurd_duration_is_replaced_by_the_times_in_the_text():
    text = "Teig 8-14 Stunden gehen lassen, dann 45 Min. backen."
    minutes, warnung = sanity.plausible_duration(3000, text)
    assert minutes == 8 * 60 + 45
    assert warnung


def test_normal_duration_passes_untouched():
    assert sanity.plausible_duration(45, "") == (45, "")


def test_long_but_possible_duration_is_kept_with_a_warning():
    minutes, warnung = sanity.plausible_duration(900, "")
    assert minutes == 900
    assert warnung


def test_ingredients_only_in_the_steps_are_found():
    zutaten = ["400 g Nudeln", "2 Zwiebeln", "Salz"]
    schritte = ["Zwiebeln und Knoblauch anbraten.", "Mit Gemüsebrühe ablöschen."]
    assert sorted(sanity.missing_ingredients(zutaten, schritte)) == ["Gemüsebrühe", "Knoblauch"]


def test_complete_ingredient_list_reports_nothing():
    zutaten = ["400 g Nudeln", "2 Zwiebeln", "3 Zehen Knoblauch", "500 ml Gemüsebrühe"]
    schritte = ["Zwiebeln und Knoblauch anbraten.", "Mit Gemüsebrühe ablöschen."]
    assert sanity.missing_ingredients(zutaten, schritte) == []


def test_german_compounds_do_not_cause_false_findings():
    """"Lauch" inside "Knoblauch", "Oliven" inside "Olivenöl"."""
    zutaten = ["3 Zehen Knoblauch", "2 EL Olivenöl", "400 g Austernpilze"]
    schritte = ["Knoblauch in Olivenöl anbraten, Pilze zugeben."]
    assert sanity.missing_ingredients(zutaten, schritte) == []


def test_missing_ingredients_are_appended_and_marked():
    merged, added = sanity.merge_missing_ingredients(
        ["400 g Nudeln", "Salz"], ["Mit Knoblauch würzen."]
    )
    assert added == ["Knoblauch"]
    assert merged[-1].startswith("Knoblauch")
    assert sanity.MISSING_SUFFIX in merged[-1]


# -- The finalize pass ---------------------------------------------------------

def test_finalize_overrules_the_model_on_every_rule():
    recipe = _finalize({
        "titel": "Vegan McChicken | Chefkoch.de",
        "dauer": 5000,
        "zutaten": ["400 g Austernpilze", "200 g Mehl", "250 ml Sojamilch"],
        "zubereitung_kurz": ["Panieren", "Ausbacken"],
        "zubereitung_ausfuehrlich": [
            "Die Pilze in Mehl und Sojamilch wenden.",
            "In der Pfanne goldbraun ausbacken und im Ofen warmhalten.",
        ],
        "kueche": "Chinesisch",
        "gerichtstyp": "Hauptgericht",
        "ernaehrungsziel": ["Low Carb"],
        "hauptzutat": [],
        "zubereitungsart": [],
        "schwierigkeit": "Easy",
    })

    assert recipe["titel"] == "Vegan McChicken"       # site junk stripped
    assert recipe["ernaehrung"] == "Vegan"            # the name is no signal
    assert recipe["kueche"] == "Ostasiatisch"         # "Chinesisch" is retired
    assert recipe["ernaehrungsziel"] == []            # a flour base is not Low Carb
    assert recipe["zubereitungsart"] == ["Ofen", "Pfanne"]
    assert recipe["hauptzutat"]                       # derived from the ingredients
    assert recipe["dauer"] <= sanity.MAX_PLAUSIBLE_MINUTES
    assert recipe["warnungen"]


def test_finalize_leaves_the_diet_open_when_unclear():
    recipe = _finalize({
        "titel": "Pasta",
        "zutaten": ["2 EL Worcestersauce", "400 g Nudeln", "Tomaten"],
        "zubereitung_kurz": ["Kochen"],
        "zubereitung_ausfuehrlich": ["Nudeln kochen."],
    })
    assert recipe["ernaehrung"] == ""
    assert any("Ernaehrung" in w for w in recipe["warnungen"])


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
