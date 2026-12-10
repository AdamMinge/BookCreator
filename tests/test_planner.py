import json
import logging
import re

import pytest

from bookcreator.core.models import (
    Beat,
    CastMember,
    Character,
    Line,
    Outline,
    OutlineBeat,
    Place,
    StoryDraft,
)
from bookcreator.core.validate import speaker_problems, validate_plan
from bookcreator.settings.prefs import Preferences, new_book_spec
from bookcreator.story.capacity import page_word_capacity, panel_bubble_budget
from bookcreator.story.planner import (
    CHUNK_BEATS,
    DIALOGUE_LINES,
    LINE_BREAK_WORDS,
    PLAN_CHUNK_PAGES,
    PlanningError,
    ask_json,
    chunk_beats,
    default_bubbles,
    generate_outline,
    group_beats,
    plan_pages,
    suggest_missing_characters,
    word_targets,
    write_story,
    write_story_with_others,
)
from bookcreator.testing.fakes import ScriptedLLM, ScriptExhausted

def outline_reply(n):
    return json.dumps({"title_suggestion": "T", "beats": [{"id": f"b{i}", "summary": "s"} for i in range(1, n + 1)],
                       "continuity": []})


OUTLINE = outline_reply(16)  # enough beats for every book the outline tests make


def make_spec(tmp_path, format_id="square-picture-book", pages=12, **overrides):
    overrides.setdefault("page_text", "short")  # pages with more text: tests/test_page_text.py
    return new_book_spec(
        Preferences(text_provider="anthropic"),
        "Moon Trip",
        format_id,
        "anime-film",
        tmp_path,
        content_pages=pages,
        characters=[
            Character(id="max", name="Max", description="a boy", outfits={"everyday": "", "pj": "pyjamas"}),
            Character(id="zo", name="Zo", kind="animal", description="a cat"),
        ],
        **overrides,
    )


def make_draft(n, lines=False):
    ids = [f"b{i + 1}" for i in range(n)]
    return StoryDraft(
        outline=Outline(
            title_suggestion="Suggested", beats=[OutlineBeat(id=i, summary="s") for i in ids], continuity=[]
        ),
        beats=[
            Beat(
                id=i,
                narration=f"Narration {i}",
                lines=[Line(speaker="max", text=f"Hi {i}"), Line(speaker="zo", text=f"Yo {i}")] if lines else [],
                action="a",
                location="moon",
                cast=[{"character_id": "max", "outfit": "everyday"}],
            )
            for i in ids
        ],
    )


def illustration(cast=("max",)):
    return {"description": "a scene", "cast": [{"character_id": c, "outfit": "everyday"} for c in cast]}


def part_reply(panels_per_page, cast=("max",), template=None):
    """A part of the page plan: one page per entry of `panels_per_page`, with that many pictures."""
    pages = []
    for n in panels_per_page:
        page = {"panels": [illustration(cast) for _ in range(n)]}
        if template:
            page["template"] = template
        pages.append(page)
    return json.dumps({"pages": pages})


def covers_reply(back=False, cast=("max",)):
    reply = {"cover": illustration(cast)}
    if back:
        reply["back_cover"] = illustration(cast)
    return json.dumps(reply)


def plan_replies(spec, draft, cast=("max",), template=None):
    """Valid answers to every part of the page plan of `draft`, then to the covers."""
    groups = group_beats(spec, [b.id for b in draft.beats])
    parts = [groups[i : i + PLAN_CHUNK_PAGES] for i in range(0, len(groups), PLAN_CHUNK_PAGES)]
    replies = [part_reply([len(page) for page in part], cast, template) for part in parts]
    return replies + [covers_reply(spec.format.front_matter.back_cover, cast)]


# Enough words that a beat is not sent back for being short (a page of the test books asks for 44-67).
PAD = " " + " ".join(["word"] * 44)


def story_reply(n, speaker=None, extra=None):
    """A story of `n` beats; with `speaker`, each beat has a line of theirs (a comic's)."""
    beats = [
        {
            "id": f"b{i + 1}",
            "narration": f"N{i + 1}{PAD}",
            "lines": [{"speaker": speaker, "text": "hello"}] if speaker else [],
            "action": "a boy walks",
            "location": "moon",
            "cast": [{"character_id": "max"}],
        }
        for i in range(n)
    ]
    reply = {"beats": beats}
    if extra:
        reply.update(extra)
    return json.dumps(reply)


# ------------------------------------------------------------------- ask_json


def test_ask_json_extracts_fenced_and_embedded_json():
    llm = ScriptedLLM(['Sure!\n```json\n{"a": 1}\n```\nDone.'])
    assert ask_json(llm, "s", "p", lambda o: o["a"]) == 1
    llm = ScriptedLLM(['Here you go: {"a": {"b": 2}} hope it helps'])
    assert ask_json(llm, "s", "p", lambda o: o["a"]["b"]) == 2


def test_ask_json_gives_up_after_attempts():
    llm = ScriptedLLM(["x", "y", "z", "never used"])
    with pytest.raises(PlanningError, match="no JSON"):
        ask_json(llm, "s", "p", lambda o: o)
    assert len(llm.calls) == 3


class LoopingLLM(ScriptedLLM):
    """Answers with the replies in order; a reply that is an exception is raised instead."""

    def complete(self, system, user):
        reply = super().complete(system, user)
        if isinstance(reply, Exception):
            raise reply
        return reply


def test_ask_json_asks_again_after_an_answer_the_engine_stopped_for_repeating():
    from bookcreator.text.base import BadAnswer

    llm = LoopingLLM([BadAnswer("The story model repeated itself until the engine stopped it."), '{"a": 1}'])
    assert ask_json(llm, "s", "p", lambda o: o["a"]) == 1
    assert len(llm.calls) == 2
    assert "repeated itself" in llm.calls[1][1]  # the second ask says why the first was not used
    llm = LoopingLLM([BadAnswer("looped")] * 3)
    with pytest.raises(PlanningError, match="looped"):
        ask_json(llm, "s", "p", lambda o: o)


def test_ask_json_does_not_retry_other_text_errors():
    from bookcreator.text.base import TextError

    llm = LoopingLLM([TextError("The story model's answer was cut off."), '{"a": 1}'])
    with pytest.raises(TextError, match="cut off"):
        ask_json(llm, "s", "p", lambda o: o)
    assert len(llm.calls) == 1


def test_ask_json_checks_for_a_stop_before_every_try():
    from bookcreator.text.base import RunHooks, run_hooks

    class Stopped(Exception):
        pass

    llm = ScriptedLLM(["x", '{"a": 1}'])
    checks: list[int] = []

    def checkpoint():
        checks.append(len(llm.calls))
        if len(llm.calls) == 1:
            raise Stopped  # the run was cancelled while the first answer came back

    with run_hooks(RunHooks(checkpoint=checkpoint)), pytest.raises(Stopped):
        ask_json(llm, "s", "p", lambda o: o["a"])
    assert checks == [0, 1] and len(llm.calls) == 1  # no second request


def test_scripted_llm_runs_out_clearly():
    llm = ScriptedLLM(["a"])
    llm.complete("s", "u")
    with pytest.raises(ScriptExhausted):
        llm.complete("s", "u")


# -------------------------------------------------------------------- outline


def test_outline_retry_after_malformed_json(tmp_path):
    spec = make_spec(tmp_path)
    llm = ScriptedLLM(["nope", OUTLINE])
    outline = generate_outline(spec, llm)
    assert outline.title_suggestion == "T" and [b.id for b in outline.beats] == [f"b{i}" for i in range(1, 17)]
    assert len(llm.calls) == 2
    assert "rejected" in llm.calls[1][1]


def test_a_comic_outline_asks_for_about_two_and_a_half_beats_a_page_within_its_range(tmp_path):
    for pages, wanted in ((16, "about 40 beats (between 16 and 64"), (1, "about 2 beats (between 1 and 4"),
                          (30, "about 75 beats (between 30 and 120")):
        llm = ScriptedLLM([outline_reply(2 * pages)])
        generate_outline(make_spec(tmp_path, format_id="a4-comic", pages=pages), llm)
        assert wanted in llm.calls[0][1]
    spec = make_spec(tmp_path, format_id="a4-comic", pages=4)
    spec.format.comic.panels_min = 3  # 12 to 16 beats: 10 is too few, so 12
    llm = ScriptedLLM([outline_reply(12)])
    generate_outline(spec, llm)
    assert "about 12 beats (between 12 and 16" in llm.calls[0][1]


def test_a_comic_outline_outside_its_range_is_sent_back_naming_the_count(tmp_path):
    spec = make_spec(tmp_path, format_id="a4-comic", pages=16)
    llm = ScriptedLLM([outline_reply(14), outline_reply(70), outline_reply(40)])
    outline = generate_outline(spec, llm)
    assert len(outline.beats) == 40 and len(llm.calls) == 3
    assert "the outline has 14 beats; write between 16 and 64" in llm.calls[1][1]
    assert "the outline has 70 beats; write between 16 and 64" in llm.calls[2][1]


def test_a_picture_book_outline_with_fewer_beats_than_pages_is_sent_back(tmp_path):
    spec = make_spec(tmp_path, pages=12)
    llm = ScriptedLLM([outline_reply(10), outline_reply(15)])
    outline = generate_outline(spec, llm)
    assert len(outline.beats) == 15  # more beats than pages is fine: consecutive beats share a page
    assert "the outline has 10 beats; write at least 12, one for each page" in llm.calls[1][1]
    assert "about 12 beats (at least 12" in llm.calls[0][1]


def test_outline_prompt_carries_the_book(tmp_path):
    spec = make_spec(tmp_path, language="pl")
    spec.story.premise = "A boy flies to the moon"
    spec.story.must_include = ["a red balloon"]
    spec.story.avoid = ["spiders"]
    spec.audience = "toddlers"
    llm = ScriptedLLM([OUTLINE])
    generate_outline(spec, llm)
    system, user = llm.calls[0]
    text = system + user
    for needle in ("A boy flies to the moon", "a red balloon", "spiders", "toddlers", "Polish (pl)",
                   "max", "pyjamas", "12", "picture_book"):
        assert needle in text
    assert "English" in text


def test_outline_rejects_duplicate_beat_ids(tmp_path):
    spec = make_spec(tmp_path)
    bad = '{"title_suggestion":"T","beats":[{"id":"b1","summary":"s"},{"id":"b1","summary":"t"}],"continuity":[]}'
    with pytest.raises(PlanningError, match="duplicate"):
        generate_outline(spec, ScriptedLLM([bad, bad, bad]))


# ---------------------------------------------------------------------- story


def test_write_story_follows_outline_and_defaults_outfits(tmp_path):
    spec = make_spec(tmp_path)
    outline = make_draft(2).outline
    draft = write_story(spec, outline, ScriptedLLM([story_reply(2)]))
    assert [b.id for b in draft.beats] == ["b1", "b2"]
    assert draft.outline == outline
    assert draft.beats[0].cast[0].outfit == "everyday"


def test_write_story_rejects_a_narrator_with_lines_and_wrong_beats(tmp_path):
    spec = make_spec(tmp_path, format_id="a4-comic", pages=1)
    outline = make_draft(2).outline
    llm = ScriptedLLM([story_reply(2, speaker="Narrator"), story_reply(1), story_reply(2, speaker="max")])
    draft = write_story(spec, outline, llm)
    assert len(draft.beats) == 2 and len(llm.calls) == 3
    assert "Narrator is no character" in llm.calls[1][1] and "rejected" in llm.calls[1][1]


def test_others_in_the_story_are_named_by_beat_and_never_added(tmp_path):
    spec = make_spec(tmp_path)
    reply = json.loads(story_reply(2))
    reply["beats"][0]["others"] = ["Fox", "Max", "Everyone"]  # max is declared, and everyone is nobody
    reply["beats"][1]["others"] = [{"name": "Grandma Rose"}]
    reply["beats"][1]["cast"].append({"character_id": "grandma-rose"})
    result = write_story_with_others(spec, make_draft(2).outline, ScriptedLLM([json.dumps(reply)]))
    assert result.others == {"b1": ["Fox"], "b2": ["Grandma Rose"]}
    assert [c.id for c in spec.characters] == ["max", "zo"]
    assert [c.character_id for c in result.draft.beats[1].cast] == ["max"]


def test_suggest_missing_characters(tmp_path):
    spec = make_spec(tmp_path)
    draft = make_draft(2, lines=True)
    assert suggest_missing_characters(spec, draft) == []
    draft.beats[0].lines.append(Line(speaker="fox", text="x"))
    draft.beats[1].cast.append(CastMember(character_id="owl", outfit="everyday"))
    draft.beats[1].lines.append(Line(speaker="fox", text="y"))
    assert suggest_missing_characters(spec, draft) == ["fox", "owl"]


# ---------------------------------------------------------------------- pages


def comic_spec(tmp_path, pages, panels=(1, 4)):
    spec = make_spec(tmp_path, format_id="a4-comic", pages=pages)
    spec.format.comic.panels_min, spec.format.comic.panels_max = panels
    return spec


def flat(groups):
    return [beat for page in groups for panel in page for beat in panel]


def test_group_beats_puts_one_beat_on_each_picture_book_page(tmp_path):
    spec = make_spec(tmp_path, pages=4)
    assert group_beats(spec, ids(1, 4)) == [[["b1"]], [["b2"]], [["b3"]], [["b4"]]]


def test_group_beats_lets_consecutive_beats_share_a_picture_book_page(tmp_path):
    spec = make_spec(tmp_path, pages=4)
    groups = group_beats(spec, ids(1, 6))
    assert len(groups) == 4 and all(len(page) == 1 for page in groups)
    assert flat(groups) == ids(1, 6)  # in story order, every beat once
    assert sorted(len(page[0]) for page in groups) == [1, 1, 2, 2]


def test_a_picture_book_with_fewer_beats_than_pages_gets_wordless_pages_between_its_beats(tmp_path):
    groups = group_beats(make_spec(tmp_path, pages=12), ids(1, 8))
    assert len(groups) == 12 and all(len(page) == 1 for page in groups)
    assert flat(groups) == ids(1, 8)  # every beat once, in order
    wordless = [n for n, page in enumerate(groups, start=1) if page == [[]]]
    assert wordless == [2, 5, 8, 11]  # spread between the beats: never before the first, the last on the last page
    assert group_beats(make_spec(tmp_path, pages=4), ids(1, 1)) == [[["b1"]], [[]], [[]], [[]]]


