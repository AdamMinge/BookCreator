# GUI: dropdowns, layout and activity — design

Date: 2026-12-07. Approved by the author ("continue") after the proposal in the conversation.

## Why

The author reported four problems in the desktop app (pywebview + Qt WebEngine on GNOME Wayland,
a 4096×2304 screen):

1. Dropdown lists (for example "Text provider") show tiny items and look bad.
2. The Language dropdown closes the moment the mouse button is released; the author has to hold
   the button down to choose.
3. The layout does not react to the window size.
4. Started, finished and cancelled work is reported poorly; the author wants a list in its own
   widget that can be hidden, is easy to read, and lets them look into the details.

## Root causes (found before designing)

- 1 and 2: every dropdown is a native `<select>`. Qt WebEngine draws a native select's list as a
  separate popup window. On Wayland that popup is drawn without the screen's scale (tiny items)
  and closes on mouse release (Red Hat bug 2483236, QTBUG-128651, KDE bug 465819,
  QTBUG-113574). The long Language list opens under the pointer, so the release lands on it.
- 3: book steps are capped at `--page-narrow` (56rem) and pinned to the left of the main area; at
  2048 px about 40% of the window is empty. Settings is centred instead (inconsistent).
  `MIN_WINDOW_SIZE = (1280, 800)` in `app.py` keeps the window above the compact breakpoints that
  already exist (1100 px, 880 px), so they never show in the app.
- 4: the bottom activity bar shows one line and an expandable list without times, durations,
  history filters or per-item detail, although the run log (`jobs/<run_id>.jsonl`) records
  every request, item outcome and run state.

## Approaches considered

- Dropdowns: (a) an in-page dropdown component drawn by the page itself — no popup window, so it
  behaves the same on Wayland, X11 and in tests, and its look is ours; (b) force XWayland with
  `QT_QPA_PLATFORM=xcb` — likely blurry at this scale, and does not fix the look. **(a) chosen.**
- Activity: (a) a side panel that can be hidden, with filters, a run list and a run details view;
  (b) a larger bottom drawer; (c) a separate "Activity" page. **(a) chosen**: it stays beside the
  work, so the author sees pictures land while watching the run.

## Design

### Dropdowns
- One component, `web/src/components/Select.svelte`, replaces every `<select>` in the app.
  It follows the WAI-ARIA "select-only combobox" pattern: a button with `role="combobox"`,
  `aria-expanded`, `aria-controls`, `aria-activedescendant`; a `role="listbox"` of
  `role="option"` items with `aria-selected`.
- The list is drawn in the page (absolutely positioned, flips above when there is no room
  below, scrolls when long, max height about 20rem). Items are at least 2.25rem tall.
- Mouse: click opens; click on an item chooses and closes; click outside closes. Opening never
  chooses on the same press (no "release selects").
- Keyboard: Enter/Space/Alt+Down open; Up/Down/Home/End move; Enter chooses; Esc closes without
  change; Tab chooses nothing and closes; typing letters jumps to the first match.
- Optional search (`searchable`): a text box at the top of the list filters items by name; used
  by the Language list. "No match" is shown when nothing matches.
- Props mirror what callers use today: `id`, `value` (bindable), `options: {value, label,
  disabled?}[]` (or groups if a caller uses `<optgroup>`), `invalid`, `describedby`,
  `onchange`, `disabled`, and an accessible name from an external `<label for=id>`
  (the component's button carries the id).
- Theme tokens only (`--input-border` for the border, focus ring as elsewhere).

### Layout
- The book view's main area centres its content. Steps that are mostly forms keep a readable
  cap (`--page-narrow`); steps that are grids (Characters, Places & things, Illustrations,
  Library) use `--page-wide`, raised to about 110rem, and fill the width below it.
- The step footer and the activity bar line up with the content column.
- `MIN_WINDOW_SIZE` drops to `(960, 640)` so the compact layouts can appear.
- Checked by screenshots at 960, 1280, 2048 and 2560 px wide.

### Activity panel
- A side panel on the right of the book view, opened from a header button "Activity" (with a
  count of live runs and runs needing attention) or from the bottom bar. Hidden by default; its
  open/closed state is remembered (localStorage).
- Filters: Running (n) · Needs you (n) · Finished · All. "Needs you" = failed runs and runs with
  items of unknown outcome.
- Each run row: state icon and word, label, start time, duration (live while running), a
  progress bar with "N of M", and its actions (Pause/Resume, Cancel, Try again). A row opens the
  run's details.
- Details view: start time, requests used of the limit; a timeline of run events with times
  (started, paused, resumed, cancelled, finished, failed with its error); the items with their
  outcome (made, failed with reason, unknown, waiting, cancelled) and, for a picture item, an
  "Open" link to that picture (illustration, character or place look).
- The bottom bar stays a one-line summary. When a run ends it briefly says so ("Pictures: pages
  1–12 finished", "… cancelled", "… failed") — an `aria-live` polite notice.
- Backend: every new log event gets an `"at"` ISO timestamp (old logs without it still load and
  show no time). A new route `GET /books/{id}/jobs/{run_id}` returns the run with its timeline and
  items (label, state, error, target to open). The list route gains `created_at` and `ended_at`.
- Pause/resume of the queue are recorded as run events so they appear in the timeline.

## Non-goals
- No change to how runs work, are paid or limited.
- No app-wide (cross-book) activity list; the panel is per book, as the queue is.
- No restyling beyond these three areas.

## Constraints
- API keys never in files, logs or args; tests use fake providers only.
- Fingerprint pins (`tests/test_fingerprint_pins.py`) unchanged; `PROMPT_VERSION` unchanged.
- WCAG: text ≥ 4.5:1, control borders ≥ 3:1, focus visible, every control labelled.
- Existing e2e tests keep passing (their dropdown steps move to the new component's helper).
