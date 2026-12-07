import json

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
from bookcreator.story.planner import (
    PlanningError,
    ask_json,
    generate_outline,
    plan_pages,
    suggest_missing_characters,
    write_story,
    write_story_with_suggestions,
)
from bookcreator.testing.fakes import ScriptedLLM, ScriptExhausted

OUTLINE = '{"title_suggestion":"T","beats":[{"id":"b1","summary":"s"}],"continuity":[]}'


def make_spec(tmp_path, format_id="square-picture-book", pages=12, **overrides):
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


def pages_reply(panels_per_page, extra_cast=("max",), cover=True, back=False):
    """One page per entry of panels_per_page; each panel covers one more beat."""
    pages, beat = [], 0
    for n in panels_per_page:
        panels = []
        for _ in range(n):
            beat += 1
            panels.append({"beats": [f"b{beat}"], "illustration": illustration(extra_cast)})
        template = "image_above_text" if n == 1 and panels_per_page != "comic" else f"comic_{n}"
        pages.append({"template": template, "panels": panels})
    reply = {"pages": pages}
    if cover:
        reply["cover"] = illustration()
    if back:
        reply["back_cover"] = illustration()
    return reply


def story_reply(n, speaker="max", extra=None):
    beats = [
        {
            "id": f"b{i + 1}",
            "narration": f"N{i + 1}",
            "lines": [{"speaker": speaker, "text": "hello"}],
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
    assert outline.title_suggestion == "T" and [b.id for b in outline.beats] == ["b1"]
    assert len(llm.calls) == 2
    assert "rejected" in llm.calls[1][1]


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
    assert draft.beats[0].lines[0].speaker == "max"


def test_write_story_rejects_unknown_speaker_and_wrong_beats(tmp_path):
    spec = make_spec(tmp_path)
    outline = make_draft(2).outline
    llm = ScriptedLLM([story_reply(2, speaker="ghost"), story_reply(1), story_reply(2)])
    draft = write_story(spec, outline, llm)
    assert len(draft.beats) == 2 and len(llm.calls) == 3
    assert "ghost" in llm.calls[1][1] and "rejected" in llm.calls[1][1]


def test_new_character_suggestion_returned_not_added(tmp_path):
    spec = make_spec(tmp_path)
    extra = {"new_characters": [
        {"id": "fox", "name": "Fox", "kind": "animal", "description": "a sly fox"},
        {"id": "max", "name": "Max again"},
    ]}
    result = write_story_with_suggestions(spec, make_draft(1).outline, ScriptedLLM([story_reply(1, extra=extra)]))
    assert [c.id for c in result.suggested_characters] == ["fox"]
    assert result.suggested_characters[0].description == "a sly fox"
    assert [c.id for c in spec.characters] == ["max", "zo"]
    assert [c.character_id for c in result.draft.beats[0].cast] == ["max"]


def test_suggest_missing_characters(tmp_path):
    spec = make_spec(tmp_path)
    draft = make_draft(2, lines=True)
    assert suggest_missing_characters(spec, draft) == []
    draft.beats[0].lines.append(Line(speaker="fox", text="x"))
    draft.beats[1].cast.append(CastMember(character_id="owl", outfit="everyday"))
    draft.beats[1].lines.append(Line(speaker="fox", text="y"))
    assert suggest_missing_characters(spec, draft) == ["fox", "owl"]


# ---------------------------------------------------------------------- pages


def test_plan_exact_page_count_picture_book(tmp_path):
    spec = make_spec(tmp_path, pages=12)
    draft = make_draft(12)
    plan = plan_pages(spec, draft, ScriptedLLM([json.dumps(pages_reply([1] * 12))]))
    assert len(plan.pages) == 12
    assert validate_plan(spec, draft, plan) == []
    assert all(p.template == "image_above_text" for p in plan.pages)
    assert plan.pages[0].panels[0].narration == "Narration b1"


def test_plan_wrong_page_count_is_retried(tmp_path):
    spec = make_spec(tmp_path, pages=12)
    draft = make_draft(12)
    llm = ScriptedLLM([json.dumps(pages_reply([1] * 11)), json.dumps(pages_reply([1] * 12))])
    plan = plan_pages(spec, draft, llm)
    assert len(plan.pages) == 12
    assert "11 content pages" in llm.calls[1][1]


def test_plan_comic_panels_and_bubbles(tmp_path):
    spec = make_spec(tmp_path, format_id="a4-comic", pages=2)
    draft = make_draft(5, lines=True)
    reply = pages_reply([2, 3], extra_cast=("max", "zo"))
    plan = plan_pages(spec, draft, ScriptedLLM([json.dumps(reply)]))
    assert [p.template for p in plan.pages] == ["comic_2", "comic_3"]
    assert validate_plan(spec, draft, plan) == []
    for page in plan.pages:
        for panel in page.panels:
            assert len(panel.bubbles) == len(panel.lines) == 2
            for i, bubble in enumerate(panel.bubbles):
                assert bubble.line_index == i
                assert bubble.x == (0.04 if i % 2 == 0 else 0.52)
                assert (bubble.w, bubble.h) == (0.44, 0.2)
                assert bubble.x + bubble.w <= 1 and bubble.y + bubble.h <= 1
                # the tail points toward the panel centre
                assert abs(bubble.tail_x - 0.5) < abs(bubble.x + bubble.w / 2 - 0.5) + 1e-9


def test_many_lines_keep_bubbles_inside_the_panel(tmp_path):
    spec = make_spec(tmp_path, format_id="a4-comic", pages=1)
    draft = make_draft(1)
    draft.beats[0].lines = [Line(speaker="max", text=str(i)) for i in range(12)]
    reply = pages_reply([1])
    reply["pages"][0]["template"] = "comic_1"
    plan = plan_pages(spec, draft, ScriptedLLM([json.dumps(reply)]))
    bubbles = plan.pages[0].panels[0].bubbles
    assert len(bubbles) == 12
    assert all(b.y + b.h <= 1 + 1e-9 for b in bubbles)


def test_picture_book_panels_have_no_bubbles(tmp_path):
    spec = make_spec(tmp_path, pages=1)
    draft = make_draft(1, lines=True)
    plan = plan_pages(spec, draft, ScriptedLLM([json.dumps(pages_reply([1]))]))
    assert plan.pages[0].panels[0].bubbles == []
    assert len(plan.pages[0].panels[0].lines) == 2


def test_plan_adds_cover_not_counted(tmp_path):
    spec = make_spec(tmp_path, pages=2)
    draft = make_draft(2)
    plan = plan_pages(spec, draft, ScriptedLLM([json.dumps(pages_reply([1, 1]))]))
    covers = [i for i in plan.illustrations if i.kind == "cover"]
    assert len(covers) == 1 and covers[0].id == "cover"
    assert len(plan.pages) == 2
    used = {panel.illustration_id for page in plan.pages for panel in page.panels}
    assert "cover" not in used
    assert not [i for i in plan.illustrations if i.kind == "back_cover"]
    assert validate_plan(spec, draft, plan) == []


def test_back_cover_when_the_format_has_one(tmp_path):
    spec = make_spec(tmp_path, pages=1)
    spec.format.front_matter.back_cover = True
    draft = make_draft(1)
    llm = ScriptedLLM([json.dumps(pages_reply([1])), json.dumps(pages_reply([1], back=True))])
    plan = plan_pages(spec, draft, llm)
    assert [i.kind for i in plan.illustrations if i.kind != "scene"] == ["cover", "back_cover"]
    assert "back_cover" in llm.calls[1][1] or "back cover" in llm.calls[0][0] + llm.calls[0][1]


def test_unknown_character_rejected_then_reported(tmp_path):
    spec = make_spec(tmp_path, pages=1)
    draft = make_draft(1)
    bad = json.dumps(pages_reply([1], extra_cast=("ghost",)))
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
    plan_pages(make_spec(tmp_path, pages=1), draft, ScriptedLLM([json.dumps(pages_reply([1]))]))
    assert spec.model_dump() == before


def test_prompts_state_the_language_and_artwork_rules(tmp_path):
    spec = make_spec(tmp_path, pages=1, language="de")
    draft = make_draft(1)
    llm = ScriptedLLM([json.dumps(pages_reply([1]))])
    plan_pages(spec, draft, llm)
    text = llm.calls[0][0] + llm.calls[0][1]
    assert "image_above_text" in text and "English" in text
    assert "no text" in text.lower() or "no letters" in text.lower()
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


def spec_with_places(tmp_path, pages=3):
    spec = make_spec(tmp_path, pages=pages)
    spec.places = [
        Place(id="garden", name="Grandma's garden", description="A green lawn with an apple tree"),
        Place(id="teddy", name="Teddy", kind="thing", description="A brown bear with one ear"),
    ]
    return spec


def tagged_story(*per_beat, speaker="max"):
    beats = [
        {
            "id": f"b{i + 1}", "narration": f"N{i + 1}", "lines": [], "action": "a boy walks",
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


def plan_reply(*panels, cover=None):
    """One page per entry: its beat id, and the illustration's own extra keys."""
    pages = []
    for n, (beat, extra) in enumerate(panels, 1):
        pages.append({"template": "image_above_text", "panels": [
            {"beats": [beat], "illustration": {"description": f"Scene {n}", **extra}}]})
    return json.dumps({"pages": pages, "cover": cover or {"description": "The cover", "cast": []}})


def test_planner_defaults_picture_places_to_its_beats(tmp_path):
    spec = spec_with_places(tmp_path)
    draft = make_draft(3)
    draft.beats[0].places = ["teddy", "garden"]
    draft.beats[1].places = ["garden"]
    llm = ScriptedLLM([plan_reply(("b1", {}), ("b2", {}), ("b3", {}))])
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
    llm = ScriptedLLM([plan_reply(("b1", {}))])
    plan_pages(spec, draft, llm)
    assert '"cover": {"description": "...", "cast": [], "places": []}' in llm.calls[0][1]
    plain = make_spec(tmp_path, pages=1)
    llm = ScriptedLLM([plan_reply(("b1", {}))])
    plan_pages(plain, make_draft(1), llm)
    assert '"cover": {"description": "...", "cast": []}' in llm.calls[0][1]
    assert '"places"' not in llm.calls[0][1]


def test_a_panel_of_several_beats_takes_the_places_of_all_in_order_of_first_appearance(tmp_path):
    spec = spec_with_places(tmp_path, pages=1)
    draft = make_draft(3)
    draft.beats[0].places = ["garden"]
    draft.beats[1].places = ["teddy", "garden"]
    reply = json.dumps({"pages": [{"template": "image_above_text", "panels": [
        {"beats": ["b1", "b2", "b3"], "illustration": {"description": "All three"}}]}],
        "cover": {"description": "c"}})
    plan = plan_pages(spec, draft, ScriptedLLM([reply]))
    assert plan.illustrations[0].places == ["garden", "teddy"]


def test_the_model_may_override_a_pictures_places_and_unknown_ones_are_refused(tmp_path):
    spec = spec_with_places(tmp_path)
    draft = make_draft(3)
    draft.beats[0].places = ["garden"]
    good = plan_reply(("b1", {"places": ["teddy"]}), ("b2", {"places": []}), ("b3", {}),
                      cover={"description": "c", "places": ["garden"]})
    bad = plan_reply(("b1", {"places": ["shed"]}), ("b2", {}), ("b3", {}))
    llm = ScriptedLLM([bad, good])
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
    llm = ScriptedLLM([plan_reply(("b1", {}), ("b2", {}), ("b3", {}))])
    plan_pages(spec, draft, llm)
    summaries = llm.calls[0][1].split("Story beats, in order:")[1].split("Make exactly")[0]
    assert summaries.count('"places"') == 1


# ---------------------------------------------------- speakers, names and continuity


def test_story_rejects_a_speaker_outside_the_beat_cast(tmp_path):
    spec = make_spec(tmp_path)
    outline = make_draft(1).outline
    llm = ScriptedLLM([story_reply(1, speaker="zo"), story_reply(1)])  # zo talks, but only max is there
    draft = write_story(spec, outline, llm)
    assert [line.speaker for line in draft.beats[0].lines] == ["max"]
    assert len(llm.calls) == 2
    feedback = llm.calls[1][1]
    assert "rejected" in feedback and "beat b1: zo speaks but is not in the beat's cast" in feedback


def test_story_prompt_keeps_voices_from_outside_the_scene_in_the_narration(tmp_path):
    llm = ScriptedLLM([story_reply(1)])
    write_story(make_spec(tmp_path), make_draft(1).outline, llm)
    assert (
        "A line's speaker must be in the beat's cast. A voice from outside the scene (a phone, a shout "
        "from another room) is narration, not a line." in llm.calls[0][1]
    )


def test_plan_adds_missing_speakers_to_the_picture_cast(tmp_path):
    spec = make_spec(tmp_path, pages=1)
    zo = spec.characters[1]
    zo.outfits = {"everyday": "", "coat": "a red coat"}
    zo.default_outfit = "coat"
    draft = make_draft(1, lines=True)  # max and zo speak
    plan = plan_pages(spec, draft, ScriptedLLM([json.dumps(pages_reply([1]))]))  # the picture shows max only
    [scene] = [i for i in plan.illustrations if i.kind == "scene"]
    assert [(m.character_id, m.outfit) for m in scene.cast] == [("max", "everyday"), ("zo", "coat")]
    assert speaker_problems(plan) == []
    assert validate_plan(spec, draft, plan) == []


def test_a_comic_beat_over_two_panels_adds_its_speakers_to_the_panel_that_shows_its_words(tmp_path):
    spec = make_spec(tmp_path, format_id="a4-comic", pages=1)
    draft = make_draft(1, lines=True)
    reply = {"pages": [{"template": "comic_2", "panels": [
        {"beats": ["b1"], "illustration": illustration(("max",))},
        {"beats": ["b1"], "illustration": illustration(())},
    ]}], "cover": illustration()}
    plan = plan_pages(spec, draft, ScriptedLLM([json.dumps(reply)]))
    casts = [[m.character_id for m in i.cast] for i in plan.illustrations if i.kind == "scene"]
    assert casts == [["max", "zo"], []]  # the second panel shows the action only, no words


def test_plan_prompt_asks_for_names_poses_and_continuity(tmp_path):
    spec = make_spec(tmp_path, pages=1)
    spec.characters[1].looks = "A small tabby cat with white paws"
    llm = ScriptedLLM([json.dumps(pages_reply([1]))])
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
    llm = ScriptedLLM([json.dumps(pages_reply([1]))])
    plan_pages(spec, make_draft(1), llm)
    rows = {line.split("`")[1]: line for line in llm.calls[0][1].splitlines() if line.startswith("- id `")}
    assert "body: a real animal" in rows["zo"]
    assert "body: a storybook animal" in rows["bun"] and "real animal" not in rows["bun"]
    assert "body:" not in rows["max"]


def test_plan_prompt_example_without_an_animal_in_the_book(tmp_path):
    spec = make_spec(tmp_path, pages=1)
    spec.characters = spec.characters[:1]  # max only
    llm = ScriptedLLM([json.dumps(pages_reply([1]))])
    plan_pages(spec, make_draft(1), llm)
    assert 'on first mention ("Ruby the dog")' in llm.calls[0][1]


def test_speaker_problems_lists_invisible_speakers(tmp_path):
    spec = make_spec(tmp_path, pages=1)
    draft = make_draft(1, lines=True)
    plan = plan_pages(spec, draft, ScriptedLLM([json.dumps(pages_reply([1]))]))
    plan.illustrations[0].cast = [CastMember(character_id="max", outfit="everyday")]  # zo taken out of the picture
    panel = plan.pages[0].panels[0].id
    assert speaker_problems(plan) == [f"panel {panel}: zo speaks but is not in the picture"]
    plan.pages[0].panels[0].lines.append(Line(speaker="zo", text="again"))
    assert speaker_problems(plan) == [f"panel {panel}: zo speaks but is not in the picture"]  # once per speaker


def test_old_plan_with_invisible_speaker_still_validates(tmp_path):
    spec = make_spec(tmp_path, pages=1)
    draft = make_draft(1, lines=True)
    plan = plan_pages(spec, draft, ScriptedLLM([json.dumps(pages_reply([1]))]))
    plan.illustrations[0].cast = []
    assert len(speaker_problems(plan)) == 2
    assert validate_plan(spec, draft, plan) == []
