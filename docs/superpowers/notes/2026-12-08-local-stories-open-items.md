# Open items after the local-stories branch (2026-12-08)

Branch `feature/local-stories`, stacked on `feature/scene-stability`. The final review is clean
after one fix wave. These items were noted by task reviews and left for later. None blocks merging.

## Waiting on a free GPU
- **Real-model run.** A 12-page Polish story through the app's own local backend has not run yet.
  For 2 hours a ComfyUI server (another program) held 4.8 GB of the card.
  - The script is ready: `/tmp/claude-1000/s/169074202270/scratchpad/real-run/real_run.py`.
  - It uses the engine in `~/.cache/bookcreator-t6`.
  - The spike runs (`2026-12-07-story-model-spike.md`) already cover the same prompts with a
    stand-in backend.

## Story writing
- **Polish text.** Qwen3.5 9B's Polish still has grammar errors. The language pass helps but does
  not make the text clean, so a read-through is advised (the README says so). No tested local
  model writes clean Polish fast enough with JSON mode.
- **Bielik.** Bielik 11B writes clean Polish, but this engine refuses its JSON and schema modes.
  Revisit with a newer engine.
- **Polish beat length.** Polish beats run shorter than their targets. The model writes short
  sentences.
- **Idea, not tried.** Outline beat summaries written in English, so the model cannot copy them
  into the book text.
- **Pause.** Pausing a story run discards the parts already written, and resume starts again at
  part 1.
- **Languages without spaces.** Word counts split on spaces, so ja/zh beats look short.
- **Comic outlines.** `_comic_beat_range` ignores template gaps in custom formats.
- **Small wording points.**
  - A spanning beat says "on the panel before".
  - A crowded page can give a re-ask that says "aim for 14–14".
  - The comic long-line feedback says "at most 8" while the trigger is 25 words.
- **Arc parsing.** `arc_turns` takes the first bracket holding a beat id.
- **Real animals.** Their sound examples are English verbs; the model spells the sounds.
- **Suggested characters.**
  - Characters suggested from dropped speakers are always human.
  - "Narrator (V.O.)" can be suggested.
  - An empty description may leave a blank line.
- **Meta-word check.** A bare "beatcie" in a book with a character named Beata is not caught. The
  beat id is still caught.
- **Picture-book targets.** They use the format's first text template.
- **Words written.** The "words written" progress counts the JSON field names too.

## Comics layout
- **Tails.** The tails of upper-row bubbles can cross lower bubbles.
- **Overflow test.** The over-budget test does not assert `bubble_overflow`.
- **Render version.** `RENDER_VERSION` was not bumped for the new first-guess bubble placement.
- **Wordless pages.** A wordless page is labelled "no story parts" in the Pages list.

## GPU and engine
- **Cancel.** A cancel during a cold model load waits up to about 30 s for the first token.
- **Write from description.** It fails at once ("try again") while the card is taken, instead of
  waiting.
- **Nested backends.** A `plain_text()` backend used inside a run would wait on its own parent.
  No caller does this today.

## Migration
- **Photos.** Adding photos no longer marks old OpenAI designs as out of date when they were made
  without photo consent. This is honest: they never used the photos.
- **Picture quality.** `local_quality` now applies to migrated OpenAI books. No real book is
  affected.
- **Retired fields.** New books still write `openai_prompt: ""` and `use_photos_with_openai: false`
  at their defaults.
