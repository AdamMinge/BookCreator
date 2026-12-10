"""Who and what matters is read out of the finished story: what is kept, what the author's own
characters get, adding the cards to the book without pictures, writing again, restoring, finding
again and removing."""

import json
import re

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from bookcreator.api.server import create_app
from bookcreator.context import AppContext
from bookcreator.core.models import Beat, CastMember, Character, Line, Outline, OutlineBeat, Place, Target
from bookcreator.settings.library import Library
from bookcreator.settings.prefs import Preferences, new_book_spec
from bookcreator.story import cast
from bookcreator.testing.fake_providers import FakeStoryLLM

TOKEN, PORT, WAIT = "t0ken-for-tests", 5555, 10.0
BASE = f"http://127.0.0.1:{PORT}"


class CastLLM:
    """Gives `found` as the list of who and what matters, and a card to everyone asked about."""

    def __init__(self, characters=(), places=(), fail=False):
        self.characters, self.places, self.fail = list(characters), list(places), fail
        self.asked = []  # the ids of each request for cards

    def complete(self, system, user):
        if self.fail:
            return "I would rather not."
        if "List who and what the pictures of this story" in user:
            return json.dumps({"characters": self.characters, "places": self.places})
        asked = user.split("look the same in every picture:\n", 1)[1].split("\n\n", 1)[0]
        ids = re.findall(r"^- `([^`]+)`: ", asked, re.M)
        self.asked.append(ids)
        card = {"description": "Opis", "looks": "Tall, with a hat", "outfit": "a red coat", "role": "Rola",
                "personality": "Miły", "talks": True}
        return json.dumps({"cards": {i: card for i in ids}})


def who(name, beats, kind="human"):
    return {"name": name, "kind": kind, "beats": [f"b{n}" for n in beats]}


def make_spec(tmp_path, characters=None, places=()):
    spec = new_book_spec(Preferences(), "T", "square-picture-book", "anime-film", tmp_path, content_pages=8)
    spec.characters = [Character(id="max", name="Max")] if characters is None else characters
    spec.places = list(places)
    return spec


def beats_of(n=8, lines=None):
    return [
        Beat(id=f"b{i}", narration=f"Page {i}.", action="They walk", lines=(lines or {}).get(i, []),
             cast=[CastMember(character_id="max", outfit="everyday")])
        for i in range(1, n + 1)
    ]


def find(spec, llm, beats=None, **more):
    beats = beats or beats_of()
    outline = Outline(title_suggestion="T", beats=[OutlineBeat(id=b.id, summary="s") for b in beats], continuity=[])
    return cast.find_cast(spec, outline, beats, llm, **more)


# ------------------------------------------------------------------ what is kept


def test_only_who_and_what_is_on_two_beats_or_more_is_kept_in_story_order(tmp_path):
    llm = CastLLM(
        [who("Old Tom", [5, 6, 7]), who("Krezus", [2, 3], "animal"), who("A postman", [4])],
        [who("The Mill", [6, 7], "place"), who("Red Lamp", [1, 8], "thing"), who("A shop", [3], "place")],
    )
    found = find(make_spec(tmp_path), llm)
    assert [(c.id, c.kind, c.animal_body) for c in found.characters] == [
        ("krezus", "animal", "storybook"), ("old-tom", "human", "real"),
    ]
    assert [(p.name, p.kind, p.description) for p in found.places] == [
        ("Red Lamp", "thing", "Tall, with a hat"), ("The Mill", "place", "Tall, with a hat"),
    ]
    assert found.character_beats["old-tom"] == ["b5", "b6", "b7"] and not found.failed


def test_never_more_than_the_most_seen_few(tmp_path):
    llm = CastLLM([who(f"Person {i}", range(1, i + 1)) for i in range(2, 9)] + [who("Nina", [1, 2, 3])],
                  [who(f"Place {i}", range(1, i + 1), "place") for i in range(2, 9)])
    found = find(make_spec(tmp_path), llm)
    assert len(found.characters) == cast.MAX_CHARACTERS and len(found.places) == cast.MAX_PLACES
    assert "person-2" not in {c.id for c in found.characters} and "person-8" in {c.id for c in found.characters}
    assert all(len(ids) <= cast.CARDS_AT_ONCE for ids in llm.asked)


def test_the_authors_own_and_made_up_beats_are_not_listed_again(tmp_path):
    spec = make_spec(tmp_path, places=[Place(id="mill", name="The Mill")])
    llm = CastLLM([who("max", [1, 2]), {"name": "Ghost", "beats": ["b1", "b99"]}, "nonsense", {"name": 3}],
                  [who("the mill", [1, 2], "place")])
    found = find(spec, llm)
    assert found.characters == [] and found.places == []


