# BookCreator design

Status: draft for the author's approval, 2026-12-05. Replaces all earlier BookCreator specs and plans.

## Intent

BookCreator is a personal desktop application for making illustrated books with AI. The author describes a book, its characters, and a story idea. The app helps write the story with an LLM, spreads it across pages, generates several image versions for every illustration so the author can pick the best, and lays everything out into a finished PDF. The author never needs a terminal or a configuration file.

Books are not limited to one kind. A book might star the author's children, a grandparent, or invented characters. It might be a picture book with pictures and text kept separate, or a comic with panels and speech bubbles. Art styles and book formats come from presets that ship with the app, and adding a new one should be easy.

The author is rebuilding from scratch. All earlier code was removed on purpose. The first version should work end to end. It will be extended and polished afterwards, so it needs a clean foundation that is easy to extend rather than every feature at once.

## Goals

- **Settings shared by every book.** Text AI and image AI providers, models, API keys, and defaults for new books, such as how many image versions to generate.
- **A library of books** with cover thumbnails, progress, and actions to create a book or reopen one.
- **A workspace for each book** that covers the whole process:
  - characters
  - story, written with LLM help
  - page count and distribution of the story onto pages or panels, with LLM help
  - several image versions per illustration, with explicit selection
  - layout preview and editing
  - export
- **Going back is a first-class feature.** Every step stays editable at any time. When an earlier change affects later work, the app marks the affected items instead of deleting them. Old story drafts and image versions stay available.
- **Format and style presets.** Picture book and comic formats, plus several art styles. Users add their own by duplicating and editing a preset in the app, or by dropping a preset file into the presets folder.
- **Character consistency** is the top quality priority for images. Every illustration of a character is generated from that character's approved reference images.
- **Two interchangeable image providers,** local GPU and OpenAI, chosen in Settings and overridable per book. Text providers are chosen independently of the image provider.

## Non-goals for the first version

- Hosted or multi-user use, accounts, cloud sync.
- Free-form desktop publishing. The layout editor is constrained to templates, crops, text, and bubble positions.
- Press certification (PDF/X, CMYK), wraparound covers with a spine.
- Training character LoRAs or automatic identity scoring.
- Installers for Windows or macOS. Linux is the verified target, and the code stays portable.
- Migrating books made by the old application.

## Anti-goals (failure even if it technically works)

- Selecting a character's look that later illustrations don't actually use.
- Losing work when going back: overwriting a chosen image, deleting old versions, or discarding a manually edited story.
- Silently dropping a character reference, silently falling back from local to paid generation, or silently clipping text.
- Sending paid requests the author didn't start, or making more requests than the per-run limit.
- An app that only works for the developer: it must not require editing files, reading logs, or using a terminal after installation.

## Approaches considered

| Approach | Trade-offs | Decision |
| --- | --- | --- |
| A. Python + Qt Quick (PySide6/QML) | One language and a native app. Polishing galleries in QML is slow, and the page preview must rasterize PDFs because QML cannot show the book's HTML. | Not chosen |
| B. Python backend + web UI in a native desktop window | The best tooling for a polished interface. The book is already HTML/CSS for the PDF, so the layout editor shows the real pages with drag handles, and the preview matches the export. Costs a second language (TypeScript) and a frontend build step. | **Chosen by the author** |
| C. Qt Widgets | The fastest route to forms, but galleries, comparisons, and the layout editor would feel dated. | Rejected |

For local images, the builder recommended moving from SDXL with a face adapter to a modern multi-reference image-editing model. See Image providers. Choosing an engine requires a test on the author's GPU first.

## The author's experience

### Library

The app opens to the library: a grid of book cards and a **New book** card. Each book card shows:

- the cover (the chosen cover image, or a placeholder)
- the title
- the format
- the page count
- a progress line, such as "Illustrations 7/12 chosen" or "Ready to export"

