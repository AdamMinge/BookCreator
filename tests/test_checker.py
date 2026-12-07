"""The picture checker: the rules that judge its answer, the cast it is judged against, the
engine client that asks the local vision model, and the fake checker of test mode.

No real engine or model is used: a small local HTTP server stands in for Ollama's `/api/chat`.
"""

import base64
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PIL import Image

from bookcreator.core.models import (
    BookSpec,
    CastMember,
    Character,
    GenerationSettings,
    Illustration,
    StoryInputs,
)
from bookcreator.engine.models import MODELS
from bookcreator.images.base import GenerationError
from bookcreator.images.checker import (
    CHECK_PROMPT,
    MAX_PIXELS,
    REPEAT_PENALTY,
    CastEntry,
    CheckResult,
    Figure,
    PictureChecker,
    cast_entries,
    judge,
    parse_answer,
    read_answer,
    species_matches,
)
from bookcreator.presets.loader import list_formats, list_styles
from bookcreator.testing.fake_providers import CHECK_ANSWERS_FILE, fake_checker

WIKA = CastEntry(name="Wika", kind="human", animal_body="real", species="girl")
RUBY = CastEntry(name="Ruby", kind="animal", animal_body="real", species="golden retriever dog")
CAST = [WIKA, RUBY]


def person(**flags) -> Figure:
    return Figure(type="person", species="human", on_four_legs=flags.get("on_four_legs", False),
                  wears_clothes=flags.get("wears_clothes", True), human_face=flags.get("human_face", True))  # fmt: skip


def animal(species: str = "dog", *, on_four_legs=True, wears_clothes=False, human_face=False) -> Figure:
    return Figure(type="animal", species=species, on_four_legs=on_four_legs,
                  wears_clothes=wears_clothes, human_face=human_face)  # fmt: skip


# ------------------------------------------------------------------ judge


def test_one_person_and_a_real_dog_pass():
    assert judge([person(), animal()], CAST) == CheckResult("passed", [])


def test_an_extra_person_fails():
    assert judge([person(), person(), animal()], CAST) == CheckResult("failed", ["1 extra person"])


def test_more_extra_people_are_counted():
    result = judge([person(), person(), person(), animal()], CAST)
    assert result == CheckResult("failed", ["2 extra people"])


@pytest.mark.parametrize(
    "flags",
    [{"wears_clothes": True}, {"human_face": True}, {"on_four_legs": False, "wears_clothes": True}],
)
def test_a_real_animal_drawn_like_a_person_fails(flags):
    assert judge([person(), animal(**flags)], CAST) == CheckResult("failed", ["Ruby looks like a person"])


def test_not_on_four_legs_alone_never_fails():
    """The model reads a sitting or lying dog as not on four legs: the flag is asked, not judged."""
    assert judge([person(), animal(on_four_legs=False)], CAST) == CheckResult("passed", [])


def test_a_missing_animal_and_a_missing_person():
    assert judge([person()], CAST) == CheckResult("failed", ["Ruby is missing"])
    assert judge([animal()], CAST) == CheckResult("failed", ["Wika is missing"])


def test_a_second_animal_of_the_species_is_a_duplicate():
    result = judge([person(), animal(), animal("golden retriever")], CAST)
    assert result == CheckResult("failed", ["A second dog (Ruby appears twice?)"])


def test_other_animals_are_allowed():
    figures = [person(), animal(), animal("robin", on_four_legs=False), animal("deer"), animal("deer")]
    assert judge(figures, CAST) == CheckResult("passed", [])


def test_a_storybook_animal_standing_in_clothes_passes_and_is_not_a_person():
    ruby = CastEntry(name="Ruby", kind="animal", animal_body="storybook",
                     species="golden retriever dog")  # fmt: skip
    upright = Figure(type="animal", species="dog", on_four_legs=False, wears_clothes=True, human_face=False)
    typed_person = Figure(type="person", species="dog", on_four_legs=False, wears_clothes=True, human_face=True)
    assert judge([person(), upright], [WIKA, ruby]) == CheckResult("passed", [])
    assert judge([person(), typed_person], [WIKA, ruby]) == CheckResult("passed", [])