@pytest.mark.parametrize("pages,beats", [(16, 40), (16, 64), (16, 16), (5, 13), (3, 7), (1, 3)])
def test_group_beats_spreads_a_comic_evenly_one_beat_a_panel(tmp_path, pages, beats):
    spec = comic_spec(tmp_path, pages)
    groups = group_beats(spec, ids(1, beats))
    assert len(groups) == pages
    counts = [len(page) for page in groups]
    assert all(1 <= n <= 4 for n in counts) and max(counts) - min(counts) <= 1
    assert sum(counts) == beats
    assert all(len(panel) == 1 for page in groups for panel in page)
    assert flat(groups) == ids(1, beats)


def test_group_beats_spreads_the_fuller_comic_pages_through_the_book(tmp_path):
    groups = group_beats(comic_spec(tmp_path, 16), ids(1, 40))
    assert [len(page) for page in groups] == [2, 3] * 8


def test_group_beats_puts_consecutive_beats_on_a_panel_when_a_comic_has_too_many(tmp_path):
    groups = group_beats(comic_spec(tmp_path, 2, panels=(1, 2)), ids(1, 6))
    assert [len(page) for page in groups] == [2, 2]
    assert flat(groups) == ids(1, 6)
    assert sorted(len(panel) for page in groups for panel in page) == [1, 1, 2, 2]


def test_group_beats_lets_a_comic_beat_span_panels_when_there_are_too_few(tmp_path):
    groups = group_beats(comic_spec(tmp_path, 2, panels=(2, 4)), ids(1, 3))
    assert groups == [[["b1"], ["b1"]], [["b2"], ["b3"]]]


def test_group_beats_uses_only_the_panel_counts_the_format_has(tmp_path):
    spec = comic_spec(tmp_path, 4)
    spec.format.templates = ["comic_2", "comic_4"]
    groups = group_beats(spec, ids(1, 12))
    assert sorted(len(page) for page in groups) == [2, 2, 4, 4]
    assert flat(groups) == ids(1, 12)


def test_a_picture_book_is_planned_a_few_pages_at_a_time(tmp_path):
    spec = make_spec(tmp_path, pages=12)
    draft = make_draft(12)
    llm = ScriptedLLM(plan_replies(spec, draft))
    seen = []
    plan = plan_pages(spec, draft, llm, progress=lambda n, m: seen.append((n, m)))
    assert PLAN_CHUNK_PAGES == 4
    assert len(llm.calls) == 4 and seen == [(1, 4), (2, 4), (3, 4), (4, 4)]
    assert len(plan.pages) == 12 and validate_plan(spec, draft, plan) == []
    assert all(p.template == "image_above_text" for p in plan.pages)  # the first choice, when none is given
    assert plan.pages[0].panels[0].narration == "Narration b1"
    assert [p.panels[0].beat_ids for p in plan.pages] == [[f"b{i}"] for i in range(1, 13)]
    for part, (first, last) in enumerate(((1, 4), (5, 8), (9, 12)), start=1):
        user = llm.calls[part - 1][1]
        assert f"Plan part {part} of 3 of the pages of this book: pages {first} to {last} of 12." in user
        listed = re.findall(r"^Page (\d+):", user, re.M)
        assert listed == [str(n) for n in range(first, last + 1)]
        shown = re.findall(r"shows (b\d+)", user)
        assert shown == [f"b{n}" for n in range(first, last + 1)]  # its own beats only
    assert "Plan the covers of this book" in llm.calls[3][1]


def test_each_part_carries_the_previous_picture_for_continuity(tmp_path):
    spec = make_spec(tmp_path, pages=8)
    draft = make_draft(8)
    first = json.loads(part_reply([1, 1, 1, 1]))
    first["pages"][3]["panels"][0]["description"] = "Max under the old oak at dusk, rain falling"
    llm = ScriptedLLM([json.dumps(first), part_reply([1] * 4), covers_reply()])
    plan_pages(spec, draft, llm)
    assert "This part opens the book." in llm.calls[0][1]
    assert "The picture just before this part (page 4): Max under the old oak at dusk, rain falling" in llm.calls[1][1]
    assert "place, time of day, weather and light" in llm.calls[1][1]


def test_a_picture_book_page_chooses_its_template_but_never_a_spread(tmp_path):
    spec = make_spec(tmp_path, pages=2)
    draft = make_draft(2)
    reply = json.loads(part_reply([1, 1]))
    reply["pages"][1]["template"] = "full_page_caption"
    llm = ScriptedLLM([json.dumps(reply), covers_reply()])
    plan = plan_pages(spec, draft, llm)
    assert [p.template for p in plan.pages] == ["image_above_text", "full_page_caption"]
    user = llm.calls[0][1]
    assert "- `image_beside_text`" in user and "- `spread`" not in user
    assert '"template"' in user
    bad = json.loads(part_reply([1, 1]))
    bad["pages"][0]["template"] = "spread"
    llm = ScriptedLLM([json.dumps(bad), json.dumps(reply), covers_reply()])
    plan_pages(spec, draft, llm)
    assert "page 1: template spread is not one of image_above_text, image_beside_text, full_page_caption" in llm.calls[1][1]


def test_a_comic_page_has_its_template_set_in_code_and_is_not_asked_for_one(tmp_path):
    spec = make_spec(tmp_path, format_id="a4-comic", pages=2)
    draft = make_draft(5, lines=True)
    llm = ScriptedLLM(plan_replies(spec, draft, cast=("max", "zo")))
    plan = plan_pages(spec, draft, llm)
    assert [p.template for p in plan.pages] == ["comic_2", "comic_3"]
    user = llm.calls[0][1]
    assert '"template"' not in user and "choose" not in user.lower()
    assert "Page 1: 2 panels, template comic_2" in user and "Page 2: 3 panels, template comic_3" in user
    assert validate_plan(spec, draft, plan) == []
    for page in plan.pages:
        for panel in page.panels:
            assert len(panel.bubbles) == len(panel.lines) == 2
            for i, bubble in enumerate(panel.bubbles):
                assert bubble.line_index == i
                assert bubble.x + bubble.w <= 1 and bubble.y + bubble.h <= 1


def test_a_part_with_the_wrong_pages_or_panels_is_asked_again_alone(tmp_path):
    spec = make_spec(tmp_path, pages=8)
    draft = make_draft(8)
    llm = ScriptedLLM([part_reply([1] * 4), part_reply([1] * 3), part_reply([1, 2, 1, 1]), part_reply([1] * 4),
                       covers_reply()])
    plan = plan_pages(spec, draft, llm)
    assert len(plan.pages) == 8 and len(llm.calls) == 5
    assert "Plan part 2 of 2" in llm.calls[2][1] and "exactly 4 pages (pages 5 to 8), got 3" in llm.calls[2][1]
    assert "Plan part 2 of 2" in llm.calls[3][1] and "page 6 needs exactly 1 panel, got 2" in llm.calls[3][1]


def test_a_rule_error_in_one_part_resends_only_that_part(tmp_path):
    spec = make_spec(tmp_path, pages=8)
    draft = make_draft(8)
    llm = ScriptedLLM([part_reply([1] * 4), part_reply([1] * 4, cast=("ghost",)), part_reply([1] * 4),
                       covers_reply()])
    plan = plan_pages(spec, draft, llm)
    assert validate_plan(spec, draft, plan) == []
    assert len(llm.calls) == 4
    assert "Plan part 2 of 2" in llm.calls[2][1] and "illustration ill-5-1: unknown character ghost" in llm.calls[2][1]


def test_the_covers_come_last_in_a_small_request(tmp_path):
    spec = make_spec(tmp_path, pages=8)
    spec.format.front_matter.back_cover = True
    draft = make_draft(8)
    draft.outline.premise_line = "Max wants to reach the moon before dawn."
    llm = ScriptedLLM([part_reply([1] * 4), part_reply([1] * 4), covers_reply(), covers_reply(back=True)])
    plan = plan_pages(spec, draft, llm)
    assert [i.kind for i in plan.illustrations if i.kind != "scene"] == ["cover", "back_cover"]
    covers = llm.calls[2][1]
    assert "Plan the covers of this book" in covers and "back cover" in covers
    assert "Max wants to reach the moon before dawn." in covers
    assert "Narration b1" not in covers  # the story in short, not the written beats
    assert len(covers) < len(llm.calls[0][1])
    assert "back_cover" in llm.calls[3][1] and "rejected" in llm.calls[3][1]


def test_a_stopped_plan_asks_nothing_more(tmp_path):
    class Stop(Exception):
        pass

    def progress(part, parts):
        if part == 2:
            raise Stop

    spec = make_spec(tmp_path, pages=8)
    draft = make_draft(8)
    llm = ScriptedLLM(plan_replies(spec, draft))
    with pytest.raises(Stop):
        plan_pages(spec, draft, llm, progress=progress)
    assert len(llm.calls) == 1


def test_a_sixty_four_beat_comic_plan_asks_nothing_over_six_thousand_tokens(tmp_path):
    spec = make_spec(tmp_path, format_id="a4-comic", pages=16)
    spec.places = [Place(id="forest", name="The old forest", description="Tall pines, moss and a narrow path")]
    for c in spec.characters:
        c.personality = "brave, curious and a little stubborn, with a dry sense of humour"
        c.looks = "a long description of how this character looks, " * 4
    words = "słowo " * 14
    beats = [
        Beat(id=f"b{i}", narration=f"Narracja {i}: {words}", action="Max and Zo walk through the forest " * 3,
             location="the old forest near the village", time="dusk",
             lines=[Line(speaker="max" if n % 2 else "zo", text=f"Kwestia {n}: {words}") for n in range(4)],
             cast=[{"character_id": "max", "outfit": "everyday"}, {"character_id": "zo", "outfit": "everyday"}],
             places=["forest"])
        for i in range(1, 65)
    ]
    outline = Outline(title_suggestion="T", premise_line="Max i Zo szukają drogi do domu przez stary las.",
                      beats=[OutlineBeat(id=b.id, summary=f"Streszczenie {b.id}: {words}") for b in beats], continuity=[])
    draft = StoryDraft(outline=outline, beats=beats)
    llm = ScriptedLLM(plan_replies(spec, draft, cast=("max", "zo")))
    plan = plan_pages(spec, draft, llm)
    assert len(plan.pages) == 16 and all(p.template == "comic_4" for p in plan.pages)
    assert len(llm.calls) == 5  # four parts of four pages, and the covers
    largest = max(len(system) + len(user) for system, user in llm.calls)
    assert largest / 4 < 6000, largest / 4


def test_plan_bubbles_take_the_shape_of_their_panel(tmp_path):
    from bookcreator.story.capacity import panel_shape

    spec = make_spec(tmp_path, format_id="a4-comic", pages=1)
    draft = make_draft(2)
    draft.beats[0].lines = [Line(speaker="max", text=f"Line {i}") for i in range(6)]
    plan = plan_pages(spec, draft, ScriptedLLM(plan_replies(spec, draft)))
    assert plan.pages[0].template == "comic_2"
    panel = plan.pages[0].panels[0]
    shape = panel_shape(spec, "comic_2", 0)
    assert panel.bubbles == default_bubbles(panel.id, panel.lines, bool(panel.narration), aspect=shape)
    assert panel.bubbles != default_bubbles(panel.id, panel.lines, bool(panel.narration))  # a wide panel: narrower bubbles


def test_many_lines_keep_bubbles_inside_the_panel(tmp_path):
    spec = make_spec(tmp_path, format_id="a4-comic", pages=1)
    draft = make_draft(1)
    draft.beats[0].lines = [Line(speaker="max", text=str(i)) for i in range(12)]
    plan = plan_pages(spec, draft, ScriptedLLM(plan_replies(spec, draft)))
    assert plan.pages[0].template == "comic_1"
    bubbles = plan.pages[0].panels[0].bubbles
    assert len(bubbles) == 12
    assert all(b.y + b.h <= 1 + 1e-9 for b in bubbles)


def test_picture_book_panels_have_no_bubbles(tmp_path):
    spec = make_spec(tmp_path, pages=1)
    draft = make_draft(1, lines=True)
    plan = plan_pages(spec, draft, ScriptedLLM(plan_replies(spec, draft)))
    assert plan.pages[0].panels[0].bubbles == []
    assert len(plan.pages[0].panels[0].lines) == 2


def test_plan_adds_cover_not_counted(tmp_path):
    spec = make_spec(tmp_path, pages=2)
    draft = make_draft(2)
    plan = plan_pages(spec, draft, ScriptedLLM(plan_replies(spec, draft)))
    covers = [i for i in plan.illustrations if i.kind == "cover"]
    assert len(covers) == 1 and covers[0].id == "cover"
    assert len(plan.pages) == 2
    used = {panel.illustration_id for page in plan.pages for panel in page.panels}
    assert "cover" not in used
    assert not [i for i in plan.illustrations if i.kind == "back_cover"]
    assert validate_plan(spec, draft, plan) == []


def test_unknown_character_rejected_then_reported(tmp_path):
    spec = make_spec(tmp_path, pages=1)
    draft = make_draft(1)
    bad = part_reply([1], cast=("ghost",))
    llm = ScriptedLLM([bad, bad, bad])
    with pytest.raises(PlanningError, match="ghost"):
        plan_pages(spec, draft, llm)
    assert len(llm.calls) == 3
    assert "ghost" in llm.calls[1][1]


def test_draft_with_undeclared_character_fails_without_asking_the_llm(tmp_path):
    spec = make_spec(tmp_path, pages=1)
    draft = make_draft(1, lines=True)
    draft.beats[0].lines.append(Line(speaker="fox", text="x"))
    llm = ScriptedLLM([])
    with pytest.raises(PlanningError, match="fox"):
        plan_pages(spec, draft, llm)
    assert llm.calls == []


