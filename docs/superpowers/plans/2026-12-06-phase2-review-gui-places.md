# Phase 2: Release Fixes, Refactors, GUI and Places & Things — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make BookCreator release-ready and add Places & things. This plan:
- fixes the whole-branch review's Important findings;
- does the refactors that make the feature cheap (SOLID/DRY);
- improves the GUI;
- adds reference images for places and objects, used in scenes.

**Architecture:**
1. **Backend first.** Release fixes, then the shared seams: one write path under the book lock, typed accessors, provider capabilities owning reference roles and budgets, a cached staleness view, and a generic "subject" pipeline.
2. **The web.** Shared view-sync and action helpers, a step scaffold, then the GUI work.
3. **Places & things last.** They are built on the generic subject pipeline and generic UI cards.

**Tech Stack:**
- Backend: Python 3.12, uv, Pydantic 2, FastAPI.
- Web: Svelte 5 + TS + Vite, Vitest, Playwright.
- Local engine: FLUX.2-klein-4B NF4.

**Sources:** the plan argues from these. Executors read the parts their task names.
- Spec: `docs/superpowers/specs/2026-12-06-places-and-things-design.md`. For all other behaviour the original `docs/superpowers/specs/2026-12-05-bookcreator-design.md` still holds.
- Code review: `.superpowers/sdd/2026-12-05-bookcreator/phase2-code-review.md`. IDs I1–I4, M1–M7 and D1–D9 below refer to it, and it gives the file:line and the fix for each.
- GUI review: `.superpowers/sdd/2026-12-05-bookcreator/phase2-gui-review.md`. IDs G1–G10, Q1–Q15 and L1–L5. Its screenshots are in `/tmp/claude-1000/s/169074202270/scratchpad/gui/shots/`.
- Ledger: `.superpowers/sdd/2026-12-05-bookcreator/progress.md`, for rulings and deferred minors.

## Global Constraints

All of the original plan's Global Constraints still hold (`docs/superpowers/plans/2026-12-05-bookcreator.md`, "Global Constraints"):
- API keys never in files, logs or arguments;
- no paid requests in tests;
- Pydantic `extra="forbid"`;
- atomic writes;
- fake providers only through `context.default_context()`;
- commits with explicit paths;
- no merge or push without the author's instruction.

The rest are specific to this plan.

**Backward compatibility**
- Existing books open unchanged.
- A picture with no places and things keeps a **byte-identical** illustration fingerprint.
- A character keeps a byte-identical reference-inputs fingerprint.
- `schema_version` stays `1`.
- New model fields default to empty or `"full"`.
- `PROMPT_VERSION` is not bumped. That is ruled: M4 stays deferred.

**Ids and data**
- Ids are unique across characters and places.
- Deleting a subject clears its state entries.
- A new subject never inherits an old look.

**Reference budget and limits**
- The reference budget is checked and refused with words. It is never trimmed.
- Places and things have caps: name ≤ 80 characters, description ≤ 600 characters.

**Privacy**
- Photos go to OpenAI only with the item's own consent.
- EXIF and GPS are always stripped.
- Consent is judged under the provider the item was made with (I1).

**UI rules**
- Every new Svelte load follows the latest-wins rules from Task 18a: a newer load wins, an action's answer wins over older loads, and typed or saving text wins over any load. Use the helpers from Task 6.
- Contrast: text at least 4.5:1, borders and controls at least 3:1 (G7).
- One primary button per screen state (G9).

## Review Focus

1. A book made before this plan is opened after it. Every existing picture and reference stays "fresh", and every candidate keeps its choice. Task 3 pins the fingerprints with literal hex values before any refactor, and Tasks 9 and 10 assert them again.
2. The author switches between OpenAI and the local engine, back and forth, with photos and consent off. Nothing goes stale and nothing is refused (Task 1).
3. The author re-plans the pages, with a different count or a re-generated plan. Scenes whose beats are unchanged keep their ids, versions and choices, and no picture of one scene ever appears as chosen on another (Task 2).
4. The author deletes a place called "garden", then creates a character or place with the same name. The new one starts with no looks, approvals or acceptances (Task 9).
5. A picture with 3 characters and a place on the local engine is refused before any request, with a message naming the picture and offering the lighter mode. With the lighter mode it is generated and all 4 subjects are recognisable (Tasks 10, 11 and 12, the last on the GPU).

---

### Task 1: Release fixes: provider switch, generate-more acceptance, deleting a busy book (I1, M3, M6)

**Files:**
- Modify:
  - `src/bookcreator/core/staleness.py` (`photo_paths_used`, `_reference_inputs`, `_cast_inputs`, `references_status`)
  - `src/bookcreator/core/models.py` (`ReferenceSet.provider: Literal["openai","local"] | None = None`)
  - `src/bookcreator/services/characters.py` (`approve_references` records the provider)
  - `src/bookcreator/services/illustrations.py:374-375`
  - `src/bookcreator/api/routes/library.py:84-91`
- Test: `tests/test_staleness.py`, `tests/test_illustrations_api.py`, `tests/test_library_api.py`. Use the existing test files these areas already use; find them with `grep -l`.