Clicking a card opens the book at its next unfinished step. Books live in folders, so the library also offers **Open folder…** and **Locate…** for a book that was moved. Removing a book from the library does not delete its folder, unless the author explicitly chooses to delete it after a confirmation.

### Settings (global)

Settings are grouped into sections:

- **Text AI:** provider (Anthropic, OpenAI, Codex CLI, Ollama), model, and a **Test connection** button.
- **Image AI:**
  - provider (local or OpenAI)
  - model, quality, and local engine preset
  - versions per illustration (default 3)
  - versions per character design (default 3)
  - request limit per run (default 100)
  - **Test connection** or a local readiness check
- **API keys:** masked inputs stored in the OS keyring. If no keyring is available, a session-only key is offered. An environment variable takes precedence and is labeled as such. Keys never appear in book files, exports, logs, or process arguments.
- **Defaults for new books:** format, style, language, audience, page count, and typography.
- **Storage:** where new books are created (default `~/Documents/BookCreator`), the model cache location, and clearing the cache. Clearing the cache never touches book data.
- **Presets:** a list of style and format presets with **Duplicate**, **Edit**, **Delete** (user presets only), and **Open presets folder**.

Changing a global setting never changes an existing book. Each book copies what it uses when it is created, and the book's own settings page can change those copies.

### New book

A single form with:

- title, audience (free description plus an age range when it is for children), and language
- a **format** picker with a thumbnail of each format preset
- an **art style** picker with a sample image of each style preset
- page count

The author can change any of these later.

### Book workspace

A sidebar lists the steps with a status icon for each. Done, needs attention, and not started are distinguishable, and stale items show a count. Every step can be opened at any time; there is no locked wizard. A short next-step hint guides first-time use. An activity panel at the bottom shows running and queued jobs, progress, errors, and Pause and Cancel buttons.

1. **Book settings.** Format, style, page count, language, audience, typography, and per-book provider overrides.
2. **Characters.** A card per character. Each card holds:
   - name, role, and appearance description
   - personality
   - named outfits with a default outfit
   - optional photos
   - kind (human, animal, or other)

   **Generate designs** makes N candidates. The author picks one as the canonical look, and the app generates reference views from it: face close-up, full body showing the outfit, and three-quarter view. The author picks or regenerates each view, then **approves** the reference set. Characters can be exported and imported as packages for use in other books.
3. **Story.** The author edits the premise, tone, themes, must-include items, and things to avoid.
   - **Generate outline** proposes a title suggestion and ordered story beats.
   - **Write story** produces narration and dialogue per beat.
   - Everything is editable inline.
   - **Regenerate** creates a new draft and keeps the old one; a draft history allows restoring any previous draft.
   - The LLM may suggest that a new recurring character is needed. It never invents one silently; the author adds it in Characters.
4. **Pages.** The author sets the page count and clicks **Plan pages**. The LLM distributes beats onto pages (picture book) or pages and panels (comic) using the format's templates, and writes an English scene description for every illustration. The author can then:
   - reorder pages or panels with validation
   - change a page's template
   - split or merge pages
   - edit the scene description, the characters present, and their outfits
5. **Illustrations.** A grid of every illustration, with the cover first, showing status and the chosen version.
   - **Generate pilot** makes versions for three representative illustrations first: a close view, an action scene, and a shared scene. The author checks that the characters look right before spending on the whole book.
   - **Generate all** fills in the rest. It is enabled once the author marks the pilot as OK; the author can skip the pilot after a confirmation.
   - Opening an illustration shows its versions side by side with zoom. The author clicks one to choose it (with undo), clicks **Generate more** for more versions, or edits the scene description and regenerates.
   - A **continuity view** shows all chosen images together.
   - Before a batch starts, the app shows the number of requests and, for OpenAI, that they are paid.
6. **Layout.** The real rendered pages, with:
   - page/spread navigation
   - a template switch
   - text editing
   - image crop and focal point
   - for comics, drag handles for speech bubble bodies and tails

   Text that does not fit is flagged. Edits support undo and redo.
