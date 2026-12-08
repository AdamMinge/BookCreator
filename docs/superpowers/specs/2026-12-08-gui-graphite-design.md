# BookCreator GUI restyle ("Graphite") — design

Date: 2026-12-08. Branch `feature/gui-graphite` (from `master`).

## Intent

The author finds the BookCreator interface plain and asked to migrate it to a more styled look, like the sibling
project FlowForge (`../FlowForge/web`). The author opted out of questions: every call below is the builder's
(marked *call*), to be corrected after seeing the result.

FlowForge and BookCreator share a stack (Svelte 5, Vite, plain CSS variables, vitest + Testing Library, Playwright),
so the restyle reuses FlowForge's design system — its "Graphite" tokens, base styles, icon set, theme choice and app
shell — rather than inventing a new one. The two apps then look like siblings.

## Goals

1. **Graphite look.** Layered dark surfaces with hairline borders, a 1 px inset highlight on cards, deep soft
   shadows, the indigo → violet accent gradient on the logo and primary buttons, tinted status pills, uppercase
   eyebrow labels, 120–180 ms motion (off under reduced motion).
2. **Light, dark and automatic themes.** Every colour token has a dark and a light value; a theme menu offers
   Auto / Light / Dark, stored in `localStorage` (`bookcreator.theme`). Dark is the default, as in FlowForge (*call*).
3. **FlowForge's app shell.** A left sidebar with the brand, the main navigation (Library, Presets, Settings, each
   with an icon) and, while a book is open, that book's steps underneath — the way FlowForge lists its runs under
   its navigation. It collapses to an icon rail (choice stored), and is compact automatically in narrow windows.
   A "New book" primary button and the theme menu sit in its foot.
4. **One token vocabulary across both apps.** BookCreator's tokens are renamed to FlowForge's (`--ink` →
   `--text`, `--line` → `--border`, `--danger` → `--tone-bad-fg`, …), and the few BookCreator-only ones (test mode,
   cover placeholder, page canvas) get dark and light values in the same file.
5. **Polished key screens.** Library cards (cover, title, progress pill, gradient "New book" tile), the book
   header bar (translucent, breadcrumb, Activity button), step headers with eyebrow, dialogs and drawers on the
   shared backdrop token, the save-state dot and status ticks as tinted pills.

## Non-goals and anti-goals

- No component library, no Tailwind, no web fonts or network resources: the app is local only.
- No behaviour changes: routes, API calls, autosave, undo, jobs, focus handling and every accessibility guarantee
  stay. Existing tests stay green; selectors may change only where the structure moves (the step list leaves
  `Book.svelte` for the app sidebar).
- No backend changes.
- Anti-goal: dark mode that hurts the pictures. Picture and page previews keep their own colours; the canvas
  around a page stays neutral so the page edge reads in both themes.
- Anti-goal: lower contrast. Every text pair stays ≥ 4.5:1 and control borders ≥ 3:1 in both themes, checked by a
  test (ported from FlowForge's `contrast.test.ts`).

## Approaches considered

- **A. Re-skin the existing tokens only** (keep `--ink`, `--line`… and change their values, add a dark block). Least
  churn, but leaves two vocabularies across the sibling apps and keeps the top-bar shell, which is most of what
  makes the app look plain. Rejected.
- **B. Port FlowForge's design system and shell** (*chosen*): copy `tokens.css` / `app.css` structure, the icon
  set, the theme store and menu, and the sidebar shell; rename BookCreator's tokens to the FlowForge names with a
  mechanical rewrite; then polish the screens that carry the look.
- **C. Share one package between the apps.** Neat in theory, but the projects are separate repositories with
  separate builds; a shared package adds release plumbing for two CSS files. Rejected (*call*); the files carry a
  header naming their FlowForge origin so they can be kept in step by hand.

## Design

### 1. Styles (`web/src/styles/`)
- `tokens.css`: FlowForge's Graphite tokens (shared size/type/motion block, dark `:root,[data-theme='dark']`,
  `[data-theme='light']`, and the `prefers-color-scheme: light` copy for `[data-theme='auto']`), minus the
  FlowForge-only diff/terminal tokens, plus BookCreator's: `--test-fg/-bg/-border`, `--cover-gradient`,
  `--canvas`, `--page-shadow`. Spacing becomes FlowForge's px scale (`--space-1` … `--space-8`). `--page-wide`
  stays 110rem (wide boards of pictures) (*call*).
- `app.css`: FlowForge's base (elements, focus ring, scroll bars, `.btn` variants, controls, `.card`, `.badge`
  tones, `.banner`, `.eyebrow`, `.mono`, `.pulse`, `.modal-backdrop`) plus BookCreator's own classes:
  `.step-column` (+ `.wide`), the `badge.test / .missing / .stale / .check-*` variants mapped onto tones.
- `theme.css` is removed. `contrast.test.ts` checks both themes; `layout.test.ts` reads the new files.

### 2. Token rename (mechanical)
`--ink`→`--text`, `--ink-2`/`--ink-3`→`--text-muted`, `--line`→`--border`, `--line-strong`→`--border-strong`,
`--radius-sm`→`--radius-s`, `--radius`→`--radius-l`, `--accent-ink`→`--on-accent`, `--accent-line`→`--accent-border`,
`--focus`→`--accent`, `--shadow`→`--shadow-2`, `--font`→`--font-ui`, `--done`→`--tone-done-fg`,
`--done-soft`→`--tone-done-bg`, `--attention`→`--tone-attention-fg`, `--attention-soft`→`--tone-attention-bg`,
`--attention-line`→`--tone-attention-border`, `--danger`→`--tone-bad-fg`, `--danger-soft`/`--danger-wash`→`--tone-bad-bg`,
`--danger-line`→`--tone-bad-border`, `--test-soft/-ink/-line`→`--test-bg/-fg/-border`.
Solid fills of a status colour with white text (save-state dot, step ticks, candidate "chosen" mark, Library "+")
do not survive a dark theme (light green text colour as a fill): they become accent gradient or tinted pills.
Raw `rgb()` backdrops in dialogs and drawers use `--backdrop` / `--shadow-2`.

### 3. Theme and icons
- `lib/theme.ts` and `components/ThemeToggle.svelte` from FlowForge (key `bookcreator.theme`); `main.ts` applies
  the stored theme before mounting.
- `components/icons/` from FlowForge plus BookCreator glyphs: `library`, `palette`, `image`, `users`, `map-pin`,
  `pen`, `pages`, `layout`, `export`, `activity`, `folder`, `book`.

### 4. Shell
- `App.svelte`: `AppSidebar` + a column holding the test-mode banner and the routed screen.
- `components/AppSidebar.svelte`: brand (gradient logo), `nav[aria-label=Main]` with Library (current on library,
  new book and book), Presets, Settings; the open book's title and its `Sidebar` step list (`nav "Book steps"`,
  unchanged behaviour) fed from a `bookNav` store that `Book.svelte` publishes; foot: "New book" primary link,
  theme menu, collapse button. Collapsed or below 900 px: 72 px rail, labels visually hidden with `title`s, steps
  show their numbered rings only.
- `Book.svelte` loses its own `.side` column; the breadcrumb row becomes a translucent header bar.

### 5. Screens
Library (cards, cover gradient, progress pill, empty state), StepHeader (eyebrow "Step n of 8"), Settings and
PresetEditor (sections as cards), dialogs/drawers, page canvas. Everything else follows from the tokens.

## Left to the builder
Exact glyph paths, minor spacing, which secondary screens get extra polish beyond the token migration.