**Interfaces:**
- Produces:
  - `photo_paths_used(spec: BookSpec, subject: Character, provider: str | None = None) -> list[str]`. `provider=None` means the current provider.
  - `ReferenceSet.provider`.
- For a recorded reference set, the provider is `references.provider`. If that is `None` (an old book), fall back to the provider in the candidate metadata of the canonical design. If that is missing too, use the current provider.
- For a picture, the provider is the one in its candidate metadata.

- [ ] **Step 1: Write the failing tests.**
  - `test_switching_provider_keeps_photo_characters_fresh`: an OpenAI book, a character with photos and `use_photos_with_openai=False`, references approved, a scene chosen. Set `image_provider="local"`. Assert:
    - `references_status(...) == "fresh"`;
    - `illustration_status(...) == "fresh"`;
    - `scene_request` builds without `BookError`.
    - Then switch back to `"openai"` and assert the same.
  - `test_new_designs_use_the_current_provider_photos`: after the switch to local, `design_request(...).references` contains the photos.
  - `test_generate_more_keeps_accept_as_is_until_a_new_version_is_chosen`: accept a stale picture, call `generate(... more ...)`, make the fake provider fail the run, and assert `illustration_status == "accepted"`.
  - `test_delete_book_with_active_jobs_is_refused`: a running job gives 409 `{"code": "jobs_running"}`, and the folder still exists.
- [ ] **Step 2: Run them and confirm they fail.** `uv run pytest -q -k "switching_provider or current_provider_photos or generate_more_keeps or active_jobs_is_refused"` should give 4 failures.
- [ ] **Step 3: Implement.**
  - Staleness judges photos under the recorded provider. New requests use the current provider.
  - Remove `forget_acceptance` from `generate`.
  - The library delete raises `Conflict("jobs_running", ...)` while `book.queue.has_active_jobs()`.
- [ ] **Step 4: Run the full suite.** `uv run pytest -q` should all pass.
- [ ] **Step 5: Commit.** `fix: provider switch keeps photo characters fresh; generate-more keeps acceptance; no deleting a busy book`.

### Task 2: Stable picture ids across re-planning (I3)

**Files:**
- Create: `src/bookcreator/services/plan_ids.py`
- Modify:
  - `src/bookcreator/services/story.py:203-206`, where plan runs commit;
  - `src/bookcreator/story/planner.py:603-605`, only to accept an id allocator.
- Test: `tests/test_plan_ids.py`

**Interfaces:**
- Produces: `carry_ids(old: PagePlan | None, new: PagePlan, used_ids: set[str]) -> PagePlan`. It is pure: it returns a copy and never mutates its inputs.
  - A new scene illustration whose panel `beat_ids` equal an old panel's `beat_ids` takes the old illustration id and panel id. It keeps the old `description`, `cast` and (after Task 10) `places`/`reference_detail`. Only `aspect_ratio` is new.
  - Otherwise, the largest overlap of `beat_ids` (≥ 1 beat, each old id used once) takes the old id, with the new description and cast.
  - Cover and back cover keep their ids.
  - Every other new illustration and panel gets a fresh id not in `used_ids`. `used_ids` is every id in every plan revision, plus every `illustration/<id>` target that has candidates.
- Call it under `book.write_lock` in the plan commit, before `save_revision`. The pilot ids are mapped through the same id map.

- [ ] **Step 1: Write the failing tests.**
  - `test_replan_keeps_unchanged_scenes`: plan 4 pages through `plan_pages` with ScriptedLLM, choose pictures, then re-plan to 5 pages with the same beats grouped the same way plus one new beat. Assert:
    - every old chosen picture's illustration is still `fresh`;
    - selections are unchanged;
    - the new picture is `missing`.
  - `test_replan_never_reuses_an_id_for_another_scene`: re-plan with the beats regrouped. No illustration id that had candidates now names a panel with different `beat_ids` unless it matched by overlap; a fresh id is never in `used_ids`.
  - `test_carry_ids_is_pure`: the inputs are unchanged after the call.
- [ ] **Step 2: Run them and confirm they fail.** `uv run pytest -q tests/test_plan_ids.py` should FAIL.
- [ ] **Step 3: Implement `carry_ids`, and call it in the plan commit.**
- [ ] **Step 4: Run the full suite.** `uv run pytest -q` should PASS.
- [ ] **Step 5: Commit.** `fix: re-planning keeps unchanged scenes' pictures and never hands one scene's pictures to another`.

### Task 3: Pin the fingerprints, then one write path and typed accessors (D1, D2, D9, M1, M2 backend)

**Files:**
- Create:
  - `tests/test_fingerprint_pins.py`
  - `src/bookcreator/services/settings_update.py` (field-scoped book settings)
- Modify:
  - `core/store.py`: add `current_story()`, `current_plan()`, `require_writable()`.
  - `core/models.py` or a new `core/subjects.py`: add `find_character(spec, id) -> Character`, raising `NotFound`.
  - `services/characters.py`, `services/story.py`, `services/plan.py`, `services/illustrations.py`, `services/layout.py`, `core/staleness.py`, `images/prompts.py`: use the accessors and delete the local loaders listed in D2.
  - `api/routes/story.py:39-47`: move story-inputs into `services/story.update_story_inputs`.
  - `api/routes/books.py:134-146`: replace `PUT /spec` with `PUT /books/{id}/settings`.
  - `api/routes/characters.py`: add `DELETE …/characters/{cid}/photos/{name}`, and map `JobError` through `deps.service_errors`.
  - `web/src/routes/steps/BookSettings.svelte` and `web/src/lib/api.ts`: use `/settings`.
