<script lang="ts">
  import { onMount } from 'svelte'
  import ActivityPanel from '../components/ActivityPanel.svelte'
  import Sidebar from '../components/Sidebar.svelte'
  import { api, ApiError } from '../lib/api'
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
  let activityOpen = $state(false)

  const current = $derived<Step>(step ?? book?.progress.step ?? 'settings')
  // Steps that are boards of cards use the wide column; forms and reading steps the narrow one.
  const WIDE_STEPS: Step[] = ['characters', 'places', 'illustrations', 'layout']
  const wide = $derived(WIDE_STEPS.includes(current))

  // Layout and Export need the checks and the exports, which cost more than the book itself, so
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

  $effect(() => {
    // a new book id starts from scratch
    id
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
        if (run.state === 'failed') activityOpen = true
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

<div class="workspace">
  {#if loadError}
    <main class="center">
      <div class="banner error" role="alert">{loadError}</div>
      <a class="btn" href="#/">Back to the library</a>
    </main>
  {:else if !book}
    <main class="center"><p class="muted" role="status">Opening the book…</p></main>
  {:else}
    <aside class="side">
      <Sidebar bookId={id} step={current} {book} {stepStatus} />
    </aside>
    <div class="crumbs-row">
      <nav class="crumbs step-column" class:wide aria-label="Breadcrumb">
        <a href="#/">Library</a>
        <span aria-hidden="true">›</span>
        <span class="book-title"><strong title={book.spec.title}>{book.spec.title}</strong></span>
        {#if book.state.test_mode}
          <span class="badge test" title="Made with the fake providers (development only). Nothing in it is real.">Made in test mode</span>
        {/if}
      </nav>
    </div>
    <main class="main">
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
    <div class="bottom">
      <div class="step-column" class:wide>
        <ActivityPanel {runs} onaction={jobAction} error={jobError} bind:open={activityOpen} />
      </div>
    </div>
  {/if}
</div>

<style>
  .workspace {
    display: grid;
    --gutter: 2rem;
    grid-template-columns: var(--sidebar-w) minmax(0, 1fr);
    grid-template-rows: auto minmax(0, 1fr) auto;
    height: 100%;
    min-height: 0;
  }
  .side {
    grid-row: 1 / span 3;
    border-right: 1px solid var(--line);
    background: var(--surface);
    overflow-y: auto;
  }
  /* The breadcrumb, the step and the activity bar share one gutter and one centred column. */
  .crumbs-row {
    grid-column: 2;
    padding: 0.7rem var(--gutter) 0;
    min-width: 0;
  }
  .crumbs {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    color: var(--ink-2);
  }
  .crumbs a {
    color: var(--ink-2);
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
    color: var(--ink);
  }
  .main {
    overflow-y: auto;
    /* The step's footer is sticky at the bottom: a control that takes the focus is scrolled clear
       of it, not left under it (WCAG 2.4.11). A little more than the footer's height. */
    scroll-padding-bottom: 7rem;
    padding: 1rem var(--gutter) 0;
  }
  /* the banner sits in the column, above the step: the space the old grid gap gave it */
  .read-only {
    margin-bottom: 1rem;
  }
  .bottom {
    grid-column: 2;
    border-top: 1px solid var(--line);
    background: var(--surface);
    padding-inline: var(--gutter);
  }
  /* the bar's own side padding is the gutter above, so its text starts where the column does */
  .bottom :global(.bar),
  .bottom :global(.runs-wrap) {
    padding-inline: 0;
  }
  .center {
    grid-column: 1 / -1;
    grid-row: 1 / -1;
    display: grid;
    gap: 1rem;
    justify-items: center;
    align-content: center;
  }
  /* Narrower windows: the step list keeps its names, a little narrower. */
  @media (max-width: 1100px) {
    .workspace {
      --sidebar-w: 190px;
      --gutter: 1.25rem;
    }
    .crumbs-row {
      padding-top: 0.6rem;
    }
    .main {
      padding-top: 0.75rem;
    }
  }
  /* Very narrow: numbers only. */
  @media (max-width: 880px) {
    .workspace {
      --sidebar-w: 4.25rem;
    }
  }
</style>