def test_title_not_overwritten(tmp_path):
    spec = make_spec(tmp_path)
    before = spec.model_dump()
    outline = generate_outline(spec, ScriptedLLM([OUTLINE]))
    assert outline.title_suggestion == "T"
    assert spec.title == "Moon Trip"
    draft = write_story(spec, make_draft(1).outline, ScriptedLLM([story_reply(1)]))
    one = make_spec(tmp_path, pages=1)
    plan_pages(one, draft, ScriptedLLM(plan_replies(one, draft)))
    assert spec.model_dump() == before


def test_prompts_state_the_language_and_artwork_rules(tmp_path):
    spec = make_spec(tmp_path, pages=1, language="de")
    draft = make_draft(1)
    llm = ScriptedLLM(plan_replies(spec, draft))
    plan_pages(spec, draft, llm)
    for system, user in llm.calls:
        text = system + user
        assert "English" in text
        assert "no text" in text.lower() or "no letters" in text.lower()
    assert "image_above_text" in llm.calls[0][1]
    llm = ScriptedLLM([story_reply(1)])
    write_story(spec, draft.outline, llm)
    text = llm.calls[0][0] + llm.calls[0][1]
    assert "German (de)" in text and "max" in text and "declared" in text


def test_language_is_named_with_its_code_and_falls_back_to_the_code(tmp_path):
    for code, expected in (("pl", "Polish (pl)"), ("pt-BR", "Portuguese (pt-BR)"), ("zz", "zz")):
        llm = ScriptedLLM([OUTLINE])
        generate_outline(make_spec(tmp_path, language=code), llm)
        text = "".join(llm.calls[0])
        assert f"Book language: {expected}\n" in text


# ------------------------------------------------------------- places and things


def spec_with_places(tmp_path, pages=3, **overrides):
    spec = make_spec(tmp_path, pages=pages, **overrides)
    spec.places = [
        Place(id="garden", name="Grandma's garden", description="A green lawn with an apple tree"),
        Place(id="teddy", name="Teddy", kind="thing", description="A brown bear with one ear"),
    ]
    return spec


def tagged_story(*per_beat, speaker="max"):
    beats = [
        {
            "id": f"b{i + 1}", "narration": f"N{i + 1}{PAD}", "lines": [], "action": "a boy walks",
            "location": "somewhere", "cast": [{"character_id": speaker}], "places": list(tags),
        }
        for i, tags in enumerate(per_beat)
    ]
    return json.dumps({"beats": beats})


def test_writer_tags_beats_with_declared_places_and_refuses_unknown(tmp_path):
    spec = spec_with_places(tmp_path)
    outline = make_draft(3).outline
    llm = ScriptedLLM([
        tagged_story(["garden"], ["shed"], []),  # a shed nobody declared
        tagged_story(["garden"], ["teddy", "garden"], []),
    ])
    draft = write_story(spec, outline, llm)
    assert [b.places for b in draft.beats] == [["garden"], ["teddy", "garden"], []]
    assert len(llm.calls) == 2
    feedback = llm.calls[1][1]
    assert "rejected" in feedback and "beat b2: unknown place or thing shed" in feedback

    system, user = llm.calls[0]
    assert "Declared places and things" in user
    assert "id `garden`: Grandma's garden, place; looks: A green lawn with an apple tree" in user
    assert "id `teddy`: Teddy, thing; looks: A brown bear with one ear" in user
    assert "`places`" in user and "never invent" in user.lower()


def test_writer_refuses_a_character_id_as_a_place(tmp_path):
    spec = spec_with_places(tmp_path)
    llm = ScriptedLLM([tagged_story(["max"]), tagged_story(["garden"])])
    draft = write_story(spec, make_draft(1).outline, llm)
    assert draft.beats[0].places == ["garden"]
    assert "unknown place or thing max" in llm.calls[1][1]


def test_writer_without_places_does_not_mention_them(tmp_path):
    spec = make_spec(tmp_path)
    llm = ScriptedLLM([story_reply(1)])
    write_story(spec, make_draft(1).outline, llm)
    assert "Declared places" not in llm.calls[0][1]
    assert "`places`" not in llm.calls[0][1]


def plan_reply(*extras, cover=None):
    """A part of one-panel pages: each entry is the extra keys of that page's picture."""
    pages = [{"panels": [{"description": f"Scene {n}", **extra}]} for n, extra in enumerate(extras, 1)]
    return json.dumps({"pages": pages})


def plan_covers(cover=None):
    return json.dumps({"cover": cover or {"description": "The cover", "cast": []}})


def test_planner_defaults_picture_places_to_its_beats(tmp_path):
    spec = spec_with_places(tmp_path)
    draft = make_draft(3)
    draft.beats[0].places = ["teddy", "garden"]
    draft.beats[1].places = ["garden"]
    llm = ScriptedLLM([plan_reply({}, {}, {}), plan_covers()])
    plan = plan_pages(spec, draft, llm)
    scenes = [i for i in plan.illustrations if i.kind == "scene"]
    assert [i.places for i in scenes] == [["teddy", "garden"], ["garden"], []]
    assert [i.places for i in plan.illustrations if i.kind == "cover"] == [[]]
    assert validate_plan(spec, draft, plan) == []
    user = llm.calls[0][1]
    assert "Declared places and things" in user and "id `teddy`" in user
    assert user.count('"places"') >= 2  # the beats that have places say so; the answer shape asks for them


def test_cover_answer_shape_shows_places_only_when_the_book_has_them(tmp_path):
    spec = spec_with_places(tmp_path, pages=1)
    draft = make_draft(1)
    llm = ScriptedLLM([plan_reply({}), plan_covers()])
    plan_pages(spec, draft, llm)
    assert '"cover": {"description": "...", "cast": [], "places": []}' in llm.calls[1][1]
    plain = make_spec(tmp_path, pages=1)
    llm = ScriptedLLM([plan_reply({}), plan_covers()])
    plan_pages(plain, make_draft(1), llm)
    assert '"cover": {"description": "...", "cast": []}' in llm.calls[1][1]
    assert all('"places"' not in user for _system, user in llm.calls)


def test_a_panel_of_several_beats_takes_the_places_of_all_in_order_of_first_appearance(tmp_path):
    spec = spec_with_places(tmp_path, pages=1)
    draft = make_draft(3)
    draft.beats[0].places = ["garden"]
    draft.beats[1].places = ["teddy", "garden"]
    reply = json.dumps({"pages": [{"panels": [{"description": "All three"}]}]})
    plan = plan_pages(spec, draft, ScriptedLLM([reply, plan_covers({"description": "c"})]))
    assert plan.pages[0].panels[0].beat_ids == ["b1", "b2", "b3"]
    assert plan.illustrations[0].places == ["garden", "teddy"]


def test_the_model_may_override_a_pictures_places_and_unknown_ones_are_refused(tmp_path):
    spec = spec_with_places(tmp_path)
    draft = make_draft(3)
    draft.beats[0].places = ["garden"]
    good = plan_reply({"places": ["teddy"]}, {"places": []}, {})
    bad = plan_reply({"places": ["shed"]}, {}, {})
    llm = ScriptedLLM([bad, good, plan_covers({"description": "c", "places": ["garden"]})])
    plan = plan_pages(spec, draft, llm)
    scenes = [i for i in plan.illustrations if i.kind == "scene"]
    assert [i.places for i in scenes] == [["teddy"], [], []]  # its own list wins, even an empty one
    assert [i.places for i in plan.illustrations if i.kind == "cover"] == [["garden"]]
    assert "illustration ill-1-1: unknown place or thing shed" in llm.calls[1][1]


def test_planning_refuses_a_story_whose_beats_name_an_undeclared_place(tmp_path):
    spec = spec_with_places(tmp_path)
    draft = make_draft(3)
    draft.beats[1].places = ["shed"]
    with pytest.raises(PlanningError, match="beat b2: unknown place or thing shed"):
        plan_pages(spec, draft, ScriptedLLM([]))


def test_the_beat_summary_in_the_plan_prompt_says_places_only_when_there_are_some(tmp_path):
    spec = spec_with_places(tmp_path)
    draft = make_draft(3)
    draft.beats[0].places = ["garden"]
    llm = ScriptedLLM([plan_reply({}, {}, {}), plan_covers()])
    plan_pages(spec, draft, llm)
    summaries = llm.calls[0][1].split("Page 1:")[1].split("Answer with")[0]
    assert summaries.count('"places"') == 1


# ---------------------------------------------------- speakers, names and continuity


def test_story_rejects_a_speaker_outside_the_beat_cast(tmp_path):
    spec = make_spec(tmp_path, format_id="a4-comic", pages=1)
    outline = make_draft(1).outline
    llm = ScriptedLLM([story_reply(1, speaker="zo"), story_reply(1, speaker="max")])  # zo talks, but only max is there
    draft = write_story(spec, outline, llm)
    assert [line.speaker for line in draft.beats[0].lines] == ["max"]
    assert len(llm.calls) == 2
    feedback = llm.calls[1][1]
    assert "rejected" in feedback and "beat b1: zo speaks but is not in the beat's cast" in feedback


def test_comic_prompt_keeps_voices_from_outside_the_scene_in_the_narration(tmp_path):
    llm = ScriptedLLM([story_reply(1)])
    write_story(make_spec(tmp_path, format_id="a4-comic", pages=1), make_draft(1).outline, llm)
    assert (
        "A line's speaker must be in the beat's `cast` or `others`. A voice from outside the scene (a phone, a shout "
        "from another room) is narration, not a line." in llm.calls[0][1]
    )


def plan_prompt_of(spec, draft):
    llm = ScriptedLLM(plan_replies(spec, draft))
    plan_pages(spec, draft, llm)
    return llm.calls[0][1]


def test_plan_adds_missing_speakers_to_the_picture_cast(tmp_path):
    spec = make_spec(tmp_path, pages=1)
    zo = spec.characters[1]
    zo.outfits = {"everyday": "", "coat": "a red coat"}
    zo.default_outfit = "coat"
    draft = make_draft(1, lines=True)  # max and zo speak
    plan = plan_pages(spec, draft, ScriptedLLM(plan_replies(spec, draft)))  # the picture shows max only
    [scene] = [i for i in plan.illustrations if i.kind == "scene"]
    assert [(m.character_id, m.outfit) for m in scene.cast] == [("max", "everyday"), ("zo", "coat")]
    assert speaker_problems(plan) == []
    assert validate_plan(spec, draft, plan) == []


def test_a_comic_beat_over_two_panels_adds_its_speakers_to_the_panel_that_shows_its_words(tmp_path):
    spec = comic_spec(tmp_path, 1, panels=(2, 4))  # one beat, two panels at least: b1 spans both
    draft = make_draft(1, lines=True)
    reply = {"pages": [{"panels": [illustration(("max",)), illustration(())]}]}
    plan = plan_pages(spec, draft, ScriptedLLM([json.dumps(reply), covers_reply()]))
    assert [p.beat_ids for p in plan.pages[0].panels] == [["b1"], ["b1"]]
    assert "shows b1 again" in plan_prompt_of(spec, draft)
    casts = [[m.character_id for m in i.cast] for i in plan.illustrations if i.kind == "scene"]
    assert casts == [["max", "zo"], []]  # the second panel shows the action only, no words


def test_plan_prompt_asks_for_names_poses_and_continuity(tmp_path):
    spec = make_spec(tmp_path, pages=1)
    spec.characters[1].looks = "A small tabby cat with white paws"
    llm = ScriptedLLM(plan_replies(spec, make_draft(1)))
    plan_pages(spec, make_draft(1), llm)
    user = llm.calls[0][1]
    assert (
        'Name each character with what it is on first mention ("Zo the cat"), give each visible character a '
        "pose that suits its body (a real animal moves like that animal), and state the place, time of day, "
        "weather and light, kept the same as the previous picture unless the story moves on." in user
    )
    for needle in ("name each character with what it is", "pose that suits its body", "place, time of day, weather and light"):
        assert needle in user.lower()
    assert "naming characters by their ids" not in user


def test_plan_prompt_says_which_animals_are_real(tmp_path):
    spec = make_spec(tmp_path, pages=1)
    spec.characters.append(Character(id="bun", name="Bun", kind="animal", animal_body="storybook",
                                     looks="A white rabbit in a blue waistcoat"))
    llm = ScriptedLLM(plan_replies(spec, make_draft(1)))
    plan_pages(spec, make_draft(1), llm)
    rows = {line.split("`")[1]: line for line in llm.calls[0][1].splitlines() if line.startswith("- id `")}
    assert "body: a real animal" in rows["zo"]
    assert "body: a storybook animal" in rows["bun"] and "real animal" not in rows["bun"]
    assert "body:" not in rows["max"]


def test_plan_prompt_example_without_an_animal_in_the_book(tmp_path):
    spec = make_spec(tmp_path, pages=1)
    spec.characters = spec.characters[:1]  # max only
    llm = ScriptedLLM(plan_replies(spec, make_draft(1)))
    plan_pages(spec, make_draft(1), llm)
    assert 'on first mention ("Ruby the dog")' in llm.calls[0][1]


def test_speaker_problems_lists_invisible_speakers(tmp_path):
    spec = make_spec(tmp_path, pages=1)
    draft = make_draft(1, lines=True)
    plan = plan_pages(spec, draft, ScriptedLLM(plan_replies(spec, draft)))
    plan.illustrations[0].cast = [CastMember(character_id="max", outfit="everyday")]  # zo taken out of the picture
    panel = plan.pages[0].panels[0].id
    assert speaker_problems(plan) == [f"panel {panel}: zo speaks but is not in the picture"]
    plan.pages[0].panels[0].lines.append(Line(speaker="zo", text="again"))
    assert speaker_problems(plan) == [f"panel {panel}: zo speaks but is not in the picture"]  # once per speaker


def test_old_plan_with_invisible_speaker_still_validates(tmp_path):
    spec = make_spec(tmp_path, pages=1)
    draft = make_draft(1, lines=True)
    plan = plan_pages(spec, draft, ScriptedLLM(plan_replies(spec, draft)))
    plan.illustrations[0].cast = []
    assert len(speaker_problems(plan)) == 2
    assert validate_plan(spec, draft, plan) == []


# ------------------------------------------------- structured outlines (story writing design §2)


