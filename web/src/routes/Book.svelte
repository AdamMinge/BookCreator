<script lang="ts">
  import { onDestroy, onMount, tick } from 'svelte'
  import ActivityDrawer from '../components/ActivityDrawer.svelte'
  import ActivityPanel from '../components/ActivityPanel.svelte'
  import Icon from '../components/icons/Icon.svelte'
  import { attentionCount, OVERLAY_QUERY, readOpen, writeOpen, type FilterId } from '../lib/activity'
  import { api, ApiError } from '../lib/api'
  import { clearBookNav, publishBookNav } from '../lib/bookNav'
  import { message } from '../lib/errors'
  import { jobRequest, watchJobs } from '../lib/jobs'
  import { navigate } from '../lib/stores'
  import type { BookPayload, JobAction, JobRun, Step, StepStatus } from '../lib/types'
  import { createViewSync, settleLater } from '../lib/viewSync'
  import BookSettings from './steps/BookSettings.svelte'
  import Characters from './steps/Characters.svelte'
  import Export from './steps/Export.svelte'
  import Illustrations from './steps/Illustrations.svelte'
  import Layout from './steps/Layout.svelte'
  import Places from './steps/Places.svelte'
  import Pages from './steps/Pages.svelte'
  import Story from './steps/Story.svelte'

  let { id, step, focus = null }: { id: string; step: Step | null; focus?: string | null } = $props()

  let book = $state<BookPayload | null>(null)
  let loadError = $state<string | null>(null)
  let runs = $state<JobRun[]>([])
  let jobError = $state<string | null>(null)
  // The activity drawer: hidden until asked for; what the author chose is kept for next time.
  let activityOpen = $state(readOpen())
  const attention = $derived(attentionCount(runs))
  let activityButton = $state<HTMLButtonElement | undefined>()
  // Opened by the author (not just remembered): the drawer then takes the focus.
  let activityAsked = $state(false)
  // Where the drawer starts when the author opens it from the bar: on everything. From the header
  // button, or when it was left open, it starts where it fits (what goes, else what needs them).
  let activityFilter = $state<FilterId | undefined>(undefined)
  // The bar's notice of a run that ended, for the drawer to show where it covers the bar.
  let notice = $state<string | null>(null)
  function showActivity(open: boolean, filter?: FilterId): void {
    activityOpen = open
    activityAsked = open
    activityFilter = open ? filter : undefined
    writeOpen(open)
  }
  // Over a narrow window the drawer covers the breadcrumb, the step and the bar: they are inert
  // then, so that Tab and the screen reader do not go behind it. Beside the step they are not.
  let overlay = $state(false)
  onMount(() => {
    const query = window.matchMedia?.(OVERLAY_QUERY)
    if (!query) return
    overlay = query.matches
    const change = (event: MediaQueryListEvent) => (overlay = event.matches)
    query.addEventListener('change', change)
    return () => query.removeEventListener('change', change)
  })
  const covered = $derived(overlay && activityOpen)
  /** Closing hands the focus back to what opened the drawer; when that is gone (the drawer was
   * left open last time), to the header button. */
  async function closeActivity(): Promise<void> {
    showActivity(false)
    await tick()
    if (!document.activeElement || document.activeElement === document.body) activityButton?.focus()
  }

  const current = $derived<Step>(step ?? book?.progress.step ?? 'settings')
  // Steps that are boards of cards use the wide column; forms and reading steps the narrow one.
  const WIDE_STEPS: Step[] = ['characters', 'places', 'illustrations', 'layout']
  const wide = $derived(WIDE_STEPS.includes(current))

  // Layout and Export need the checks and the exports, which take longer than the book itself, so
  // the sidebar gets them in a second request, a moment after the book last changed.
  let stepStatus = $state<StepStatus | null>(null)
  let statusTimer: ReturnType<typeof setTimeout> | undefined
  // Only the newest answer (or error) is used; a new book id outdates everything asked for the old one.
  const statuses = createViewSync<StepStatus | undefined>({
    fetch: () => api.get<StepStatus>(`/books/${encodeURIComponent(id)}/step-status`),
    take: (next) => {
      if (next) stepStatus = next
    },
    // the sidebar is still usable without them: Layout and Export read "not started"
  })

  $effect(() => {
    if (!book) return
    // a new book payload (every save and every finished job brings one): ask again shortly
    clearTimeout(statusTimer)
    statusTimer = setTimeout(() => void statuses.load(), 250)
    return () => clearTimeout(statusTimer)
  })

  // The app sidebar lists this book's steps (see AppSidebar): it follows the book, the step and the statuses.
  $effect(() => {
    if (book) publishBookNav({ id, step: current, book, stepStatus })
  })
  onDestroy(() => clearBookNav(id))

  const books = createViewSync<BookPayload>({
    fetch: () => api.get<BookPayload>(`/books/${encodeURIComponent(id)}`),
    take: (next, how) => {
      book = next
      if (how === 'load') loadError = null
    },
    fail: (e) =>
      (loadError =
        e instanceof ApiError && e.status === 404 ? 'This book is not open. Open it again from the library.' : message(e, 'Could not open the book.')),
  })
  const load = books.load

  // An answer is what the server knew when it was asked: one load follows, shortly after the last.
  const settle = settleLater(() => void load())
  onMount(() => settle.cancel)

  /** The book as an action's answer has it (a save, a choice, a step's own action). A load that
  started before that answer is older and is dropped, so it cannot undo it. An answer about
  another book (asked before this one was opened) is not this book's. */
  const adoptBook = (payload: BookPayload) => {
    if (payload.spec?.id !== id) return
    books.took(payload)
    settle()
  }

  let startedFor: string | undefined
  $effect(() => {
    // a new book id starts from scratch. The same id again (the address gained its step) is the
    // same book: what it knows, the runs included, stays.
    if (id === startedFor) return
    startedFor = id
    book = null
    runs = []
    stepStatus = null
    settle.cancel()
    books.answered() // answers still on their way for the old book are dropped
    statuses.answered()
    void load()
  })

  // A bare #/book/<id> follows the book to its next step.
  $effect(() => {
    if (step === null && book) navigate({ name: 'book', id, step: book.progress.step }, true)
  })

  // The runs come from the job list (also after a reconnect) and then from job events.
  onMount(() =>
    watchJobs(
      id,
      (next) => {
        runs = next
      },
      (run) => {
        if (['complete', 'failed', 'cancelled', 'unknown'].includes(run.state)) void load()
      },
    ),
  )

  async function jobAction(action: JobAction, runId: string): Promise<void> {
    const { path, body } = jobRequest(id, action, runId)
    try {
      jobError = null
      await api.post(path, body)
    } catch (e) {
      jobError = message(e, 'Could not do that.')
    }
  }