7. **Export.** A checklist of missing, stale, or unchosen images and text overflow; each item links to the place to fix it. The author exports a PDF (print, with bleed) and optionally HTML, then clicks **Open** or **Show in folder**. A clearly labeled draft export is allowed with placeholders.

### Going back and what it affects

Every generated or edited item records the inputs it was made from. When an earlier input changes, the app compares and marks dependants **stale**. Stale items keep their content and stay selectable, but final export requires every item to be fresh, or explicitly accepted by the author with an **Accept as is** action.

| Change | Effect |
| --- | --- |
| Character appearance, outfit text, or photos | The character's references become stale. The author regenerates or re-approves them. Illustrations featuring that character become stale. |
| New approved references | Illustrations featuring that character become stale. |
| Art style | All character references and illustrations become stale (a new style needs new references). |
| Story text (narration or dialogue) | Only layout is affected. Images stay fresh. |
| Scene description, characters present, or outfit in a scene | That illustration becomes stale. |
| Page count, format, or a replan | A new page plan revision. Illustrations whose scene inputs are unchanged keep their versions and choices. |
| Image provider or model | Existing choices stay fresh. New versions use the new provider. Mixing is allowed and visible. |

"Accept as is" exists because a small text edit to a character description should not force the author to regenerate a whole book. The flag is visible in Export and can be cleared by regenerating.

Story drafts and page plans are kept as revisions. Image versions are never deleted automatically. A **Clean up unused images** action in the book's settings removes unchosen versions after a confirmation.

## Presets

Presets are versioned files. Built-in presets ship inside the application. User presets live in the application config folder and appear in the same pickers.

- **Style preset:**
  - id, name, and description
  - a positive look description for image prompts
  - things to avoid
  - a palette
  - a sample image
  - optional per-provider tuning, such as a local engine LoRA and its weight, or extra OpenAI prompt text
- **Format preset:**
  - id, name, and kind (`picture_book` or `comic`)
  - page sizes offered (for example 21 cm square, A5, A4), with bleed and safe margins
  - the page templates allowed
  - typography defaults (font family, sizes, minimum size)
  - for comics: panels per page, gutters, reading direction, and lettering mode
  - front matter options: cover, title page, dedication, end page, back cover

Page templates are code plus CSS, because they define geometry. Format presets choose which templates to use and set their parameters. A new template is a developer change; a new format or style is not.

First built-in styles, named by their look rather than by studio:

- hand-painted anime film
- soft watercolor
- classic storybook (gouache)
- clean ink comic
- flat modern vector

First built-in formats:

- square picture book (21 cm)
- A4 picture book
- A4 comic

When a book uses a preset, it stores a snapshot of it. Editing or deleting the preset later never changes that book. The book's settings show "based on preset X" and offer **Update from preset**.

## Architecture

```text
┌───────────── desktop window (pywebview) ──────────────┐
│  Web UI: Svelte + TypeScript, built to static files   │
└──────────────┬────────────────────────────────────────┘
               │ HTTP + WebSocket on 127.0.0.1, per-launch token
┌──────────────┴────────────────────────────────────────┐
│ Python backend (FastAPI)                              │
│  api/      HTTP routes, WebSocket events              │
│  core/     models, project store, revisions, staleness│
│  story/    outline, script, page planning (LLM)       │
│  images/   provider interface, prompts, references    │
│  render/   templates, HTML/CSS, WeasyPrint PDF, checks│
│  jobs/     queue, job records, worker supervision     │
│  presets/  built-in + user styles and formats         │
│  settings/ preferences, library index, keyring        │
└──────────────┬────────────────────────────────────────┘
               │ JSON lines over pipes
┌──────────────┴──────────┐
│ GPU worker subprocess   │  loads the local image model once per batch
└─────────────────────────┘
```

