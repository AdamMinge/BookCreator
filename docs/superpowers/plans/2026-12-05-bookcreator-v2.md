# BookCreator Desktop v2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver the approved desktop book/comic workflow with configurable local/OpenAI images and reusable approved character identities.

**Architecture:** A Qt-independent Python core owns validated configuration, revisions, jobs, candidates, and rendering. A PySide6/QML desktop presents those services and supervises subprocess workers; workers operate on immutable snapshots and return staged results. The supervisor alone commits project changes.

**Tech Stack:** Python 3.12, Pydantic 2, PyYAML, Pillow, httpx, existing text providers, optional Torch/diffusers, PySide6/Qt Quick, WeasyPrint, pytest.

**Spec:** [Approved desktop design](../specs/2026-12-05-bookcreator-v2-design.md).

## Global Constraints

- Linux is the first verified desktop target; normal authoring must not require CLI commands or YAML edits.
- Preserve existing book folders and user photos; unsupported legacy projects are reported without mutation.
- Defaults: three candidates, three pilot illustrations, 12 content pages, local images, independent text provider, 300 DPI export target, 3 mm bleed, 10 mm safe margin, 11 pt minimum type.
- Use approved character references in all conditioned requests. Never silently omit identities or fall back from local to paid generation.
- API secrets stay out of project files, exported packages, logs, and process arguments.
- One project writer; immutable completed candidates; preserve older revisions, choices, and manual edits.
- Keep image models optional/lazy; no paid or GPU generation in default tests.
- Preserve existing Python support range; native Qt is a new application dependency.

## Review Focus

- Interrupted work and uncertain remote outcomes must not silently duplicate paid requests (Tasks 3, 7).
- An edit during generation must retain the old result without selecting it for the new revision (Tasks 2, 7).
- Imported packages and configuration paths must not write outside the selected project (Tasks 2, 4).
- Text-only edits, photo replacement, style changes, and model changes need different invalidation behavior (Tasks 2, 5).
- Long/Unicode dialogue and narrow panels must report overflow, preserve glyphs, and keep preview/export aligned (Tasks 6, 9).

## File responsibilities

- `core/models.py`: configuration and generated document schemas; `core/presets.py`: explicit style/layout defaults.
- `core/store.py`: atomic files, revisions, candidates, selections, project lock; `core/library.py`: app preferences, library index, credential resolution.
- `core/generation.py`: request/capability/result contracts and fingerprints; `providers/openai_images.py`, `providers/local_images.py`: concrete image providers.
- `core/characters.py`: designs, reference sets, reusable packages; `core/story.py`: validated outline/script/page planning.
- `core/render.py`, `core/templates.py`: shared page geometry, typography, PDF/HTML, checks and previews.
- `worker.py`: subprocess protocol and staging; `desktop/jobs.py`: supervisor and queue; `desktop/controller.py`: GUI-facing application operations.
- `desktop/app.py`, `desktop/qml/`: application entry, library, settings, character/story/illustration/layout/export views.
- Preserve `text/`, `imageio.py`, fonts, and useful environment support; remove obsolete photo-only CLI paths after replacement acceptance.
- Behavioral tests live in `tests/v2/`; preserve applicable existing text/environment/image decoding tests.

## Task 1: Validated project and publication models

**Files:** Create `src/bookcreator/core/__init__.py`, `core/models.py`, `core/presets.py`, `tests/v2/test_models.py`.

**Interfaces:** `BookSpec`, `Character`, `Script`, `PublicationPlan`, `Illustration`, `Candidate`, `Manifest`, `Job` are Pydantic models. `BookSpec` uses the design's nested fields and `schema_version=2`. `validate_plan(spec: BookSpec, script: Script, plan: PublicationPlan) -> None` enforces identities, outfits, speakers, page/panel counts, and beat references. `resolve_style(spec: BookSpec) -> dict` resolves presets and explicit descriptions.

- [ ] Write `test_description_only_spec`, `test_reject_unknown_duplicate_and_bad_outfit`, `test_plan_rejects_unknown_speaker_and_wrong_page_count`, `test_establishing_scene_has_no_character_requirement`; assert user-visible validation outcomes with literal fixtures.
- [ ] Run `.venv/bin/python -m pytest tests/v2/test_models.py -q`; expected missing model/validator failures.
- [ ] Implement strict nested models, stable safe IDs, ordered page/panel structures, normalized editable bubble/crop coordinates, style presets; keep typed provider options separate.
- [ ] Run the same focused command; expected all pass. Commit `feat: add v2 book and publication models`.

