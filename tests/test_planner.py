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
from bookcreator.story.capacity import page_word_capacity, panel_bubble_budget
from bookcreator.story.planner import (
    CHUNK_BEATS,
    DIALOGUE_LINES,
    LINE_BREAK_WORDS,
    PlanningError,
    ask_json,
    chunk_beats,
    default_bubbles,
    generate_outline,
    plan_pages,
    suggest_missing_characters,
    word_targets,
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


# Enough words that a beat is not sent back for being short (a page of the test books asks for 44-67).
PAD = " " + " ".join(["word"] * 44)


def story_reply(n, speaker="max", extra=None):
    beats = [
        {
            "id": f"b{i + 1}",
            "narration": f"N{i + 1}{PAD}",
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


def test_the_page_plan_prompt_gives_each_panels_bubble_budget(tmp_path):
    spec = make_spec(tmp_path, format_id="a4-comic", pages=2)
    draft = make_draft(5, lines=True)
    llm = ScriptedLLM([json.dumps(pages_reply([2, 3], extra_cast=("max", "zo")))])
    plan_pages(spec, draft, llm)
    user = llm.calls[0][1]
    for template in spec.format.templates:
        counts = [panel_bubble_budget(spec, template, i)[0] for i in range(int(template[-1]))]
        row = next(r for r in user.splitlines() if r.startswith(f"- `{template}`"))
        if len(counts) == 1:
            assert f"its panel holds at most {counts[0]} speech bubbles" in row
        else:
            listed = ", ".join(str(c) for c in counts[:-1]) + f" and {counts[-1]}"
            assert f"its panels hold at most {listed} speech bubbles" in row, row
    assert "one bubble per line" in user
    assert "a beat with a long conversation" in user


def test_plan_bubbles_take_the_shape_of_their_panel(tmp_path):
    from bookcreator.story.capacity import panel_shape

    spec = make_spec(tmp_path, format_id="a4-comic", pages=1)
    draft = make_draft(2)
    draft.beats[0].lines = [Line(speaker="max", text=f"Line {i}") for i in range(6)]
    reply = pages_reply([2])
    plan = plan_pages(spec, draft, ScriptedLLM([json.dumps(reply)]))
    panel = plan.pages[0].panels[0]
    shape = panel_shape(spec, "comic_2", 0)
    assert panel.bubbles == default_bubbles(panel.id, panel.lines, bool(panel.narration), aspect=shape)
    assert panel.bubbles != default_bubbles(panel.id, panel.lines, bool(panel.narration))  # a wide panel: narrower bubbles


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
    outline = generate_outline(make_spec(tmp_path), ScriptedLLM([reply]))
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
    assert "an author of spooky stories for children aged 5 to 7" in system
    assert "spooky" in user and "dread" not in user  # the audience wins over the genre


# ------------------------------------------------------- chunked writing with word targets


def beats_reply(ids, words=45, speaker="max", lines=1):
    """A valid answer for these beat ids, each `words` words long (narration and lines together)."""
    beats = []
    for beat_id in ids:
        said = [{"speaker": speaker, "text": "hello"}] * lines
        narration = " ".join([f"{beat_id}-text"] + ["word"] * (words - 1 - lines))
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
    draft = write_story_with_suggestions(spec, outline, llm, progress=lambda n, m: seen.append((n, m))).draft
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
    assert rows[:2] == ["- b1: s", "  Written: b1-text word word word word word word word word word word word word "
                        "word word word word word word word word word word word word …"]
    assert sum(line.startswith("  Written:") for line in rows) == 3
    assert "The last beat written (b4), in full:\nNarration: b4-text word" in second
    assert "max: hello" in second.split("The last beat written")[1]
    assert "The story so far" not in llm.calls[0][1]


def test_a_rule_error_in_one_part_resends_only_that_part(tmp_path):
    spec = make_spec(tmp_path)
    outline = make_draft(12).outline
    llm = ScriptedLLM([
        beats_reply(ids(1, 4)), beats_reply(ids(5, 8)),
        beats_reply(ids(9, 12), speaker="ghost"), beats_reply(ids(9, 12)),
    ])
    draft = write_story(spec, outline, llm)
    assert [b.id for b in draft.beats] == ids(1, 12)
    assert len(llm.calls) == 4
    resent = llm.calls[3][1]
    assert "Write part 3 of 3" in resent and "rejected" in resent and "ghost" in resent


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
        assert f"- {beat_id} ({low}–{high} words): s" in llm.calls[0][1]


def test_a_picture_book_page_aims_for_most_of_its_text_box_less_room_for_dialogue(tmp_path):
    spec = make_spec(tmp_path)
    capacity = page_word_capacity(spec, spec.format.templates[0])
    room = capacity - DIALOGUE_LINES * LINE_BREAK_WORDS
    assert word_targets(spec, make_draft(12).outline)["b1"] == (round(room * 0.6), round(room * 0.9))
    # twice the beats: each has half a page
    half = capacity / 2 - DIALOGUE_LINES * LINE_BREAK_WORDS
    assert word_targets(spec, make_draft(24).outline)["b1"] == (round(half * 0.6), round(half * 0.9))
    # a tiny text box still asks for 15 words
    spec.format.typography.body_pt = 40
    assert word_targets(spec, make_draft(12).outline)["b1"] == (15, 15)


def test_a_comic_beat_aims_for_its_panels_bubbles_not_the_panels_whole_capacity(tmp_path):
    spec = make_spec(tmp_path, format_id="a4-comic", pages=4)
    assert chunk_beats(spec) == 3
    one_panel = word_targets(spec, make_draft(4).outline)["b1"]  # one beat per page: comic_1
    bubbles, _words = panel_bubble_budget(spec, "comic_1", 0)
    ceiling = min(bubbles * 15, page_word_capacity(spec, "comic_1", 0))  # bubbles of 15 words on average
    assert one_panel == (round(ceiling * 0.6), round(ceiling * 0.9))
    assert ceiling < page_word_capacity(spec, "comic_1", 0)  # the bubbles, not the whole panel
    four = word_targets(spec, make_draft(16).outline)["b1"]  # four beats per page: comic_4
    smallest = min(min(panel_bubble_budget(spec, "comic_4", i)[0] * 15, page_word_capacity(spec, "comic_4", i))
                   for i in range(4))
    assert four == (round(smallest * 0.6), round(smallest * 0.9)) and four[1] < one_panel[1]


def test_a_short_beat_is_sent_back_once_and_a_second_short_answer_is_kept(tmp_path):
    spec = make_spec(tmp_path)
    outline = make_draft(4).outline
    low, high = word_targets(spec, outline)["b4"]
    short = json.loads(beats_reply(ids(1, 4)))
    short["beats"][3]["narration"] = "Only a few words here, eleven in all, far too short."
    short = json.dumps(short)
    llm = ScriptedLLM([short, short])
    draft = write_story(spec, outline, llm)
    assert len(llm.calls) == 2
    assert f"beat b4 is 12 words; aim for {low}–{high}" in llm.calls[1][1]
    assert "beat b1" not in llm.calls[1][1].split("wrong length:")[1].split("\n")[0]
    assert "Only a few words here" in llm.calls[1][1]  # the answer to lengthen is shown
    assert draft.beats[3].narration.startswith("Only a few words")


def test_a_beat_too_long_for_its_page_is_sent_back_and_the_better_answer_kept(tmp_path):
    spec = make_spec(tmp_path)
    outline = make_draft(1).outline
    capacity = page_word_capacity(spec, spec.format.templates[0])
    llm = ScriptedLLM([beats_reply(["b1"], words=capacity), beats_reply(["b1"], words=50)])
    draft = write_story(spec, outline, llm)
    assert len(llm.calls) == 2 and f"beat b1 is {capacity} words" in llm.calls[1][1]
    assert len(draft.beats[0].narration.split()) == 49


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
    assert "Where the moment is a conversation, let the characters talk in `lines`" in user
    assert "Write natural, idiomatic Polish (pl)" in user and "sounds translated" in user
    assert "own voice" in user


def test_comic_prompt_asks_for_conversations_within_the_bubble_budget(tmp_path):
    spec = make_spec(tmp_path, format_id="a4-comic", pages=1)
    spec.characters[0].personality = "grumpy but kind"
    outline = make_draft(4).outline  # four beats on one page: comic_4
    bubbles, words = min((panel_bubble_budget(spec, "comic_4", i) for i in range(4)))
    llm = ScriptedLLM([beats_reply(ids(1, 3), words=30), beats_reply(["b4"], words=30)])
    write_story(spec, outline, llm)
    assert len(llm.calls) == 2  # parts of three beats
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
    llm = ScriptedLLM([beats_reply(ids(1, 3), words=6), beats_reply(["b4"], words=6)])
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
