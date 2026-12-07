# Local only, with better stories — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Stories are written by a local model in the app's own engine, richer and genre-aware with natural dialogue and text that fills its page, and the app has no paid provider left.

**Architecture:** Genre and audience guides plus layout-derived word targets feed new outline and story prompts; the story is written in chunks. A "local" text provider talks to the app-managed Ollama (built in the scene-stability branch) with a chosen story model. Anthropic, OpenAI and Codex code, keys and wording are removed, and old books migrate to "local" on load.

**Tech Stack:** Python 3.12, FastAPI, Pydantic 2, httpx; Ollama (app-managed, pinned); Svelte 5 + TS, Vitest, Playwright.

**Specs:** docs/superpowers/specs/2026-12-07-story-writing-design.md and docs/superpowers/specs/2026-12-07-local-only-design.md (the engine is the one of docs/superpowers/specs/2026-12-07-scene-stability-design.md §4b).

## Global Constraints

- `tests/test_fingerprint_pins.py` is unchanged; `PROMPT_VERSION` is not bumped. Story text is not in any picture fingerprint; nothing in this plan may change a picture or reference fingerprint of an existing book.
- Old `book.yaml` (any `text_provider`, `image_provider: openai`, OpenAI fields, no genre) and old prefs files load; models stay `extra="forbid"` (migrate in a `model_validator(mode="before")`).
- Tests use fake providers only; no model runs in the test suite. Nothing is downloaded without the author pressing a button. Calls to the local engine use `engine.local_http.client()` (no proxy).
- No paid requests, ever: after Task 6 the code cannot make one.
- Never write under `output/` or `~/.ollama`. `/tmp` has a small per-user quota: clean up your own temp files; keep big files in `~/.cache/`.
- Commit with explicit paths, never `git add -A`. End each message with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never push.
- Full check before each task's last commit: `uv run pytest -q && npm --prefix web test && npm --prefix web run check && npm --prefix web run build && npx --prefix web playwright test`.
- UI copy: plain words; WCAG (text ≥ 4.5:1, every control labelled); the in-page `Select` for choices.

## Review Focus

1. A book made before this plan (text provider anthropic/openai/codex/ollama, image provider openai, no genre): it opens, its pictures stay up to date, and the Story step works with the local model.
2. A story request while a picture batch runs: it neither fails with "out of memory" nor puts two models on the card; the author sees why it is slow or waiting.
3. A model answer that breaks JSON or the rules in chunk 3 of 4: only that chunk is retried; chunks 1–2 are kept; a final failure says which part failed.
4. Text that is far longer than its box (a too-eager model): the length check sends it back once; a page that still overflows is reported by the existing fit check, never silently cut.
5. The engine or the story model is not installed: the Story step says what to install and links to Settings; nothing tries a paid fallback.

---

### Task 1: Genre and audience guides; text capacity per page and panel

**Files:**
- Create: `src/bookcreator/story/genres.py` (genre guides, audience bands), `src/bookcreator/story/capacity.py` (word capacity).
- Modify: `src/bookcreator/core/models.py` (`StoryInputs.genre: str = ""`), `web/src/routes/NewBook.svelte` (or the form that edits story inputs) and `web/src/routes/steps/BookSettings.svelte`, `web/src/lib/types.ts`, `web/src/lib/bookForm.ts`.
- Test: `tests/test_genres.py`, `tests/test_capacity.py`, the forms' vitest files.