def test_the_writers_own_word_on_who_is_in_a_beat_counts_too(tmp_path):
    llm = CastLLM([who("Krezus", [3], "animal")])
    found = find(make_spec(tmp_path), llm, others={"b6": ["Krezus"]})
    assert found.character_beats == {"krezus": ["b3", "b6"]}


def test_a_speaker_always_gets_a_card(tmp_path):
    beats = beats_of(lines={4: [Line(speaker="captain-io", text="Ahoy!")]})
    found = find(make_spec(tmp_path), CastLLM(), beats, speakers={"captain-io": "Captain Io"})
    assert [(c.id, c.name) for c in found.characters] == [("captain-io", "Captain Io")]
    failed = find(make_spec(tmp_path), CastLLM(fail=True), beats, speakers={"captain-io": "Captain Io"})
    assert failed.failed and [(c.id, c.looks) for c in failed.characters] == [("captain-io", "")]


def test_a_story_without_any_character_keeps_its_most_seen_one(tmp_path):
    found = find(make_spec(tmp_path, characters=[]), CastLLM([who("Ala", [2]), who("Ola", [])]))
    assert [c.name for c in found.characters] == ["Ala"]


def test_only_empty_fields_of_the_authors_characters_are_filled(tmp_path):
    spec = make_spec(tmp_path, characters=[
        Character(id="max", name="Max", description="Mine", outfits={"everyday": ""}),
        Character(id="zo", name="Zo", description="Hers", looks="Short"),
        Character(id="ada", name="Ada", photos=["photos/ada/1.png"]),
        Character(id="ben", name="Ben"),
    ])
    llm = CastLLM()
    found = find(spec, llm, fill={"max", "zo", "ada"})
    assert llm.asked == [["max"]]
    assert found.filled == {
        "max": {"looks": "Tall, with a hat", "role": "Rola", "personality": "Miły", "outfits": {"everyday": "a red coat"}}
    }


def test_names_are_asked_for_in_the_books_language(tmp_path):
    asked = {}
    for language in ("pl", "en"):
        spec = make_spec(tmp_path)
        spec.language = language
        asked[language] = cast._list_prompt(spec, "story", [])
    assert "its name in Polish" in asked["pl"] and "never the English words" in asked["pl"]
    assert "its name as the story's own text calls it" in asked["en"] and "English" not in asked["en"]


# ------------------------------------------------------------------- in the book


@pytest.fixture
def ctx(tmp_path):
    config = tmp_path / "config"
    prefs = Preferences(books_dir=str(tmp_path / "books"), cache_dir=str(tmp_path / "cache"), default_page_text="short")
    ctx = AppContext(config_dir=config, prefs=prefs, library=Library(config), presets_dir=config / "presets")
    ctx.writer = FakeStoryLLM()
    ctx.text_factory = lambda spec: ctx.writer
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


class BookOf:
    """One book over the API."""

    def __init__(self, client, ctx, pages=4):
        self.client, self.ctx = client, ctx
        made = client.post("/api/books", json={"title": "B", "format_id": "square-picture-book", "style_id": "anime-film",
                                               "content_pages": pages})
        self.base = f"/api/books/{made.json()['book_id']}"
        self.id = made.json()["book_id"]
        self.ok("post", "characters", json={"name": "Max", "description": "A brave boy"})

    @property
    def store(self):
        return self.ctx.open_books[self.id].store

    def ok(self, method, tail, **more):
        response = getattr(self.client, method)(f"{self.base}/{tail}", **more)
        assert response.status_code == 200, response.text
        assert self.ctx.open_books[self.id].queue.wait_idle(WAIT)
        return response.json()

    def write(self, pages=False):
        self.ok("post", "story/outline")
        self.ok("post", "story/write")
        if pages:
            self.ok("post", "plan/generate")

    def names(self):
        return [c.name for c in self.store.spec.characters], [p.name for p in self.store.spec.places]


@pytest.fixture
def book(client, ctx):
    return BookOf(client, ctx)


class WithoutTheOwl(FakeStoryLLM):
    """The next story: nobody new is in it."""

    def complete(self, system, user):
        if "List who and what the pictures of this story" in user:
            return json.dumps({"characters": [], "places": []})
        return super().complete(system, user)