def test_a_real_animal_typed_as_a_person_looks_like_a_person():
    typed_person = Figure(type="person", species="dog", on_four_legs=False, wears_clothes=True, human_face=True)
    assert judge([person(), typed_person], CAST) == CheckResult("failed", ["Ruby looks like a person"])


def test_an_empty_cast_with_a_person():
    assert judge([person()], []) == CheckResult("failed", ["1 extra person"])
    assert judge([animal("robin")], []) == CheckResult("passed", [])


def test_an_unreadable_answer_is_unsure():
    assert judge(None, CAST) == CheckResult("unsure", ["The checker's answer could not be read"])


def test_a_real_bird_is_judged_by_clothes_and_face():
    robin = CastEntry(name="Pip", kind="animal", animal_body="real", species="robin")
    flying = animal("robin", on_four_legs=False)
    assert judge([flying], [robin]) == CheckResult("passed", [])
    assert judge([animal("bird", on_four_legs=False)], [robin]) == CheckResult("passed", [])  # a robin is a bird
    assert judge([animal("robin", on_four_legs=False, wears_clothes=True)], [robin]) == CheckResult(
        "failed", ["Pip looks like a person"]
    )


def test_unknown_flags_are_not_held_against_it():
    unknown = Figure(type="animal", species="dog", on_four_legs=None, wears_clothes=None, human_face=None)
    assert judge([person(), unknown], CAST) == CheckResult("passed", [])


def test_other_figures_are_counted_only():
    robot = Figure(type="other", species="robot", on_four_legs=None, wears_clothes=None, human_face=None)
    bolt = CastEntry(name="Bolt", kind="other", animal_body="real", species="robot")
    assert judge([person(), animal(), robot], [*CAST, bolt]) == CheckResult("passed", [])
    assert judge([person(), animal()], [*CAST, bolt]) == CheckResult("passed", [])


def test_an_other_character_accounts_for_one_figure_of_any_type():
    """A fairy is "other" in the cast, but the model sees a person: she is that person."""
    fairy = CastEntry(name="Fae", kind="other", animal_body="real", species="fairy")
    assert judge([person(), person(), animal()], [WIKA, fairy, RUBY]) == CheckResult("passed", [])
    assert judge([person(), person(), person(), animal()], [WIKA, fairy, RUBY]) == CheckResult(
        "failed", ["1 extra person"]
    )
    robot = Figure(type="other", species="robot", on_four_legs=None, wears_clothes=None, human_face=None)
    bolt = CastEntry(name="Bolt", kind="other", animal_body="real", species="robot")
    # a person left over goes first; then an animal or "other" figure; none left is fine
    assert judge([person(), person(), animal(), robot], [WIKA, bolt, RUBY]) == CheckResult("passed", [])
    assert judge([person(), animal(), animal("fox")], [WIKA, bolt, RUBY]) == CheckResult("passed", [])


def test_two_people_in_the_cast():
    tom = CastEntry(name="Tom", kind="human", animal_body="real", species="boy")
    assert judge([person(), person(), animal()], [WIKA, tom, RUBY]) == CheckResult("passed", [])
    assert judge([animal()], [WIKA, tom, RUBY]) == CheckResult("failed", ["Wika is missing", "Tom is missing"])
    assert judge([person(), animal()], [WIKA, tom, RUBY]) == CheckResult(
        "failed", ["1 of Wika and Tom is missing"]
    )


def test_an_animal_of_unknown_species_needs_only_some_animal():
    blob = CastEntry(name="Blob", kind="animal", animal_body="storybook", species="animal")
    assert judge([animal("creature")], [blob]) == CheckResult("passed", [])
    assert judge([person()], [blob]) == CheckResult("failed", ["1 extra person", "Blob is missing"])