**Interfaces:**
- Produces: `GENRES: list[tuple[str, str]]` (value, label) in the order of spec §1; `genre_guide(genre: str) -> str` (built-in guide text; a generic guide naming the genre for unknown text; "" → the generic children's/general guide by audience); `audience_band(spec: BookSpec) -> Literal["2-4","5-7","8-10","11-13","teen","adult"]` and `audience_guide(band) -> str`; `page_word_capacity(spec, template: str, panel_index: int | None = None) -> int` and `panel_bubble_budget(spec, template, panel_index) -> tuple[int, int]` (max bubbles, max words per bubble).
- [ ] **Step 1: Write the failing tests:** genre empty in an old book loads; `genre_guide("horror")` mentions peril and atmosphere; horror for band "5-7" is softened by the audience guide (a test that the combined guide for horror + 5-7 contains "spooky" and not "gore"); capacity grows with the text slot and shrinks with `body_pt` (12 pt > 16 pt); a page template without a text slot → 0; a comic panel budget is ≥ 1 bubble and ≤ 6. Vitest: the Genre select shows the spec's list and "Other…" reveals a text box; saving keeps the value.
- [ ] **Step 2:** Run; see them fail.
- [ ] **Step 3: Implement.** Capacity: chars per line = slot width / (0.5 em at body_pt), lines = slot height / (body_pt × line_height), words = chars × lines / 6 (spec §3). Guides: 4–8 lines each, plain English, respectful of children (spec Goal 2).
- [ ] **Step 4:** Full check; commit `feat(story): genre and audience guides, and text capacity per page and panel`.

### Task 2: Outline with structure; story written in chunks with word targets and natural dialogue

**Files:**
- Modify: `src/bookcreator/story/planner.py` (`generate_outline`, `write_story_with_suggestions`, `_book_block`, `_characters_block`, `_system`), `src/bookcreator/core/models.py` (`Outline.premise_line: str = ""`, `Outline.arc: list[str] = []`, `Outline.setups: list[Setup] = []` with `Setup(setup_beat, payoff_beat, what)`), `src/bookcreator/services/story.py` (progress "Writing part N of M"), `src/bookcreator/testing/fake_providers.py`.
- Test: `tests/test_planner.py`, `tests/test_story_api.py`.

**Interfaces:**
- Consumes: Task 1's guides and `page_word_capacity`.
- Produces: `CHUNK_BEATS = 4` (3 for comics); `word_targets(spec, outline) -> dict[str, tuple[int, int]]` (beat id → (low, high)); progress events for the story run `{"part": n, "parts": m}` shown by the Story step.
- [ ] **Step 1: Write the failing tests:**
  - outline prompt asks for want, obstacle, stakes, turning points, setups/payoffs, character change; a subplot only when content pages ≥ 16 or comic beats ≥ 30; an old outline without the new fields loads.
  - the system role names the genre and audience ("an author of <genre> for <band>"), never "children's … editor" for an adult horror book.
  - a 12-beat picture book is written in 3 requests of 4 beats; each request carries the summary so far and the previous beat's full text; a rule error in chunk 3 resends only chunk 3.
  - each beat in the prompt carries its word range; a beat under half its low target is sent back once with "beat b4 is 12 words; aim for 45–65"; a second short answer is accepted.
  - picture book prompt no longer says "use `lines` sparingly"; comic prompt asks for conversations of several lines within the panel's bubble budget and each character speaking in their own voice.
  - the prompt asks for natural, idiomatic text in the book's language.
  - every existing planner test still passes (ids, cast, speakers in the picture, places).
- [ ] **Step 2:** Run; see them fail.
- [ ] **Step 3: Implement.** Keep `ask_json` and its retry; chunk validation reuses `story_problems` + `_speakers_outside_the_cast` per chunk.
- [ ] **Step 4:** Full check; commit `feat(story): structured outlines, chunked writing with word targets, natural dialogue by genre`.

### Task 3: Comic panels hold real conversations

**Files:**
- Modify: `src/bookcreator/story/planner.py` (`default_bubbles`, `plan_pages` comic guidance), possibly `src/bookcreator/render/bubbles.py` constants.
- Test: `tests/test_comics.py`, `tests/test_render.py`.

- [ ] **Step 1: Write the failing tests:** `default_bubbles` with 5 lines places 5 bubbles in reading order (top-left → bottom-right for ltr, mirrored for rtl), none overlapping, all inside the panel, sized down with the count; with a caption they start under it; the plan prompt passes each panel's bubble budget; a rendered comic page with a 5-line panel at the default size has no `bubble_overflow` for lines of ≤ 25 words.
- [ ] **Step 2:** Run; see them fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4:** Full check; commit `feat(comics): panels place a whole conversation in reading order`.

### Task 4: Spike — choose the story models

**Files:**
- Create: `scripts/spike_story_models.py`, `docs/superpowers/notes/2026-12-07-story-model-spike.md`.

- [ ] **Step 1:** Using the app's engine in `~/.cache/bookcreator-t6/` (Task 6 of the scene-stability plan; `LocalEngine`), pull candidates (confirm tags in the Ollama library): `qwen3:8b`, `qwen3.5:9b` if published, `gemma3:12b`, and a Bielik 11B GGUF build (Polish). If the GPU is held by another program, wait for it to be free (check `nvidia-smi` every few minutes, at most 2 hours) and say so in the report; never stop another program.
- [ ] **Step 2:** For each, run the app's real outline → story → page plan (Tasks 2–3 prompts, through a `TextBackend` pointed at the engine with `format: "json"`) on two fixed books: a 12-page Polish picture book (a woman and her dog, genre Adventure, ages 5–7) and a 16-page English comic (genre Mystery, teen). Record: valid first answers, retries, length-target hit rate, total time, words/s, peak GPU memory, and a read-through note on story quality and dialogue (Polish grammar for Polish).
- [ ] **Step 3:** Pick a default and 1–2 alternatives with labels (e.g. "faster", "better writing, slower"); record tags, sizes, recommended options (temperature, `think`), and the pass/fail against the local-only spec's Evaluation. Commit the script and the notes.

### Task 4b: Pages grouped in code; the page plan asked in small parts (from the spike)

The Task 4 spike found two problems. No model kept a comic's page count: it made 7, 39 or 59 pages for 16. The page plan of a 64-beat comic needs about 21K tokens.

**Files:** `src/bookcreator/story/planner.py` (`generate_outline` beat count, `plan_pages`), tests in `tests/test_planner.py` and `tests/test_comics.py`, and `testing/fake_providers.py`.

**Interfaces:** produces `group_beats(spec, beat_ids) -> list[list[list[str]]]`: pages → panels → beat ids, decided in code. `PLAN_CHUNK_PAGES = 4`.

- [ ] **Step 1: Write the failing tests:**
  - **Comic outline size.**
    - The comic outline prompt asks for about `round(content_pages × 2.5)` beats, clamped to the format's range (for example "about 40 beats (between 16 and 64)").
    - An outline with a beat count outside the range is sent back with feedback naming the count.
    - A picture-book outline with fewer beats than content pages is sent back.
  - **`group_beats`.**
    - It spreads beats over exactly `content_pages` pages in story order, every beat once.
    - Comic pages hold between `panels_min` and `panels_max` panels, as evenly as possible, one beat per panel. When there are more beats than panels allow, a panel shows consecutive beats.
    - Picture-book pages show one beat each, or consecutive beats when there are more beats than pages. Automatic plans make no spreads.
  - **`plan_pages`.**
    - It asks the model in parts of at most `PLAN_CHUNK_PAGES` pages.
    - Each part gets its pages' fixed grouping.
    - For each page the model chooses a `template` among those matching the page's panel count, and writes each picture (description, cast, places).
    - Each part carries the previous picture's description for continuity.
    - The covers come in a final small request.
    - A rule error re-asks only that part.
    - The whole plan still passes `validate_plan`.
  - **Request size.** A 64-beat comic's largest page-plan request stays under 6K tokens, estimated at 4 characters per token.
- [ ] **Step 2:** Run the tests; see them fail.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the full check. Commit `feat(story): pages grouped in code and planned a few at a time`.

### Task 4c: Writing fixes from the spike

**Files:** `src/bookcreator/story/planner.py`, `src/bookcreator/core/models.py` (`Outline.voices: dict[str, str] = {}`), tests.

- [ ] **Step 1: Write the failing tests:**
  - **Voices.**
    - The outline asks for one concrete voice note per declared character, for example "short, sarcastic, asks questions". These are stored in `Outline.voices`.
    - Every story part uses a character's note in place of the generic voice line. An old outline without voices still works.
  - **Real animals.** A character with `animal_body == "real"` is described in the characters block as making only animal sounds, never words. The story prompt says the same.
  - **Arc labels.** The outline prompt says the arc labels stay in English. Turns are parsed by their `(bN)` ids whatever the label words are.
  - **Undeclared speakers.**
    - The outline and story prompts say that only declared characters speak.
    - When the last try of a part fails only because of speakers who are not declared characters, those lines are dropped. Each such name is offered as a suggested new character. The story never fails for that alone.
  - **Length targets.**
    - Each beat's target is also given in sentences. Narration runs at about 13 words a sentence: "about 4–5 sentences (44–67 words)".
    - A beat is sent back when it is under 70% of its low target. This replaces "under half".
    - The comic range is 40–80% of the panel ceiling, instead of 60–90%.
    - The 2–4 audience band gets 60% of the picture-book targets.
- [ ] **Step 2:** Run the tests; see them fail.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the full check. Commit `feat(story): voices, silent real animals and better length targets`.

### Task 4d: Spike rerun on the fixed planner

- [ ] Run `scripts/spike_story_models.py`:
  - with `qwen3.5:9b` on both books;
  - with Bielik v3.1 (`--format none`) on the Polish book at temperature 0.7 and at 0.3.
- [ ] Record in the spike notes under "Rerun after Tasks 4b–4c":
  - whether the comic now finishes;
  - the length hit rate;
  - the voices;
  - whether the animals stay silent;
  - Bielik's validity, time and Polish.
- [ ] Confirm or change the pick. Commit the notes.

### Task 4e: Prompt variants and a language pass (from the follow-up experiments)

Evidence: the spike notes, "Follow-up experiments".

**Files:** `src/bookcreator/story/planner.py`, `src/bookcreator/story/capacity.py`, `src/bookcreator/services/story.py` (progress), `testing/fake_providers.py`, tests.

- [ ] **Step 1: Write the failing tests:**
  - **Comics.**
    - Story parts hold 2 beats (`COMIC_CHUNK_BEATS = 2`).
    - When two or more characters who can speak are in a beat's cast, the beat asks for "at least 3 lines".
  - **Both formats.**
    - Each beat's outline summary appears under the label "What happens (do not copy these words; write the scene: what they see, do, say and feel)".
    - The prompt says "Never mention beats, ids or the outline in the text".
  - **A code check.**
    - A part whose narration or lines contain a beat id (`\bb\d+\b`) or the word "beat" is sent back as a rule error.
    - So is a real animal's line in a non-English book that contains an English sound word (woof, bark, growl, grumble, meow, purr, whine).
  - **Language-aware capacity.**
    - Words are estimated from a per-language average word length, `WORD_CHARS = {"en": 6.0, "pl": 7.0, …}` with a default of 6.5.
    - `SENTENCE_WORDS` is per language (`en` 13, `pl` 9).
    - When a beat is sent back for being short, the feedback asks for concrete additions ("add 2–3 sentences: what they see, hear and feel") on top of the numbers.
  - **The language pass.**
    - For a book whose language is not English, after all parts are written, the story model rereads the text in parts of 4 beats. It fixes grammar, spelling, agreement, invented words, calques and unnatural phrasing, and keeps the meaning, speakers, the number of lines, real animals' sound-only lines and the length.
    - A part is kept only if it has the same ids, the same speakers and line counts, and words within ±15%. Otherwise the original part is kept.
    - Progress shows "Checking the language, part N of M".
    - English books skip the pass.
    - Cancel stops between parts.
- [ ] **Step 2:** Run them; see them fail.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the full check. Commit `feat(story): no copied summaries, comic parts of two beats, language pass for non-English books`.

### Task 5: The "local" text provider and the story model choice

**Files:**
- Modify: `src/bookcreator/engine/models.py` (story models from Task 4), `src/bookcreator/text/ollama.py` (or a new `text/local.py`), `src/bookcreator/text/factory.py`, `src/bookcreator/settings/prefs.py`, `src/bookcreator/core/models.py` (`GenerationSettings.text_provider` → "local"; migration), `src/bookcreator/jobs/queue.py` (text runs and the GPU gate), `web/src/components/LocalAiSection.svelte`, `web/src/routes/steps/Story.svelte`, `web/src/lib/api.ts`, `web/src/lib/types.ts`.
- Test: `tests/test_text.py`, `tests/test_engine.py`, `tests/test_jobs.py`, `tests/test_settings.py`, vitest files.

**Interfaces:**
- Produces: `Preferences.story_model: str` (a story model id from `engine.models.MODELS`, default from Task 4); `make_text_backend(...)` returns the local backend for "local"; the backend uses `format: "json"`, `stream: true` with word-count progress, timeout 1800 s, the model's options from Task 4.
- [ ] **Step 1: Write the failing tests:** the local backend posts to the engine with the chosen tag, JSON format and streams progress; a story request while a picture batch runs waits for the queue's GPU gate or runs with `num_gpu: 0` (pick one per the local-only spec §1 and the queue's gate — the spec says CPU; if the queue already serialises text runs behind picture runs, keep that and show "Waiting for the pictures to finish" instead; record the choice); with the engine or story model not installed the Story step shows "Install the local AI engine and a story model in Settings" with a button to that section; Settings lists story models with Install/Remove, sizes and labels, and a "Story model" select of the installed ones.
- [ ] **Step 2:** Run; see them fail.
- [ ] **Step 3: Implement.**
- **From the Task 4 spike** (see `docs/superpowers/notes/2026-12-07-story-model-spike.md`):
  - **Story models.** Default `qwen3.5:9b`, "Qwen3.5 9B — recommended". No alternative ships: Bielik was withdrawn after Task 4d because the engine cannot run it in JSON mode. The model list keeps room for more.
  - **Per-model options.** `json_mode` is off for Bielik, whose replies are parsed by `_extract_json`. Also temperature, top_p, `think: false`, and `num_ctx` (8192, or sized from the request up to 24576).
  - **Engine errors.**
    - A 500 "token repeat limit" is a retryable bad answer.
    - A 400 (prompt longer than `num_ctx`, or samplers) and `done_reason: "length"` raise a clear error.
  - **Stopping.** A stop check runs between `ask_json` attempts, so a cancelled run cannot overlap a new one on the engine.
  - **Non-English books.** The Story step says that the text is checked for language, and that a read-through is still advised.
