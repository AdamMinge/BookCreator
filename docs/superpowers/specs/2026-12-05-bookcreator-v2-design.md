# BookCreator v2 design

Status: proposed design for approval, 2026-12-05.

## Purpose and agreed direction

BookCreator should turn a description of a story and its cast into a coherent illustrated book or comic through a desktop GUI. The author edits book settings, establishes how the characters look, compares image alternatives, and builds a carefully typeset publication. Character consistency is the first quality priority.

The user chose a staged redesign of the core pipeline and explicitly allowed replacing old code and workflows. They subsequently requested a GUI to manage creation, inspect progress, and edit settings instead of using CLI commands or YAML. Image generation must offer local and OpenAI providers, chosen by the author. Photos become optional; descriptions must be sufficient to start. Existing text-provider choices remain independent of image generation.

This is a substantial project, delivered through working stages. The proposed defaults and scope boundaries below are implementation recommendations, not additional user requirements. On approval, this design supersedes the product direction in the [original design](2026-12-05-bookcreator-design.md); the [original implementation plan](../plans/2026-12-05-bookcreator.md) remains historical.

## Approaches

| Approach | Benefits | Tradeoffs | Decision |
| --- | --- | --- | --- |
| Extend current commands and scene files | Smaller initial change; retains the familiar workflow | One image per page and photo-dependent characters keep constraining comics and configuration | Not selected |
| Redesign the pipeline in stages, retaining useful infrastructure | Clear character identity, candidate history, and separate publication layouts; local and hosted generation share the workflow | More initial schema and orchestration work | Selected by the user |

Keep Python, Pydantic, Pillow, and HTML/CSS PDF rendering where they remain useful. Preserve working text-provider integrations and environment loading. Replace the CLI-first workflow, photo-only character flow, fixed prompt assembly, single-image storage, and scene-equals-page assumption. Do not retain obsolete implementations merely to preserve old command syntax.

