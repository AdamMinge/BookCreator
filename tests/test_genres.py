"""Genre and audience guides: what the story writer is told about tone and about its readers."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bookcreator.api.server import create_app
from bookcreator.context import AppContext
from bookcreator.core.models import BookSpec, Character, GenerationSettings, StoryInputs
from bookcreator.presets.loader import list_formats, list_styles
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences
from bookcreator.story.genres import (
    BANDS,
    GENRES,
    Audience,
    audience,
    audience_band,
    audience_guide,
    genre_guide,
    readers,
    story_guide,
)

TOKEN = "t0ken-for-tests"
PORT = 5555
BASE = f"http://127.0.0.1:{PORT}"


def make_spec(audience="", age_range=None, genre="") -> BookSpec:
    fmt = {f.id: f for f in list_formats(Path("/nonexistent"))}["square-picture-book"]
    return BookSpec(
        id="my-book",
        title="Book",
        audience=audience,
        age_range=age_range,
        page_size=fmt.default_page_size,
        story=StoryInputs(premise="A day out", genre=genre),
        characters=[Character(id="max", name="Max")],
        style=list_styles(Path("/nonexistent"))[0],
        format=fmt,
        generation=GenerationSettings(
            text_provider="anthropic", image_provider="local", openai_model="m", local_engine="e"
        ),
    )


# ---------------------------------------------------------------- the field


def test_a_book_saved_before_genres_loads_with_no_genre():
    old = make_spec().model_dump(mode="json")
    del old["story"]["genre"]
    assert BookSpec.model_validate(old).story.genre == ""


def test_the_genre_list_is_the_one_the_design_names_in_its_order():
    assert GENRES == [
        ("bedtime", "Bedtime story"),
        ("fairy-tale", "Fairy tale"),
        ("adventure", "Adventure"),
        ("fantasy", "Fantasy"),
        ("mystery", "Mystery"),
        ("comedy", "Comedy"),
        ("everyday", "Friendship & everyday life"),
        ("sci-fi", "Science fiction"),
        ("drama", "Drama"),
        ("horror", "Horror / spooky"),
        ("romance", "Romance"),
        ("myth", "Myth & legend"),
    ]


# ---------------------------------------------------------------- genre guides


def test_horror_speaks_of_peril_and_atmosphere():
    guide = genre_guide("horror").lower()
    assert "peril" in guide and "atmosphere" in guide


@pytest.mark.parametrize("genre", [g for g, _label in GENRES])
def test_every_genre_has_a_plain_guide_of_four_to_eight_lines(genre):
    lines = genre_guide(genre).splitlines()
    assert 4 <= len(lines) <= 8
    assert "dialogue" in genre_guide(genre).lower()  # each guide says how much talk it wants


@pytest.mark.parametrize("band", BANDS)
def test_every_audience_has_a_guide_of_four_to_eight_lines(band):
    assert 4 <= len(audience_guide(band).splitlines()) <= 8


@pytest.mark.parametrize("band", ["2-4", "5-7", "8-10", "11-13"])
def test_a_childrens_band_asks_for_real_feelings_and_stakes_never_a_naive_story(band):
    guide = audience_guide(band).lower()
    assert "feelings" in guide and "stakes" in guide
    assert "naive" in guide  # said as what to avoid


def test_a_genre_by_its_label_or_in_capitals_is_the_same_genre():
    assert genre_guide("Horror / spooky") == genre_guide("horror")
    assert genre_guide(" FANTASY ") == genre_guide("fantasy")


def test_a_genre_the_app_does_not_know_gets_a_guide_that_names_it():
    guide = genre_guide("Space western")
    assert "Space western" in guide
    assert 4 <= len(guide.splitlines()) <= 8


def test_no_genre_gets_the_childrens_guide_for_children_and_a_general_one_for_adults():
    young, grown = genre_guide("", "5-7"), genre_guide("", "adult")
    assert young and grown and young != grown
    assert "child" in young.lower()


def test_horror_for_young_readers_is_spooky_and_never_gory():
    for band in ("2-4", "5-7", "8-10"):
        guide = story_guide("horror", band).lower()
        assert "spooky" in guide
        assert "gore" not in guide
    assert story_guide("horror", "adult") != story_guide("horror", "5-7")
    assert genre_guide("horror", "11-13") == genre_guide("horror")  # older readers get the real genre


def test_the_whole_guide_ends_by_letting_the_audience_win():
    for band in ("2-4", "adult"):
        assert story_guide("fairy-tale", band).splitlines()[-1] == (
            "If the genre and the audience conflict, the audience wins."
        )


def test_the_whole_guide_carries_the_genre_and_the_audience():
    guide = story_guide("mystery", "teen")
    assert genre_guide("mystery", "teen") in guide
    assert audience_guide("teen") in guide


# ---------------------------------------------------------------- audience bands


@pytest.mark.parametrize(
    ("ages", "band"),
    [((2, 4), "2-4"), ((3, 6), "5-7"), ((6, 7), "5-7"), ((7, 10), "8-10"), ((9, 13), "11-13"),
     ((12, 17), "teen"), ((16, 99), "adult")],
)
def test_the_band_follows_the_middle_reader(ages, band):
    assert audience_band(make_spec(audience="adults", age_range=ages)) == band


@pytest.mark.parametrize(
    ("ages", "expected"),
    [((5, 7), Audience("5-7", "5-7", "children aged 5 to 7")),
     ((11, 13), Audience("11-13", "11-13", "readers aged 11 to 13")),
     ((30, 60), Audience("adult", "adult", "adults")),
     ((5, 12), Audience("8-10", "5-7", "readers aged 5 to 12", (5, 12))),
     ((4, 14), Audience("8-10", "2-4", "readers aged 4 to 14", (4, 14))),
     ((4, 6), Audience("5-7", "2-4", "children aged 4 to 6", (4, 6)))],
)
def test_the_youngest_reader_sets_the_darkness_and_a_wide_range_is_named(ages, expected):
    assert audience(make_spec(age_range=ages)) == expected


@pytest.mark.parametrize("words", ["children", "teenagers", "adults", "my family", ""])
def test_without_ages_the_audience_words_set_band_and_darkness_alike(words):
    band = audience_band(make_spec(audience=words))
    assert audience(make_spec(audience=words)) == Audience(band, band, readers(band))


def test_horror_for_ages_5_to_12_is_spooky_with_the_youngest_readers_darkness():
    a = audience(make_spec(age_range=(5, 12)))
    guide = story_guide("horror", a.band, a.darkness, a.ages)
    assert guide.startswith(genre_guide("horror", "5-7"))  # the spooky guide
    assert "real and threatening" not in guide
    assert "no blood or cruelty" in guide  # the darkness of 5 to 7
    assert "Audience: ages 5 to 12" in guide
    assert "Vocabulary: rich and precise" in guide  # the words of 8 to 10, the middle of the range
    assert 4 <= len(audience_guide(a.band, a.darkness, a.ages).splitlines()) <= 8


def test_horror_for_ages_11_to_13_is_not_turned_down():
    a = audience(make_spec(age_range=(11, 13)))
    assert story_guide("horror", a.band, a.darkness, a.ages) == story_guide("horror", "11-13")
    assert "real and threatening" in story_guide("horror", "11-13")


@pytest.mark.parametrize("band", BANDS)
def test_a_band_with_its_own_darkness_reads_as_before(band):
    assert audience_guide(band, band) == audience_guide(band)
    assert story_guide("horror", band, band) == story_guide("horror", band)


@pytest.mark.parametrize(
    ("audience", "band"),
    [("children", "5-7"), ("Kids who love dogs", "5-7"), ("teenagers", "teen"),
     ("Young adult readers", "teen"), ("adults", "adult"), ("my family", "8-10"), ("", "8-10")],
)
def test_without_ages_the_band_comes_from_the_audience_words(audience, band):
    assert audience_band(make_spec(audience=audience)) == band


# ---------------------------------------------------------------- the API


@pytest.fixture
def ctx(tmp_path):
    config = tmp_path / "config"
    prefs = Preferences(
        text_provider="anthropic",
        books_dir=str(tmp_path / "books"),
        cache_dir=str(tmp_path / "cache"),
    )
    ctx = AppContext(
        config_dir=config, prefs=prefs, library=Library(config), presets_dir=config / "presets"
    )
    yield ctx
    ctx.shutdown()


@pytest.fixture
def client(ctx, tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html></html>")
    with TestClient(create_app(ctx, TOKEN, PORT, web_dist=dist), base_url=BASE) as c:
        c.headers.update({"X-BookCreator-Token": TOKEN})
        yield c


NEW_BOOK = {"title": "My Book", "format_id": "square-picture-book", "style_id": "anime-film"}


def test_a_new_book_takes_its_genre(client, ctx):
    book_id = client.post("/api/books", json={**NEW_BOOK, "genre": "mystery"}).json()["book_id"]
    assert ctx.open_books[book_id].store.spec.story.genre == "mystery"
    other = client.post("/api/books", json={**NEW_BOOK, "title": "Other"}).json()["book_id"]
    assert ctx.open_books[other].store.spec.story.genre == ""


def test_the_settings_save_the_genre_and_the_story_step_keeps_it(client, ctx):
    book_id = client.post("/api/books", json=NEW_BOOK).json()["book_id"]
    response = client.put(f"/api/books/{book_id}/settings", json={"genre": "Space western"})
    assert response.status_code == 200, response.text
    assert response.json()["spec"]["story"]["genre"] == "Space western"
    # the Story step sends its own inputs without the genre: the genre stays
    client.put(f"/api/books/{book_id}/story-inputs", json={"premise": "A cow on Mars"})
    story = ctx.open_books[book_id].store.spec.story
    assert (story.premise, story.genre) == ("A cow on Mars", "Space western")


def test_a_genre_is_at_most_sixty_characters_wherever_it_is_sent(client, ctx):
    long = "x" * 61
    assert client.post("/api/books", json={**NEW_BOOK, "genre": long}).status_code == 422
    book_id = client.post("/api/books", json={**NEW_BOOK, "genre": "y" * 60}).json()["book_id"]
    assert client.put(f"/api/books/{book_id}/settings", json={"genre": long}).status_code == 422
    assert client.put(f"/api/books/{book_id}/story-inputs", json={"premise": "p", "genre": long}).status_code == 422
    assert ctx.open_books[book_id].store.spec.story.genre == "y" * 60
    sent = client.put(f"/api/books/{book_id}/story-inputs", json={"premise": "p", "genre": "drama"})
    assert sent.status_code == 200, sent.text
    assert ctx.open_books[book_id].store.spec.story.genre == "drama"