- [ ] **Step 4:** Full check; screenshots of Settings and the Story step (not installed / installed / writing part 2 of 3) into `/tmp/claude-1000/s/169074202270/scratchpad/story-t5/`, looked at; commit `feat: stories are written by a local model in the app's engine`.

### Task 6: Remove paid providers (backend) and migrate old books

**Files:**
- Delete: `src/bookcreator/text/anthropic.py`, `src/bookcreator/text/openai.py`, `src/bookcreator/text/codex.py`, `src/bookcreator/images/openai.py`, their tests.
- Modify: `pyproject.toml` (drop `anthropic`, any `openai`), `src/bookcreator/settings/secrets.py` (removed or reduced to nothing the app reads), `src/bookcreator/api/routes/settings.py`, `src/bookcreator/core/models.py` (`image_provider` always "local"; old values migrate), `src/bookcreator/settings/prefs.py`, `src/bookcreator/services/*` and `jobs/queue.py` (paid flags, cost estimates in money, "may be charged"), `src/bookcreator/context.py`, `src/bookcreator/app.py`, `src/bookcreator/testing/*`.
- Test: `tests/test_models.py`, `tests/test_settings.py`, `tests/test_fingerprint_pins.py` (unchanged, must pass), the rest updated.

- [ ] **Step 1: Write the failing tests:** an old book with `text_provider: anthropic` and `image_provider: openai` and OpenAI fields loads as local and saves without the removed fields only when that changes no fingerprint (pins pass); old prefs load; `grep -ri "anthropic\|openai\|codex" src/` finds only the migration code and staleness code that reads old recorded providers; no route accepts an API key; the batch estimate has no money.
- [ ] **Step 2:** Run; see them fail.
- [ ] **Step 3: Implement.** Keep `recorded_provider` / `photo_paths_used` reading an old "openai" value (local-only spec, Constraints).
- [ ] **Step 4:** Full check; commit `feat!: BookCreator is local only — no paid providers, no API keys`.