- **Startup.** One launcher (the `bookcreator` command and a Linux `.desktop` entry) starts the backend on a random local port with a random token, then opens a pywebview window pointing at it. Closing the window shuts the backend down. If jobs are running, the app first asks whether to finish the current item or cancel, and makes clear that generation does not continue after exit.
- **Local server security.** Bind to 127.0.0.1 only. Every request requires the per-launch token. Reject unexpected `Host` and `Origin` headers, so other web pages and processes on the machine cannot drive the API.
- **Core is UI-independent.** All rules live in Python services: validation, staleness, prompt assembly, and selection. The web UI only calls the API and displays results. A small headless API is enough for tests; there is no CLI workflow.
- **Jobs.**
  - **One generation queue per open book.** Remote requests (OpenAI, LLMs) run in the backend with conservative concurrency (OpenAI images: 2 in parallel).
  - **Local GPU work** runs in a separate worker subprocess. It loads the model once per batch and can be told to release GPU memory when idle. Workers receive immutable request snapshots and write only to a staging folder; the backend validates the staged result and commits it.
  - **Progress, results, and errors** are pushed to the UI over WebSocket. Progress is honest: completed/total and the current item. No invented percentages or time estimates.
  - **Pause** stops after the current request. **Cancel** stops pending work.
  - **Job records survive restarts.** On reopening, the app reconciles staged results and shows interrupted work with **Resume**. A request whose outcome is unknown, such as a timeout after submission, is marked for review and never automatically resubmitted.
- **One writer per book.** The backend holds a lock file per open book. A second app instance opens the book read-only. If `book.yaml` is changed on disk by something else, the app reloads instead of overwriting it.
- **Autosave.** Forms save valid edits after a short pause, and the UI shows saved or unsaved state. Invalid values stay in the form with an error beside the field and are not saved.

## Data and storage

Each book is a self-contained folder that can be moved:

```text
book.yaml                       settings, characters, story inputs, style/format snapshots
characters/<id>/designs/<candidate>.png + .json
characters/<id>/references/<revision>/{canonical,face,body,three_quarter}.png
characters/<id>/photos/...      copied in when added
story/<revision>.json           outline + script (beats, narration, dialogue)
plan/<revision>.json            pages, panels, templates, illustrations, bubbles, crops
images/<illustration-id>/<candidate>.png + .json
state.json                      current revisions, selections, approvals, accepted-stale flags
jobs/<run-id>.jsonl             job records and events
exports/<timestamp>/book.pdf, book.html
```

- **IDs.** Stable, safe identifiers, never display names, are used in references and file names.
- **Files.** All file writes are atomic. Candidates are immutable once complete, and their metadata records:
  - the exact prompt
  - the reference hashes
  - the provider, model, and settings
  - the seed when supported
  - dimensions, usage, and request ID
- **Selections.** A selection is a pointer in `state.json`, never a copy or rename.
- **Fingerprints.** A canonical hash of only the inputs that affect a result. Staleness is fingerprint inequality.
  - An illustration's fingerprint includes its scene description, characters and outfits, each character's approved reference hashes, the style snapshot's image fields, the aspect ratio, and the prompt template version. It does not include narration.
  - Provider and model are recorded but excluded, as the staleness table says.
- **Imported files.** Photos and imported characters are copied into the book. Paths inside the book are relative, and any path that escapes the book folder is rejected.
- **Application data** lives in the OS config folder (`~/.config/bookcreator`): preferences, the library index, and user presets. Downloaded models live in the cache folder.

## Story and page planning

- **Text providers** sit behind one interface (`complete(system, prompt) -> text`): Anthropic and OpenAI APIs, the Codex CLI, and Ollama. Provider and model are configurable.
- **Outline.** The LLM returns a structured outline: a suggested title, ordered beats, and continuity notes. Characters may only be referenced by declared IDs.
- **Script.** Per beat: narration and dialogue (speaker ID plus text) in the book's language, plus a visual action, location, time of day, and outfits. The visual fields are in English for the image models.
- **Page plan.**
  - The LLM maps beats onto exactly the configured number of content pages using the format's allowed templates.
  - Picture books: one illustration per page, or one per two-page spread (which consumes two pages).
  - Comics: 1–4 panels per page, and one beat may span several panels.
  - The cover, title page, dedication, and back cover are added by the app and are not counted as content pages.
