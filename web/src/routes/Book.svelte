<script lang="ts">
  import { onMount } from 'svelte'
  import ActivityPanel from '../components/ActivityPanel.svelte'
  import Sidebar from '../components/Sidebar.svelte'
  import { api, ApiError } from '../lib/api'
  import { message } from '../lib/errors'
  import { jobRequest, watchJobs } from '../lib/jobs'
  import { navigate } from '../lib/stores'
  import type { BookPayload, JobAction, JobRun, Step, StepStatus } from '../lib/types'
  import { createViewSync } from '../lib/viewSync'
  import BookSettings from './steps/BookSettings.svelte'
  import Characters from './steps/Characters.svelte'
  import Export from './steps/Export.svelte'
  import Illustrations from './steps/Illustrations.svelte'
  import Layout from './steps/Layout.svelte'
  import Pages from './steps/Pages.svelte'
  import Story from './steps/Story.svelte'

  let { id, step, focus = null }: { id: string; step: Step | null; focus?: string | null } = $props()

  let book = $state<BookPayload | null>(null)
  let loadError = $state<string | null>(null)
  let runs = $state<JobRun[]>([])
  let jobError = $state<string | null>(null)
  let activityOpen = $state(false)

  const current = $derived<Step>(step ?? book?.progress.step ?? 'settings')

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

  /** The book as an action's answer has it (a save, a choice, a step's own action). A load that
  started before that answer is older and is dropped, so it cannot undo it. */
  const adoptBook = (payload: BookPayload) => books.took(payload)

  $effect(() => {
    // a new book id starts from scratch
    id
    book = null
    runs = []
    stepStatus = null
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

  const busy = $derived(runs.some((r) => ['pending', 'running', 'paused'].includes(r.state)))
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
    <nav class="crumbs" aria-label="Breadcrumb">
      <a href="#/">Library</a>
      <span aria-hidden="true">›</span>
      <span class="book-title"><strong title={book.spec.title}>{book.spec.title}</strong></span>
      {#if book.state.test_mode}
        <span class="badge test" title="Made with the fake providers (development only). Nothing in it is real.">Made in test mode</span>
      {/if}
    </nav>
    <main class="main">
      {#if book.read_only}
        <div class="banner warning" role="status">
          This book is open read-only because another BookCreator window has it open. Close it there to make changes here.
        </div>
      {/if}
      {#if book.progress.step !== current}
        <p class="hint banner" role="note">
          Next step: <a href="#/book/{encodeURIComponent(id)}/{book.progress.step}">{book.progress.label}</a>
        </p>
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
    </main>
    <section class="bottom" class:open={activityOpen || busy}>
      <button
        type="button"
        class="toggle btn quiet small"
        aria-expanded={activityOpen || busy}
        onclick={() => (activityOpen = !activityOpen)}
      >
        Activity{#if busy}{' · '}running{/if}
      </button>
      <div class="panel">
        <ActivityPanel {runs} onaction={jobAction} error={jobError} />
      </div>
    </section>
  {/if}
</div>

<style>
  .workspace {
    display: grid;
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
  .crumbs {
    grid-column: 2;
    display: flex;
    align-items: center;
    gap: 0.5rem;
    padding: 0.7rem 2rem 0;
    min-width: 0;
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
    padding: 1rem 2rem 1.5rem;
    display: grid;
    gap: 1rem;
    align-content: start;
  }
  .hint {
    max-width: var(--page-narrow);
  }
  .bottom {
    grid-column: 2;
    border-top: 1px solid var(--line);
    background: var(--surface);
  }
  .bottom .panel {
    display: none;
  }
  .bottom.open .panel {
    display: block;
  }
  .toggle {
    margin: 0.25rem 0.75rem;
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
    }
    .crumbs {
      padding: 0.6rem 1.25rem 0;
    }
    .main {
      padding: 0.75rem 1.25rem 1.25rem;
    }
  }
  /* Very narrow: numbers only. */
  @media (max-width: 880px) {
    .workspace {
      --sidebar-w: 4.25rem;
    }
  }
</style>