@pytest.mark.parametrize(
    ("figure", "character"),
    [
        ("dog", "golden retriever dog"),
        ("dog", "golden retriever"),
        ("golden retriever", "golden retriever dog"),
        ("puppy", "dog"),
        ("puppies", "dog"),
        ("kitten", "black and white cat"),
        ("bunny", "rabbit"),
        ("guinea pig", "guinea pig"),
        # a young one is its species: the word before it says which
        ("bear", "brown bear cub"),
        ("elephant", "elephant calf"),
        ("zebra", "zebra foal"),
        ("owl", "owl chick"),
        ("baby elephant", "elephant calf"),
        ("dog", "puppy"),
        ("sheep", "lamb"),
        # a class word matches any species of its class
        ("robin", "blue bird"),
        ("bird", "robin"),
        ("small bird", "owl chick"),
        ("goldfish", "fish"),
        ("fish", "clownfish"),
    ],
)
def test_species_match(figure, character):
    assert species_matches(figure, character)


@pytest.mark.parametrize(
    ("figure", "character"),
    [
        ("cat", "golden retriever dog"),
        ("human", "golden retriever dog"),
        ("deer", "dog"),
        ("cow", "elephant calf"),
        ("horse", "zebra foal"),
        ("pig", "guinea pig"),
        ("robin", "goldfish"),
        ("bird", "cat"),
        ("dog", "animal"),
    ],
)
def test_species_mismatch(figure, character):
    assert not species_matches(figure, character)


def test_a_young_animal_character_is_found_by_its_species():
    cub = CastEntry(name="Bruno", kind="animal", animal_body="real", species="brown bear cub")
    assert judge([person(), animal("bear")], [WIKA, cub]) == CheckResult("passed", [])
    assert judge([person(), animal("bear"), animal("bear cub")], [WIKA, cub]) == CheckResult(
        "failed", ["A second bear (Bruno appears twice?)"]
    )


# ------------------------------------------------------------------ parsing


def test_parse_answer_reads_the_figures_and_ignores_the_rest():
    text = 'Here:\n```json\n{"figures": [{"looks": "a dog", "where": "left", "type": "animal", ' \
           '"species": " Dog ", "on_four_legs": "yes", "wears_clothes": false, "human_face": "maybe"},' \
           ' {"type": "ghost"}]}\n```'  # fmt: skip
    assert parse_answer(text) == [
        Figure(type="animal", species="dog", on_four_legs=True, wears_clothes=False, human_face=None)
    ]
    assert parse_answer("[]") == []
    assert parse_answer("no JSON here") is None
    assert parse_answer('{"figures": "none"}') is None
    assert parse_answer('{"figures": [') is None


def test_a_cut_off_answer_keeps_its_complete_figures():
    """A model that loops is cut off mid-answer: the figures written whole before that count."""
    girl = '{"looks": "girl", "where": "left", "type": "person", "species": "human", ' \
           '"on_four_legs": false, "wears_clothes": true, "human_face": true}'
    dog = '{"looks": "dog with a human body", "where": "right", "type": "animal", "species": "dog", ' \
          '"on_four_legs": false, "wears_clothes": true, "human_face": true}'
    cut = f'{{"figures": [{girl}, {dog}, {{"looks": "pine tree", "where": "back'
    figures = parse_answer(cut)
    assert figures == [
        Figure(type="person", species="human", on_four_legs=False, wears_clothes=True, human_face=True),
        Figure(type="animal", species="dog", on_four_legs=False, wears_clothes=True, human_face=True),
    ]
    assert read_answer(cut) == (figures, True)
    assert judge(figures, CAST, cut_off=True) == CheckResult("failed", ["Ruby looks like a person"])
    whole = f'{{"figures": [{girl}, {dog}]}}'
    assert read_answer(whole) == (figures, False)
    assert parse_answer(f'```json\n{{"figures": [\n  {girl},\n  {{"looks"') == figures[:1]  # fences, new lines
    assert parse_answer('{"figures": [{"looks": "pine tree", "where": "back') is None  # nothing whole: unsure
    assert parse_answer('{"figures": [') is None