- **Validation and retries.** Every LLM result is parsed as JSON and validated: known characters and outfits, page and panel counts, every beat covered in order, speakers exist, and text roughly fits its template. If validation fails, the app retries with the error message (up to 3 attempts), then shows a clear error. A failed generation never replaces the current draft.
- **Cover.** Page planning also writes the cover illustration's scene description, which the author can edit.
- **Approval.** Approval is a lightweight checkpoint, not a lock.
  - The author approves the story, which enables page planning, and approves the page plan, which enables illustration generation.
  - Editing after approval creates a new working revision. Generating images from unapproved changes asks once ("Approve these changes and generate?").
  - Approval is never required to look at or edit anything.

## Characters and images

### Identity flow

1. **Design.** Text-only generation from the description, plus optional photos used as references. Photos are sent to OpenAI only if the author enables "use photos with OpenAI" on that character.
2. **References.** The author picks the canonical design. The face, body, and three-quarter views are generated with the canonical image as their only reference; views never chain from other views.
3. **Approval.** The approved reference set gets a revision ID.
4. **Scenes.** Every scene request includes, for each character present: its ID, the fixed description, the outfit text, and the approved references, each labeled by character and purpose. If a provider cannot take all the references a scene needs, the app rejects the request before sending it; it never silently drops a character.

References improve consistency but don't guarantee it. Human review of the pilot illustrations is the quality gate.

### Provider interface

- **`ImageRequest`:** operation (design, reference view, scene, cover), prompt, things to avoid, labeled references, target size or aspect ratio, seed, and provider options.
- **`ImageResult`:** image bytes, dimensions, effective settings, provider and model, usage, and request ID.
- **Capabilities** declare the maximum number of references, supported character kinds, sizes, and seed support. Requests are validated before a batch starts.
- **Errors.** Authentication and validation errors stop the batch. Rate limits and connection failures use bounded retries. Ambiguous timeouts are marked "unknown outcome".
- **Request limit.** A run is one batch the author starts, for example "Generate all". The per-run limit is enforced before every request, including retries and the same batch after a resume.

### OpenAI provider

- **Endpoints.** The Images API is called directly over HTTP: generations for text-only requests, and edits with multiple input images for reference-based requests. One image per request.
- **Model.** Configurable, defaulting to the current GPT Image model. Account access and quality are verified with **Test connection** and the pilot.
- **Parameters.** Only parameters supported by the selected model are sent.

### Local provider

The first planned task is a **local engine test on the author's GPU** (RTX 4060 Laptop, 8 GB):

1. Try a multi-reference image-editing model, from the FLUX.2 / Klein family or a quantized equivalent, through diffusers.
2. Generate the same two-character cast across three scenes.
3. Record whether it fits in memory (with CPU offload as needed), the time per 1024 px image, and the results.
4. The author judges consistency.

If it passes, it becomes the default local engine. If not, the local provider uses SDXL with IP-Adapter face conditioning from approved face references, with its limits declared in its capabilities: up to 3 human characters per scene, and no animal identity. Both engines sit behind the same provider interface as presets, so the other can be added later.

Local dependencies (Torch, diffusers) are optional and loaded lazily. The app starts and works in OpenAI mode without them or without a GPU. Settings shows local readiness (dependencies, GPU, model files) and model download progress. The app never falls back from local to OpenAI automatically.

## Rendering and layout