## Task 2: Revision and candidate store

**Files:** Create `core/store.py`, `tests/v2/test_store.py`.

**Interfaces:** `Project.create(root: Path, spec: BookSpec) -> Project`, `Project.open(root: Path, writable: bool=True) -> Project`, `save_spec(spec)`, `save_revision(kind: str, data: dict) -> str`, `add_candidate(illustration_id: str, staged: Path, metadata: dict) -> Candidate`, `select(illustration_id, candidate_id)`, `close()`. `fingerprint(data: object) -> str` is canonical JSON SHA256. `current_fingerprint(illustration_id) -> str` and manifest selection freshness govern build eligibility.

- [ ] Write `test_create_reopen_preserves_selections`, `test_new_candidate_does_not_replace_selection`, `test_external_edit_is_not_overwritten`, `test_second_writer_is_readonly`, `test_reference_bytes_change_fingerprint`, `test_reject_legacy_without_mutation`, `test_path_escape_is_rejected`.
- [ ] Run `.venv/bin/python -m pytest tests/v2/test_store.py -q`; expected missing store failures.
- [ ] Implement atomic writes, safe paths, per-project lock, immutable revision/candidate IDs, stale detection, staging reconciliation, selection undo, current working revisions and approvals. Do not retain open image handles.
- [ ] Run same command; expected all pass. Commit `feat: persist book revisions and image choices`.

## Task 3: Provider contracts and image generation

**Files:** Create `core/generation.py`, `providers/__init__.py`, `providers/openai_images.py`, `providers/local_images.py`, `tests/v2/test_generation.py`.

**Interfaces:** `ImageRequest` includes operation, prompt, references (path/hash/character/purpose), target size and typed options; `ImageResult` includes bytes/settings/usage. `Capabilities.validate(request)` rejects unsupported requests. `make_image_provider(options, api_key=None)` returns an object implementing `generate(request: ImageRequest) -> ImageResult`. `GenerationError` includes retryability and uncertain outcome.

- [ ] Write transport-boundary tests for text generation vs multipart reference edits, returned PNG decoding, errors/timeouts, unsupported parameters and missing references. Test local request construction with a fake pipeline: no-reference operation must bypass adapters, approved identities must be used, zero-character scenes must work, imports must not load Torch.
- [ ] Run `.venv/bin/python -m pytest tests/v2/test_generation.py -q`; expected missing provider failures.
- [ ] Implement OpenAI generation/edits using documented API and configurable model; strict base64/image validation, no secrets in errors, conservative explicit capability rules. Adapt existing local SDXL load/mask implementation to optional references and preset settings. Support a fake provider only by dependency injection/test worker configuration, never a misleading UI production provider.
- [ ] Run same command; expected all pass. Commit `feat: support local and OpenAI image requests`.

## Task 4: Character identity and reusable packages

**Files:** Create `core/characters.py`, `tests/v2/test_characters.py`.

**Interfaces:** `design_requests(project, character_id) -> list[ImageRequest]`, `reference_requests(project, character_id, canonical_candidate_id) -> list[ImageRequest]`, `approve_character(project, character_id, references: dict[str, str]) -> str`, `scene_request(project, illustration: Illustration) -> ImageRequest`, `export_character(project, character_id, destination: Path)`, `import_character(project, source: Path) -> str`.

- [ ] Write tests proving an approved canonical reference changes subsequent request bytes/hashes; supplementary views always use the canonical image; descriptions work without photos; malformed/traversing packages fail without outside writes; imported characters are independent snapshots.
- [ ] Run `.venv/bin/python -m pytest tests/v2/test_characters.py -q`; expected missing character service failures.
- [ ] Implement canonical and supplemental reference flow, named outfits, labeled character references, character packages and character-scoped invalidation. Local uses a face reference derived from approved artwork; provider capability validation runs before batch creation.
- [ ] Run same command; expected all pass. Commit `feat: reuse approved character identities`.

## Task 5: Story and publication planning

**Files:** Create `core/story.py`, `tests/v2/test_story.py`.