def test_a_cut_off_answer_fails_only_for_a_character_drawn_like_a_person():
    """The figures after the break are unknown: missing and extra ones say nothing then."""
    cut = CheckResult("unsure", ["The checker's answer was cut off"])
    assert judge([person()], CAST, cut_off=True) == cut  # Ruby may come after the break
    assert judge([person(), person(), animal()], CAST, cut_off=True) == cut  # a loop repeats a figure
    assert judge([person(), animal(), animal()], CAST, cut_off=True) == cut
    assert judge([person(), animal()], CAST, cut_off=True) == CheckResult("passed", [])
    humanised = animal(wears_clothes=True)
    assert judge([humanised], CAST, cut_off=True) == CheckResult("failed", ["Ruby looks like a person"])
    assert judge([person(), humanised, humanised], CAST, cut_off=True) == CheckResult(
        "failed", ["Ruby looks like a person"]
    )


def test_check_judges_a_cut_off_answer_as_cut_off(ollama, tmp_path):
    ollama.content = '{"figures": [{"type": "person", "species": "human", "on_four_legs": false, ' \
                     '"wears_clothes": true, "human_face": true}, {"type": "other", "species": "pine'  # fmt: skip
    result = PictureChecker(StubEngine(ollama.url)).check(_png(tmp_path / "p.png"), CAST)
    assert result == CheckResult("unsure", ["The checker's answer was cut off"])


# ------------------------------------------------------------------ the cast of a picture


def _spec(tmp_path) -> BookSpec:
    fmt = next(f for f in list_formats(tmp_path / "user") if f.kind == "picture_book")
    return BookSpec(
        id="wr", title="Wika i Ruby", page_size=fmt.default_page_size, story=StoryInputs(),
        characters=[
            Character(id="wika", name="Wika", looks="A seven-year-old girl with glasses"),
            Character(id="ruby", name="Ruby", kind="animal", looks="A golden retriever dog with a golden coat"),
            Character(id="pip", name="Pip", kind="animal", animal_body="storybook", looks="A small robin in a scarf"),
            Character(id="leo", name="Leo", kind="animal", description="A small yellow dog"),
        ],
        style=list_styles(tmp_path / "user")[0], format=fmt,
        generation=GenerationSettings(text_provider="anthropic", image_provider="openai",
                                      openai_model="gpt-image-1", local_engine="sdxl"),
    )  # fmt: skip


def test_cast_entries_follow_the_illustration_cast(tmp_path):
    spec = _spec(tmp_path)
    illustration = Illustration(
        id="ill-1", description="A walk", aspect_ratio=1.0,
        cast=[CastMember(character_id=cid, outfit="everyday") for cid in ("ruby", "wika", "pip", "ruby", "leo", "gone")],
    )  # fmt: skip
    assert cast_entries(spec, illustration) == [
        CastEntry(name="Ruby", kind="animal", animal_body="real", species="golden retriever dog"),
        CastEntry(name="Wika", kind="human", animal_body="real", species="girl"),
        CastEntry(name="Pip", kind="animal", animal_body="storybook", species="robin"),
        # no `looks`: what it is comes from the description
        CastEntry(name="Leo", kind="animal", animal_body="real", species="yellow dog"),
    ]


# ------------------------------------------------------------------ the engine client