def test_outline_prompt_asks_for_a_real_shape(tmp_path):
    llm = ScriptedLLM([OUTLINE])
    generate_outline(make_spec(tmp_path), llm)
    user = llm.calls[0][1]
    for needle in ("`premise_line`", '"Want: ..."', '"Obstacle: ..."', '"Stakes: ..."', "turning points",
                   "`setups`", "pay off later", '"setup_beat"', '"payoff_beat"', '"Change: ..."', "never naive"):
        assert needle in user, needle
    assert '"Subplot: ..."' not in user  # 12 pages: no room for a subplot


def test_a_longer_book_gets_a_subplot(tmp_path):
    for spec, wanted in (
        (make_spec(tmp_path, pages=15), False),
        (make_spec(tmp_path, pages=16), True),
        (make_spec(tmp_path, format_id="a4-comic", pages=11), False),  # 11 to 44 beats: about 27
        (make_spec(tmp_path, format_id="a4-comic", pages=12), True),  # 12 to 48 beats: about 30
    ):
        llm = ScriptedLLM([OUTLINE])
        generate_outline(spec, llm)
        assert ('"Subplot: ..."' in llm.calls[0][1]) is wanted, (spec.format.kind, spec.content_pages)


def test_the_outline_keeps_its_shape_and_drops_setups_that_do_not_fit(tmp_path):
    reply = json.dumps({
        "title_suggestion": "T", "premise_line": "Max wants the moon.", "arc": ["Want: the moon", "Change: patience"],
        "setups": [
            {"setup_beat": "b1", "payoff_beat": "b3", "what": "a red balloon"},
            {"setup_beat": "b3", "payoff_beat": "b1", "what": "backwards"},
            {"setup_beat": "b1", "payoff_beat": "b9", "what": "no such beat"},
            "not a setup",
        ],
        "beats": [{"id": f"b{i}", "summary": "s"} for i in (1, 2, 3)], "continuity": [],
        "subplot": "a key a smaller model added",
    })
    outline = generate_outline(make_spec(tmp_path, pages=3), ScriptedLLM([reply]))
    assert outline.premise_line == "Max wants the moon."
    assert outline.arc == ["Want: the moon", "Change: patience"]
    assert [(s.setup_beat, s.payoff_beat, s.what) for s in outline.setups] == [("b1", "b3", "a red balloon")]


def test_an_outline_saved_before_its_shape_was_asked_for_loads():
    old = {"title_suggestion": "T", "beats": [{"id": "b1", "summary": "s"}], "continuity": []}
    outline = Outline.model_validate(old)
    assert (outline.premise_line, outline.arc, outline.setups) == ("", [], [])
    StoryDraft.model_validate({"outline": old, "beats": []})


# --------------------------------------------------------------- genre and audience


def test_the_writer_is_an_author_of_the_books_genre_for_its_readers(tmp_path):
    spec = make_spec(tmp_path, age_range=(30, 60))
    spec.story.genre = "horror"
    llm = ScriptedLLM([OUTLINE, story_reply(1)])
    generate_outline(spec, llm)
    write_story(spec, make_draft(1).outline, llm)
    for system, user in llm.calls:
        assert "an author of horror for adults" in system
        assert "children" not in system.lower() and "editor" not in system
        assert "Genre: Horror / spooky" in user
        assert "If the genre and the audience conflict, the audience wins." in user

    young = make_spec(tmp_path, age_range=(4, 6))
    young.story.genre = "horror"
    llm = ScriptedLLM([OUTLINE])
    generate_outline(young, llm)
    system, user = llm.calls[0]
    assert "an author of spooky stories for children aged 4 to 6" in system  # the real range, wider than a band
    assert "spooky" in user and "dread" not in user  # the audience wins over the genre


def test_a_wide_age_range_takes_its_darkness_from_the_youngest_reader(tmp_path):
    spec = make_spec(tmp_path, age_range=(5, 12))
    spec.story.genre = "horror"
    llm = ScriptedLLM([OUTLINE])
    generate_outline(spec, llm)
    system, user = llm.calls[0]
    assert "an author of spooky stories for readers aged 5 to 12" in system
    assert "aged 11 to 13" not in system and "aged 8 to 10" not in system
    assert "spooky" in user and "dread" not in user and "real and threatening" not in user
    assert "no blood or cruelty" in user  # the 5-7 darkness
    assert "written for readers aged 5 to 12" in user

    older = make_spec(tmp_path, age_range=(11, 13))
    older.story.genre = "horror"
    llm = ScriptedLLM([OUTLINE])
    generate_outline(older, llm)
    system, user = llm.calls[0]
    assert "an author of horror for readers aged 11 to 13" in system
    assert "real and threatening" in user and "Genre: spooky story" not in user


# ------------------------------------------------------- chunked writing with word targets


def beats_reply(ids, words=45, speaker="max", lines=0):
    """A valid answer for these beat ids, each `words` words long (narration and lines together)."""
    beats = []
    for beat_id in ids:
        said = [{"speaker": speaker, "text": "hello"}] * lines
        narration = " ".join([f"{beat_id}text"] + ["word"] * (words - 1 - lines))  # never "b1" alone: a beat id
        beats.append({"id": beat_id, "narration": narration, "lines": said, "action": "a boy walks",
                      "location": "moon", "cast": [{"character_id": "max"}]})
    return json.dumps({"beats": beats})


def ids(a, b):
    return [f"b{i}" for i in range(a, b + 1)]


def test_a_twelve_beat_picture_book_is_written_in_three_parts_of_four(tmp_path):
    spec = make_spec(tmp_path)
    outline = make_draft(12).outline
    llm = ScriptedLLM([beats_reply(ids(1, 4)), beats_reply(ids(5, 8)), beats_reply(ids(9, 12))])
    seen = []
    draft = write_story_with_others(spec, outline, llm, progress=lambda n, m: seen.append((n, m))).draft
    assert [b.id for b in draft.beats] == ids(1, 12)
    assert len(llm.calls) == 3 and seen == [(1, 3), (2, 3), (3, 3)]
    assert CHUNK_BEATS == 4 and chunk_beats(spec) == 4
    for part, (first, last) in enumerate(((1, 4), (5, 8), (9, 12)), start=1):
        user = llm.calls[part - 1][1]
        assert f"Write part {part} of 3 of the story script" in user
        assert f'exactly the beats {json.dumps(ids(first, last))}' in user
    second = llm.calls[1][1]
    so_far = second.split("The story so far, in short")[1].split(":\n", 1)[1].split("The last beat written")[0]
    rows = so_far.strip().splitlines()
    assert [line.split(":")[0] for line in rows if line.startswith("- ")] == ["- b1", "- b2", "- b3", "- b4"]
    # each written beat but the last (shown in full) also says how its text begins
    assert rows[:2] == ["- b1: s", "  Written: b1text word word word word word word word word word word word word "
                        "word word word word word word word word word word word word …"]
    assert sum(line.startswith("  Written:") for line in rows) == 3
    assert "The last beat written (b4), in full:\nNarration: b4text word" in second
    assert "The story so far" not in llm.calls[0][1]


def test_a_rule_error_in_one_part_resends_only_that_part(tmp_path):
    spec = make_spec(tmp_path)
    outline = make_draft(12).outline
    llm = ScriptedLLM([
        beats_reply(ids(1, 4)), beats_reply(ids(5, 8)),
        beats_reply(ids(9, 12)).replace('"character_id": "max"', '"character_id": "max", "outfit": "armour"'), beats_reply(ids(9, 12)),
    ])
    draft = write_story(spec, outline, llm)
    assert [b.id for b in draft.beats] == ids(1, 12)
    assert len(llm.calls) == 4
    resent = llm.calls[3][1]
    assert "Write part 3 of 3" in resent and "rejected" in resent and "unknown outfit armour" in resent


def test_a_story_part_that_never_works_names_its_part_and_beats(tmp_path):
    spec = make_spec(tmp_path, pages=16)
    outline = make_draft(16).outline
    llm = ScriptedLLM([beats_reply(ids(1, 4)), beats_reply(ids(5, 8))] + ["no json here"] * 3)
    with pytest.raises(PlanningError, match=r"^Part 3 of 4 \(b9–b12\): the model's answer was not usable after 3 tries: "):
        write_story(spec, outline, llm)
    assert len(llm.calls) == 5  # three tries of part 3, then nothing more


def test_a_part_with_wrong_ids_is_refused(tmp_path):
    spec = make_spec(tmp_path)
    llm = ScriptedLLM([beats_reply(["b1", "b3"]), beats_reply(ids(1, 2))])
    draft = write_story(spec, make_draft(2).outline, llm)
    assert [b.id for b in draft.beats] == ["b1", "b2"]
    assert "exactly the ids ['b1', 'b2']" in llm.calls[1][1]


def test_every_beat_is_asked_for_its_word_range(tmp_path):
    spec = make_spec(tmp_path)
    outline = make_draft(12).outline
    targets = word_targets(spec, outline)
    low, high = targets["b1"]
    assert set(targets) == set(ids(1, 12)) and all(t == (low, high) for t in targets.values())
    llm = ScriptedLLM([beats_reply(ids(1, 4)), beats_reply(ids(5, 8)), beats_reply(ids(9, 12))])
    write_story(spec, outline, llm)
    for beat_id in ids(1, 4):
        assert f"- {beat_id}, about 4–5 sentences ({low}–{high} words).\n  {LABEL}: s" in llm.calls[0][1]


def test_a_picture_book_page_aims_for_most_of_its_text_box_less_room_for_dialogue(tmp_path):
    spec = make_spec(tmp_path)
    capacity = page_word_capacity(spec, spec.format.templates[0])
    room = capacity - DIALOGUE_LINES * LINE_BREAK_WORDS
    assert word_targets(spec, make_draft(12).outline)["b1"] == (round(room * 0.6), round(room * 0.9))
    # twice the beats: each has half a page
    half = capacity / 2 - DIALOGUE_LINES * LINE_BREAK_WORDS
    assert word_targets(spec, make_draft(24).outline)["b1"] == (round(half * 0.6), round(half * 0.9))
    # a small text box still asks for 15 words
    spec.format.typography.body_pt = 30
    assert word_targets(spec, make_draft(12).outline)["b1"] == (15, 15)
    # but never more than a tiny one holds
    spec.format.typography.body_pt = 40
    tiny = page_word_capacity(spec, spec.format.templates[0])
    assert tiny < 15 and word_targets(spec, make_draft(12).outline)["b1"] == (tiny, tiny)


def test_a_crowded_picture_book_page_never_asks_a_beat_for_more_than_its_share_holds(tmp_path):
    spec = make_spec(tmp_path, pages=2)  # twelve beats on two pages: six share each text box
    outline = make_draft(12).outline
    capacity = page_word_capacity(spec, spec.format.templates[0]) / 6
    assert capacity < 15  # less than the usual least a page is asked for
    targets = word_targets(spec, outline)
    assert all(low <= high <= int(capacity) for low, high in targets.values())
    assert targets["b1"] == (int(capacity), int(capacity))
    # a beat written at its high target, with no lines, is not sent back as too long
    llm = ScriptedLLM([beats_reply(ids(1, 4), words=int(capacity), lines=0), beats_reply(ids(5, 8), words=int(capacity), lines=0),
                       beats_reply(ids(9, 12), words=int(capacity), lines=0)])
    write_story(spec, outline, llm)
    assert len(llm.calls) == 3


def test_a_comic_beat_aims_for_its_panels_bubbles_not_the_panels_whole_capacity(tmp_path):
    spec = make_spec(tmp_path, format_id="a4-comic", pages=4)
    assert chunk_beats(spec) == 2
    one_panel = word_targets(spec, make_draft(4).outline)["b1"]  # one beat per page: comic_1
    bubbles, _words = panel_bubble_budget(spec, "comic_1", 0)
    ceiling = min(bubbles * 15, page_word_capacity(spec, "comic_1", 0))  # bubbles of 15 words on average
    assert one_panel == (round(ceiling * 0.4), round(ceiling * 0.8))
    assert ceiling < page_word_capacity(spec, "comic_1", 0)  # the bubbles, not the whole panel
    four = word_targets(spec, make_draft(16).outline)["b1"]  # four beats per page: comic_4
    smallest = min(min(panel_bubble_budget(spec, "comic_4", i)[0] * 15, page_word_capacity(spec, "comic_4", i))
                   for i in range(4))
    assert four == (round(smallest * 0.4), round(smallest * 0.8)) and four[1] < one_panel[1]


def longer_reply(words, start="Longer"):
    return json.dumps({"narration": " ".join([start] + ["word"] * (words - 1))})


def test_a_short_page_is_made_longer_on_its_own_at_most_twice(tmp_path):
    spec = make_spec(tmp_path)
    outline = make_draft(4).outline
    low, high = word_targets(spec, outline)["b4"]
    short = json.loads(beats_reply(ids(1, 4)))
    short["beats"][3]["narration"] = "Only a few words here, eleven in all, far too short."
    llm = ScriptedLLM([json.dumps(short), longer_reply(25), longer_reply(30, "Best")])
    draft = write_story(spec, outline, llm)
    assert len(llm.calls) == 3  # the part, then two requests for page 4 alone
    ask = llm.calls[1][1]
    assert "Make one page of this picture book longer" in ask and "Only a few words here" in ask
    assert "b1text" not in ask and "b3text" in ask  # the page before it is shown, the others are not
    assert f"It must have {low} to {high} words" in ask and "\n" + "Longer word" not in ask
    assert "Longer word" in llm.calls[2][1]  # the second starts from the longest so far
    assert draft.beats[3].narration.startswith("Best word")  # still short, and kept


def test_a_longer_page_that_is_not_longer_or_does_not_fit_is_not_used(tmp_path):
    spec = make_spec(tmp_path)
    low, _high = word_targets(spec, make_draft(1).outline)["b1"]
    first = beats_reply(["b1"], words=20)
    huge = longer_reply(page_word_capacity(spec, "small_image_text") * 3)
    llm = ScriptedLLM([first, longer_reply(12), huge])
    draft = write_story(spec, make_draft(1).outline, llm)
    assert len(llm.calls) == 3 and draft.beats[0].narration == json.loads(first)["beats"][0]["narration"]
    assert "not longer than it was" in llm.calls[2][1]
    llm = ScriptedLLM([first, longer_reply(low)])
    assert write_story(spec, make_draft(1).outline, llm).beats[0].narration.startswith("Longer")
    assert len(llm.calls) == 2  # long enough: not asked again