**Interfaces:** `generate_story(spec: BookSpec, backend: TextBackend) -> tuple[dict, Script, PublicationPlan]`; `save_story(project, outline, script, plan) -> str`; `approve_story(project)`. Continue using existing text providers through explicit provider/model settings.

- [ ] Write scripted-provider tests for validated picture-book/comic plans, exactly configured content pages, dialogue IDs, retry after malformed JSON, unknown recurring cast, no partial replacement, narration edit not invalidating image inputs, action/style edit invalidating relevant candidates.
- [ ] Run `.venv/bin/python -m pytest tests/v2/test_story.py -q`; expected missing planning failures.
- [ ] Implement outline then structured script/plan requests, constrained JSON repair retries, preserved input title, immutable revisions, explicit approval and image-only fingerprints. Keep setting/action prompts English while story text follows configured language.
- [ ] Run same command; expected all pass. Commit `feat: plan stories independently from publication pages`.

## Task 6: Shared book and comic renderer

**Files:** Create `core/templates.py`, `core/render.py`, `tests/v2/test_render.py`.

**Interfaces:** `render_html(project, draft: bool=False) -> str`, `render_pdf(project, destination: Path, draft: bool=False) -> Path`, `preflight(project, draft: bool=False) -> list[dict]`, `page_geometry(spec, page) -> dict`. Use existing bundled fonts and WeasyPrint. Preview and export share the exact renderer.

- [ ] Write tests for cover/title/content count, two-page spread consumption, comic reading order, escaped Unicode text, selected candidate rendering, stale/missing selection blocking, oversized text overflow, bubble coordinates, effective DPI reporting.
- [ ] Run `.venv/bin/python -m pytest tests/v2/test_render.py -q`; expected missing renderer failures.
- [ ] Implement template geometry for image/text, caption, spread and 1–4 comic panels; vector bubble tails, editable crops, margins, bleeding geometry, cover/dedication/back-cover handling. Measure layout using actual renderer boxes, report overflow rather than hiding it. Preserve raw images and output edition revisions.
- [ ] Run same command; expected all pass. Commit `feat: render picture books and comics from selected artwork`.

## Task 7: Durable jobs and subprocess supervisor

**Files:** Create `worker.py`, `desktop/__init__.py`, `desktop/jobs.py`, `tests/v2/test_jobs.py`; update `pyproject.toml` for PySide6, keyring, desktop GUI script and test support.

**Interfaces:** `JobQueue(project, worker_program=None)` exposes start/pause/resume/cancel/release and progress/completion/error signals. Worker reads JSON lines on stdin and emits JSON lines on stdout; diagnostics go to stderr. Work units include kind, ID, revision/fingerprint, staging path, request snapshot; results never directly mutate project state.

- [ ] Write tests with a small delayed fixture worker proving Qt event-loop responsiveness, result persistence, stale-result retention, pause at boundary, cancel preserving completed jobs, request limit across resume, partial protocol buffering, crash and unknown outcome recovery.
- [ ] Run `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest tests/v2/test_jobs.py -q`; expected missing queue failures.
- [ ] Implement QProcess supervisor, persistent job records, serial scheduling and bounded retry decisions, request accounting, worker parent-loss behavior, image/text/render operations and credential channel. Workers keep backend instances for a batch. Resume reconciles staging before issuing requests.
- [ ] Run same command; expected all pass. Commit `feat: supervise resumable background generation`.

## Task 8: Desktop library and settings

**Files:** Create `core/library.py`, `desktop/controller.py`, `desktop/app.py`, `desktop/qml/Main.qml`, `desktop/qml/LibraryView.qml`, `desktop/qml/SettingsView.qml`, shared QML controls, `tests/v2/test_desktop.py`.

**Interfaces:** `AppController(QObject)` exposes project state as Qt properties, errors/status signals, library/settings actions, validated autosave and close lifecycle. `create_app(argv=None) -> tuple[QGuiApplication, QQmlApplicationEngine, AppController]`. `Preferences` stores application configuration; `Credentials` resolves environment, session and keyring without persisting keys in YAML.

- [ ] Write tests for create/open/reopen through controller, global defaults not changing existing books, secret-free preferences, secure-store failure/session fallback, invalid form recovery, application engine loading, external YAML conflicts.
- [ ] Run `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest tests/v2/test_desktop.py -q`; expected missing desktop failures.
- [ ] Implement a polished scalable desktop shell, project library and settings forms for all configuration sections. Lazy ML imports; native file/folder dialogs; open locked projects read-only. Add background provider checks/download readiness, explicit connection test and no automatic paid calls.
- [ ] Run same command; expected all pass. Commit `feat: add desktop library and visual book settings`.