For the GUI, the proposed choice is PySide6 with Qt Quick/QML. Qt Widgets offers a faster route to conventional desktop forms; a local browser application offers web tooling but adds a server/frontend lifecycle. Qt Quick is selected as the design recommendation for custom galleries, canvas interaction, and a cohesive desktop interface, while keeping the core in Python. This framework choice is the builder's recommendation under the user's permission to choose suitable tools. Qt documents both Qt Quick and Widgets as supported UI approaches. [Qt for Python](https://doc.qt.io/qtforpython-6/), [UI technology comparison](https://doc.qt.io/qtforpython-6/overviews/qtdoc-topics-ui.html).

## Goals and boundaries

Required outcomes:

- GUI forms configure the book, story, cast, visual style, providers, and publication format; one versioned configuration persists those settings underneath.
- Character review, story editing, image selection, generation progress, and page preview work in the GUI without a terminal or manual YAML editing.
- Description-only character creation works with either image provider; photo-assisted creation is optional.
- Approved visual references, stable descriptions, and named outfits accompany subsequent character illustrations.
- The author can generate, compare, select, and retain multiple candidates for every illustration, including covers.
- Picture books and comics have separate composition and typography rules, with editable text outside generated images.
- Work resumes after interruption, and changes regenerate only affected assets.
- Configuration, generated plans, selections, prompts, and output remain inspectable local files.

Initial scope is a personal desktop application, targeting the author's Linux environment first, with native file dialogs and a launchable desktop entry. Keep platform boundaries portable, but Windows/macOS installers and GPU support on other platforms require their own verification and are deferred. A hosted web application, accounts, databases, training character LoRAs, automatic identity scoring, publisher-specific press certification, and an unrestricted desktop-publishing editor are deferred. Template selection, crop adjustment, text editing, and comic bubble positioning are included. Reusable character packages are included; cross-book live synchronization is not.

Failure conditions include selecting a character design that does not affect later generations, overwriting selected artwork while making alternatives, silent provider fallback, silently dropping references, silently clipped text, or claiming consistent identity based only on passing software tests.

## Authoring configuration

The GUI's validated project model is persisted in `book.yaml`, the authoritative saved configuration. Normal use never requires opening it. Generated story plans and runtime selections are separate outputs; generation never rewrites the author's premise or title. A suggested title can be stored in a generated draft.

Illustrative configuration, with proposed defaults:

```yaml
schema_version: 2
book:
  id: forest-adventure
  title: The Lantern in the Forest
  language: en
  audience_age: [5, 8]
story:
  premise: Two brothers find an old lantern and use it to find their way home.
  tone: warm adventure
  themes: [kindness, teamwork]
  must_include: [a lantern, a happy ending]
  avoid: [frightening violence]
characters:
  - id: max
    name: Max
    kind: human
    role: protagonist
    description: A small boy with a blond bowl cut and brown eyes.
    personality: Curious and sometimes impatient.
    outfits:
      everyday: Blue striped shirt, brown shorts, yellow boots.
    default_outfit: everyday
    reference_photos: []
  - id: leo
    name: Leo
    kind: human
    role: protagonist
    description: A smaller boy with dark curls and brown eyes.
    personality: Patient and observant.
    outfits:
      everyday: Green sweater, dark trousers, red shoes.
    default_outfit: everyday
    reference_photos: []
world:
  locations:
    - id: forest
      description: Mossy forest with tall pines and a winding stream.
  props:
    - id: lantern
      description: Small brass lantern with a round handle and amber light.
style:
  preset: soft_storybook
  description: Hand-painted backgrounds, simple shapes, gentle linework.
  palette: [moss green, warm amber, muted blue]
generation:
  text:
    provider: codex
  images:
    provider: local
    character_candidates: 3
    candidates_per_illustration: 3
    pilot_illustrations: 3
    max_requests_per_run: 100
    local:
      preset: sdxl_storybook
      steps: 30
      guidance: 6.0
      reference_strength: 0.4
    openai:
      model: gpt-image-2.5-flare
      quality: medium
publication:
  format: picture_book
  content_pages: 12
  page_size: square21
  picture_book:
    templates: [image_above_text, full_page_with_caption, facing_pages]
  comic:
    panels_per_page: [2, 4]
    reading_direction: ltr
    lettering: speech_bubbles
  typography:
    preset: readable_serif
    minimum_font_pt: 11
export:
  formats: [pdf, html]
  bleed_mm: 3
  safe_margin_mm: 10
  target_dpi: 300
```

Every recurring figure whose identity matters must have a character entry and approved references before production; story planning flags an undeclared recurring figure for addition instead of silently inventing an identity.

Use stable IDs rather than display names in relationships and filenames. Validate unknown fields, duplicate IDs, missing outfits, impossible page counts, and provider-specific parameters before making requests, with errors beside the corresponding GUI fields. Paths resolve relative to the configuration file. Presets expand to a recorded resolved configuration; explicit book fields override preset defaults. Temporary generation overrides chosen in the GUI apply to the current run and are recorded. User settings provide defaults for new books; later global changes never silently change an existing book. Credentials come from the environment or OS credential storage and never enter saved configuration snapshots.

`content_pages` means interior story pages, excluding cover, title page, and optional end matter. A facing-page illustration consumes two content pages. Comic panel counts must fit the configured content page count. One configuration describes one edition; changing format creates a new plan revision and preserves the previous edition's assets and exports.

## Workflow and review

1. Validate configuration and provider capabilities; report requested work and request limits.
2. Generate character design candidates from descriptions, optionally conditioned on supplied photos.
3. Let the author choose each character's canonical design and approve its reference set.
4. Generate the story outline, then an editable story script and publication plan. Review the text and pacing before illustrations.
5. Generate candidates for three representative illustrations: a close view, an action view, and a shared scene where the story permits. For smaller projects use the available illustrations without duplication.
6. Review those pilot candidates against the approved cast. A single explicit pilot acceptance lets the remaining batch proceed; failed pilots can be revised without generating the entire book.
7. Generate the remaining candidates, select one for each illustration, and build preview pages.
8. Run publication checks and export the completed book or comic.

The application opens to a book library with Create, Open, and Resume actions. Within a book, persistent navigation exposes Overview, Characters, Story, Illustrations, Layout, and Export. Global Settings contains providers, credentials, storage, and application preferences; Book Settings contains that book's audience, style, format, page count, and generation choices. A next-action hint guides first-time users without locking experienced users into a modal wizard.

Review takes place in an interactive in-app gallery. Candidate cards show the image, selection state, and revision; side-by-side comparison and zoom help judge identity and detail. Selecting a candidate saves the choice immediately, with an undo action. Users can inspect all selected illustrations together to judge continuity. Contact sheets and static HTML galleries remain optional exports. Final export requires explicit choices; a clearly labeled draft export may use provisional choices/placeholders. No automatic claim that the first candidate is the best.

## Desktop application

### Workspace and editing

Use a persistent navigation sidebar, a central workspace, a contextual inspector, and a collapsible activity panel. Maintain keyboard navigation, visible focus, readable contrast, and scalable thumbnails. At smaller window sizes the inspector collapses instead of forcing a fixed wide layout. The initial minimum supported window is 1280 by 800 logical pixels; support normal desktop DPI scaling.

| View | Author actions |
| --- | --- |
| Library and overview | Create/open a book, see cover thumbnails and completion state, resume the next unfinished stage |
| Characters | Edit descriptions and outfits, add optional photos, compare designs, select and approve references, import/export a reusable character |
| Story | Edit premise and constraints, generate/review outlines, edit narration and dialogue, inspect beat continuity, approve a draft |
| Illustrations | Inspect page/panel requests, generate pilot/full batches, compare candidates, select artwork, regenerate a subset |
| Layout | Choose templates, reorder pages/panels with validation, edit text, adjust image crop/focal point, move comic bubbles/tails, preview a page or spread |
| Export | Review missing/stale assets and overflow issues, choose PDF/HTML destinations, export and open results |
| Settings | Choose providers/models, edit generation defaults and book overrides, manage credentials and model readiness |

The layout workspace is a constrained template editor, not arbitrary vector editing. Page/panel moves update the publication plan and revalidate story order; no silent renumbering of stable IDs. Inline text and crop edits support undo/redo within the editing session. Autosave valid edits atomically after a short debounce, with a visible saved/unsaved state; preserve invalid in-progress form values in a recovery draft without replacing the last valid project. Existing approved story/plan revisions remain immutable: editing makes a working revision, which is approved explicitly when ready. Pure text/crop changes preserve unaffected image candidates.

Use the same publication renderer for authoritative previews and export. The GUI displays rendered page images and overlays edit handles in normalized page/panel coordinates; it does not reimplement typesetting in QML. While a new preview renders, show that the previous preview is outdated. An inexpensive interaction preview can be provisional, but final validation uses the rendered result.

### Application and worker boundaries

Keep domain schemas, storage, planning, and provider contracts independent of Qt. Python view models expose validated application-service operations to QML. GUI code never assembles model prompts or edits manifest structures directly. An optional headless entry point may call the same services for tests and scripting; preserving the old CLI is not a deliverable.

Run model loading, image generation, remote requests, and publication rendering in worker subprocesses. The UI supervisor owns the project writer lock and commits project-state changes. Workers consume immutable request snapshots, write only to designated staging paths, and emit structured progress/results; they do not concurrently modify the authoritative configuration or manifest. QProcess offers subprocess lifecycle and output notifications suitable for this bridge. [QProcess documentation](https://doc.qt.io/qtforpython-6/PySide6/QtCore/QProcess.html).

Each job carries a run ID and input revision. A result from an older revision is retained under that revision and marked stale for the current plan; it never replaces the current selection. The initial application runs one project generation queue at a time, with serial local GPU work and conservative hosted request concurrency. Keep the local worker alive for a batch to avoid loading models for every candidate, and offer release of GPU resources when idle. Thumbnail loading and preview caching must not load all full-resolution assets into the UI.

Progress reports stages, completed/total candidates, current work, and errors. Use indeterminate progress during provider/model operations without meaningful progress signals; do not invent percentages or reliable completion times. Pause stops scheduling after the current request finishes. Cancel stops pending work and requests cooperative interruption; already submitted remote work may finish or incur usage. A forced worker stop preserves completed assets and marks any uncertain remote request outcome for review rather than automatically retrying it.

On application close with active work, offer to finish the current unit and close or cancel and close; do not imply background generation continues after exit. Workers detect loss of their supervisor and exit without starting another unit. On restart, reconcile staged results, abandoned worker records, and unknown requests before offering Resume. A second application instance opens an already locked project read-only. Externally edited YAML is detected and requires a reload/reconciliation instead of overwriting newer disk content.

### Settings, storage, and setup

Use the OS application-config location for user preferences, library index, and default providers. Keep each book in its own movable folder, with imported reference assets copied into it and portable relative paths. The library stores links to those folders and offers to locate a moved project. Default new-book location is a BookCreator folder under the user's Documents directory, editable in Settings. Cache downloaded models and expendable thumbnails separately from project data; clearing a cache never removes approved assets.

Provide a masked API-key input in Settings backed by the OS credential store. If no secure store is available, offer a session-only key or existing environment variable; do not silently save a secret in YAML. Explicit environment credentials take precedence and are labeled as such. Worker credentials are passed through a private process channel or inherited environment, never command-line arguments or logs. Provider setup reports missing credentials/dependencies and exposes an explicit connection test; entering a key does not generate a paid image.

The desktop application starts and supports OpenAI generation without importing Torch or requiring a GPU. Local setup reports whether dependencies, GPU access, and model files are ready, with visible download/load progress. The initial supported installation remains the project's managed Python environment plus a desktop launch entry; model files are downloaded into cache and are not bundled. Standalone installers are a later packaging milestone. Qt documents desktop deployment tooling, but successful packaging must be verified for each claimed platform. [Qt for Python deployment](https://doc.qt.io/qtforpython-6/deployment/index.html).

## Character identity and continuity

A character has a stable text specification and a versioned visual reference set. The author chooses a canonical design, then generates and approves complementary views: a clear face view, a full-body view showing the outfit, and a three-quarter view. Each supplementary view uses the chosen canonical reference; supplementary generations do not become an uncontrolled chain of references to references. Imported approved artwork may supply the reference set directly after validation.

Every relevant illustration request includes character IDs, the fixed appearance description, the selected outfit, and the approved references appropriate for that provider. References are explicitly labeled by character and purpose so identities are not intentionally blended. A changed reference creates a new identity revision; previous artwork remains available but affected selections become stale.

The default keeps one outfit throughout a book. Intentional changes use named outfits in the script. Location descriptions, props, time of day, and continuity notes belong in the plan. Human characters are the first supported local identity path; animal/fantasy characters require a general image-reference adapter path before being advertised as supported locally. Unsupported cast/provider combinations fail validation with an actionable explanation, never silently downgrade to text-only identity. OpenAI and local generation share the workflow, not a promise of identical output quality.

Reuse a character across books by exporting/importing a package containing the specification, approved references, and hashes. The importing book snapshots it, so editing one book cannot silently alter another. A new visual style may require a new approved reference set for that edition.

References reduce ambiguity but do not guarantee identical appearance. Human visual review is the initial quality gate. Identity scoring and LoRA training remain later extensions, justified only if reference-based generation is insufficient.

## Image providers

Define a provider-neutral request with operation (design, reference view, scene, cover), prompt, negative constraints, typed reference assets, composition, target aspect ratio, and provider options. Results carry image bytes, actual dimensions, effective settings, provider/model, usage when available, and request identifiers. Capability metadata declares reference limits, supported identity types, sizes, seeds, and editing support. Validate capabilities before generating a batch. There is no universal seed or guarantee of byte-identical regeneration.

### Local

Retain SDXL as the first local engine and preserve lazy loading, offload, and optional ML dependencies. Description-only design generation must work without activating an image-reference adapter. After approval, human scene generation uses references derived from approved artwork rather than always loading the original photo crop. Existing regional face conditioning is a starting point, with its one-to-three-human limit exposed in capabilities and enforced during planning. Empty establishing scenes must work without face conditioning. Avoid representing left/center/right thirds as precise face or balloon coordinates.

Move model IDs, style LoRA settings, negative constraints, inference parameters, and reference strength into typed presets. A generic reference adapter for nonhuman identities is an extension with its own visual acceptance checks, not a prerequisite for the first human-cast release. Local generation stays serial by default to suit the existing documented 8 GB GPU constraint.

### OpenAI

Use the Image API directly: text-only generation for new designs and reference-image edits for reference-conditioned illustrations. The official guide documents generation and editing; the edit reference documents multiple input images. Use one candidate per request initially to simplify persistence and retries. The proposed configurable default is `gpt-image-2.5-flare`, selected from the current documented family; account access and quality on this task must be checked before promising availability. [Image generation guide](https://developers.openai.com/api/docs/guides/image-generation), [image edit reference](https://developers.openai.com/api/reference/python/resources/images/methods/edit).

Map only supported parameters for the configured model. Reference order and purpose are persisted. If reference limits cannot accommodate a scene, reject it before the paid request rather than dropping a character. Keep original approved images even when producing provider-specific resized inputs. Do not imply that references guarantee recurring-character consistency; OpenAI documents this as a remaining limitation. [Documented limitations](https://developers.openai.com/api/docs/guides/image-generation#limitations).

Choosing OpenAI explicitly permits the image stage to send the needed descriptions and approved references. Original photos are sent only when the author explicitly configures photo-assisted creation with OpenAI; ordinary scene requests use approved artwork. Never fall back from local to hosted generation automatically. API keys stay in the environment, OS credential store, or session memory. Text providers receive story and appearance text, not image files.

Record request counts and returned usage. Enforce `max_requests_per_run` before each request, including retries, across a resumed run. Monetary estimates may be shown only with a documented pricing basis and assumptions; exact dollar caps are deferred. Authentication and validation failures stop immediately. Ambiguous timeouts are marked as unknown outcomes and are not automatically resubmitted as if free; other transient failures use bounded retries.

## Story and publication models

Separate the narrative from its visual presentation:

- Story outline: premise, arc, ordered beats, cast roles, and continuity facts.
- Story script: stable beat IDs, narration, dialogue with speaker IDs, actions, location IDs, outfits, and time progression.
- Publication plan: ordered pages and panels, template IDs, source beat IDs, illustration IDs, camera framing, text blocks, and editable composition hints.
- Illustration specification: visible action, characters, reference revisions, setting, aspect ratio, focal/safe areas, and image-only prompt inputs.

A picture-book page can illustrate a beat; a two-page spread can share an illustration. A comic page contains several ordered panels, with a large panel available for a major moment. One beat can become multiple panels. Validate page and panel counts, reading order, speakers, references, and text limits before saving an approved plan. If constraints cannot be met, report the conflict rather than silently adding pages or omitting story beats.

Generated drafts are versioned and editable. An explicit regeneration creates another revision and preserves manual work. Only approved story/plan revisions drive production. Format or page-count changes replan from the story, and may require revised pacing. An edit that changes visible action invalidates the affected illustrations; a spelling correction in narration invalidates only layout/export. Approval does not erase the dependency history.

## Candidates and project state

Suggested storage:

```text
book.yaml
assets/characters/<character-id>/<identity-revision>/...
story/<revision>/outline.yaml
story/<revision>/script.yaml
plans/<revision>/pages.yaml
images/<illustration-id>/<candidate-id>.png
images/<illustration-id>/<candidate-id>.json
state/manifest.json
runs/<run-id>/resolved-config.yaml
runs/<run-id>/events.jsonl
review/index.html
build/<edition-revision>/preview.html
build/<edition-revision>/book.pdf
```

Candidates are immutable. Metadata records exact prompt inputs, reference content hashes, provider/model and adapter versions where available, dimensions, settings, seed when supported, and request outcome. Selection is a separate pointer, not a renamed/copied image pretending to be the original. Generating another candidate never changes a selection. Candidate IDs remain unique across interrupted and resumed runs.

Fingerprint only relevant inputs. Illustration fingerprints include actual reference bytes, identity/style revisions, image specification, renderer prompt version, model/adapter identity, dimensions, and effective provider settings. They exclude unrelated narration text. Export fingerprints include chosen candidate hashes, typography, crop decisions, layout, and publication settings. A provider change invalidates affected image selections; changing generation defaults does not invalidate imported canonical artwork unless that artwork's own specification changes.

Track pending, running, paused, cancelled, complete, failed, unknown, and stale work. Use atomic file replacement and a per-project writer lock owned by the application supervisor. Write the image and metadata completely before marking a candidate complete. Resume reconciles partially written records, preserves completed assets, and does not repeat finished requests. Final export rejects missing, stale, or unselected required assets, with navigable issues that open the affected GUI view.

## Book and comic rendering

Keep text out of generated artwork. Use editable structured text and templates with a shared typography system, font fallbacks, and language-aware wrapping.

Picture books initially support three template families: illustration above/beside text, a full-page illustration with text in a reserved safe area, and a facing-page spread. Include dedicated front-cover artwork, title page, optional dedication and end matter, and optional back cover. Cover art has its own candidates and selection. Back covers are exported as individual pages initially; a press-specific wraparound cover/spine requires binding specifications and is deferred.

Comics initially support fixed two-, three-, and four-panel templates plus a single large panel. Templates define reading order, gutters, caption areas, and optional bubble zones. Speech bubbles are vector overlays with explicit speaker IDs, tail targets, and normalized editable coordinates. Use planned text-safe regions and conservative defaults; do not infer precise face locations from character thirds. Overlap/overflow checks report potential problems, and the author can move bubble bodies and tail targets directly in the GUI, persisted in the plan. Automatic face-aware balloon placement is deferred.

Layout planning establishes aspect ratios before illustration generation. Record focal points and crop transforms; avoid unreviewed face cuts when adapting to a panel. Text fitting may shrink only to the configured minimum font size, after which export reports an overflow instead of hiding text. The builder chooses the exact supported rendering primitives after testing WeasyPrint behavior.

Produce a screen HTML preview and PDF. Separate trim, bleed, and safe margins, with facing-page inner margins. Report source resolution and effective DPI separately from the export target: resizing to 300 DPI does not create detail. Generate full-resolution artwork where the provider allows it; optional upscaling must preserve originals. Do not claim PDF/X or CMYK press compliance without implementing and verifying those specific requirements.

## Delivery order and acceptance

| Stage | Deliverable | Evidence required |
| --- | --- | --- |
| 1 | Core schemas/store plus desktop shell, library, Settings, autosave, and fake worker | A book can be created, configured, closed, and reopened through GUI; delayed fake jobs leave navigation responsive |
| 2 | Local/OpenAI character creation, character editor, approved references, and pilot comparison | Provider contract tests plus human review of the same two-character cast across close view, profile/action, and shared scenes |
| 3 | Story editor, publication plans, candidate gallery, generation queue, resume, and request accounting | Interruptions preserve work; selections persist; stale results cannot overwrite current choices; pause/cancel and credential failures are handled |
| 4 | Picture-book layout workspace, cover candidates, typography, live previews, and exports | Sample PDF has expected pages, text, dimensions, and no known overflow; preview/export agree; visual inspection of generated pages |
| 5 | Comic planning, panel templates, captions, and draggable bubbles/tails | Sample comic has correct reading order, selected images, editable lettering, and matching saved/reopened bubble positions |
| 6 | Character reuse, Linux desktop launch, documentation/examples, and removal of superseded implementation | A new user completes both workflows without a terminal or YAML edits after installation; missing GPU dependencies do not block OpenAI mode |

These are delivery stages of the approved scope, not reasons to omit later requirements. Automated tests use fake image/text providers and mocked OpenAI transport. GUI tests cover saving/reopening, candidate selection, model notifications, delayed-worker responsiveness, worker failure/cancellation, undo of important edits, and stale-result handling. Headless checks are supplemented by an actual Linux desktop run to inspect font scaling, keyboard access, drag controls, and preview quality. Local GPU and paid API checks are explicitly invoked integration runs, not routine tests. Real visual acceptance must inspect identity, outfit, relative proportions, style, action correctness, and distinguishability of multiple characters. Record failures and tune references/provider parameters before generating a full book. Software checks alone cannot prove visual consistency.

## Replacement policy and builder decisions

Old commands and internal schemas may change. Existing book folders and user photos are never deleted or rewritten during the redesign. Legacy projects receive a clear unsupported-version message in the GUI; automatic migration is outside the initial scope. Preserve the existing repository's text-provider and environment behavior unless the new schema requires an explicit documented change. Replace obsolete tests with tests of the new contracts while retaining applicable regression coverage.

Builder decisions include exact module boundaries, UI component composition, preset palettes, typography within the specified limits, retry intervals, provider transport library, worker protocol details, and template implementation details. The proposed defaults to confirm with the author are PySide6/Qt Quick, Linux as the first verified desktop target, three candidates per illustration, three pilot illustrations, explicit image selections, local generation as the default, and no automatic legacy-project migration. Every normal book-creation setting and review action is available through the GUI; YAML is an implementation/storage and optional import/export format.

Future extensions include standalone cross-platform installers, unrestricted page design, general local references for animal/fantasy casts, optional automated continuity review, trained identity adapters, additional exports, and printer-specific cover production. None should displace the desktop workflow, character consistency, and complete book/comic outputs above.