def test_a_beat_too_long_for_its_page_is_sent_back_and_the_better_answer_kept(tmp_path):
    spec = make_spec(tmp_path)
    outline = make_draft(1).outline
    capacity = page_word_capacity(spec, spec.format.templates[0])
    llm = ScriptedLLM([beats_reply(["b1"], words=capacity + 1), beats_reply(["b1"], words=50)])
    draft = write_story(spec, outline, llm)
    assert len(llm.calls) == 2 and f"beat b1 is {capacity + 1} words" in llm.calls[1][1]
    assert len(draft.beats[0].narration.split()) == 50


def test_a_failed_length_retry_keeps_the_first_answer(tmp_path):
    spec = make_spec(tmp_path)
    first = beats_reply(["b1"], words=5)
    llm = ScriptedLLM([first, "not json", "still not json"])
    draft = write_story(spec, make_draft(1).outline, llm)
    assert len(llm.calls) == 3 and draft.beats[0].narration == json.loads(first)["beats"][0]["narration"]


def test_picture_book_prompt_welcomes_dialogue_and_natural_language(tmp_path):
    spec = make_spec(tmp_path, language="pl")
    llm = ScriptedLLM([beats_reply(["b1"])])
    write_story(spec, make_draft(1).outline, llm)
    user = llm.calls[0][1]
    assert "sparingly" not in user
    assert "write the conversation inside `narration`" in user and "— Chodź — powiedział Max." in user
    assert "`lines`" not in user and "Never write a speaker's name with a colon" in user
    assert "Write natural, idiomatic Polish (pl)" in user and "sounds translated" in user
    assert "own voice" in user


def test_comic_prompt_asks_for_conversations_within_the_bubble_budget(tmp_path):
    spec = make_spec(tmp_path, format_id="a4-comic", pages=1)
    spec.characters[0].personality = "grumpy but kind"
    outline = make_draft(4).outline  # four beats on one page: comic_4
    bubbles, words = min((panel_bubble_budget(spec, "comic_4", i) for i in range(4)))
    llm = ScriptedLLM([beats_reply(ids(1, 2), words=30), beats_reply(ids(3, 4), words=30)])
    write_story(spec, outline, llm)
    assert len(llm.calls) == 2  # parts of two beats
    user = llm.calls[0][1]
    assert "a conversation of several `lines`" in user
    assert f"a panel holds at most {bubbles} speech bubbles" in user
    assert f"A speech bubble holds at most {words} words" in user
    assert "interruptions" in user and "own voice" in user
    assert "voice: their own way of talking, from who they are (personality: grumpy but kind)" in user


def test_the_story_so_far_shows_how_each_written_beat_begins(tmp_path):
    from bookcreator.story.planner import _excerpt

    beat = Beat(id="b1", narration="Max found a brass key. It was cold.", action="a")
    assert _excerpt(beat) == "Max found a brass key."
    beat = Beat(id="b2", lines=[Line(speaker="zo", text=" Where is it? "), Line(speaker="max", text="Here.")], action="a")
    assert _excerpt(beat) == "zo: Where is it?"
    assert _excerpt(Beat(id="b3", action="a")) == ""
    long = Beat(id="b4", narration=" ".join(["word"] * 30) + ".", action="a")
    assert _excerpt(long) == " ".join(["word"] * 25) + " …"


def test_a_comic_panel_of_one_bubble_is_not_asked_for_a_conversation(tmp_path):
    from bookcreator.story.planner import comic_budget

    spec = make_spec(tmp_path, format_id="a4-comic", pages=1)
    spec.format.typography.body_pt = 40  # so big that a quarter-page panel takes one bubble
    budget = comic_budget(spec, 4)
    assert budget is not None and budget.bubbles == 1
    llm = ScriptedLLM([beats_reply(ids(1, 2), words=6), beats_reply(ids(3, 4), words=6)])
    write_story(spec, make_draft(4).outline, llm)
    user = llm.calls[0][1]
    assert "several" not in user and "speech bubbles" not in user
    assert "A panel holds one speech bubble" in user


def test_the_outline_examples_name_beats_the_outline_will_have(tmp_path):
    for pages, wanted in ((12, ("b4", "b2", "b9")), (3, ("b2", "b1", "b2")), (6, ("b2", "b2", "b4"))):
        llm = ScriptedLLM([OUTLINE])
        generate_outline(make_spec(tmp_path, pages=pages), llm)
        user = llm.calls[0][1]
        turn, plant, payoff = wanted
        assert f'"Turn ({turn}): ..."' in user
        assert f'{{"setup_beat": "{plant}", "payoff_beat": "{payoff}", "what": "..."}}' in user
        assert int(payoff[1:]) <= pages  # a copied id is a beat of the outline


def test_a_comic_beat_aims_for_the_smallest_panel_of_the_pages_it_is_grouped_on(tmp_path):
    from bookcreator.story.planner import comic_budget

    spec = make_spec(tmp_path, format_id="a4-comic", pages=16)
    assert sorted({len(page) for page in group_beats(spec, ids(1, 40))}) == [2, 3]  # pages of two and of three
    smallest = min(
        (min(panel_bubble_budget(spec, t, i)[0] * 15, page_word_capacity(spec, t, i)), panel_bubble_budget(spec, t, i)[0])
        for t, n in (("comic_2", 2), ("comic_3", 3)) for i in range(n)
    )
    budget = comic_budget(spec, 40)
    assert (budget.ceiling, budget.bubbles) == smallest


@pytest.mark.parametrize("format_id,pages", [("square-picture-book", 12), ("a4-comic", 16), ("a4-comic", 2)])
def test_the_fake_story_writer_makes_a_whole_plan_in_parts(tmp_path, format_id, pages):
    from bookcreator.testing.fake_providers import FakeStoryLLM

    spec = make_spec(tmp_path, format_id=format_id, pages=pages)
    spec.format.front_matter.back_cover = True
    llm = FakeStoryLLM()
    outline = generate_outline(spec, llm)
    draft = write_story(spec, outline, llm)
    plan = plan_pages(spec, draft, llm)
    assert validate_plan(spec, draft, plan) == []
    assert len(plan.pages) == pages
    assert [i.kind for i in plan.illustrations if i.kind != "scene"] == ["cover", "back_cover"]
    if format_id == "a4-comic":
        assert {p.template for p in plan.pages} == {"comic_2"}  # two panels to a page, as before


# ------------------------------------------------------ fix round 1: wordless pages, templates, targets


def test_eight_beats_on_twelve_pages_make_a_plan_with_four_wordless_pages(tmp_path):
    spec = make_spec(tmp_path, pages=12)
    draft = make_draft(8, lines=True)
    draft.beats[0].cast = [CastMember(character_id="zo", outfit="everyday")]
    draft.beats[0].lines = [Line(speaker="zo", text="Miau")]
    uncast = [json.dumps({"pages": [{"panels": [{"description": "A scene"}]}] * 4})] * 3  # `cast` left out
    llm = ScriptedLLM(uncast + [covers_reply()])
    plan = plan_pages(spec, draft, llm)
    assert len(plan.pages) == 12 and validate_plan(spec, draft, plan) == []
    assert [i for p in plan.pages for panel in p.panels for i in panel.beat_ids] == ids(1, 8)
    wordless = [p for p in plan.pages if p.panels[0].beat_ids == []]
    assert [p.id for p in wordless] == ["page-2", "page-5", "page-8", "page-11"]
    assert all((p.panels[0].narration, p.panels[0].lines, p.panels[0].bubbles) == ("", [], []) for p in wordless)
    assert plan.pages[2].panels[0].narration == "Narration b2"
    # the model left the cast out: a wordless picture continues the beat before it
    second = next(i for i in plan.illustrations if i.id == "ill-2-1")
    assert [m.character_id for m in second.cast] == ["zo"]
    user = llm.calls[0][1]
    row = next(line for line in user.splitlines() if line.startswith("Page 2:"))
    following = user.split(row)[1].splitlines()[1]
    assert "no words" in following and "continues the beat before it, b1" in following
    assert '"zo: Miau"' in following  # its summary is given


def test_a_picture_book_page_is_offered_only_the_templates_that_hold_its_words(tmp_path):
    from bookcreator.story.planner import _page_options

    spec = make_spec(tmp_path, pages=3)
    holds = {t: page_word_capacity(spec, t) for t in ("image_above_text", "image_beside_text", "full_page_caption")}
    smallest, roomiest = min(holds.values()), max(holds.values())
    draft = make_draft(3)
    draft.beats[0].narration = " ".join(["word"] * (smallest - 5))
    draft.beats[1].narration = " ".join(["word"] * (smallest + 1))
    draft.beats[2].narration = " ".join(["word"] * (roomiest + 20))
    beats = {b.id: b for b in draft.beats}
    groups = group_beats(spec, ids(1, 3))
    assert _page_options(spec, groups[0], beats) == list(holds)  # everything holds a short page
    assert _page_options(spec, groups[1], beats) == [t for t, n in holds.items() if n > smallest]
    assert _page_options(spec, groups[2], beats) == ["small_image_text"]  # none holds it: a page made for more text
    llm = ScriptedLLM(plan_replies(spec, draft))
    plan = plan_pages(spec, draft, llm)
    user = llm.calls[0][1]
    assert "Page 3: 1 panel, template " in user  # one option: set in code, not asked
    assert plan.pages[2].template == "small_image_text"
    assert "Page 1: 1 panel; choose its template: `image_above_text`, `image_beside_text`, `full_page_caption`" in user
    # a template the page was not offered is asked again
    bad = json.loads(part_reply([1, 1, 1]))
    bad["pages"][1]["template"] = min(holds, key=holds.get)
    llm = ScriptedLLM([json.dumps(bad), part_reply([1, 1, 1]), covers_reply()])
    plan_pages(spec, draft, llm)
    assert f"page 2: template {min(holds, key=holds.get)} is not one of" in llm.calls[1][1]


def test_a_picture_book_beat_aims_for_its_own_share_of_its_page(tmp_path):
    spec = make_spec(tmp_path, pages=12)
    outline = make_draft(15).outline
    page = page_word_capacity(spec, spec.format.templates[0])
    targets = word_targets(spec, outline)
    groups = group_beats(spec, ids(1, 15))
    for group in groups:
        share = page / len(group[0])
        room = share - DIALOGUE_LINES * LINE_BREAK_WORDS
        for beat_id in group[0]:
            assert targets[beat_id] == (max(15, round(room * 0.6)), max(15, round(room * 0.9))), beat_id
    alone = next(g[0][0] for g in groups if len(g[0]) == 1)
    shared = next(g[0][0] for g in groups if len(g[0]) == 2)
    assert targets[shared][1] < targets[alone][1]
    # fewer beats than pages: each beat still has a page of its own
    assert word_targets(spec, make_draft(8).outline)["b1"] == word_targets(spec, make_draft(12).outline)["b1"]


def test_an_answer_with_the_wrong_page_numbers_is_sent_back(tmp_path):
    spec = make_spec(tmp_path, pages=8)
    draft = make_draft(8)
    swapped = json.loads(part_reply([1] * 4))
    for page, number in zip(swapped["pages"], (5, 7, 6, 8)):
        page["page"] = number
    numbered = json.loads(part_reply([1] * 4))
    for page, number in zip(numbered["pages"], (5, 6, 7, 8)):
        page["page"] = number
    llm = ScriptedLLM([part_reply([1] * 4), json.dumps(swapped), json.dumps(numbered), covers_reply()])
    plan_pages(spec, draft, llm)
    assert len(llm.calls) == 4
    assert "the pages must be numbered [5, 6, 7, 8] in this order, got [5, 7, 6, 8]" in llm.calls[2][1]


def test_a_part_that_never_works_names_its_pages(tmp_path):
    spec = make_spec(tmp_path, pages=12)
    draft = make_draft(12)
    bad = part_reply([1] * 4, cast=("ghost",))
    llm = ScriptedLLM([part_reply([1] * 4), part_reply([1] * 4), bad, bad, bad])
    with pytest.raises(PlanningError, match=r"^Pages 9 to 12: the model's answer was not usable after 3 tries: .*ghost"):
        plan_pages(spec, draft, llm)
    llm = ScriptedLLM(plan_replies(spec, draft)[:-1] + ["{}"] * 3)
    with pytest.raises(PlanningError, match=r"^The covers: the model's answer"):
        plan_pages(spec, draft, llm)


# ------------------------------------------- fixes from the story model spike: voices, animals, targets


def rows_of(user):
    """The characters block's rows of a prompt, by character id."""
    return {line.split("`")[1]: line for line in user.splitlines() if line.startswith("- id `")}


def outline_with(n, **fields):
    return make_draft(n).outline.model_copy(update=fields)


def test_the_outline_asks_for_a_voice_note_per_character_and_keeps_the_declared_ones(tmp_path):
    reply = json.loads(outline_reply(3))
    reply["voices"] = {"max": " short, sarcastic, asks questions ", "ghost": "not in the book",
                       "bun": 5, "zo": "talks in long, wise sentences"}
    spec = make_spec(tmp_path, pages=3)  # zo: a real cat
    spec.characters.append(Character(id="bun", name="Bun", kind="animal", animal_body="storybook", description="a rabbit"))
    llm = ScriptedLLM([json.dumps(reply)])
    outline = generate_outline(spec, llm)
    assert outline.voices == {"max": "short, sarcastic, asks questions"}  # a real animal has no voice note
    user = llm.calls[0][1]
    row = next(line for line in user.splitlines() if line.startswith("- `voices`"))
    assert "how that character talks, not what they are" in row
    for aspect in ("sentence length", "favourite words or habits", "what they avoid saying", "under stress"):
        assert aspect in row, aspect
    assert '"' not in row and "sarcastic" not in user  # nothing a model could copy
    assert len(row.split()) <= 35
    assert '"voices": {"max": "...", "bun": "..."}' in user  # every talking character, no real animal


def test_an_outline_of_a_book_where_nobody_talks_asks_for_no_voices(tmp_path):
    spec = make_spec(tmp_path, pages=3)
    spec.characters = spec.characters[1:]  # zo, a real cat, only
    llm = ScriptedLLM([outline_reply(3)])
    generate_outline(spec, llm)
    assert "`voices`" not in llm.calls[0][1] and '"voices"' not in llm.calls[0][1]