</script>

<div class="workspace" class:with-activity={activityOpen && book !== null}>
  {#if loadError}
    <main class="center">
      <div class="banner error" role="alert">{loadError}</div>
      <a class="btn" href="#/">Back to the library</a>
    </main>
  {:else if !book}
    <main class="center"><p class="muted" role="status">Opening the book…</p></main>
  {:else}
    <div class="crumbs-row" inert={covered}>
      <div class="step-column head-line" class:wide>
      <nav class="crumbs" aria-label="Breadcrumb">
        <a href="#/">Library</a>
        <span aria-hidden="true">›</span>
        <span class="book-title"><strong title={book.spec.title}>{book.spec.title}</strong></span>
        {#if book.state.test_mode}
          <span class="badge test" title="Made with the fake providers (development only). Nothing in it is real.">Made in test mode</span>
        {/if}
      </nav>
      <button
        type="button"
        bind:this={activityButton}
        class="btn small activity-button"
        aria-label={attention > 0 ? `Activity, ${attention} running or needing you` : 'Activity'}
        aria-expanded={activityOpen}
        aria-controls={activityOpen ? 'activity-drawer' : undefined}
        onclick={() => showActivity(!activityOpen)}
      >
        <Icon name="activity" size={14} />
        Activity
        {#if attention > 0}<span class="badge count" aria-hidden="true">{attention}</span>{/if}
      </button>
      </div>
    </div>
    <main class="main" inert={covered}>
      <div class="step-column" class:wide>
        {#if book.read_only}
          <div class="banner warning read-only" role="status">
            This book is open read-only because another BookCreator window has it open. Close it there to make changes here.
          </div>
        {/if}
        {#if current === 'settings'}
          <BookSettings
            bookId={id}
            {book}
            {focus}
            onsaved={adoptBook}
          />
        {:else if current === 'characters'}
          <Characters
            bookId={id}
            {book}
            {runs}
            {focus}
            onbook={adoptBook}
          />
        {:else if current === 'places'}
          <Places
            bookId={id}
            {book}
            {runs}
            {focus}
            onbook={adoptBook}
          />
        {:else if current === 'story'}
          <Story
            bookId={id}
            {book}
            {runs}
            onbook={adoptBook}
          />
        {:else if current === 'pages'}
          <Pages
            bookId={id}
            {book}
            {runs}
            {focus}
            onbook={adoptBook}
          />
        {:else if current === 'illustrations'}
          <Illustrations
            bookId={id}
            {book}
            {runs}
            {focus}
            onbook={adoptBook}
          />
        {:else if current === 'layout'}
          <Layout
            bookId={id}
            {book}
            {runs}
            {focus}
            onbook={adoptBook}
          />
        {:else}
          <Export
            bookId={id}
            {book}
            {runs}
            onbook={adoptBook}
          />
        {/if}
      </div>
    </main>
    <div class="bottom" inert={covered}>
      <div class="step-column" class:wide>
        <ActivityPanel {runs} onaction={jobAction} error={jobError} open={activityOpen} ontoggle={() => showActivity(!activityOpen, 'all')} onnotice={(text) => (notice = text)} />
      </div>
    </div>
    {#if activityOpen}
      <div class="drawer-slot" id="activity-drawer">
        <ActivityDrawer
          bookId={id}
          {runs}
          onaction={jobAction}
          onclose={closeActivity}
          takeFocus={activityAsked}
          initialFilter={activityFilter}
          error={jobError}
          {overlay}
          {notice}
        />
      </div>
    {/if}
  {/if}
</div>

<style>
  .workspace {
    display: grid;
    --gutter: 2rem;
    --drawer-w: 26rem;
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: auto minmax(0, 1fr) auto;
    height: 100%;
    min-height: 0;
    position: relative;
  }
  /* The activity drawer sits beside the step, the full height of the window. */
  .workspace.with-activity {
    grid-template-columns: minmax(0, 1fr) var(--drawer-w);
  }
  .drawer-slot {
    grid-column: 2;
    grid-row: 1 / span 3;
    min-height: 0;
    min-width: 0;
  }
  .activity-button {
    margin-left: auto;
    flex: none;
  }
  .crumbs .badge {
    flex: none;
    white-space: nowrap;
  }
  .count {
    background: var(--tone-attention-bg);
    color: var(--tone-attention-fg);
  }
  /* The breadcrumb, the step and the activity bar share one gutter and one centred column. */
  /* The book's header bar, as FlowForge's: translucent over the page, with a hairline below. */
  .crumbs-row {
    grid-column: 1;
    grid-row: 1;
    background: var(--header-bg);
    backdrop-filter: blur(12px);
    border-bottom: 1px solid var(--border);
    /* room under the button for its focus ring (3px and 2px offset): the row clips what is outside */
    padding: 0.6rem var(--gutter) 0.55rem;
    min-width: 0;
    /* the same gutter as the step's scrollbar takes (see .main), so the three stay in line */
    overflow: hidden;
    scrollbar-gutter: stable;
  }
  .head-line {
    display: flex;
    align-items: center;
    gap: 0.75rem;
  }
  .crumbs {
    flex: 1;
    min-width: 0;
    display: flex;
    align-items: center;
    gap: 0.5rem;
    color: var(--text-muted);
  }
  .crumbs a {
    color: var(--text-muted);
    text-decoration: none;
    font-weight: 550;
  }
  .crumbs a:hover {
    text-decoration: underline;
  }
  .book-title {
    min-width: 0;
    display: grid;
  }
  .book-title strong {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    color: var(--text);
  }
  .main {
    grid-column: 1;
    grid-row: 2;
    overflow-y: auto;
    /* A classic scrollbar takes its width from the column, and the breadcrumb and the bar share it
       (they hold the same gutter), so that the three stay in line. */
    scrollbar-gutter: stable;
    /* The step's footer is sticky at the bottom: a control that takes the focus is scrolled clear
       of it, not left under it (WCAG 2.4.11). A little more than the footer's height. */
    scroll-padding-bottom: calc(var(--footer-h, 5.5rem) + 1.5rem);
    padding: var(--space-6) var(--gutter) 0;
  }
  /* the banner sits in the column, above the step: the space the old grid gap gave it */
  .read-only {
    margin-bottom: 1rem;
  }
  .bottom {
    grid-column: 1;
    grid-row: 3;
    border-top: 1px solid var(--border);
    background: var(--surface);
    padding-inline: var(--gutter);
    overflow: hidden;
    scrollbar-gutter: stable;
  }
  .center {
    grid-column: 1 / -1;
    grid-row: 1 / -1;
    display: grid;
    gap: 1rem;
    justify-items: center;
    align-content: center;
  }
  /* Narrower windows: a smaller gutter. */
  @media (max-width: 1100px) {
    .workspace {
      --gutter: 1.25rem;
    }
    .crumbs-row {
      padding-top: 0.6rem;
    }
    .main {
      padding-top: 0.75rem;
    }
  }
  /* Too narrow for the step and the drawer side by side: the drawer covers the step (the app sidebar
     stays). (Its grid place is reset: an absolute box would keep the width of the column it left.) */
  @media (max-width: 1250px) {
    .workspace.with-activity {
      grid-template-columns: minmax(0, 1fr);
    }
    .drawer-slot {
      grid-column: auto;
      grid-row: auto;
      position: absolute;
      inset: 0;
      z-index: 5;
    }
  }
</style>