- Test: `tests/test_fingerprint_pins.py`, `tests/test_settings_update.py`, `tests/test_characters_api.py`, `web/src/routes/steps/BookSettings.test.ts`.

**Interfaces:**
- Produces:
  - `BookStore.current_story() -> StoryDraft | None`
  - `BookStore.current_plan() -> PagePlan | None`
  - `BookStore.require_writable() -> None` (raises `BookError` with the one read-only message)
  - `find_character(spec, id)`
  - `update_settings(book, fields: dict) -> BookSpec`. It is `@locked`. Allowed keys: `title, language, audience, age_range, content_pages, page_size, dedication, end_text, typography, generation, format_options`. Any other key gives 422. Characters, places and style are never accepted here.
  - `update_story_inputs(book, fields) -> BookSpec`, `@locked`.
  - `remove_photo(book, subject_id, rel) -> None`, `@locked`.
  - Every spec and state mutator in services is `@locked`: character create, update, delete, add_photo, import, select, undo, accept and pilot_ok.

- [ ] **Step 1: Write the pin tests first, and confirm they PASS on the current code.**
  - `test_fingerprint_pins.py` builds a fixed book: 2 characters, one with a photo fixture, a plan of 3 pictures, OpenAI.
  - It asserts literal hex values for `reference_inputs_fingerprint` (each character), `illustration_fingerprint` (each picture) and `illustration_input_parts`.
  - Fill in the literals by running the code at HEAD once. These pins must never change in this plan.