def test_an_outline_without_voices_loads_and_a_reply_without_them_is_fine(tmp_path):
    old = {"title_suggestion": "T", "beats": [{"id": "b1", "summary": "s"}], "continuity": []}
    assert Outline.model_validate(old).voices == {}
    assert generate_outline(make_spec(tmp_path, pages=3), ScriptedLLM([outline_reply(3)])).voices == {}
    weird = json.loads(outline_reply(3))
    weird["voices"] = ["not", "a", "map"]
    assert generate_outline(make_spec(tmp_path, pages=3), ScriptedLLM([json.dumps(weird)])).voices == {}


def test_every_story_part_uses_the_characters_voice_note_in_place_of_the_generic_line(tmp_path):
    spec = make_spec(tmp_path)
    spec.characters[0].personality = "grumpy but kind"
    outline = outline_with(8, voices={"max": "short, sarcastic, asks questions"})
    llm = ScriptedLLM([beats_reply(ids(1, 4)), beats_reply(ids(5, 8))])
    write_story(spec, outline, llm)
    assert len(llm.calls) == 2
    for _system, user in llm.calls:
        row = rows_of(user)["max"]
        assert row.endswith("; voice: short, sarcastic, asks questions")
        assert "their own way of talking" not in row
        assert "When a character speaks, they sound like their `voice` line above" in user
        assert "in every beat" not in user
    # an outline without notes keeps the generic line
    llm = ScriptedLLM([beats_reply(ids(1, 4))])
    write_story(spec, outline_with(4), llm)
    assert "voice: their own way of talking, from who they are (personality: grumpy but kind)" in rows_of(llm.calls[0][1])["max"]


def test_a_real_animal_makes_only_its_own_sounds_and_a_storybook_animal_may_talk(tmp_path):
    spec = make_spec(tmp_path)  # zo: a real cat
    spec.characters.append(Character(id="rex", name="Rex", kind="animal", looks="A golden retriever dog with a red collar"))
    spec.characters.append(Character(id="glo", name="Glo", kind="animal", description="a glorp"))
    spec.characters.append(Character(id="bun", name="Bun", kind="animal", animal_body="storybook", description="a rabbit"))
    llm = ScriptedLLM([beats_reply(ids(1, 4))])
    write_story(spec, outline_with(4), llm)
    user = llm.calls[0][1]
    rows = rows_of(user)
    assert ("a real cat: makes only cat sounds (for example meows, purrs, hisses), never words; "
            "shows feelings through its body") in rows["zo"]
    assert "a real dog: makes only dog sounds (for example barks, whines, growls), never words" in rows["rex"]
    assert "a real animal: makes only animal sounds, never words; shows feelings through its body" in rows["glo"]
    assert "never words" not in rows["bun"] and "never words" not in rows["max"]
    assert "voice: their own way of talking" not in rows["zo"]  # no generic talking voice for a real animal
    llm = ScriptedLLM([beats_reply(ids(1, 4))])
    write_story(spec, outline_with(4, voices={"zo": "talks in long, wise sentences"}), llm)
    assert "wise" not in rows_of(llm.calls[0][1])["zo"]  # an old note for a real animal is ignored
    assert "cannot talk: a real animal says no words" in user
    # a book without a real animal is not told about them
    spec.characters = [c for c in spec.characters if c.id in ("max", "bun")]
    llm = ScriptedLLM([beats_reply(ids(1, 4))])
    write_story(spec, outline_with(4), llm)
    assert "cannot talk: a real animal says no words" not in llm.calls[0][1]


def test_the_arc_labels_stay_in_english_and_turns_are_found_by_their_beat_ids(tmp_path):
    from bookcreator.story.planner import arc_turns

    llm = ScriptedLLM([OUTLINE])
    generate_outline(make_spec(tmp_path), llm)
    assert "Keep the arc's labels (Want, Obstacle, Stakes, Turn, Change) in English" in llm.calls[0][1]
    outline = outline_with(4, arc=["Chce: lody", "Zatrzyma (b2): Ola upada", "Turn (b3): the storm", "Turn (b9): none"])
    assert arc_turns(outline) == {"b2": "Ola upada", "b3": "the storm"}
    odd = outline_with(4, arc=["Turn (ola) (b4): she runs", "Want (b1x): a bike"])
    assert arc_turns(odd) == {"b4": "she runs"}
    llm = ScriptedLLM([beats_reply(ids(1, 4))])
    write_story(make_spec(tmp_path), outline, llm)
    now = llm.calls[0][1].split("Write these beats now, each")[1].split("\n\n")[0]
    assert "- b2, " in now and "s (a turning point: Ola upada)" in now
    assert sum("a turning point" in line for line in now.splitlines()) == 2


def test_the_story_may_bring_in_others_and_keeps_their_names(tmp_path):
    spec = make_spec(tmp_path, pages=8)
    llm = ScriptedLLM([outline_reply(8)])
    generate_outline(spec, llm)
    assert "The declared characters are the main characters" in llm.calls[0][1]
    assert "Name every character there who is not declared above" in llm.calls[0][1]
    first = json.loads(beats_reply(ids(1, 4)))
    first["beats"][1]["others"] = first["beats"][2]["others"] = ["Krezus"]
    llm = ScriptedLLM([json.dumps(first), beats_reply(ids(5, 8))])
    write_story(spec, make_draft(8).outline, llm)
    assert "Others met so far" not in llm.calls[0][1]
    assert "Others met so far (keep their names): Krezus (b2, b3)" in llm.calls[1][1]


def test_a_book_without_characters_lets_the_outline_invent_them(tmp_path):
    spec = make_spec(tmp_path)
    spec.characters = []
    llm = ScriptedLLM([OUTLINE])
    generate_outline(spec, llm)
    assert "No character is declared: invent the ones this story needs" in llm.calls[0][1]


def undeclared_reply(chunk, speaker="dziadek", in_cast=True):
    """A valid answer but for a line of `speaker`, an undeclared character, in its first beat."""
    reply = json.loads(beats_reply(chunk))
    first = reply["beats"][0]
    first["lines"] = [{"speaker": speaker, "text": "Witajcie!"}, {"speaker": "max", "text": "hello"}]
    if in_cast:
        first["cast"].append({"character_id": speaker})
    return json.dumps(reply)


def test_an_undeclared_speaker_of_a_comic_keeps_their_lines_under_an_id_of_their_name(tmp_path):
    spec = make_spec(tmp_path, format_id="a4-comic", pages=2)
    llm = ScriptedLLM([undeclared_reply(ids(1, 2)), undeclared_reply(ids(3, 4), speaker="Mr. Harlow")])
    result = write_story_with_others(spec, make_draft(4).outline, llm)
    assert len(llm.calls) == 2
    first = result.draft.beats[0]
    assert [line.speaker for line in first.lines] == ["dziadek", "max"]
    assert [m.character_id for m in first.cast] == ["max"]  # they join the cast once they have a card
    assert [line.speaker for line in result.draft.beats[2].lines] == ["mr-harlow", "max"]
    assert result.speakers == {"dziadek": "Dziadek", "mr-harlow": "Mr. Harlow"}
    assert result.others == {"b1": ["Dziadek"], "b3": ["Mr. Harlow"]}
    assert [c.id for c in spec.characters] == ["max", "zo"]


def test_a_last_try_drops_the_lines_of_narrators_and_empty_ones_and_keeps_a_speaker_apart_from_a_place(tmp_path):
    spec = spec_with_places(tmp_path, pages=1, format_id="a4-comic")
    place = spec.places[0].id
    reply = json.loads(beats_reply(["b1"]))
    reply["beats"][0]["lines"] = [{"speaker": s, "text": "..."} for s in (
        "Narrator", "Narrator/Narrador/Narrateur/Narrator", "All", "Everyone", "Wszyscy", "Chór", place, "dziadek",
    )] + [{"speaker": "max", "text": "hello"}, {"speaker": "max", "text": " "}]
    llm = ScriptedLLM([json.dumps(reply)] * 3)
    result = write_story_with_others(spec, make_draft(1).outline, llm)
    assert [line.speaker for line in result.draft.beats[0].lines] == [f"{place}-who", "dziadek", "max"]
    assert list(result.speakers) == [f"{place}-who", "dziadek"]


def test_a_speaker_or_cast_member_named_by_a_declared_characters_name_is_that_character(tmp_path):
    spec = make_spec(tmp_path, format_id="a4-comic", pages=1)
    reply = json.loads(beats_reply(["b1"]))
    reply["beats"][0]["lines"] = [{"speaker": "MAX", "text": "hello"}, {"speaker": "zo", "text": "Miau"}]
    reply["beats"][0]["cast"] = [{"character_id": "Max"}, "Zo"]
    llm = ScriptedLLM([json.dumps(reply)])
    draft = write_story(spec, make_draft(1).outline, llm)
    assert len(llm.calls) == 1
    assert [line.speaker for line in draft.beats[0].lines] == ["max", "zo"]
    assert [m.character_id for m in draft.beats[0].cast] == ["max", "zo"]


def test_a_last_try_with_any_other_problem_still_fails(tmp_path):
    spec = make_spec(tmp_path)
    bad = json.loads(undeclared_reply(["b1"]))
    bad["beats"][0]["lines"].append({"speaker": "zo", "text": "Miau"})  # zo is declared, but not in the picture
    llm = ScriptedLLM([json.dumps(bad)] * 3)
    with pytest.raises(PlanningError, match="zo speaks but is not in the beat's cast"):
        write_story(spec, make_draft(1).outline, llm)


def test_each_picture_book_beat_is_asked_for_sentences_as_well_as_words(tmp_path):
    spec = make_spec(tmp_path)
    assert word_targets(spec, make_draft(4).outline)["b1"] == (44, 67)
    llm = ScriptedLLM([beats_reply(ids(1, 4))])
    write_story(spec, make_draft(4).outline, llm)
    assert f"- b1, about 4–5 sentences (44–67 words).\n  {LABEL}: s" in llm.calls[0][1]
    spec.format.typography.body_pt = 40  # a tiny text box: what it holds, 13 words, never 15
    llm = ScriptedLLM([beats_reply(ids(1, 4), words=13, lines=0)])
    write_story(spec, make_draft(4).outline, llm)
    assert f"- b1, about 1 sentence (13 words).\n  {LABEL}: s" in llm.calls[0][1]
    assert len(llm.calls) == 1  # its target fits: not sent back


def test_a_sentence_count_never_asks_for_more_words_than_the_range_allows():
    from bookcreator.story.planner import _target

    assert _target({"b1": (20, 25, 40)}, "b1", None) == "about 1 sentence (20–25 words)"
    assert _target({"b1": (15, 15, 20)}, "b1", None) == "about 1 sentence (15 words)"
    assert _target({"b1": (44, 67, 90)}, "b1", None) == "about 4–5 sentences (44–67 words)"
    assert _target({"b1": (30, 40, 60)}, "b1", None) == "about 3 sentences (30–40 words)"


def test_each_comic_beat_is_asked_for_lines_and_words_in_total(tmp_path):
    from bookcreator.story.planner import comic_budget

    spec = make_spec(tmp_path, format_id="a4-comic", pages=1)
    budget = comic_budget(spec, 4)
    low, high = word_targets(spec, make_draft(4).outline)["b1"]
    llm = ScriptedLLM([beats_reply(ids(1, 2), words=low), beats_reply(ids(3, 4), words=low)])
    write_story(spec, make_draft(4).outline, llm)
    assert budget.bubbles >= 2
    assert f"- b1, 1–{budget.bubbles} lines, about {low}–{high} words in total.\n  {LABEL}: s" in llm.calls[0][1]


def test_a_page_under_ninety_percent_of_its_low_target_is_made_longer(tmp_path):
    spec = make_spec(tmp_path)
    low, _high = word_targets(spec, make_draft(1).outline)["b1"]  # 44: 90% is 39.6
    llm = ScriptedLLM([beats_reply(["b1"], words=40)])
    write_story(spec, make_draft(1).outline, llm)
    assert len(llm.calls) == 1
    llm = ScriptedLLM([beats_reply(["b1"], words=39), longer_reply(low)])
    write_story(spec, make_draft(1).outline, llm)
    assert len(llm.calls) == 2 and "The page as it is, 39 words" in llm.calls[1][1]


def test_dialogue_outside_a_picture_books_prose_is_sent_back_and_kept_on_the_last_try(tmp_path):
    spec = make_spec(tmp_path)
    script = beats_reply(["b1"], lines=1)
    llm = ScriptedLLM([script, beats_reply(["b1"])])
    assert write_story(spec, make_draft(1).outline, llm).beats[0].lines == []
    assert "beat b1: write the dialogue inside `narration`" in llm.calls[1][1]
    draft = write_story(spec, make_draft(1).outline, ScriptedLLM([script] * 3))
    assert [x.text for x in draft.beats[0].lines] == ["hello"]


def test_paragraphs_of_a_page_are_kept_without_blank_lines(tmp_path):
    reply = json.loads(beats_reply(["b1"]))
    reply["beats"][0]["narration"] = "First  one." + PAD + "\n\n  “Come on,” said Max. \r\n\nThird."
    draft = write_story(make_spec(tmp_path), make_draft(1).outline, ScriptedLLM([json.dumps(reply)]))
    assert draft.beats[0].narration.split("\n")[1:] == ["“Come on,” said Max.", "Third."]
    assert draft.beats[0].narration.startswith("First one. word")


def test_a_comic_beat_aims_for_forty_to_eighty_percent_of_its_panel(tmp_path):
    from bookcreator.story.planner import comic_budget

    spec = make_spec(tmp_path, format_id="a4-comic", pages=4)
    ceiling = comic_budget(spec, 4).ceiling
    assert word_targets(spec, make_draft(4).outline)["b1"] == (round(ceiling * 0.4), round(ceiling * 0.8))


def test_the_youngest_readers_get_sixty_percent_of_the_picture_book_targets(tmp_path):
    older = word_targets(make_spec(tmp_path, age_range=(5, 7)), make_draft(12).outline)["b1"]
    young = word_targets(make_spec(tmp_path, age_range=(2, 4)), make_draft(12).outline)["b1"]
    assert young == (round(older[0] * 0.6), round(older[1] * 0.6))


