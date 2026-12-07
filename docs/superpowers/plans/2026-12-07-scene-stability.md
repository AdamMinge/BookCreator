# Scene stability Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every picture shows exactly the story's characters, each as what it is (animals as animals), in a setting that follows on, nobody speaks who is not in the picture, and every new scene or cover version is checked by a local vision model and remade (up to 2 more times) when it fails.

**Architecture:** `Character` gains `looks` and `animal_body`; picture prompts introduce each character by name and what it is and state the exact cast; the planner writes continuity and keeps speakers in the cast. A local vision model run by an app-managed Ollama (the local AI engine, shared with the next sub-project's story model) checks pictures; the job queue runs a check phase after a batch's pictures are made (the two models never share the 8 GB card), remakes failures and keeps the best try.

**Tech Stack:** Python 3.12, FastAPI, Pydantic 2, Ollama (app-managed, pinned release) for the checker; Svelte 5 + TS, Vitest, Playwright.

**Spec:** docs/superpowers/specs/2026-12-07-scene-stability-design.md

## Global Constraints

- `tests/test_fingerprint_pins.py` is unchanged; `PROMPT_VERSION` is not bumped. New character fields enter a fingerprint only when they differ from their default (`looks` not empty; `animal_body` not "real" for an animal).
- Old `book.yaml` files load unchanged; models stay `extra="forbid"`.
- The checker and the picture model never hold the GPU at the same time.
- Nothing is downloaded without the author pressing a button; the engine release is pinned with its SHA-256; model tags are fixed in code. The engine listens on 127.0.0.1 only.
- Tests use fake providers and a fake checker only; no model runs in the test suite (GPU tests stay behind the existing `test_local_gpu.py` marker).
- API keys never in files, logs or command arguments. No paid requests.
- The author's book folder `output/` is never written to; the spike copies pictures to the scratchpad.
- Commit with explicit paths, never `git add -A`. End each message with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never push.
- Full check before each task's last commit: `uv run pytest -q && npm --prefix web test && npm --prefix web run check && npm --prefix web run build && npx --prefix web playwright test`.
- UI copy: plain words, WCAG (text ≥ 4.5:1, every control labelled), the in-page `Select` for choices.

## Review Focus

1. A book saved before this change (no `looks`, an animal without `animal_body`): it loads, its pictures and references stay up to date (pins), and prompts fall back to `description`.
2. A batch cancelled or paused during the check phase: versions already made are kept and marked "not_checked"; nothing is left half-replaced; the checker is released so the next batch can load the picture model.
3. The checker answers with broken JSON or crashes (out of memory): the check is "unsure" (counted as passed with a note), the batch goes on, and the picture model can load again.
4. A cast id that is also an ordinary word or part of another word ("max" in "maximum"): only whole-word ids of cast members are replaced by names in the prompt.
5. An existing plan with a line whose speaker is not in the panel's picture: the book still opens, edits and approval are not blocked, and the Layout step shows the problem on that panel.

---

### Task 1: Spike — choose and measure the picture checker

**Files:**
- Create: `scripts/spike_checker.py` (kept, run by hand; not imported by the app), `docs/superpowers/notes/2026-12-07-checker-spike.md` (the report).

- [ ] **Step 1:** Copy the scene and cover pictures of `output/wika-i-ruby` (selected and unselected versions) into `/tmp/claude-1000/s/169074202270/scratchpad/checker-spike/pictures/` (read only from `output/`). Label each by looking at it: which characters are visible (Wika: a woman; Ruby: a golden retriever), whether Ruby is drawn as a real dog, and any extra people. Save the labels as `labels.json` beside them. Aim for at least 30 pictures, including every bad one you find.
- [ ] **Step 2:** Download `Qwen/Qwen3-VL-4B-Instruct` at a pinned revision into the scratchpad (via `huggingface_hub.snapshot_download`; no token). Load it with transformers in 4-bit NF4 (bitsandbytes) on the GPU.
- [ ] **Step 3:** For each picture, ask for the JSON list `{figures: [{type: "person"|"animal"|"other", species, on_four_legs, wears_clothes, human_face}]}` and score it against the labels with the rules of spec §4 (the same rules Task 7 implements). Record the load time, the time per picture, the peak GPU memory, misses (a bad picture passed) and false alarms (a good picture failed).
- [ ] **Step 4:** Pass when: every human-Ruby and extra person is caught; false alarms ≤ 1 in 10; ≤ about 15 s per picture after loading; peak memory fits the 8 GB card alone. If not, try (in order) a better prompt, a yes/no follow-up per animal character, then `Qwen/Qwen3-VL-8B-Instruct` in 4-bit if it fits. Stop at the first that passes.
- [ ] **Step 5:** Write the report: the chosen repo, pinned revision, the files needed with their exact byte sizes (the `MODEL_FILES` shape of `images/local.py`), the final prompt text, the results table, and the timings. Commit the script and the report.

### Task 2: Character "drawn as" and the animal body (model, fingerprints, API)

**Files:**
- Modify: `src/bookcreator/core/models.py` (`Character`), `src/bookcreator/core/staleness_view.py` (reference and illustration inputs), `src/bookcreator/api/routes/characters.py`, `src/bookcreator/services/characters.py`, `src/bookcreator/testing/fake_providers.py`.
- Test: `tests/test_models.py`, `tests/test_staleness.py`, `tests/test_characters_api.py`.

**Interfaces:**
- Produces: `Character.looks: str = ""`, `Character.animal_body: Literal["real", "storybook"] = "real"`; `POST /api/books/{id}/characters/{cid}/looks` → `{"looks": str}` (asks the book's text provider; does not save — the UI saves through the existing update route); `services.characters.write_looks(book, character_id) -> str`.

- [ ] **Step 1: Write the failing tests:**
  - `test_character_defaults_looks_and_body`: `Character(id="a", name="A").looks == ""` and `.animal_body == "real"`; an old character dict without them loads.
  - `test_default_looks_and_body_do_not_change_fingerprints`: a book's reference and illustration fingerprints are equal before and after setting `looks=""`, `animal_body="real"` (and the pins file still passes).
  - `test_looks_changes_fingerprints`: setting `looks="A golden retriever dog"` changes the character's reference fingerprint and the fingerprint of an illustration that casts it; `animal_body="storybook"` on an animal does too; on a human it does not.
  - `test_write_looks_route`: with the fake text provider, the route returns a non-empty English string and leaves `book.yaml` unchanged; unknown character → 404.
- [ ] **Step 2:** Run them; see them fail.
- [ ] **Step 3: Implement.** Inputs get `"looks"` only when non-empty and `"animal_body"` only when `kind == "animal"` and the value is not `"real"`. `write_looks` prompt (exact intent): "Write one or two English sentences that tell an illustrator how to draw this character: what it is (for an animal: its species and breed), build, colours, hair or fur, and distinctive features. No personality, no story, no clothes unless they are part of the body." It sends name, kind, animal body, description and the default outfit text, and returns the stripped reply (first 400 characters). The fake text provider answers with a fixed sentence.
- [ ] **Step 4:** Run the full check; commit `feat: characters get an English "drawn as" line and a real/storybook animal body`.

### Task 3: Characters step UI for "Drawn as" and "Body"

**Files:**
- Modify: `web/src/components/CharacterCard.svelte` (or the component that edits a character's fields), `web/src/lib/types.ts`, `web/src/lib/api.ts`.
- Test: the card's vitest file (create `CharacterCard.test.ts` if none), `web/e2e/full-book.spec.ts` (one step).

- [ ] **Step 1: Write the failing tests:**
  - `shows a Drawn as box and saves it like the other fields`.
  - `Write from description fills Drawn as from the API and marks it unsaved until saved`; the button is disabled while the request runs and shows the error text on failure.
  - `Body select shows only for animals, with Real animal and Storybook animal`.
  - e2e: in the full-book flow, an animal character gets "Write from description" and Body "Real animal", and the values persist after reload.
- [ ] **Step 2:** Run; see them fail.
- [ ] **Step 3: Implement.** Label "Drawn as" with the hint "In English. The pictures use this. Leave empty to use the description." Button "Write from description". Select label "Body", options "Real animal" (`real`), "Storybook animal (stands, wears clothes)" (`storybook`).
- [ ] **Step 4:** Full check; screenshot the card (human and animal) into `/tmp/claude-1000/s/169074202270/scratchpad/scene-t3/` and look at it; commit `feat(web): Drawn as and Body on the character card`.

### Task 4: Picture prompts name everyone and fix the cast

**Files:**
- Modify: `src/bookcreator/images/prompts.py` (`scene_request`, `design_request`, `view_request`, `_reference_line` for characters).
- Test: `tests/test_images.py` (or the prompts tests already there), `tests/test_scene_places.py` if its expected text changes.

**Interfaces:**
- Produces: `drawn_as(character: Character) -> str` ("a golden retriever dog: <looks>" style text; falls back to the description) and `what_it_is(character: Character) -> str` (a short noun: from `looks` first words when set, else "a person" / "an animal" / kind) in `images/prompts.py` — Task 7 uses `what_it_is` to name species in the check.

- [ ] **Step 1: Write the failing tests** (fixed spec with Wika, human, and Ruby, animal, `looks="A golden retriever dog with a golden coat"`):
  - `test_scene_prompt_introduces_characters_by_name_and_what_they_are`: the prompt contains "Ruby" with the looks text, and no line of the form "- ruby (Ruby, animal)".
  - `test_scene_prompt_states_exact_cast`: contains "Exactly 2 characters in this picture" and "Wika is the only person in it."; a cast of only Ruby contains "There are no people in this picture."; an empty cast contains "There are no characters and no people in this picture."
  - `test_real_animal_line`: contains "Ruby is a real" … "on four legs" … "no clothes"; with `animal_body="storybook"` it does not, and the outfit line stays.
  - `test_ids_become_names_whole_words_only`: description "ruby runs to maximum speed" with a cast id `max` (another character) is not changed inside "maximum"; "ruby" becomes "Ruby".
  - `test_reference_labels_use_names`: "Reference image 1: Ruby" appears; no reference label shows a bare id.
  - `test_view_prompt_uses_looks_and_body_line`.
  - `test_empty_looks_falls_back_to_description`.
  - `test_fingerprint_pins` still passes unchanged.
- [ ] **Step 2:** Run; see them fail.
- [ ] **Step 3: Implement.** Keep the places lines and the `NO_TEXT` line as they are. Keep prompts within `MAX_PROMPT_TOKENS` (a scene with 3 characters and 2 places must still fit; add that as a test using the engine's token counter if one is available to tests, else a character-length bound of 3000).
- [ ] **Step 4:** Full check; commit `feat(images): prompts name each character with what it is and state the exact cast`.

### Task 5: Planner continuity, speakers in the picture, and the line editor

**Files:**
- Modify: `src/bookcreator/story/planner.py` (`write_story_with_suggestions` prompt and parse, `plan_pages` prompt and `_illustration` cast), `src/bookcreator/core/validate.py`, `src/bookcreator/services/story.py` or `services/plan.py` (where page issues are listed), `web/src/routes/steps/Layout.svelte` (characters passed to `TextEditor`), `web/src/components/TextEditor.svelte`, `src/bookcreator/testing/fake_providers.py`.
- Test: `tests/test_planner.py`, `tests/test_story_api.py`, `web/src/components/TextEditor.test.ts`.

**Interfaces:**
- Produces: `speaker_problems(plan: PagePlan) -> list[str]` in `core/validate.py`, messages `"panel {panel_id}: {speaker} speaks but is not in the picture"`. It is NOT part of `validate_plan` (so existing plans are not refused, edits and approval are not blocked); it is listed with the page issues the Layout/Pages step shows.

- [ ] **Step 1: Write the failing tests:**
  - `test_story_rejects_a_speaker_outside_the_beat_cast`: a fake answer with a line by a character not in the beat's cast is sent back with feedback naming it; the second answer is accepted.
  - `test_plan_adds_missing_speakers_to_the_picture_cast`: a panel whose explicit `cast` omits a speaker of its beats gets that speaker added with their default outfit.
  - `test_plan_prompt_asks_for_names_poses_and_continuity`: the prompt sent contains "name each character with what it is", "pose that suits its body" and "place, time of day, weather and light".
  - `test_speaker_problems_lists_invisible_speakers` and `test_old_plan_with_invisible_speaker_still_validates` (`validate_plan` returns no error for it, approval works).
  - vitest `speaker list offers only the panel's picture cast, plus the current speaker marked (not in the picture)`, and shows the hint "To give a line to someone else, add them to the picture first."
- [ ] **Step 2:** Run; see them fail.
- [ ] **Step 3: Implement.** Story prompt adds: "A line's speaker must be in the beat's cast. A voice from outside the scene (a phone, a shout from another room) is narration, not a line." Plan prompt: "Name each character with what it is on first mention (\"Ruby the dog\"), give each visible character a pose that suits its body (a real animal moves like that animal), and state the place, time of day, weather and light, kept the same as the previous picture unless the story moves on." Only `kind == "animal"` with `animal_body == "real"` counts as a real animal in that wording; the example name comes from the book when it has an animal.
- [ ] **Step 4:** Full check; commit `feat(story): continuity in picture descriptions; speakers are always in the picture`.

### Task 6: The local AI engine (app-managed Ollama); checker setting; Triton

Amendment: the spec now runs the checker in Ollama managed by the app (spec §4 "Model and runtime" and §4b). Task 1 measured the model through transformers; its prompt, rules and accuracy carry over.

**Files:**
- Create: `src/bookcreator/engine/__init__.py`, `src/bookcreator/engine/runtime.py` (download, unpack, start/stop `ollama serve`, health), `src/bookcreator/engine/models.py` (the fixed model list and pull/remove with progress), `src/bookcreator/engine/gpu.py` (hand-off with the picture worker), `src/bookcreator/api/routes/engine.py`, `web/src/components/LocalAiSection.svelte` (+ `.test.ts`).
- Modify: `pyproject.toml` (`zstandard` dependency), `src/bookcreator/context.py`, `src/bookcreator/api/app.py` (or wherever routers are included), `src/bookcreator/settings/prefs.py`, `src/bookcreator/jobs/gpu_worker.py` (`_worker_env`), `src/bookcreator/jobs/queue.py` (unload engine models before the picture worker's first request), `web/src/routes/Settings.svelte`, `web/src/lib/api.ts`, `web/src/lib/types.ts`.
- Test: `tests/test_engine.py`, `tests/test_settings.py`, `tests/test_jobs.py`.

**Interfaces:**
- Produces:
  - `engine.runtime.ENGINE_VERSION`, `ENGINE_URL`, `ENGINE_SHA256`, `ENGINE_BYTES` (pinned Ollama release `ollama-linux-amd64.tar.zst`; look up the current release and its checksum, record them).
  - `class LocalEngine` (in `engine/runtime.py`): `status() -> dict` (`{"state": "not_installed"|"installing"|"stopped"|"starting"|"running"|"failed", "source": "app"|"system", "message": str, "done": int, "total": int}`), `install()` (background download with progress events `{"type": "engine", ...}`, SHA-256 checked, unpacked into `<cache_dir>/engine/`), `cancel_install()`, `ensure_running() -> str` (base URL; starts `ollama serve` with `OLLAMA_HOST=127.0.0.1:<free port>`, `OLLAMA_MODELS=<cache_dir>/engine-models`; uses a system Ollama at 127.0.0.1:11434 when one answers and the app's is not installed), `stop()`, `unload_all()` (every model in `/api/ps` gets `keep_alive: 0`).
  - `engine.models.MODELS: dict[str, EngineModel]` with `EngineModel(id: str, tag: str, name: str, bytes: int, purpose: Literal["checker", "story"])`; `"checker"` uses the Ollama tag of the Task 1 model (e.g. `qwen3-vl:4b`; confirm it exists). `pull(model_id)`, `remove(model_id)`, `installed(model_id) -> bool`, progress events `{"type": "engine_model", "model": id, ...}`.
  - Routes: `GET /api/engine`, `POST /api/engine/install`, `DELETE /api/engine/install` (cancel), `POST /api/engine/models/{id}` (pull), `DELETE /api/engine/models/{id}`.
  - `Preferences.check_pictures: bool = True`; `checker_ready(ctx) -> bool` (engine runnable and checker model installed).
  - The fake engine for tests and `BOOKCREATOR_FAKE_PROVIDERS=1`: installs instantly, never downloads, reports models installed.
- [ ] **Step 1: Write the failing tests:**
  - `test_install_checks_sha256_and_refuses_a_bad_download` (a local HTTP fixture serves a small fake archive; wrong hash → state failed with words, nothing left unpacked).
  - `test_install_unpacks_into_the_cache_and_reports_progress`.
  - `test_ensure_running_starts_serve_on_localhost_with_app_models_dir` (the process command and env are recorded through an injectable spawner; host is 127.0.0.1; no API-key variables in its env).
  - `test_system_ollama_is_used_when_app_engine_not_installed` (fake `/api/version` answering on the system port).
  - `test_pull_progress_and_installed` (fake `/api/pull` streaming JSON lines).
  - `test_picture_worker_start_unloads_engine_models` (queue: an image batch calls `unload_all` before the first `generate`).
  - `test_check_pictures_pref_defaults_true_and_round_trips`.
  - `test_worker_env_sets_triton_fusion_unless_set`: `_worker_env()["TRITON_DEFAULT_FP_FUSION"] == "1"`; an existing value is kept.
  - vitest `LocalAiSection`: shows "Local AI engine" with state words and Install (with size); after install, the "Picture checker" model row with its size and Install; when installed, a "Check pictures" switch (on) with the hint "Checks each new picture for the right characters and remakes it if they are wrong (up to 2 more times)."
- [ ] **Step 2:** Run; see them fail.
- [ ] **Step 3: Implement.** The engine process is a child of the app and is stopped on quit (and when the app's parent dies, as the GPU worker does). Downloads go to `<cache_dir>/engine/download.part` then are verified and unpacked; a cancelled or failed install leaves nothing half-unpacked. Never send any user data to the engine except over 127.0.0.1.
- [ ] **Step 4:** Full check. Then a real check by hand (not in the suite): install the engine and the checker model from the app's Settings in a test server with a scratch data dir and the real (not fake) engine, and record sizes and times in the Task 1 report. Commit `feat: an app-managed local AI engine (Ollama), the picture checker setting, and no Triton warning`.

### Task 7: The checker and the check rules

**Files:**
- Create: `src/bookcreator/images/checker.py` (rules, cast entries, the engine client for checks).
- Modify: `src/bookcreator/testing/fake_providers.py` (a fake checker).
- Test: `tests/test_checker.py`.

**Interfaces:**
- Consumes: `what_it_is` (Task 4); `LocalEngine.ensure_running`, `MODELS["checker"]` (Task 6); the prompt from the Task 1 report.
- Produces:
  - `Figure(type: str, species: str, on_four_legs: bool | None, wears_clothes: bool | None, human_face: bool | None)`; `CastEntry(name: str, kind: str, animal_body: str, species: str)`.
  - `judge(figures: list[Figure] | None, cast: list[CastEntry]) -> CheckResult` with `CheckResult(status: Literal["passed", "failed", "unsure"], problems: list[str])`; `figures=None` (unreadable answer) → `unsure`, problems `["The checker's answer could not be read"]`.
  - `PictureChecker(engine: LocalEngine)`: `check(png_path: Path, cast: list[CastEntry]) -> CheckResult` (posts `/api/chat` with the picture as base64 `images`, `format` = the JSON schema of the figures list, `stream: false`, `options.temperature: 0`, `keep_alive: "5m"`); `release()` unloads the checker model (`keep_alive: 0`).
  - `cast_entries(spec: BookSpec, illustration: Illustration) -> list[CastEntry]`.
  - `fake_checker(answers: dict[str, CheckResult] | None)` for tests and `BOOKCREATOR_FAKE_PROVIDERS=1` (reads `<data dir>/check-answers.json` when present, else passes).

- [ ] **Step 1: Write the failing tests** for `judge` (cast Wika human, Ruby real animal "golden retriever dog"):
  - one person + one dog on four legs, no clothes → passed.
  - two people + a dog → failed, problems == ["1 extra person"].
  - one person + one dog with `wears_clothes=True` → failed, ["Ruby looks like a person"]; same with `on_four_legs=False` or `human_face=True`.
  - one person, no dog → ["Ruby is missing"]; no person + dog → ["Wika is missing"].
  - a person + two dogs → ["A second dog (Ruby appears twice?)"].
  - a person + a dog + a robin + two deer → passed.
  - storybook Ruby standing in clothes → passed and not counted as a person even if typed "person" with species "dog".
  - empty cast, any person → ["1 extra person"].
  - `figures=None` → unsure.
  - species match: "dog" matches "golden retriever dog"; "cat" does not.
  - `PictureChecker` against a fake engine HTTP server: the request carries the image, the schema and temperature 0; a non-JSON answer → unsure; an HTTP error → `GenerationError("unknown")`.
- [ ] **Step 2:** Run; see them fail.
- [ ] **Step 3: Implement.** A GPU test in `tests/test_local_gpu.py` (behind its marker, not in the default run; skipped when the engine, the model or the spike pictures are absent) checks two pictures from the spike set.
- [ ] **Step 4:** Full check. By hand: run the Task 1 picture set through `PictureChecker` on the real engine and add the results (misses, false alarms, s/picture) to the Task 1 report; if accuracy is clearly worse than Task 1's, report DONE_WITH_CONCERNS with the numbers. Commit `feat(images): the picture checker and the rules that judge its answer`.

### Task 8: The check phase in the job queue

**Files:**
- Modify: `src/bookcreator/jobs/queue.py`, `src/bookcreator/jobs/records.py`, `src/bookcreator/jobs/details.py`, `src/bookcreator/services/illustrations.py` (batch requests carry the illustration id and cast entries), `src/bookcreator/core/store.py` (update a candidate's metadata), `src/bookcreator/context.py` (the queue gets a checker factory).
- Test: `tests/test_jobs.py`, `tests/test_illustrations.py`.

**Interfaces:**
- Consumes: `PictureChecker`, `cast_entries`, `judge` results (Task 7); `Preferences.check_pictures`, `checker_ready`, `LocalEngine.unload_all` (Task 6).
- Produces: `BookStore.update_candidate_metadata(target_key: str, candidate_id: str, changes: dict) -> Candidate`; candidate metadata `"check": {"status": "passed"|"failed"|"unsure"|"not_checked", "problems": [str], "tries": int}`; run log events `{"event": "phase", "phase": "making"|"checking"|"remaking", "try": int}` (shown in the details timeline) and per-item `{"event": "check", "item": n, "status", "problems", "tries"}`.

- [ ] **Step 1: Write the failing tests** (fake image provider + fake checker; the GPU order is observed through a recorder of `generate`/`check`/`release` calls):
  - `test_check_runs_after_all_pictures_and_never_overlaps`: for a 3-picture batch the call order is make×3, release(images), check×3, release(checker); no `check` while the image provider holds the GPU.
  - `test_failed_version_is_remade_up_to_two_more_times`: a picture failing every check is made 3 times and checked 3 times; the kept candidate is the try with the fewest problems; its metadata is `failed` with `tries == 3`; the other tries' files and sidecars are gone.
  - `test_pass_on_second_try_keeps_only_that_try`.
  - `test_unsure_counts_as_passed_with_note`.
  - `test_checker_crash_is_unsure_and_the_batch_goes_on` (the checker client raises `GenerationError("unknown")`): items are `unsure`, the picture provider can run again.
  - `test_cancel_during_checking_marks_not_checked` and `test_pause_during_checking_resumes_where_it_stopped`.
  - `test_check_off_or_checker_missing_behaves_as_today` (no check calls; metadata has no "check" or `not_checked`).
  - `test_remakes_count_toward_the_request_limit`.
  - `test_designs_and_views_are_not_checked`.
  - `test_details_timeline_shows_phases`.
- [ ] **Step 2:** Run; see them fail.
- [ ] **Step 3: Implement.** Only scene and cover items are checked. A remake uses a new seed and the same request. Replaced tries are removed with `delete_candidate`. A candidate is visible as soon as it is made (metadata `not_checked` until its check), so the author still sees pictures land. Reconcile on reopen: a candidate left `not_checked` by a closed app stays so (no automatic check later).
- [ ] **Step 4:** Full check; commit `feat(jobs): check new pictures after a batch and remake the ones with the wrong characters`.

### Task 9: Check results in the UI

**Files:**
- Modify: `web/src/components/CandidateGrid.svelte` (or the version tile component), `web/src/components/IllustrationCard.svelte`, `web/src/components/ActivityDrawer.svelte`, `web/src/lib/activity.ts`, `web/src/lib/types.ts`, `src/bookcreator/services/illustrations.py` (`_candidate_info` passes `check`).
- Test: `CandidateGrid.test.ts`, `ActivityDrawer.test.ts`, `web/e2e/full-book.spec.ts` (fake checker answers via `check-answers.json`).

- [ ] **Step 1: Write the failing tests:**
  - a passed version shows "✓ Checked"; a failed one "⚠ Ruby looks like a person" (problems joined with "; "); unsure shows "Checked (not sure)"; not checked shows nothing.
  - the badge is text plus an icon (not colour alone) and has contrast ≥ 4.5:1 (existing CSS-contrast test style).
  - the activity details timeline shows "Making 3 pictures", "Checking 3 pictures", "Remaking 1, try 2 of 3".
  - e2e: with a fake answer failing one picture once, the batch ends with that picture "✓ Checked" and the run's details show a remake.
- [ ] **Step 2:** Run; see them fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4:** Full check; screenshots of the Illustrations step with checked and failed versions and the activity details into `/tmp/claude-1000/s/169074202270/scratchpad/scene-t9/`, looked at; commit `feat(web): show picture check results and the check phases`.

---

## Final: whole-branch review and evidence

- [ ] One fresh whole-branch review (most capable model) of this plan's range with this plan and the spec; fix Critical and Important findings test-first.
- [ ] Full verification; report the counts.
- [ ] A real run on the GPU: on a copy of "Wika i Ruby" in the scratchpad (never `output/`), make 3 scenes with Ruby with the checker on; record times and results in the spike report.
- [ ] `superpowers:finishing-a-development-branch`. Do not push without the author's instruction.