## Task 9: Character, story and candidate workspaces

**Files:** Add `desktop/qml/CharactersView.qml`, `StoryView.qml`, `IllustrationsView.qml`, `ActivityPanel.qml`; extend controller; create `tests/v2/test_workflow.py`.

**Interfaces:** Controller actions create design/reference/story/image jobs, approve revisions, select/undo candidates, and generate/export contact sheets. Job results are committed through the existing core services.

- [ ] Write workflow tests for design selection→reference approval→story approval→pilot approval→remaining batch, subset regeneration retaining selected candidates, text editing, user-correctable errors, job controls, and restored selection state after reopening.
- [ ] Run `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest tests/v2/test_workflow.py -q`; expected missing action failures.
- [ ] Implement visual cast cards, optional photo/import controls, canonical/reference review, story editor, page/panel list, candidate comparison/zoom, explicit selection and pilot acceptance, persistent job progress and next-action guidance. Forms never expose YAML as the normal editor.
- [ ] Run same command; expected all pass. Commit `feat: author and review book generation in the GUI`.

## Task 10: Visual layout editing and export

**Files:** Add `desktop/qml/LayoutView.qml`, `ExportView.qml`, `desktop/preview.py`; extend controller; create `tests/v2/test_layout_editor.py`.

**Interfaces:** `PreviewService` rasterizes rendered PDFs using QtPdf and caches pages; controller supports template/crop/text/bubble edits and undo/redo, plan reordering, preflight navigation, export jobs and open output.

- [ ] Write tests for bubble/crop persistence and undo, invalid page reorder rollback, preview dimensions from rendered PDF, overflow issues pointing to pages, stale preview state, cancelled export leaving previous output intact.
- [ ] Run `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest tests/v2/test_layout_editor.py -q`; expected missing editor/preview failures.
- [ ] Implement page/spread canvas with authoritative preview, template controls and drag handles normalized to panel/page geometry; configurable front/back covers, dedication/end matter, typography; PDF/HTML export with clear validation feedback.
- [ ] Run same command; expected all pass. Commit `feat: edit publication layouts and export from desktop`.

## Task 11: Integration, installation, and obsolete code removal

**Files:** Update `README.md`, `pyproject.toml`, `uv.lock`, examples and desktop launcher; remove superseded `cli.py`, `wizard.py`, `prompter.py`, old schemas/project/story/characters/illustrate/prompts/backends/layout implementations after new equivalents pass. Preserve fonts/image decoding/text integrations. Replace obsolete tests; add `tests/v2/test_end_to_end.py`.

- [ ] Write fake-backed end-to-end tests for a two-character picture book and comic through GUI controller operations, selecting candidates and exporting readable PDFs; fresh-process startup without Torch; reusable character import. Include explicit opt-in integration checks for real GPU/API images.
- [ ] Run `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest tests/v2/test_end_to_end.py -q`; expected any remaining integration gaps to fail.
- [ ] Finish wiring, document setup/desktop launcher/credentials/local models, example configurations and limitations, remove dead paths and update package version. Add VS Code launch task if needed using the task tool.
- [ ] Run `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q`; expected all retained/new tests pass. Launch on actual Linux desktop, inspect exported samples and UI, fix observed failures. Commit `feat: ship BookCreator desktop workflow`.

## Final review and evidence

- [ ] Review all design requirements against task evidence; record any external credential/GPU/display constraints without claiming untested visual quality.
- [ ] Dispatch one fresh whole-branch reviewer with the plan, approved spec, and execution ledger. Resolve important findings using repro tests and a green suite.
- [ ] Run final diagnostics, focused regression checks for fixes, and clean diff checks. Keep work on the feature branch; do not merge/push without instruction.

## Plan self-review

Configuration and persistence map to Tasks 1–2 and 8; identities and provider choice to 3–4 and 9; narrative/plan separation to 5; book/comic formats to 6 and 10; responsive GUI/recovery to 7–10; reuse/packaging/removal to 11. All five review focus items have owning test steps. Core types are defined before consumers. Tests exercise observable behavior rather than requiring exact UI copy.