# -------------------------------------- Task 4e: no copied summaries, comic parts of two, language


LABEL = "What happens (do not copy these words; write the scene: what they see, do, say and feel)"
NO_META = "Never mention beats, ids or the outline in the text"


def pl_spec(tmp_path, **overrides):
    return make_spec(tmp_path, language="pl", **overrides)


def with_text(reply, beat=0, narration=None, lines=None, cast=None):
    """`reply` (a JSON answer) with beat `beat`'s narration, lines or cast replaced."""
    body = json.loads(reply)
    if narration is not None:
        body["beats"][beat]["narration"] = narration
    if lines is not None:
        body["beats"][beat]["lines"] = [{"speaker": s, "text": t} for s, t in lines]
    if cast is not None:
        body["beats"][beat]["cast"] = [{"character_id": c} for c in cast]
    return json.dumps(body)


def test_a_comic_is_written_in_parts_of_two_beats(tmp_path):
    from bookcreator.story.planner import COMIC_CHUNK_BEATS

    spec = make_spec(tmp_path, format_id="a4-comic", pages=2)
    assert COMIC_CHUNK_BEATS == 2 and chunk_beats(spec) == 2
    llm = ScriptedLLM([beats_reply(ids(1, 2), words=30), beats_reply(ids(3, 4), words=30), beats_reply(["b5"], words=30)])
    draft = write_story(spec, make_draft(5).outline, llm)
    assert [b.id for b in draft.beats] == ids(1, 5) and len(llm.calls) == 3
    assert f"exactly the beats {json.dumps(ids(3, 4))}" in llm.calls[1][1]
    assert chunk_beats(make_spec(tmp_path)) == CHUNK_BEATS == 4  # a picture book keeps parts of four


def comic_with_two_talkers(tmp_path, pages=1):
    spec = make_spec(tmp_path, format_id="a4-comic", pages=pages)
    spec.characters.append(Character(id="ana", name="Ana", description="a girl"))
    return spec


def test_a_comic_asks_for_at_least_three_lines_when_two_who_can_speak_share_a_beat(tmp_path):
    from bookcreator.story import planner

    spec = comic_with_two_talkers(tmp_path)
    assert planner.comic_budget(spec, 4).bubbles >= 3
    llm = ScriptedLLM([beats_reply(ids(1, 2), words=30), beats_reply(ids(3, 4), words=30)])
    write_story(spec, make_draft(4).outline, llm)
    user = llm.calls[0][1]
    assert "When two or more characters who can speak are in a beat's cast, write at least 3 lines for that beat" in user
    bubbles = planner.comic_budget(spec, 4).bubbles
    # the row gives the panel's range; the least a conversation has is only in the rule above
    assert f"- b1, 1–{bubbles} lines, about " in user and f"- b1, 3–{bubbles} lines" not in user
    assert "Real animals cannot speak" in user and "A beat with one character in its cast may have fewer" in user
    # a book with one character who can speak (max, and zo the real cat) is not asked for it
    llm = ScriptedLLM([beats_reply(ids(1, 2), words=30), beats_reply(ids(3, 4), words=30)])
    write_story(make_spec(tmp_path, format_id="a4-comic", pages=1), make_draft(4).outline, llm)
    assert "at least 3 lines" not in llm.calls[0][1] and "write at least" not in llm.calls[0][1]
    # nor is a picture book
    llm = ScriptedLLM([beats_reply(ids(1, 4))])
    picture = make_spec(tmp_path)
    picture.characters.append(Character(id="ana", name="Ana", description="a girl"))
    write_story(picture, make_draft(4).outline, llm)
    assert "write at least" not in llm.calls[0][1]


def test_a_comic_panel_of_two_bubbles_asks_for_as_many_lines_as_it_holds_in_conversation(tmp_path, monkeypatch):
    from bookcreator.story import planner

    spec = comic_with_two_talkers(tmp_path)
    monkeypatch.setattr(planner, "comic_budget", lambda spec, beats: planner.ComicBudget("comic_4", 2, 20, 30))
    llm = ScriptedLLM([beats_reply(ids(1, 2), words=20), beats_reply(ids(3, 4), words=20)])
    write_story(spec, make_draft(4).outline, llm)
    user = llm.calls[0][1]
    assert "write at least 2 lines for that beat" in user and "at least 3 lines" not in user
    assert "- b1, 1–2 lines, about " in user
    assert "a panel holds at most 2 speech bubbles" in user  # the budget stays the upper limit


@pytest.mark.parametrize("format_id,pages,n", [("square-picture-book", 12, 4), ("a4-comic", 1, 2)])
def test_each_beat_summary_comes_under_the_do_not_copy_label(tmp_path, format_id, pages, n):
    spec = make_spec(tmp_path, format_id=format_id, pages=pages)
    outline = outline_with(n, arc=["Turn (b2): the storm"])
    outline.beats[0].summary = "Max finds a map"
    llm = ScriptedLLM([beats_reply(ids(1, n), words=40)] * 2)
    write_story(spec, outline, llm)
    now = llm.calls[0][1].split("Write these beats now, each")[1].split("\n\n")[0]
    rows = now.splitlines()[1:]
    assert rows[0].startswith("- b1, ") and rows[0].endswith(".")
    assert rows[1] == f"  {LABEL}: Max finds a map"
    assert rows[3] == f"  {LABEL}: s (a turning point: the storm)"
    assert sum(LABEL in row for row in rows) == n
    assert f"{NO_META}." in llm.calls[0][1]


def test_a_part_that_mentions_a_beat_or_its_id_is_sent_back_naming_the_beat_and_the_word(tmp_path):
    spec = pl_spec(tmp_path)
    reply = beats_reply(ids(1, 4))
    leaked = with_text(reply, beat=2, narration="Zapach wilgoci, który czuł pies w beatcie b3.")
    loan = with_text(reply, beat=1, narration="— To był dobry beat, prawda?" + PAD)
    llm = ScriptedLLM([leaked, loan, reply])
    draft = write_story(spec, make_draft(4).outline, llm)
    assert len(llm.calls) == 3 and draft.beats[2].narration.startswith("b3text")
    first = llm.calls[1][1].split("rejected:")[1]
    assert "beat b3" in first and '"beatcie b3"' in first and NO_META in first
    second = llm.calls[2][1].split("rejected:")[1]
    assert "beat b2" in second and '"beat"' in second
    # an English book: a beat word next to an id, and the outline's own ids
    for text in ("Beat b4 begins at the shore.", "And so beat 3 ends.", "Back to b2 we go."):
        llm = ScriptedLLM([with_text(reply, beat=0, narration=text + PAD), reply])
        write_story(make_spec(tmp_path), make_draft(4).outline, llm)
        assert len(llm.calls) == 2 and "beat b1: the text mentions" in llm.calls[1][1], text


def test_ordinary_words_names_and_other_ids_are_not_mentions_of_beats(tmp_path):
    spec = pl_spec(tmp_path)
    spec.characters.append(Character(id="beata", name="Beata", description="a girl"))
    spec.characters.append(Character(id="bea", name="Beatrix Potts", description="a woman"))
    texts = [
        "Beata biegnie, a Beatka i Beatrix patrzą.",  # names, and words that start with them
        "Witaminy B12 i B2, autobus b9, pokój B3.",  # not the outline's ids (b1-b4), or not lowercase
        "Beaty?",  # a name's form
    ]
    for text in texts:
        llm = ScriptedLLM([with_text(beats_reply(ids(1, 4)), beat=0, narration=text + PAD)])
        write_story(spec, make_draft(4).outline, llm)
        assert len(llm.calls) == 1, text
    english = make_spec(tmp_path)
    for text in ("Her heart beat fast, and the drums beat on.", "They beat the storm; the beaten path, the beats of rain."):
        llm = ScriptedLLM([with_text(beats_reply(ids(1, 4)), beat=0, narration=text + PAD)])
        write_story(english, make_draft(4).outline, llm)
        assert len(llm.calls) == 1, text


def test_a_last_try_that_fails_only_for_a_mention_of_a_beat_is_kept_as_it_is(tmp_path):
    reply = with_text(beats_reply(["b1"]), narration="As the outline says in beat b1, Max runs." + PAD)
    llm = ScriptedLLM([reply] * 3)
    draft = write_story(pl_spec(tmp_path), make_draft(1).outline, llm)
    assert len(llm.calls) == 3 and draft.beats[0].narration.startswith("As the outline says")
    # any other fault still fails the part
    bad = with_text(reply, lines=[("zo", "Miau")])  # zo is not in the beat's cast
    with pytest.raises(PlanningError, match="zo speaks but is not in the beat's cast"):
        write_story(pl_spec(tmp_path), make_draft(1).outline, ScriptedLLM([bad] * 3))


def test_an_english_sound_from_a_real_animal_in_a_non_english_book_is_sent_back(tmp_path):
    spec = pl_spec(tmp_path, format_id="a4-comic", pages=1)  # zo: a real cat
    reply = with_text(beats_reply(["b1"]), lines=[("max", "Cześć"), ("zo", "Meow! Purr...")], cast=["max", "zo"])
    good = with_text(beats_reply(["b1"]), lines=[("max", "Cześć"), ("zo", "Miau!")], cast=["max", "zo"])
    llm = ScriptedLLM([reply, good])
    draft = write_story(spec, make_draft(1).outline, llm)
    assert len(llm.calls) == 2 and draft.beats[0].lines[1].text == "Miau!"
    said = llm.calls[1][1].split("rejected:")[1]
    assert "beat b1" in said and "zo" in said and '"Meow"' in said and "Polish" in said
    # an English book keeps its animal's English sounds, and a character who talks may say anything
    llm = ScriptedLLM([reply])
    write_story(make_spec(tmp_path, format_id="a4-comic", pages=1), make_draft(1).outline, llm)
    assert len(llm.calls) == 1
    llm = ScriptedLLM([with_text(beats_reply(["b1"]), lines=[("max", "Woof, says the dog. Bark!")])])
    write_story(spec, make_draft(1).outline, llm)
    assert len(llm.calls) == 1
    # every sound of the list, in any case
    for word in ("woof", "BARK", "Growl", "grumble", "meow", "purr", "whine"):
        bad = with_text(beats_reply(["b1"]), lines=[("zo", f"{word}...")], cast=["zo"])
        llm = ScriptedLLM([bad, good])
        write_story(spec, make_draft(1).outline, llm)
        assert len(llm.calls) == 2, word
    # in prose, the sounds that are no word of another language
    prose = pl_spec(tmp_path)
    llm = ScriptedLLM([with_text(beats_reply(["b1"]), narration="Kot zrobił meow." + PAD), beats_reply(["b1"])])
    write_story(prose, make_draft(1).outline, llm)
    assert len(llm.calls) == 2 and '"meow" is English' in llm.calls[1][1]


def test_a_last_try_that_fails_only_for_an_english_sound_is_kept_as_it_is(tmp_path):
    spec = pl_spec(tmp_path, format_id="a4-comic", pages=1)
    reply = with_text(beats_reply(["b1"]), lines=[("zo", "Hrrrff... grumble...")], cast=["max", "zo"])
    llm = ScriptedLLM([reply] * 3)
    draft = write_story(spec, make_draft(1).outline, llm)
    assert len(llm.calls) == 3 and draft.beats[0].lines[0].text == "Hrrrff... grumble..."
    # with a narrator's line as well: the sound is kept, the narrator's line is not
    both = json.loads(reply)
    both["beats"][0]["lines"].append({"speaker": "Narrator", "text": "Witajcie!"})
    result = write_story_with_others(spec, make_draft(1).outline, ScriptedLLM([json.dumps(both)] * 3))
    assert [line.speaker for line in result.draft.beats[0].lines] == ["zo"]
    assert result.speakers == {}
    # with a mention of a beat as well: both are content, so it is kept as it is
    worse = with_text(reply, narration="W beatcie kot mruczy." + PAD)
    draft = write_story(spec, make_draft(1).outline, ScriptedLLM([worse] * 3))
    assert draft.beats[0].narration.startswith("W beatcie")


def test_words_and_sentences_are_counted_by_the_books_language(tmp_path):
    from bookcreator.story.planner import SENTENCE_WORDS, _target, sentence_words

    assert SENTENCE_WORDS == {"en": 13, "pl": 9}
    assert sentence_words("en") == 13 and sentence_words("pl") == 9 and sentence_words("pl-PL") == 9
    assert sentence_words("de") == 11 and sentence_words("en-GB") == 13
    assert _target({"b1": (44, 67, 90)}, "b1", None) == "about 4–5 sentences (44–67 words)"
    assert _target({"b1": (36, 54, 90)}, "b1", None, sentence_words=9) == "about 4–6 sentences (36–54 words)"
    english, polish = make_spec(tmp_path), pl_spec(tmp_path)
    template = english.format.templates[0]
    assert page_word_capacity(polish, template) < page_word_capacity(english, template)
    room = page_word_capacity(polish, template) - DIALOGUE_LINES * LINE_BREAK_WORDS
    low, high = word_targets(polish, make_draft(12).outline)["b1"]
    assert (low, high) == (round(room * 0.6), round(room * 0.9))
    llm = ScriptedLLM([beats_reply(ids(1, 4), words=low)])
    write_story(polish, make_draft(4).outline, llm)
    asked = _target({"b1": (low, high, 1)}, "b1", None, sentence_words=9)
    assert asked.startswith("about ") and f"- b1, {asked}." in llm.calls[0][1]
    assert asked != _target({"b1": (low, high, 1)}, "b1", None)  # nine words a sentence, not thirteen
    # a comic panel's words follow the language too
    en_comic, pl_comic = make_spec(tmp_path, format_id="a4-comic", pages=4), make_spec(tmp_path, format_id="a4-comic", pages=4, language="pl")
    assert word_targets(pl_comic, make_draft(16).outline)["b1"] < word_targets(en_comic, make_draft(16).outline)["b1"]