- **Shared HTML/CSS.** Pages are generated as HTML/CSS from the page plan and the format snapshot. WeasyPrint makes the PDF. The UI preview uses the same HTML (same fonts and CSS) inside the app, and final checks run on the WeasyPrint layout.
- **Text stays out of the artwork.** Prompts ask for no lettering, and all text is typeset.
- **Picture-book templates:** image above text, image beside text, full-page image with a caption in a safe area, and a two-page spread. Also a cover with the title over the art, a title page, an optional dedication, an optional end page, and an optional back cover.
- **Comic templates:** 1, 2, 3, and 4 panels with gutters and reading order, and optional caption boxes. Speech bubbles are vector shapes (SVG) with a speaker, text, and a tail target. Their positions are stored in normalized panel coordinates and edited by dragging in the Layout step. Initial positions use conservative defaults (top area, alternating sides); no face detection.
- **Images.** Each image has a crop: a focal point and zoom. Defaults keep the center, and the author adjusts them.
- **Text fitting.** Text may shrink down to the format's minimum font size. Below that, the page is flagged with a text-overflow issue; text is never hidden.
- **Print geometry.** The PDF has trim size plus bleed, and safe margins are respected. The export check reports each image's source resolution and effective DPI at print size, as a warning only. Upscaling is not pretended to add detail.
- **Fonts.** Bundled open fonts with full Latin Extended coverage, such as Polish diacritics. Text is escaped, never injected as HTML.

## Visual design of the app

- **Look.** Calm, modern, and image-first, with a light theme (dark optional later), generous thumbnails, and clear selected/stale/missing badges. It should feel like a creative tool, not a settings dialog.
- **Window.** The minimum window is 1280×800. Panels collapse on smaller widths.
- **Accessibility.** Keyboard navigation and visible focus throughout.
- **Feedback.** Errors appear next to the thing they concern, in plain language, with the fix.

## Testing and acceptance

- **Default tests** use fake text and image providers and a mocked OpenAI transport. They make no paid requests and no GPU calls.
- **Backend tests** cover:
  - models and validation
  - the store (atomic writes, lock, revisions, selections)
  - staleness rules from the table above
  - story and page planning with scripted LLM replies (including malformed JSON)
  - provider request construction
  - job queue behavior (pause, cancel, resume, unknown outcomes, request limit)
  - rendering (page counts, dimensions, Unicode, spreads, comic order, overflow, bubbles, DPI warnings)
  - API security (token, Origin, Host)
- **Frontend tests** cover component and flow behavior with a mocked API. One end-to-end test drives the real backend with fake providers through a full picture book and a full comic.
- **Opt-in integration runs** cover a real OpenAI request and the local GPU engine.
- **Acceptance** means the author makes one picture book and one comic with two recurring characters, entirely in the app. That includes going back to change a character and a scene, choosing versions, and exporting. The author then inspects the PDFs and judges character consistency.

## Delivery stages

Each stage ends with something the author can run.

1. **Local engine test** (throwaway script plus a written result) and the project skeleton: backend, web UI build, desktop window, a token-protected API, Settings with keyring, the library, and creating and reopening a book.
2. **Characters:** providers (OpenAI and local), designs, references, approval, and the job queue with progress.
3. **Story and pages:** LLM outline, script, page planning, editing, revisions, and approvals.
4. **Illustrations:** pilot and full batches, version comparison, selection with undo, staleness, and going back.
5. **Picture-book rendering:** layout preview, text and crop editing, export checks, and PDF/HTML export.
6. **Comics:** panel templates, speech bubbles with dragging, and a comic export.
7. **Presets and polish:** the preset editor, character packages, the desktop entry, README, and the acceptance run.

## Decisions left to the builder

- Exact module boundaries, UI component structure, and visual details within the look described above.
- The frontend library (Svelte proposed) and its test tools, the HTTP framework (FastAPI proposed), and the WebSocket message format.
- Retry intervals, concurrency, preset file format (YAML proposed), and prompt wording.
- Which bundled fonts, and the exact template geometry.
- How the built web UI is packaged with the Python app, and the pywebview backend on Linux (GTK WebKit or Qt). Document any system packages it needs in the README.
- The default text provider for new installs. The proposal is the first provider that has a working credential, in the order Anthropic, OpenAI, Codex CLI, Ollama.
- Which local engine and which quantization, decided by the stage-1 test and the author's judgment.
