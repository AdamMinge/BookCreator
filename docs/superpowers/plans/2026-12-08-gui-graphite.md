# GUI restyle ("Graphite") Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give BookCreator's web UI FlowForge's Graphite look (tokens, themes, icons, sidebar shell) with no behaviour change.

**Architecture:** Port FlowForge's `tokens.css`/`app.css`, theme store and menu, and icon set; rename BookCreator's
CSS variables to FlowForge's names with a scripted rewrite; replace the top bar with an app sidebar that also hosts
the open book's step list (published by `Book.svelte` through a store); polish the screens that carry the look.

**Tech Stack:** Svelte 5, Vite, plain CSS custom properties, vitest + Testing Library, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-08-gui-graphite-design.md`

## Global Constraints

- No new dependencies, no network resources (fonts, CDNs).
- Components use tokens only: no raw hex or `rgb()` colours in `.svelte` files (picture content excepted).
- Every text pair ≥ 4.5:1 and control borders ≥ 3:1, in both the dark and the light theme.
- Theme key `bookcreator.theme`, values `auto | light | dark`, default `dark`. Sidebar key `bookcreator.sidebar`.
- Behaviour, routes, API calls and accessible names stay the same; `nav "Main"` and `nav "Book steps"` keep their names.
- `cd web && npm test`, `npm run check` and `npm run build` pass after every task.

## Review Focus

- Light theme chosen while the system is dark (and Auto following the system): every screen readable — covered by
  the contrast test over both theme blocks and by the auto-light block equality test (Task 1).
- A stored theme applied before mount, so a light choice does not flash dark — `main.ts` test of `applyTheme` (Task 2).
- Status fills that carried white text (save dot, step ticks, chosen candidate) still readable in dark — Task 3
  removes solid status fills; a test greps that no `background: var(--tone-*-fg)` remains.
- A narrow window with the Activity drawer open: the step list (now in the app sidebar) is not made inert, the
  drawer covers only the book column — Task 4 updates the Book test.
- Leaving a book (back to Library) clears the steps from the sidebar — Task 4 `bookNav` test.

---

### Task 1: Graphite tokens and base styles

**Files:**
- Create: `web/src/styles/tokens.css`, `web/src/styles/app.css`
- Delete: `web/src/styles/theme.css`
- Modify: `web/src/main.ts` (import `./styles/app.css`)
- Test: `web/src/styles/contrast.test.ts` (rewrite: FlowForge's parser over both themes), `web/src/styles/layout.test.ts` (read `app.css`/`tokens.css`)

**Interfaces:**
- Produces: FlowForge token names (`--bg --sidebar-bg --header-bg --surface --surface-2 --surface-3 --surface-raised
  --surface-inset --hover-bg --selected-bg --selected-border --border --border-strong --input-border --input-bg
  --disabled-bg --backdrop --text --text-muted --accent --accent-gradient --accent-btn --accent-btn-hover --on-accent
  --accent-soft --accent-border --accent-ring --tone-{attention,running,waiting,paused,done,bad}-{fg,bg,border}
  --scrollbar-thumb(-hover) --shadow-1 --shadow-2 --inset-hi --glow --btn-glow(-hover)`) plus
  `--test-fg --test-bg --test-border --cover-gradient --canvas --page-shadow`; shared `--space-1..8`, `--radius-s/m/l/pill`,
  `--font-ui --font-mono --text-xs..2xl --ease --dur-fast --dur --dur-pulse --sidebar-w (248px) --rail-w (72px)
  --page-narrow (56rem) --page-wide (110rem)`. Classes: FlowForge's plus `.step-column(.wide)`, `.badge.test/.missing/.stale/.check-passed/.check-failed/.check-unsure`.

- [ ] Step 1: Rewrite `contrast.test.ts` from FlowForge's (pairs: text/text-muted on every surface; each tone fg on its bg and on bg/surface; accent on bg/surface/accent-soft; `--test-fg` on `--test-bg`; on-accent on both stops of `--accent-btn(-hover)`; input-border ≥ 3 on bg/surface; light/dark same token names; auto-light equals light; no raw colours in shared block). Keep `.btn` border = `--border-strong`/`--input-border` checks and the "disabled is not opacity" check against `app.css`. Update `layout.test.ts` to read `app.css` (`.step-column`) and `tokens.css` (page widths, spacing).
- [ ] Step 2: Run `npx vitest run src/styles` — FAIL (files missing).
- [ ] Step 3: Write `tokens.css` and `app.css` (FlowForge's, minus diff/terminal tokens, plus the BookCreator tokens and classes above); delete `theme.css`; import `app.css` in `main.ts`.
- [ ] Step 4: Run `npx vitest run src/styles` — PASS.
- [ ] Step 5: Commit `style(web): Graphite tokens and base styles from FlowForge`. (Components still reference old names until Task 3; do Task 3 before building.)

### Task 2: Theme store, theme menu and icons

**Files:**
- Create: `web/src/lib/theme.ts`, `web/src/lib/theme.test.ts`, `web/src/components/ThemeToggle.svelte`, `web/src/components/icons/Icon.svelte`, `web/src/components/icons/icons.ts`, `web/src/components/icons/Icon.test.ts`
- Modify: `web/src/main.ts`

**Interfaces:**
- Produces: `theme: Writable<ThemeChoice>`, `applyTheme(choice, root?)`, `storedTheme()`, `THEME_KEY = 'bookcreator.theme'`; `<Icon name size? title?>`; `IconName` adds `library palette image users map-pin pen pages layout export activity folder book` to FlowForge's set; `<ThemeToggle compact?>` (compact: icon only, label in `aria-label`).

- [ ] Step 1: Tests — `storedTheme()` returns `'dark'` with nothing stored and for junk; setting `theme` stores the value and sets `document.documentElement.dataset.theme`; `Icon` draws a path for every `ICON_NAMES` entry and is `aria-hidden` without a title; ThemeToggle opens a menu with three `menuitemradio` and choosing Light sets `data-theme="light"`.
- [ ] Step 2: Run — FAIL.
- [ ] Step 3: Port the files from FlowForge (`../FlowForge/web/src/lib/theme.ts`, `components/ThemeToggle.svelte`, `components/icons/*`), add the glyphs, call `applyTheme(get(theme))` in `main.ts` before `mount`.
- [ ] Step 4: Run — PASS. Commit `feat(web): theme choice (auto, light, dark) and icon set`.

### Task 3: Rename tokens in every component and fix status fills

**Files:**
- Create: `scripts/rename_css_tokens.py` (one-off, deleted at the end of the task)
- Modify: every `web/src/**/*.svelte` using an old token; `SaveState.svelte`, `Sidebar.svelte`, `CandidateGrid.svelte`, `Library.svelte`, `ConfirmDialog.svelte`, `ReviewDrawer.svelte`, `QuitNotice.svelte`, `CompareView.svelte`, `TestModeBanner.svelte`, `PagePreview.svelte`
- Test: `web/src/styles/tokens-usage.test.ts`

**Interfaces:**
- Consumes: Task 1 token names; rename map exactly as spec §2.

- [ ] Step 1: Test `tokens-usage.test.ts`: every `var(--name)` in `src/**/*.svelte` is either defined in `tokens.css` or set locally in the same file (`--name:` / `setProperty('--name'`); no `.svelte` file contains `rgb(` or a hex colour in a `<style>` block; no `background: var(--tone-*-fg)` and no `background: var(--accent)` fill with `--on-accent` text.
- [ ] Step 2: Run — FAIL (old names).
- [ ] Step 3: Run the rename script (longest names first, word-boundary on `var(--name)`), then fix fills by hand: SaveState dot uses tone fg as a 8 px dot (fine — no text) — keep dots, the test allows `background: var(--tone-*-fg)` only on elements without text (*mark them with a `/* dot */` comment the test skips*); step ticks become `--tone-done-bg` with `--tone-done-fg` text and a `--tone-done-border` ring; Library "+" uses `--accent-btn` with `--on-accent`; backdrops use `--backdrop`, drawer shadow `--shadow-2`; test banner uses `--test-*`; cover uses `--cover-gradient`.
- [ ] Step 4: Run `npm test`, `npm run check`, `npm run build` — PASS. Delete the script. Commit `style(web): move every component onto the Graphite tokens`.

### Task 4: App sidebar shell with the book's steps

**Files:**
- Create: `web/src/lib/bookNav.ts`, `web/src/lib/bookNav.test.ts`, `web/src/components/AppSidebar.svelte`, `web/src/components/AppSidebar.test.ts`
- Modify: `web/src/App.svelte`, `web/src/routes/Book.svelte`, `web/src/routes/Book.test.ts`, `web/src/components/Sidebar.svelte` (add `compact` prop, Graphite rows)

**Interfaces:**
- Produces: `bookNav: Writable<BookNav | null>` with `type BookNav = { id: string; step: Step; book: BookPayload; stepStatus: StepStatus | null }`; `publishBookNav(value: BookNav): void`, `clearBookNav(id: string): void` (clears only when the store still holds that id). `<AppSidebar />` (no props). `<Sidebar bookId step book stepStatus compact?>`.

- [ ] Step 1: Tests — `clearBookNav('a')` leaves a store holding `'b'` alone; AppSidebar: `nav "Main"` has links Library/Presets/Settings with `aria-current="page"` on the current route (Library also current inside a book); with `bookNav` set it shows the book title and `nav "Book steps"`; the collapse button toggles `aria-label` Expand/Collapse sidebar and stores `bookcreator.sidebar`; a "New book" link to `#/new`. Book.test: the narrow-window test no longer looks for the step list inside Book; it asserts the drawer slot and that Book renders no `.side`.
- [ ] Step 2: Run — FAIL.
- [ ] Step 3: Implement. Book publishes `{id, step: current, book, stepStatus}` in an `$effect` and clears on destroy; removes `.side` and the `--sidebar-w` column; narrow overlay drawer becomes `inset: 0`. App shell: `.shell { display:flex }`, sidebar then a column (test banner, scroll area). Compact = collapsed choice OR `matchMedia('(max-width: 900px)')`.
- [ ] Step 4: Run `npm test`, `npm run check` — PASS. Commit `feat(web): FlowForge-style app sidebar holding the book's steps`.

### Task 5: Screen polish

**Files:**
- Modify: `web/src/routes/Library.svelte`, `web/src/routes/Book.svelte` (header bar), `web/src/components/StepHeader.svelte`, `web/src/routes/Settings.svelte`, `web/src/routes/PresetEditor.svelte`, `web/src/components/ConfirmDialog.svelte`, `web/src/components/ActivityPanel.svelte`, `web/src/components/StepFooter.svelte`, `web/index.html`, `web/public/favicon.svg`

- [ ] Step 1: Library: header with eyebrow "Library", gradient New-book tile with `plus` icon, cards with hover lift (`--shadow-2`), progress as `.badge.done`, Open/Remove with icons. Book header bar: translucent `--header-bg`, blur, hairline. StepHeader: eyebrow line slot. Dialog: `--shadow-2`, `.modal-backdrop`-like blur. Favicon: gradient book glyph.
- [ ] Step 2: Run `npm test`, `npm run check`, `npm run build` — PASS. Commit `style(web): Graphite polish of the library, book header and dialogs`.

### Task 6: Verify in the real app and finish

- [ ] Step 1: Run the e2e suite (`npx playwright test` from `web/`, test mode) and take screenshots of Library, a book step and Settings in dark and light; fix what looks wrong.
- [ ] Step 2: Update README's UI section if it describes the old top bar. Commit. Delete the spec and plan once merged (repo hygiene rule).