class FakeOllama:
    """`/api/chat` and `/api/generate` on 127.0.0.1, answering what the test sets."""

    def __init__(self):
        self.requests: list[tuple[str, dict]] = []
        self.status = 200
        self.content = json.dumps({"figures": []})
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                server.requests.append((self.path, body))
                if server.status != 200:
                    data = json.dumps({"error": "something broke"}).encode()
                else:
                    data = json.dumps({"message": {"role": "assistant", "content": server.content}}).encode()
                self.send_response(server.status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, args=(0.02,), daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class StubEngine:
    def __init__(self, url: str | None):
        self.url = url
        self.started = 0

    def ensure_running(self) -> str:
        from bookcreator.engine.runtime import EngineError

        if self.url is None:
            raise EngineError("The local AI engine is not installed.")
        self.started += 1
        return self.url

    def running_url(self) -> str | None:
        return self.url

    def wait_unloaded(self, model=None, timeout=None) -> bool:
        self.waited = [*getattr(self, "waited", []), model]
        return True


@pytest.fixture
def ollama():
    server = FakeOllama()
    yield server
    server.close()


def _png(path, size=(64, 48)):
    Image.new("RGB", size, (200, 120, 40)).save(path)
    return path


def test_check_posts_the_picture_the_prompt_and_the_schema(ollama, tmp_path):
    ollama.content = json.dumps(
        {"figures": [{"looks": "girl", "where": "left", "type": "person", "species": "human",
                      "on_four_legs": False, "wears_clothes": True, "human_face": True},
                     {"looks": "dog", "where": "right", "type": "animal", "species": "golden retriever",
                      "on_four_legs": True, "wears_clothes": False, "human_face": False}]}
    )  # fmt: skip
    picture = _png(tmp_path / "p.png")
    result = PictureChecker(StubEngine(ollama.url)).check(picture, CAST)
    assert result == CheckResult("passed", [])
    (path, body), = ollama.requests
    assert path == "/api/chat"
    assert body["model"] == MODELS["checker"].tag == "qwen3-vl:4b-instruct"
    assert body["stream"] is False
    assert body["options"]["temperature"] == 0
    assert body["options"]["num_predict"] == 600
    assert body["options"]["repeat_penalty"] == REPEAT_PENALTY
    assert body["keep_alive"] == "5m"
    (message,) = body["messages"]
    assert message["role"] == "user" and message["content"] == CHECK_PROMPT
    assert "Report what is really drawn, not what the story should show." in CHECK_PROMPT
    (image,) = message["images"]
    assert Image.open(io.BytesIO(base64.b64decode(image))).size == (64, 48)
    schema = body["format"]
    figure = schema["properties"]["figures"]["items"]
    assert schema["required"] == ["figures"]
    for key in ("type", "species", "on_four_legs", "wears_clothes", "human_face"):
        assert key in figure["properties"] and key in figure["required"]
    assert figure["properties"]["type"]["enum"] == ["person", "animal", "other"]
    assert figure["properties"]["on_four_legs"]["type"] == "boolean"


def test_check_judges_the_answer(ollama, tmp_path):
    ollama.content = json.dumps({"figures": [{"type": "person", "species": "human"}]})
    result = PictureChecker(StubEngine(ollama.url)).check(_png(tmp_path / "p.png"), CAST)
    assert result == CheckResult("failed", ["Ruby is missing"])


def test_a_large_picture_is_made_smaller_first(ollama, tmp_path):
    PictureChecker(StubEngine(ollama.url)).check(_png(tmp_path / "big.png", (2048, 1536)), CAST)
    image = Image.open(io.BytesIO(base64.b64decode(ollama.requests[0][1]["messages"][0]["images"][0])))
    assert image.width * image.height <= MAX_PIXELS == 1024 * 1024
    assert abs(image.width / image.height - 2048 / 1536) < 0.01


def test_a_non_json_answer_is_unsure(ollama, tmp_path):
    ollama.content = "I see a girl and a dog."
    result = PictureChecker(StubEngine(ollama.url)).check(_png(tmp_path / "p.png"), CAST)
    assert result.status == "unsure"


def test_an_http_error_is_a_generation_error(ollama, tmp_path):
    ollama.status = 500
    with pytest.raises(GenerationError) as caught:
        PictureChecker(StubEngine(ollama.url)).check(_png(tmp_path / "p.png"), CAST)
    assert caught.value.kind == "unknown"


def test_no_engine_or_no_connection_is_a_generation_error(tmp_path):
    picture = _png(tmp_path / "p.png")
    with pytest.raises(GenerationError) as caught:
        PictureChecker(StubEngine(None)).check(picture, CAST)
    assert caught.value.kind == "unknown" and "not installed" in caught.value.message
    with pytest.raises(GenerationError) as caught:
        PictureChecker(StubEngine("http://127.0.0.1:9")).check(picture, CAST)
    assert caught.value.kind == "unknown"


def test_release_unloads_the_checker(ollama):
    PictureChecker(StubEngine(ollama.url)).release()
    assert ollama.requests == [("/api/generate", {"model": "qwen3-vl:4b-instruct", "keep_alive": 0})]
    PictureChecker(StubEngine(None)).release()  # no engine running: nothing to do, no error
    PictureChecker(StubEngine("http://127.0.0.1:9")).release()  # never raises


def test_release_waits_until_the_checker_has_left_the_card(ollama):
    engine = StubEngine(ollama.url)
    PictureChecker(engine).release()
    assert engine.waited == ["qwen3-vl:4b-instruct"]  # the picture model loads next
    gone = StubEngine("http://127.0.0.1:9")
    PictureChecker(gone).release()  # the unload could not be asked: nothing to wait for
    assert not hasattr(gone, "waited")


# ------------------------------------------------------------------ the fake checker


def test_fake_checker_passes_by_default(tmp_path):
    checker = fake_checker(None)
    assert checker.check(tmp_path / "images/ill-1/c1.png", CAST) == CheckResult("passed", [])
    checker.release()
    assert [call[0] for call in checker.calls] == ["check", "release"]


def test_fake_checker_answers_per_illustration_and_per_try(tmp_path):
    failed = CheckResult("failed", ["Ruby looks like a person"])
    checker = fake_checker({"ill-1": failed})
    assert checker.check(tmp_path / "images/ill-1/c1.png", CAST) == failed
    assert checker.check(tmp_path / "images/ill-2/c1.png", CAST).status == "passed"
    tries = fake_checker({"ill-1": [failed, CheckResult("passed", [])]})
    assert tries.check(tmp_path / "x.png", CAST, illustration_id="ill-1") == failed
    assert tries.check(tmp_path / "y.png", CAST, illustration_id="ill-1").status == "passed"
    assert tries.check(tmp_path / "z.png", CAST, illustration_id="ill-1").status == "passed"  # the last repeats


def test_fake_checker_reads_the_answers_file(tmp_path):
    answers = tmp_path / CHECK_ANSWERS_FILE
    checker = fake_checker(None, answers_file=answers)
    picture = tmp_path / "images/ill-3/c1.png"
    assert checker.check(tmp_path / "images/ill-2/c1.png", CAST).status == "passed"  # no file yet
    answers.write_text(json.dumps({"ill-3": [{"status": "failed", "problems": ["Wika is missing"]},
                                             {"status": "passed", "problems": []}]}))  # fmt: skip
    assert checker.check(picture, CAST) == CheckResult("failed", ["Wika is missing"])
    assert checker.check(picture, CAST) == CheckResult("passed", [])
    assert CHECK_ANSWERS_FILE == "check-answers.json"


def test_check_and_release_do_not_go_through_the_authors_proxy(ollama, tmp_path, behind_a_proxy):
    ollama.content = json.dumps({"figures": [{"type": "person", "species": "human"}]})
    result = PictureChecker(StubEngine(ollama.url)).check(_png(tmp_path / "p.png"), CAST)
    assert result == CheckResult("failed", ["Ruby is missing"])  # the engine answered, not a proxy
    PictureChecker(StubEngine(ollama.url)).release()
    assert [path for path, _ in ollama.requests] == ["/api/chat", "/api/generate"]