### Task 7: Remove paid providers (UI) and update the README

**Files:**
- Delete: `web/src/components/SecretsSection.svelte` and its test.
- Modify: `web/src/routes/Settings.svelte`, `web/src/routes/steps/BookSettings.svelte`, `web/src/routes/NewBook.svelte`, `web/src/components/CharacterCard.svelte`, `PlaceCard.svelte`, `PhotoInput.svelte`, `SubjectCard.svelte` ("Use photos with OpenAI"), `BatchConfirm.svelte`, `web/src/lib/providers.ts`, `prefsForm.ts`, `bookForm.ts`, `presetForm.ts`, `PresetEditor.svelte` (OpenAI prompt field hidden), `types.ts`, fixtures, e2e; `README.md` (providers, privacy, local engine, how to remove old keys from the keyring: `keyring del bookcreator openai_api_key` and `… anthropic_api_key`).
- Test: the affected vitest and e2e files.

- [ ] **Step 1: Write the failing tests:** no provider picker, no API-key section, no "charged" wording anywhere in `web/src` (a grep test), photos text says they stay on this computer; e2e full book flow runs local-only with fakes.
- [ ] **Step 2:** Run; see them fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4:** Full check; screenshots of Settings and a character card; commit `feat(web)!: local only — no provider pickers, keys or costs; README updated`.

---

## Final: whole-branch review and evidence

- [ ] One fresh whole-branch review (most capable model) with this plan and both specs; one fix wave; one scoped re-review.
- [ ] Full verification; report the counts.
- [ ] A real run (GPU free permitting): on a scratch copy of a book (never `output/`), write a 12-page Polish story with the default story model; record time and a quality note.
- [ ] `superpowers:finishing-a-development-branch`. Do not push or merge without the author's instruction.
