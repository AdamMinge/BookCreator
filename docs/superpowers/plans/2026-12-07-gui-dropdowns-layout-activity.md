# GUI: dropdowns, layout and activity — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix the broken dropdowns on Wayland, make the layout follow the window size, and replace the activity bar's list with a side panel that shows runs, their history and details.

**Architecture:** One in-page `Select.svelte` (ARIA select-only combobox) replaces every native `<select>`. Layout widths move to the book shell plus two width tokens, and the window's minimum size drops. The run log gains timestamps and a details route; a new `ActivityDrawer.svelte` shows filters, runs and a details view, while the bottom bar stays a one-line summary.

**Tech Stack:** Python 3.12, FastAPI, Pydantic 2; Svelte 5 + TS, Vitest, Playwright; pywebview (Qt).

**Spec:** docs/superpowers/specs/2026-12-07-gui-dropdowns-layout-activity-design.md

## Global Constraints

- API keys never in files, logs or command arguments. Tests use the fake providers only.
- `tests/test_fingerprint_pins.py` is unchanged; `PROMPT_VERSION` is not bumped.
- WCAG: text ≥ 4.5:1; control borders ≥ 3:1 (`--input-border`); focus visible; every control has an accessible name.
- Commit with explicit paths, never `git add -A`. End each message with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never push.
- Full check before each task's last commit: `uv run pytest -q && npm --prefix web test && npm --prefix web run check && npm --prefix web run build && npx --prefix web playwright test`.
- Screenshots go to `/tmp/claude-1000/s/169074202270/scratchpad/gui-<task>/`, and the implementer looks at each one.

## Review Focus