- [ ] **Step 2: Write the failing tests.**
  - `test_concurrent_character_updates_keep_both` (two threads update different fields; both survive on disk);
  - `test_settings_put_refuses_characters_and_style`;
  - `test_settings_put_merges_fields`;
  - `test_remove_photo_removes_only_that_photo` (a photo added after the client's last load survives);
  - vitest `BookSettings saves through PUT settings without characters`.
- [ ] **Step 3: Implement.** The refactor must keep behaviour.
- [ ] **Step 4: Run all checks.** `uv run pytest -q && npm --prefix web test && npm --prefix web run check` should all pass. The pins are unchanged.
- [ ] **Step 5: Commit.** `refactor: one locked write path, field-scoped settings, typed accessors; photo removal by intent`.

### Task 4: Capabilities own reference roles and budget; the staleness view (D3, D4, M7)

**Files:**
- Modify:
  - `images/base.py`: add to `Capabilities`:
    - `scene_roles: dict[str, tuple[str, ...]]`, keyed by subject kind group, where `"character"` → roles and `"item"` → `("canonical",)`;
    - `light_roles: tuple[str, ...]`.
  - `images/openai.py` and `images/local.py`: fill them. OpenAI: character `("face","body","three_quarter")`, light `("body",)`. Local: character `LOCAL_ROLES`, light `("canonical",)`.
  - `images/prompts.py`: no provider branching and no import from `images/local`.
  - `core/staleness.py`, `routes/characters.py:190-204`.
- Create:
  - `src/bookcreator/core/staleness_view.py`
  - `src/bookcreator/images/budget.py`
- Test: `tests/test_budget.py`, `tests/test_staleness_view.py`, `tests/test_fingerprint_pins.py` (unchanged, must pass).

**Interfaces:**
- Produces:
  - `scene_request(spec, store, illustration_id, *, capabilities: Capabilities)`. Callers pass `book.queue.capabilities()`.
  - `reference_budget(capabilities: Capabilities, illustration: Illustration) -> tuple[int, int]`, returning `(needed, limit)`. It counts distinct characters × roles (or light roles when `illustration.reference_detail == "light"`, after Task 10) plus places. Before Task 10 there are no places.
  - `StalenessView(store)`, built once per request. It loads the plan and story once and caches photo hashes by `(path, mtime_ns, size)`. It exposes:
    - `references_status(id)`;
    - `illustration_status(id)`;
    - `illustration_fingerprint(id)`;
    - `candidate_is_stale(candidate)`.
  - Module-level functions in `staleness` delegate to a fresh view, so the old callers still work.
  - `candidate_is_stale(view, candidate) -> bool` moves from routes into core.
  - `Capabilities.check` refusal text: "This picture needs {n} reference images but the image engine takes at most {m}. Take a character, place or thing out of this picture, or use one image per character for it."

- [ ] **Step 1: Write the failing tests.**
  - `test_budget_counts_roles_per_provider`: 2 characters give `(6, 16)` on OpenAI and `(4, 6)` local at 512.
  - `test_list_view_hashes_each_photo_once`: patch `_photo_hash`'s underlying read and count it. With 24 pictures and 2 characters with photos, each photo is read at most once per `list_view` call.
  - `test_scene_request_has_no_provider_branch`: grep-style, `images/prompts.py` does not import `images.local`.
- [ ] **Step 2: Run them and confirm they fail.**
- [ ] **Step 3: Implement.** Use `StalenessView` in `book_payload`, `list_view`, `remaining_ids`, `book_progress` and `scene_request`.
- [ ] **Step 4: Check the pins and the suite.** `uv run pytest -q` passes, pins included. Then re-run the reviewer's benchmark (`/tmp/claude-1000/s/169074202270/scratchpad/bench_status.py`, adapted). `list_view` should drop from 1.37 s to under 0.2 s; report the number.
- [ ] **Step 5: Commit.** `refactor: capabilities own reference roles and budget; one staleness view per request`.

### Task 5: Generic subject seams; split characters (D5, D6, I2 backend, risk 1)

**Files:**
- Create:
  - `src/bookcreator/core/subjects.py`: `Subject` protocol, `find_subject`, `subject_ids`, `usages`.
  - `src/bookcreator/services/photos.py`: `intake_photo`, `remove_photo`, decode and clean encode.
  - `src/bookcreator/services/packages.py`: character zip export and import, moved as is.
  - `src/bookcreator/services/subjects.py`: `generate_designs`, `approve`, `delete_subject_state`.
- Modify:
  - `services/characters.py`, which keeps the cards, views and outfits;
  - `core/validate.py`: `subject_problems`, replacing `planner._undeclared` and `check_cast/check_lines`;
  - `story/planner.py`;
  - `core/staleness.py`: `reference_inputs(store, subject)` dispatches by type. A character's dict is unchanged.
- Test: `tests/test_subjects.py`, plus the existing character and planner tests, which must pass unchanged apart from import paths.

**Interfaces:**
- Produces:
  - `find_subject(spec, id) -> Character | Place`. Before Task 9 this is `Character` only. Raises `NotFound`.
  - `usages(store, subject_id) -> list[str]`, giving human-readable places of use ("picture ill-2-1", "beat b3").
  - `intake_photo(store, subject_id, filename, data) -> str`.
  - `generate_designs(book, subject_id, count) -> run_id`. The run target is `f"character:{id}"` for characters, unchanged.
  - `approve(book, subject_id) -> str`. Required roles per kind come from a `REQUIRED_ROLES` mapping: character `("canonical","face","body","three_quarter")`.
  - `delete_subject_state(store, subject_id)` removes, for that id:
    - `references`, `approvals`, `selections`;
    - the `selection_history` entries of its targets;
    - the `accepted_stale` keys `references/<id>`.
  - `subject_problems(spec, where, *, cast=(), lines=(), places=()) -> list[str]`.
  - Approving re-records the current inputs' fingerprint only when the chosen pictures were made from the current inputs. Otherwise approval is refused with `Conflict("made_from_old_inputs", "…make new versions or keep the old look (Accept as is)")` (I2 backend).
  - `_free_id` refuses ids with any leftover state or folder.

- [ ] **Step 1: Write the failing tests.**
  - `test_delete_character_clears_its_state`;
  - `test_new_character_with_old_id_starts_empty` (delete "max" with an approved look, create "Max": no references, approvals, selections or acceptances, and `_free_id` gives `max` only after the state is cleared, or `max-2` if folders remain);
  - `test_subject_problems_matches_old_messages` (the same strings as before for cast and lines);
  - `test_approve_refuses_pictures_made_from_old_inputs`.
- [ ] **Step 2: Run them and confirm they fail.**
- [ ] **Step 3: Implement.** Moves are behaviour-preserving and the pins are unchanged.
- [ ] **Step 4: Run the suite.** `uv run pytest -q` passes.
- [ ] **Step 5: Commit.** `refactor: generic subject seams (photos, designs, approval, usages); character packages split out`.

### Task 6: Web foundations: view-sync and action helpers; Characters flush and accept as is (D8, I2 UI, I4, M2 UI)

**Files:**
- Create:
  - `web/src/lib/viewSync.ts`
  - `web/src/lib/action.ts`
  - `web/src/lib/errors.ts` (`message(e: unknown): string`)
  - their tests
- Modify:
  - Illustrations, Pages, Story, Layout, LookPanel, IllustrationDetail, Book: move to the helpers.
  - `CharacterCard.svelte`: one save chain and `flush()`.
  - `LookPanel.svelte`: await `flush` before actions; add "Keep the old look" (Accept as is).
  - `Book.svelte`: `adoptBook`.
  - `CharacterCard.svelte` photo removal: use the DELETE route.

**Interfaces:**
- Produces:
  - `createViewSync<T>({ fetch: () => Promise<T>, take: (v: T, how: 'load'|'action') => void, keep?: () => boolean })`, which returns `{ load(): Promise<void>; action<R>(p: Promise<R>, pick: (r: R) => T): Promise<R>; saving(): { isCurrent(): boolean } }`.
    - The latest load wins.
    - A load started before an action's answer is dropped.
    - When `keep()` is true (unsaved or saving text), a load passes `how='load'` and the step updates labels only.
    - Errors of outdated requests are dropped.
  - `createAction()` returns `{ working: boolean (rune), error: string|null, run<R>(fn: () => Promise<R>): Promise<R|undefined> }`.
  - `message(e)`.
  - `CharacterCard` exposes `flush(): Promise<void>` to `LookPanel` through a prop.
  - `adoptBook(p)` in Book.svelte bumps `bookSeq` before assigning.

- [ ] **Step 1: Write the failing tests.**
  - `viewSync.test.ts`: every out-of-order case from Task 18a fix rounds 2–5, ported as unit tests:
    - newer wins;
    - an action's answer over an older load;
    - a load started after the action is kept;
    - keep text while saving;
    - stale error dropped.
  - `Characters.test.ts`:
    - `generates designs only after the description save resolves` (a deferred PUT; the designs POST comes after);
    - `offers Keep the old look on a stale character and posts accept-stale references/<id>`.
  - `Book.test.ts`: `an onbook payload is not undone by an older load`.
- [ ] **Step 2: Run them and confirm they fail.** `npm --prefix web test` should FAIL on the new tests.
- [ ] **Step 3: Implement, and migrate the 7 components.** All 324 existing vitests stay green: the Task 18a out-of-order tests are the guard.
- [ ] **Step 4: Run the checks.** `npm --prefix web test && npm --prefix web run check && npm --prefix web run build` should all pass. Then run `npx --prefix web playwright test` and confirm 2/2.
- [ ] **Step 5: Commit.** `refactor(web): shared view-sync and action helpers; characters wait for saves and can keep the old look`.

### Task 7: GUI foundations: tokens, contrast, sidebar, wording, quick wins (G5, G6, G7, G10, Q1–Q15, L5)

**Files:**
- Modify:
  - `web/src/styles/theme.css`
  - `components/Sidebar.svelte`
  - `lib/steps.ts`: add `'draft'` and `'optional'` statuses.
  - `routes/NewBook.svelte` and `BookSettings.svelte`: language picker, closed "Advanced" section.
  - `components/PageList.svelte`: hide ids.
  - `Library.svelte`, `TestModeBanner.svelte`, `PresetEditor.svelte`, `Layout.svelte`, `Export.svelte`, `IllustrationCard.svelte`.
- Create:
  - `web/src/lib/languages.ts`: the language list by name, with codes.

**Interfaces:**
- Produces:
  - `StepStatus = 'done' | 'draft' | 'attention' | 'todo' | 'optional'`. Story and Pages are `done` only when approved and `draft` when a draft exists. Layout is `done` only after export checks pass.
  - Tokens: `--ink-3: #636b7e`, `--attention: #8a5200`, `--done: #1f6e4d`, `--input-border: #a39a89`, `--space-1..6`, `--page-narrow`, `--page-wide`.

- [ ] **Step 1: Write the failing tests.**
  - `steps.test.ts`: `story with a draft but no approval is draft`, `pages approved is done`.
  - `Sidebar.test.ts`: `shows the step number with a done badge`, `labels stay visible at 1024px` (using a class assertion).
  - `NewBook.test.ts`: `language picker lists names and saves the code`.
  - `contrast.test.ts`: parse `theme.css` tokens, compute WCAG ratios for text tokens on `--paper` and white (≥ 4.5) and for `--input-border` (≥ 3.0).
- [ ] **Step 2: Run them and confirm they fail.**
- [ ] **Step 3: Implement G5, G6, G7, G10 and Q1–Q15.** Q14: page count lives in Pages, and Book settings links to it.
- [ ] **Step 4: Run the checks.** `npm --prefix web test && npm --prefix web run check && npm --prefix web run build` passes, and Playwright 2/2 (update the e2e selectors only where the wording changed). Take before and after screenshots of Library, NewBook, BookSettings and the sidebar at 1400 and 1024 px with the reviewer's `drive.mjs`, and look at them.
- [ ] **Step 5: Commit.** `feat(web): accessible tokens and contrast, clearer sidebar statuses, plain wording, quick wins`.

### Task 8: GUI flows: activity bar, step scaffold, going back, picture review, export, character cards (G1, G2, G3, G4, G8, G9, L1, L2, L3)

**Files:**
- Create:
  - `components/StepHeader.svelte`
  - `components/StepFooter.svelte`: sticky, with status text, secondary actions and one primary.
  - `components/StaleBanner.svelte`
  - `components/ReviewDrawer.svelte`
  - `components/SubjectCard.svelte`: the generic shell (name, kind badge, status, collapse, photos with consent, stale banner, Remove).
  - `components/DesignPanel.svelte`: generic design grid, choose/undo, approve, Accept as is, "in N pictures".
  - `components/ViewsPanel.svelte`: character-only.
- Modify:
  - `ActivityPanel.svelte`, `Book.svelte`
  - all step routes, which use StepHeader/StepFooter
  - `Illustrations.svelte`, `IllustrationCard.svelte`, `IllustrationDetail.svelte`
  - `Export.svelte`
  - `CharacterCard.svelte`, which becomes SubjectCard + DesignPanel + ViewsPanel
  - `CandidateGrid.svelte`
- Backend:
  - `POST /books/{id}/accept-stale` accepts `{targets: [...]}` (a list) and applies them all under the lock.
  - `list_view` returns `stale_by: {subject_id: [illustration_ids]}`, and the references payload returns `used_in: [illustration_ids]` per subject.

**Interfaces:**
- Produces: `StepFooter` props `{ status: string; primary?: {label, onclick, disabled}; secondary?: Array<{label, onclick}> }`; `SubjectCard` with the snippet slots `fields` and `extra`; `DesignPanel` props `{ book, subjectId, flush, usedIn: string[] }`.
- `ReviewDrawer`:
  - keys: `ArrowLeft`/`ArrowRight` for previous/next picture, `1`–`9` to choose a version, `Enter` for "Choose & next", `Escape` to close;
  - it shows the page text;
  - "next needing a choice" skips chosen and fresh pictures.
- `ActivityPanel`: a one-line bar, `aria-live="polite"`. When expanded, `max-height: 30vh` and only running, paused and failed runs, plus an "N finished" toggle.
- `StaleBanner` on Illustrations: "{n} pictures were drawn with {names}'s old look." with the actions [Redraw {n} pictures…] (estimate and confirm, then generate those ids), [Keep all as they are] (bulk accept-stale) and [Review one by one →] (opens the drawer on the first one).
- Export: the latest result goes directly under the button with "Your PDF is ready · Open the PDF · Show in folder" (`aria-live`). Identical warnings are grouped with a count, with the details in a `<details>`. Accepted-as-is pictures get a neutral badge. Use "notes", not "problems", for warnings.

- [ ] **Step 1: Write the failing tests.**
  - `ActivityPanel.test.ts`: `shows one line while running and hides finished runs until asked`.
  - `Illustrations.test.ts`:
    - `banner offers redraw, keep all and review for stale pictures`;
    - `keep all posts one accept-stale with every stale target`;
    - `cards show a version strip when nothing is chosen`;
    - `a card being made says Making`.
  - `ReviewDrawer.test.ts`: `arrow keys move, 2 chooses version 2, Enter chooses and moves to the next needing a choice`.
  - `Export.test.ts`: `shows Your PDF is ready under the button after export`, `groups identical dpi warnings`.
  - `Characters.test.ts`: `approved character collapses to one row`, `stale card shows one Out of date badge`, `Approve again is secondary once approved`.
  - pytest: `test_accept_stale_many`, `test_list_view_reports_stale_by_subject`.
- [ ] **Step 2: Run them and confirm they fail.**
- [ ] **Step 3: Implement.** Keep the semantic markup the e2e relies on, and update the e2e helpers where the flows changed (choosing through the drawer).
- [ ] **Step 4: Run the checks.** `uv run pytest -q && npm --prefix web test && npm --prefix web run check && npm --prefix web run build && npx --prefix web playwright test` all pass. Take screenshots of Illustrations (stale), Export (done), Characters (approved and stale) and the drawer, and look at them.
- [ ] **Step 5: Commit.** `feat(web): status bar, step footer, going-back banner with bulk actions, picture review drawer, clearer export and character cards`.

### Task 9: Places & things: model, ids, looks, approval, staleness (spec §Model, §Looks, §Approval, §Staleness)

**Files:**
- Modify:
  - `core/models.py`:
    - `Place`;
    - `BookSpec.places`;
    - a validator for unique ids across characters and places;
    - `Beat.places`, `Illustration.places`, `Illustration.reference_detail`.
  - `core/subjects.py`: `find_subject` and `subject_ids` include places.
  - `core/staleness.py`:
    - place reference inputs `{description, kind, photos_used, photos, style}`;
    - illustration inputs `places` only when non-empty;
    - `reference_detail` only when `"light"`;
    - parts `place:<id>` and `places`;
    - `_INPUT_WORDS` gets the place words.
  - `images/prompts.py`: `place_design_request`. The photo label is per kind: "photo of the real place/object".
  - `services/subjects.py`: `REQUIRED_ROLES["place"] = ("canonical",)`.
- Create:
  - `src/bookcreator/services/places.py`: create, update, delete (with `usages` and `delete_subject_state`), `set_item_scenes`.
  - `src/bookcreator/api/routes/places.py`
- Test: `tests/test_places.py`, `tests/test_places_api.py`, `tests/test_fingerprint_pins.py` (unchanged, must pass).

**Interfaces:**
- Produces:
  - Routes under `/api/books/{id}/places`:
    - `POST` with `{name, kind}`;
    - `PUT /{pid}` with `{name?, kind?, description?, use_photos_with_openai?}`; name ≤ 80 characters and description ≤ 600 characters, else 422;
    - `DELETE /{pid}`, which gives 409 `in_use` with `usages`;
    - `POST /{pid}/photos` (multipart);
    - `DELETE /{pid}/photos/{name}`;
    - `POST /{pid}/designs` with `{count?}`, a run with target `place:<pid>`;
    - `POST /{pid}/approve`;
    - `GET /{pid}/scenes`, which returns `[{illustration_id, label, uses: bool, mentions: bool}]`;
    - `PUT /{pid}/scenes` with `{illustration_ids: [...]}`.
  - Candidates, select, undo and accept-stale reuse the existing target-keyed routes (`design/<pid>`, `references/<pid>`).
  - `set_item_scenes(book, place_id, illustration_ids) -> None` makes one plan revision through `plan_service.save_plan`, and only pictures whose list changed differ.
  - Mentions use the beat `location` text and the illustration description. Match the item name case-insensitively on whole words: `re.search(rf"\b{re.escape(name)}\b", text, re.I)`, plus each name word of 4 or more letters.
  - Book payload: `spec.places`, `statuses.references` includes places, and `used_in` per place.

- [ ] **Step 1: Write the failing tests.**
  - `test_old_book_loads_without_places`;
  - `test_ids_unique_across_characters_and_places`;
  - `test_place_design_prompt_place_and_thing` (place: "No people", aspect 3:2; thing: "plain light background", aspect 1:1; photos are included for local, or for OpenAI only with consent; the text says "photo of the real place");
  - `test_place_photo_is_stripped_of_exif` (API, with a GPS-tagged JPEG fixture);
  - `test_place_look_goes_stale_on_description_change` (then accept as is → `accepted`);
  - `test_picture_without_places_keeps_its_fingerprint` (the pins);
  - `test_picture_with_place_goes_stale_when_its_look_changes`, with the stale reason naming the place;
  - `test_set_item_scenes_is_one_revision_and_stales_only_changed`;
  - `test_scenes_marks_mentions_by_name`;
  - `test_delete_place_in_use_is_refused`;
  - `test_place_name_and_description_caps`;
  - `test_new_place_with_old_id_starts_empty`;
  - `test_replan_keeps_picture_places` (Task 2's `carry_ids` carries `places` and
    `reference_detail` for an unchanged scene).
- [ ] **Step 2: Run them and confirm they fail.** `uv run pytest -q tests/test_places.py tests/test_places_api.py`.
- [ ] **Step 3: Implement on top of the generic subject seams.** Add no copied character code.
- [ ] **Step 4: Run the suite.** `uv run pytest -q` passes, and the pins are unchanged.
- [ ] **Step 5: Commit.** `feat: places and things with styled looks, approval and staleness`.

### Task 10: Places in scenes: prompts, budget, light mode, story and planner tags, pilot (spec §Scenes, §Prompts, decisions 3 and 6)

**Files:**
- Modify:
  - `images/prompts.py`: `scene_request` adds the places lines and references after the characters, numbered on from them.
  - `images/budget.py`: count places; light mode.
  - `services/illustrations.py`:
    - `edit_illustration(..., places=None, reference_detail=None)`;
    - `list_view` adds `places`, `needed`, `limit` (or `None` when capabilities can't be read) and `reference_detail`;
    - `batch_estimate` adds `over_budget`;
    - `pilot_ids` covers places after characters.
  - `story/planner.py`:
    - the writer prompt lists the declared places and things;
    - `Beat.places` is validated by `subject_problems`;
    - a planner picture's places default to the union of its beats' places, in order of first appearance;
    - an LLM override is allowed, as for `cast`.
  - `images/local.py`: the too-long message says "Shorten the scene, character or place descriptions".
  - `api/routes/images.py`: the picture edit accepts `places` and `reference_detail`.
- Test: `tests/test_scene_places.py`, plus the planner tests.

**Interfaces:**
- Consumes: Task 4's `reference_budget` and Task 9's `find_subject`.
- Produces:
  - Prompt lines, exact copy:
    - the heading `"Places and things in this picture:"`;
    - for a place: `"- {id} ({name}, place): {description}. The setting must match Reference image {n}: same layout, landmarks and colours, seen from whatever angle the scene needs."`;
    - for a thing: `"- {id} ({name}, thing): {description}. It must look exactly like Reference image {n}."`
  - A missing look raises `BookError("{name} has no approved look yet. Approve it in Places & things before making pictures with it.")`.
  - A stale look raises `BookError("The look of {name} is out of date: {reason} Make new looks or keep the old one (Accept as is) in Places & things.")`.
  - `options["kinds"]` lists character kinds only. `options["places"]` holds the place ids.

- [ ] **Step 1: Write the failing tests.**
  - `test_scene_prompt_numbers_place_references_after_characters`: 2 characters (OpenAI, 6 refs), then a place as Reference image 7.
  - `test_scene_refuses_missing_and_stale_place_looks`, using the exact messages.
  - `test_budget_refuses_three_characters_and_a_place_locally_with_words`, then `test_light_mode_fits_three_characters_and_a_place_locally` (needed = 4).
  - `test_light_mode_enters_the_fingerprint_only_when_light`.
  - `test_estimate_lists_over_budget_pictures`.
  - `test_writer_tags_beats_with_declared_places_and_refuses_unknown`.
  - `test_planner_defaults_picture_places_to_its_beats`.
  - `test_pilot_prefers_scenes_with_uncovered_places`.
  - `test_list_view_limit_is_null_without_capabilities`.
- [ ] **Step 2: Run them and confirm they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the suite.** `uv run pytest -q` passes, and the pins are unchanged.
- [ ] **Step 5: Commit.** `feat: places and things in scenes, with the reference budget and a lighter mode`.

### Task 11: Places & things UI and e2e (spec §UI, decisions 1, 3 and 5; GUI review "Places & things UI")

**Files:**
- Create:
  - `web/src/routes/steps/Places.svelte` and `Places.test.ts`
  - `web/src/components/ScenePicker.svelte` (Use in scenes)
- Modify:
  - `lib/steps.ts` and `Sidebar.svelte`: the `places` step after `characters`, status `optional` when empty.
  - `Book.svelte`: route the step.
  - `IllustrationDetail.svelte`: "Who and what is in it" chips, "Uses N of M reference images", the over-limit warning with the one-click light mode.
  - `BatchConfirm.svelte`: list the `over_budget` pictures.
  - `lib/types.ts` and `lib/api.ts`.
  - `web/e2e/full-book.spec.ts` and `helpers.ts`: add a places flow.

**Interfaces:**
- Consumes: Task 8's `SubjectCard`/`DesignPanel`/`StepHeader`/`StepFooter`/`StaleBanner`, Task 6's helpers, and Task 9's and Task 10's routes.
- Copy:
  - Intro: "Places and things that should look the same on every page, such as your garden or a favourite toy. A photo helps; a description is enough."
  - Kind choice: "Place" / "Thing".
  - Design button: "Generate looks". Approve button: "Approve look".
  - The stale action reads "Keep the old look".

- [ ] **Step 1: Write the failing tests.**
  - `Places.test.ts`:
    - `adds a place and a thing`;
    - `generates looks after the description save resolves`;
    - `approves a look`;
    - `Use in scenes lists pictures with mentions first and saves only on Save`;
    - `keeps the old look on a stale place`;
    - `sidebar shows Places & things as optional when empty`.
  - `IllustrationDetail`:
    - `toggles a place on a picture`;
    - `shows Uses 7 of 6 as a warning with a one-click lighter mode that saves reference_detail light`.
  - `BatchConfirm`: `lists over-budget pictures`.
  - e2e `places.spec.ts`:
    1. With fake providers, make a picture book with a story and plan.
    2. Add the place "Garden" with a photo, generate looks, choose one and approve it.
    3. Use it in 2 scenes, generate those scenes, and choose pictures.
    4. Change the Garden description. The look goes stale and the 2 scenes are marked.
    5. "Keep the old look" brings the look back, then the scenes are fresh again.
    6. Change it again, make new looks and approve. The scenes are "Out of date", and the banner's "Redraw 2 pictures…" regenerates them.
- [ ] **Step 2: Run them and confirm they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the checks.** `npm --prefix web test && npm --prefix web run check && npm --prefix web run build && npx --prefix web playwright test` all pass, with the e2e run 3 times. Take screenshots of the Places step (empty, an item open, items collapsed) and the picture detail with chips, and look at them.
- [ ] **Step 5: Commit.** `feat(web): Places & things step, scene picker and reference budget in the picture editor`.

### Task 12: Places on the real local GPU, plus README

**Files:**
- Create: `scripts/check_places_local.py`, a manual script that is not part of the test suite and is marked `gpu`.
- Modify: `README.md`, adding a "Places & things" section.
- Report: the task report records the measurements.

- [ ] **Step 1: Write the script.** It makes a throwaway book in a temp folder on the local engine with the Balanced preset. It contains 2 characters (descriptions only, from the spike's two boys) and one place, "a small red-roofed cottage with a round blue door and a crooked chimney", plus a thing, "a yellow toy sailboat". It generates and approves the looks, then makes the following, with seed 7 and up to 2 tries each:
  - (a) "2 characters + the cottage";
  - (b) "1 character + the cottage + the sailboat";
  - (c) "3 characters + the cottage" in light mode;
  - (d) "3 characters + the cottage" in full mode, which must be refused before any GPU work.

  It writes the PNGs and a JSON log (seconds, peak VRAM via `nvidia-smi` sampling, needed/limit) to `/tmp/claude-1000/s/169074202270/scratchpad/places-gpu/`.
- [ ] **Step 2: Run it.** `uv run --extra local python scripts/check_places_local.py`. (a), (b) and (c) produce pictures, and (d) prints the refusal.
- [ ] **Step 3: Look at every PNG** with the image viewer you have (the Read tool) and record, in the report, each picture's verdict:
  - the cottage keeps the red roof, round blue door and crooked chimney;
  - it is not pasted as a flat copy or duplicated;
  - the characters are not merged;
  - the sailboat is yellow and recognisable.

  If the place takes over the composition in 2 of 3 pictures, change its prompt line (for example "the setting, as background") or send place references at 384 px, then re-run. Record what was changed.
- [ ] **Step 4: Update the README.** Cover what places and things are, the photo privacy rule, and the reference budget.
- [ ] **Step 5: Commit.** `chore: local GPU check for places and things; README`.

---

## Final: whole-branch review and evidence

- [ ] Run one fresh whole-branch review (opus) of `d709b3f..HEAD`, with:
  - this plan;
  - both specs;
  - both review files;
  - the ledger and its deferred minors.

  Fix Critical and Important findings, test-first.
- [ ] Run the full verification: `uv run pytest -q && npm --prefix web test && npm --prefix web run check && npm --prefix web run build && npx --prefix web playwright test`. All must pass. Report the counts.
- [ ] Run `superpowers:finishing-a-development-branch`. Do not merge or push without the author's instruction.