def test_a_written_story_brings_its_cast_as_cards_without_pictures(book):
    book.write()
    assert book.names() == (["Max", "Hoot"], ["Sunny Meadow"])
    max_, hoot = book.store.spec.characters
    assert max_.description == "A brave boy" and max_.looks and hoot.looks and hoot.animal_body == "storybook"
    assert book.store.all_candidates() == []
    story = book.store.current_story()
    assert [any(m.character_id == "hoot" for m in b.cast) for b in story.beats] == [False, True, False, True]
    assert all(b.places == ["sunny-meadow"] for b in story.beats)
    assert [c.id for c in story.found_characters] == ["hoot"] and not story.cast_not_found


def test_pages_planned_from_the_story_show_the_found_cast(book):
    book.write(pages=True)
    plan = book.store.current_plan()
    scenes = [i for i in plan.illustrations if i.kind == "scene"]
    assert any(m.character_id == "hoot" for i in scenes for m in i.cast)
    assert any("sunny-meadow" in i.places for i in scenes)


def test_a_new_story_takes_untouched_cards_away_and_keeps_changed_ones(book):
    book.write()
    book.ok("put", "places/sunny-meadow", json={"description": "The author's own meadow"})
    book.ctx.writer = WithoutTheOwl()
    book.write()
    assert book.names() == (["Max"], ["Sunny Meadow"])
    assert book.store.spec.places[0].description == "The author's own meadow"


def test_writing_again_does_not_make_the_same_cards_twice(book):
    book.write()
    book.write()
    assert book.names() == (["Max", "Hoot"], ["Sunny Meadow"])


def test_restoring_an_earlier_story_brings_its_cards_back(book):
    book.write()
    first = book.store.state.current["story"]
    book.ctx.writer = WithoutTheOwl()
    book.write()
    assert book.names() == (["Max"], [])
    book.ok("post", "story/restore", json={"rev": first})
    assert book.names() == (["Max", "Hoot"], ["Sunny Meadow"])


def test_a_story_is_kept_when_its_cast_cannot_be_read(book):
    class Mute(FakeStoryLLM):
        def complete(self, system, user):
            return "No." if "List who and what the pictures" in user else super().complete(system, user)

    book.ctx.writer = Mute()
    book.write()
    story = book.store.current_story()
    assert len(story.beats) == 4 and story.cast_not_found and book.names() == (["Max"], [])
    book.ctx.writer = FakeStoryLLM()
    book.ok("post", "story/cast")
    assert book.names() == (["Max", "Hoot"], ["Sunny Meadow"])
    assert not book.store.current_story().cast_not_found


def test_finding_again_puts_the_new_ones_only_in_pictures_not_made_yet(book, tmp_path):
    book.ctx.writer = WithoutTheOwl()
    book.write(pages=True)
    made, unmade = [p.panels[0].illustration_id for p in book.store.current_plan().pages][1::2]
    picture = tmp_path / "made.png"
    Image.new("RGB", (64, 64)).save(picture)
    book.store.add_candidate(Target(kind="illustration", id=made), picture, {})
    book.ctx.writer = FakeStoryLLM()
    book.ok("post", "story/cast")
    shown = {i.id: {m.character_id for m in i.cast} for i in book.store.current_plan().illustrations}
    assert "hoot" in shown[unmade] and "hoot" not in shown[made]


def test_finding_needs_a_story(book):
    response = book.client.post(f"{book.base}/story/cast")
    assert response.status_code == 409 and response.json()["code"] == "no_story"


def test_removing_everywhere_takes_it_out_of_story_and_pictures_without_changing_words(book):
    book.write(pages=True)
    words = [b.narration for b in book.store.current_story().beats]
    assert book.client.delete(f"{book.base}/characters/hoot").status_code == 409
    book.ok("delete", "characters/hoot?everywhere=true")
    book.ok("delete", "places/sunny-meadow?everywhere=true")
    assert book.names() == (["Max"], [])
    story, plan = book.store.current_story(), book.store.current_plan()
    assert [b.narration for b in story.beats] == words
    assert all(not b.places and [m.character_id for m in b.cast] == ["max"] for b in story.beats)
    assert all(not i.places and all(m.character_id == "max" for m in i.cast) for i in plan.illustrations)


def test_a_character_with_lines_cannot_be_removed_everywhere(book):
    book.write()
    story = book.store.current_story().model_copy(deep=True)
    story.beats[1].lines = [Line(speaker="hoot", text="Hoo!")]
    book.store.save_revision("story", story)
    response = book.client.delete(f"{book.base}/characters/hoot?everywhere=true")
    assert response.status_code == 409 and response.json()["code"] == "speaks"
    assert book.names()[0] == ["Max", "Hoot"]