def test_a_short_comic_beat_is_asked_for_concrete_additions_on_top_of_the_numbers(tmp_path):
    from bookcreator.story.planner import comic_budget

    comic = make_spec(tmp_path, format_id="a4-comic", pages=1)
    low, high = word_targets(comic, make_draft(1).outline)["b1"]
    llm = ScriptedLLM([beats_reply(["b1"], words=3), beats_reply(["b1"], words=low)])
    write_story(comic, make_draft(1).outline, llm)
    bubbles = comic_budget(comic, 1).bubbles
    assert (f"beat b1 is 3 words; aim for {low}–{high}: add 1–2 lines (at most {bubbles} in all), "
            "or make a reply longer") in llm.calls[1][1]


# ---------------------------------------------------------------- the language pass


def written(n, speaker="max", lines=1, words=12):
    """`n` written beats, as a story part's answer would give them."""
    spec_free = json.loads(beats_reply(ids(1, n), words=words, speaker=speaker, lines=lines))["beats"]
    return [Beat.model_validate({**b, "cast": [{"character_id": "max", "outfit": "everyday"}]}) for b in spec_free]


def fixed_reply(beats, change=lambda b: b):
    """The language pass's answer for `beats`: each beat's text, as `change` makes it."""
    out = []
    for beat in beats:
        entry = {"id": beat.id, "narration": beat.narration.replace("word", "słowo"),
                 "lines": [{"speaker": x.speaker, "text": x.text + "!"} for x in beat.lines]}
        out.append(change(entry))
    return json.dumps({"beats": out}, ensure_ascii=False)


def test_an_english_book_has_no_language_pass(tmp_path):
    from bookcreator.story.planner import check_language, checks_language

    assert not checks_language(make_spec(tmp_path)) and not checks_language(make_spec(tmp_path, language="en-GB"))
    assert checks_language(pl_spec(tmp_path)) and checks_language(make_spec(tmp_path, language="de"))
    beats = written(4)
    llm = ScriptedLLM([])
    assert check_language(make_spec(tmp_path), beats, llm).beats == beats and llm.calls == []


def test_the_language_pass_rereads_the_story_in_parts_of_four_and_keeps_the_rest_of_each_beat(tmp_path):
    from bookcreator.story.planner import LANGUAGE_CHUNK_BEATS, check_language

    spec = pl_spec(tmp_path)
    beats = written(6)
    llm = ScriptedLLM([fixed_reply(beats[:4]), fixed_reply(beats[4:])])
    seen = []
    out = check_language(spec, beats, llm, progress=lambda n, m: seen.append((n, m))).beats
    assert LANGUAGE_CHUNK_BEATS == 4 and len(llm.calls) == 2 and seen == [(1, 2), (2, 2)]
    assert [b.id for b in out] == ids(1, 6)
    assert out[0].narration.startswith("b1text słowo") and out[0].lines[0].text == "hello!"
    assert out[0].action == beats[0].action and out[0].cast == beats[0].cast
    system, user = llm.calls[0]
    assert "editor" in system and "Polish (pl)" in user
    for needle in ("grammar", "spelling", "agreement", "words that do not exist in Polish", "calques",
                   "unnatural", f"{NO_META}", "the same number of lines", "the same speakers",
                   "within 15%", "do not add morals"):
        assert needle in user, needle
    shown = json.loads(user.split("The beats:\n")[1])
    assert [b["id"] for b in shown["beats"]] == ids(1, 4)
    assert set(shown["beats"][0]) == {"id", "narration", "lines"}
    assert '"b5"' not in user


def test_the_language_pass_keeps_real_animals_to_their_sounds(tmp_path):
    from bookcreator.story.planner import check_language

    spec = pl_spec(tmp_path)  # zo: a real cat
    beats = written(1)
    llm = ScriptedLLM([fixed_reply(beats)])
    check_language(spec, beats, llm).beats
    user = llm.calls[0][1]
    assert "Zo" in user and "a real cat" in user and "never words" in user and "English" in user
    spec.characters = spec.characters[:1]
    llm = ScriptedLLM([fixed_reply(beats)])
    check_language(spec, beats, llm).beats
    assert "real" not in llm.calls[0][1].split("Keep:")[1].split("Answer")[0]


@pytest.mark.parametrize("change", [
    lambda b: {**b, "id": "b9"},
    lambda b: {**b, "lines": b["lines"] + [{"speaker": "max", "text": "more"}]},
    lambda b: {**b, "lines": [{"speaker": "zo", "text": "Miau"}]},
    lambda b: {**b, "lines": []},
    lambda b: {**b, "narration": b["narration"] + " a b c d"},  # more than 15% longer
    lambda b: {**b, "narration": " ".join(b["narration"].split()[:6])},  # more than 15% shorter
    lambda b: {**b, "narration": b["narration"].replace("słowo", "beatcie", 1)},  # a mention of a beat
    lambda b: {**b, "narration": 5},
])
def test_a_language_fix_that_changes_the_shape_or_length_keeps_the_original_part(tmp_path, change):
    from bookcreator.story.planner import check_language

    spec = pl_spec(tmp_path)
    beats = written(2)  # 24 words in the part: 15% is 3.6 words
    llm = ScriptedLLM([fixed_reply(beats, change)] * 3)
    out = check_language(spec, beats, llm).beats
    assert out == beats and len(llm.calls) == 3  # ask_json's own tries, then the original
    assert "rejected" in llm.calls[1][1]


def test_a_language_fix_within_fifteen_percent_with_speakers_by_name_is_kept(tmp_path):
    from bookcreator.story.planner import check_language

    spec = pl_spec(tmp_path)
    beats = written(2)  # 24 words
    longer = lambda b: {**b, "narration": b["narration"] + " a",  # noqa: E731
                        "lines": [{"speaker": "Max", "text": x["text"]} for x in b["lines"]]}
    out = check_language(spec, beats, ScriptedLLM([fixed_reply(beats, longer)])).beats
    assert out != beats and out[0].narration.endswith("słowo a") and out[0].lines[0].speaker == "max"


def test_a_language_fix_with_an_english_animal_sound_keeps_the_original(tmp_path):
    from bookcreator.story.planner import check_language

    spec = pl_spec(tmp_path)
    beats = [b.model_copy(update={"lines": [Line(speaker="zo", text="Miau")]}) for b in written(1)]
    woof = lambda b: {**b, "lines": [{"speaker": "zo", "text": "Woof"}]}  # noqa: E731
    llm = ScriptedLLM([fixed_reply(beats, woof)] * 3)
    assert check_language(spec, beats, llm).beats == beats and len(llm.calls) == 3


def test_a_failed_language_request_keeps_the_original_and_never_fails_the_story(tmp_path, caplog):
    from bookcreator.story.planner import check_language
    from bookcreator.text.base import TextError

    class Down:
        calls = 0

        def complete(self, system, user):
            Down.calls += 1
            raise TextError("The engine is not running.")

    beats = written(6)
    checked = check_language(pl_spec(tmp_path), beats, Down())
    assert checked.beats == beats and checked.unchecked == 2
    assert Down.calls == 2  # one try a part: a backend error is not retried
    llm = ScriptedLLM(["not json"] * 3 + [fixed_reply(beats[4:])])
    with caplog.at_level(logging.WARNING, logger="bookcreator.story.planner"):
        checked = check_language(pl_spec(tmp_path), beats, llm)
    assert checked.beats[:4] == beats[:4] and checked.beats[4].narration != beats[4].narration
    assert checked.unchecked == 1
    assert "language check of part 1 of 2 kept as written" in caplog.text


def test_the_language_pass_refuses_a_beat_that_grows_past_a_fifth_or_its_page(tmp_path):
    from bookcreator.story.planner import check_language

    spec = pl_spec(tmp_path)
    beats = written(4, words=20)  # 80 words: +15% is 12
    grows = lambda b: {**b, "narration": b["narration"] + (" więcej" * 12 if b["id"] == "b1" else "")}  # noqa: E731
    llm = ScriptedLLM([fixed_reply(beats, grows)] * 3)
    assert check_language(spec, beats, llm).beats == beats and len(llm.calls) == 3  # b1 +60%, the part +15%
    assert "beat b1" in llm.calls[1][1].split("rejected:")[1]
    # a fifth more is fine, and a tiny beat may change by two words
    fifth = lambda b: {**b, "narration": b["narration"] + (" więcej" * 4 if b["id"] == "b1" else "")}  # noqa: E731
    assert check_language(spec, beats, ScriptedLLM([fixed_reply(beats, fifth)])).beats != beats
    tiny = [b.model_copy(update={"narration": "", "lines": [Line(speaker="max", text="Jest tu nikogo!")]}) for b in beats]
    better = lambda b: {**b, "lines": [{"speaker": "max", "text": "Nikogo tu nie ma!"}]} if b["id"] == "b1" else b  # noqa: E731
    out = check_language(spec, tiny, ScriptedLLM([fixed_reply(tiny, better)])).beats
    assert out[0].lines[0].text == "Nikogo tu nie ma!"
    # never past what its page holds
    spec.format.typography.body_pt = 40  # a tiny text box
    from bookcreator.story.planner import _limits_for

    room = _limits_for(spec, [b.id for b in beats])["b1"][2] - LINE_BREAK_WORDS
    assert room < 24  # b1 at a fifth more: 24 words
    llm = ScriptedLLM([fixed_reply(beats, fifth)] * 3)
    assert check_language(spec, beats, llm).beats == beats
    assert "more than its page holds" in llm.calls[1][1]


@pytest.mark.parametrize("change", [
    lambda b: {**b, "narration": ""},
    lambda b: {**b, "narration": None},
    lambda b: {**b, "lines": [{"speaker": "max", "text": " "}]},
])
def test_the_language_pass_refuses_an_emptied_narration_or_line(tmp_path, change):
    from bookcreator.story.planner import check_language

    beats = written(4, words=40)  # an emptied caption is a small share of the part
    first_only = lambda b: change(b) if b["id"] == "b1" else b  # noqa: E731
    llm = ScriptedLLM([fixed_reply(beats, first_only)] * 3)
    assert check_language(pl_spec(tmp_path), beats, llm).beats == beats and len(llm.calls) == 3
    assert "beat b1" in llm.calls[1][1].split("rejected:")[1] and "empty" in llm.calls[1][1]


def test_a_stopped_language_pass_asks_nothing_more(tmp_path):
    from bookcreator.story.planner import check_language

    class Stop(Exception):
        pass

    def progress(part, parts):
        if part == 2:
            raise Stop

    beats = written(8)
    llm = ScriptedLLM([fixed_reply(beats[:4])])
    with pytest.raises(Stop):
        check_language(pl_spec(tmp_path), beats, llm, progress=progress).beats
    assert len(llm.calls) == 1


def test_a_part_with_no_words_is_not_sent_to_the_language_pass(tmp_path):
    from bookcreator.story.planner import check_language

    beats = [b.model_copy(update={"narration": "", "lines": []}) for b in written(4)]
    llm = ScriptedLLM([])
    assert check_language(pl_spec(tmp_path), beats, llm).beats == beats and llm.calls == []


def test_the_fake_story_writer_gives_the_language_pass_its_text_back_unchanged(tmp_path):
    from bookcreator.story.planner import check_language
    from bookcreator.testing.fake_providers import FakeStoryLLM

    spec = pl_spec(tmp_path)
    llm = FakeStoryLLM()
    draft = write_story(spec, generate_outline(spec, llm), llm)
    before = len(llm.calls)
    assert check_language(spec, draft.beats, llm).beats == draft.beats
    assert len(llm.calls) == before + 3  # 12 beats: three parts of four


def test_a_beat_with_no_text_gets_a_plain_what_happens_label(tmp_path):
    from bookcreator.story.planner import _chunk_prompt

    spec = make_spec(tmp_path)
    outline = make_draft(2).outline
    user = _chunk_prompt(spec, outline, ["b1", "b2"], 1, 1, [], {"b1": (0, 0, 0), "b2": (44, 67, 90)})
    assert "- b1, no text.\n  What happens: s\n" in user
    assert f"- b2, about 4–5 sentences (44–67 words).\n  {LABEL}: s" in user


# ------------------------------------------------------- comic targets the bubbles hold (final review m3)


@pytest.mark.parametrize(
    ("budget", "expected"),
    [((2, 8, 60), (24, 31, 60)),   # 80% of 60 is 48: capped at 2 bubbles of 8 words and a caption of 15
     ((1, 2, 60), (16, 17, 60)),   # the low end stays below the capped high one
     ((6, 25, 90), (36, 72, 90))],  # big bubbles: 40-80% of the ceiling as before
)
def test_a_comic_beat_is_never_asked_for_more_than_its_full_bubbles_and_a_caption(tmp_path, monkeypatch, budget, expected):
    from bookcreator.story import planner

    spec = make_spec(tmp_path, format_id="a4-comic", pages=1)
    monkeypatch.setattr(planner, "comic_budget", lambda spec, beats: planner.ComicBudget("comic_4", *budget))
    assert planner.CAPTION_WORDS == 15
    assert word_targets(spec, make_draft(4).outline)["b1"] == expected[:2]
    assert planner._limits_for(spec, ids(1, 4))["b1"] == expected


def test_a_comic_line_longer_than_any_bubble_is_sent_back_once(tmp_path):
    from bookcreator.story.capacity import MAX_BUBBLE_WORDS

    spec = make_spec(tmp_path, format_id="a4-comic", pages=1)
    low, _high = word_targets(spec, make_draft(4).outline)["b1"]
    assert MAX_BUBBLE_WORDS == 25
    long_line = " ".join(["word"] * 26)
    too_long = with_text(beats_reply(ids(1, 2), words=low), beat=1, lines=[("max", long_line)])
    fine = with_text(beats_reply(ids(1, 2), words=low), beat=1, lines=[("max", " ".join(["word"] * 25))])
    # sent back once with the length feedback; a second miss is kept
    llm = ScriptedLLM([too_long, too_long, beats_reply(ids(3, 4), words=low)])
    draft = write_story(spec, make_draft(4).outline, llm)
    assert len(llm.calls) == 3
    feedback = llm.calls[1][1]
    assert "beat b2 has a line of 26 words, more than a speech bubble holds" in feedback
    assert "split it into shorter lines" in feedback and "beat b1 has a line" not in feedback
    assert draft.beats[1].lines[0].text == long_line
    # a line of 25 words is not sent back
    llm = ScriptedLLM([fine, beats_reply(ids(3, 4), words=low)])
    write_story(spec, make_draft(4).outline, llm)
    assert len(llm.calls) == 2