1. A dropdown inside a scrolling card or near the bottom of the window: the list must stay fully visible, flipping above or scrolling, and never be clipped by `overflow: hidden` parents.
2. A dropdown in the ReviewDrawer or another dialog: Esc closes the list only, not the dialog, and the focus trap still works.
3. A dropdown whose value is not among its options (an older book's language code): it shows the value as "(other)" and keeps it, as `LanguageSelect` does today.
4. Run logs written before this change (no `"at"` keys) must still load: the details view shows no times and does not fail.
5. A run that ends while the details view is open updates in place: state, end time and items. A run deleted on disk returns 404 with a plain message.

---

### Task 1: In-page dropdown component, replacing every native select

**Files:**
- Create: `web/src/components/Select.svelte`, `web/src/components/Select.test.ts`
- Modify: every `.svelte` file with a `<select>` (25 uses: PlaceCard, CharacterCard, PageList, IllustrationDetail, TextEditor, LanguageSelect, PresetEditor, Settings, BookSettings, Story, Layout); their tests that drive selects (NewBook, Settings, Pages, BookSettings, PresetEditor, Illustrations, Layout `.test.ts`); `web/e2e/helpers.ts` (and any e2e `selectOption`).
- Create: `web/src/lib/testing/select.ts`, a vitest helper `choose(container, labelText, optionLabel)`, and an e2e helper `chooseOption(page, label, option)` in `helpers.ts`.

**Interfaces:**
- Produces: `Select.svelte` props `{ id: string; value: string (bindable); options: SelectOption[]; groups?: {label: string; options: SelectOption[]}[]; invalid?: boolean; describedby?: string; disabled?: boolean; searchable?: boolean; placeholder?: string; onchange?: (value: string) => void }` with `type SelectOption = { value: string; label: string; disabled?: boolean }` exported from `web/src/lib/types.ts`. The trigger is a `<button id={id} role="combobox">`, so an external `<label for={id}>` names it.

- [ ] **Step 1: Write the failing tests** in `Select.test.ts`:
  - `opens on click and stays open after the mouse button is released`: a `pointerdown`, `pointerup` and `click` on the trigger leave the listbox open with `aria-expanded="true"`.
  - `chooses an option on click, closes, and calls onchange once`.
  - `keyboard: ArrowDown opens, ArrowDown and Enter choose, Escape closes without change and does not bubble`: check that `keydown` Escape does not reach a parent listener.
  - `typing a letter jumps to the first matching option`.
  - `searchable filters by name and shows No match`.
  - `click outside closes without change`.
  - `keeps an unlisted value as "<value> (other)"` (through LanguageSelect).
  - `has role combobox, aria-controls to a listbox, aria-activedescendant on the highlighted option, aria-selected on the chosen one`.
  - `options are at least 2.25rem tall`: read the stylesheet rule, as the existing CSS tests do.
- [ ] **Step 2: Run them and see them fail.** `npm --prefix web test -- Select`
- [ ] **Step 3: Implement `Select.svelte`** as the spec says.
  - Position the list with `position: fixed`, computed from the trigger's `getBoundingClientRect()`, so `overflow` parents cannot clip it.
  - Flip above when the space below is under 12rem.
  - Close on window resize or scroll of an ancestor.
  - Then migrate every `<select>`, keeping each field's id, label, validation and save behaviour.
  - `LanguageSelect` uses `searchable`.
  - Update unit and e2e tests to the new helpers.
- [ ] **Step 4: Run the full check** (Global Constraints). `grep -rn "<select" web/src --include=*.svelte` must find nothing. Take screenshots of: the Settings "Text provider" list open; the Language list open with "pol" typed; a dropdown open inside the ReviewDrawer; a dropdown near the window bottom, flipped above.
- [ ] **Step 5: Commit** `feat(web): an in-page dropdown replaces native selects (Wayland popups closed on release and ignored scaling)`.

### Task 2: The layout follows the window

**Files:**
- Modify: `web/src/styles/theme.css` (`--page-wide: 110rem`); `web/src/routes/Book.svelte` (the main column centres its content, and the step footer and activity bar align with the column); the step routes that set `max-width` (Characters, Places, Illustrations, Library use wide; Story, Pages, Export, BookSettings, NewBook stay narrow and centred); `src/bookcreator/app.py` (`MIN_WINDOW_SIZE = (960, 640)`); `tests/test_app.py` (or the existing app test file) for the new minimum.
- Test: a vitest CSS test that the main column centres (`margin-inline: auto`) and that grid steps use `--page-wide`; a pytest for `MIN_WINDOW_SIZE == (960, 640)`.

- [ ] **Step 1: Write the failing tests** (above).
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.** Use one shared class, for example `.step-column` plus `.step-column.wide`, in `theme.css` or Book's shell, instead of per-step `max-width` copies. Remove the duplicated rules from the steps.
- [ ] **Step 4: Run the full check.** Take screenshots of Story, Illustrations (with several pictures), Places & things, Library and Settings at 960×640, 1280×800, 2048×1152 and 2560×1440. Look at each one: nothing is clipped or overlaps, text columns stay readable, grids fill the width, the footer and the bar line up.
- [ ] **Step 5: Commit** `feat(web): the layout follows the window size; the window can be smaller`.

### Task 3: Activity side panel with run history and details

**Files:**
- Modify (backend): `src/bookcreator/jobs/records.py` and `jobs/queue.py` (every new event carries `"at"`; queue pause and resume are recorded as run events `{"event":"run","state":"paused"|"resumed"}`, or as a new `"control"` event, whichever replays cleanly); `src/bookcreator/api/routes/jobs.py` (`GET /books/{id}/jobs/{run_id}`; the list adds `created_at` and `ended_at`).
- Create (web): `web/src/components/ActivityDrawer.svelte` and `.test.ts`; `web/src/lib/activity.ts` (filters, duration formatting, item-to-link mapping).
- Modify (web): `ActivityPanel.svelte` (one-line bar plus the end-of-run notice, and "Show activity" opens the drawer), `Book.svelte` (a header button "Activity" with a count, and the drawer beside main), `lib/types.ts`, `lib/api.ts`.
- Test: `tests/test_jobs_api.py` (or the existing jobs test file), and a new e2e in `web/e2e/activity.spec.ts`.

**Interfaces:**
- Produces `GET /api/books/{id}/jobs/{run_id}`, which returns `{run: JobRun & {created_at: string, ended_at: string|null}, timeline: {at: string|null, kind: 'started'|'paused'|'resumed'|'cancelled'|'finished'|'failed'|'unknown', text: string}[], items: {index: number, label: string, state: ItemState, error: string|null, open: {step: 'illustrations'|'characters'|'places', id: string}|null}[]}`. An unknown run gives 404 `not_found`.

- [ ] **Step 1: Write the failing tests.**
  - Backend:
    - `events carry at`;
    - `an old log without at still loads and its timeline has at null`;
    - `pause and resume appear in the timeline`;
    - `details lists items with label, state, error and an open target for a picture item`;
    - `unknown run 404`;
    - `list includes created_at and ended_at`.
  - Vitest:
    - `drawer is hidden by default and remembers open state`;
    - `filters Running, Needs you, Finished, All with counts`;
    - `a row shows start time, duration and progress`;
    - `opening a row shows its timeline and items`;
    - `an item's Open goes to the picture`;
    - `a run ending shows a polite notice in the bar`;
    - `details update in place when the run ends`;
    - `Esc closes the details, then the drawer`;
    - `focus moves into the drawer on open and back on close`.
  - e2e `activity.spec.ts`, with fake providers:
    1. Start a picture batch.
    2. Open Activity; it shows Running.
    3. Pause, then Resume; the details timeline shows both.
    4. Cancel; the run moves to Finished as Cancelled, and the bar showed the notice.
    5. Open an item and land on its picture.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.** The drawer is a `complementary` region beside `main`, not a modal; it does not trap focus. It is about 26rem wide, and full-width over the content below 1100 px. It reuses `createViewSync` for loads and the existing job polling (`watchJobs`) for freshness. Labels come from the run's item snapshots (for example "Page 3, version 2"). The copy is plain, as in the sketch in the spec.
- [ ] **Step 4: Run the full check.** Take screenshots of: the drawer closed with the bar; the drawer open on Running; the details of a cancelled run; a failed run under "Needs you"; the drawer at 960 px.
- [ ] **Step 5: Commit** `feat: activity panel with run history, timeline and details`.

---

## Final: whole-branch review and evidence

- [ ] Run one fresh whole-branch review (most capable model) of this plan's range, with this plan and the spec. Fix Critical and Important findings test-first.
- [ ] Run the full verification. All of it must pass; report the counts.
- [ ] Run `superpowers:finishing-a-development-branch`. Do not merge or push without the author's instruction.
