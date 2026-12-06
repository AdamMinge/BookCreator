<script lang="ts">
  import { onMount } from 'svelte'
  import ActivityPanel from '../components/ActivityPanel.svelte'
  import Sidebar from '../components/Sidebar.svelte'
  import { api, ApiError } from '../lib/api'
  import { jobRequest, watchJobs } from '../lib/jobs'
  import { navigate } from '../lib/stores'
  import type { BookPayload, JobAction, JobRun, Step, StepStatus } from '../lib/types'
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
  let statusAsked = 0
  // Every load of the book takes a number; only the newest one's answer (or error) is used, and a
  // new book id outdates every load of the old one.
  let bookSeq = 0

  async function loadStatus(): Promise<void> {
    const mine = ++statusAsked
    try {
      const next = await api.get<StepStatus>(`/books/${encodeURIComponent(id)}/step-status`)
      if (mine === statusAsked && next) stepStatus = next
    } catch {
      // the sidebar is still usable without them: Layout and Export read "not started"
    }
  }

  $effect(() => {
    if (!book) return
    // a new book payload (every save and every finished job brings one): ask again shortly
    clearTimeout(statusTimer)
    statusTimer = setTimeout(() => void loadStatus(), 250)
    return () => clearTimeout(statusTimer)
  })

  async function load(): Promise<void> {
    const mine = ++bookSeq
    try {
      const next = await api.get<BookPayload>(`/books/${encodeURIComponent(id)}`)
      if (mine !== bookSeq) return
      book = next
      loadError = null
    } catch (e) {
      if (mine !== bookSeq) return
      loadError =
        e instanceof ApiError && e.status === 404
          ? 'This book is not open. Open it again from the library.'
          : e instanceof Error
            ? e.message
            : 'Could not open the book.'
    }
  }

  $effect(() => {
    // a new book id starts from scratch
    id
    book = null
    runs = []
    stepStatus = null
    bookSeq += 1 // answers still on their way for the old book are dropped
    statusAsked += 1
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
      jobError = e instanceof Error ? e.message : 'Could not do that.'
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
      <div class="book-title">
        <span class="muted">Book</span>
        <strong title={book.spec.title}>{book.spec.title}</strong>
        {#if book.state.test_mode}
          <span class="badge test" title="Made with the fake providers (development only). Nothing in it is real.">Made in test mode</span>
        {/if}
      </div>
      <Sidebar bookId={id} step={current} {book} {stepStatus} />
    </aside>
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
          onsaved={(payload) => {
            book = payload
          }}
        />
      {:else if current === 'characters'}
        <Characters
          bookId={id}
          {book}
          {runs}
          onbook={(payload) => {
            book = payload
          }}
        />
      {:else if current === 'story'}
        <Story
          bookId={id}
          {book}
          {runs}
          onbook={(payload) => {
            book = payload
          }}
        />
      {:else if current === 'pages'}
        <Pages
          bookId={id}
          {book}
          {runs}
          {focus}
          onbook={(payload) => {
            book = payload
          }}
        />
      {:else if current === 'illustrations'}
        <Illustrations
          bookId={id}
          {book}
          {runs}
          {focus}
          onbook={(payload) => {
            book = payload
          }}
        />
      {:else if current === 'layout'}
        <Layout
          bookId={id}
          {book}
          {runs}
          {focus}
          onbook={(payload) => {
            book = payload
          }}
        />
      {:else}
        <Export
          bookId={id}
          {book}
          {runs}
          onbook={(payload) => {
            book = payload
          }}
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
        Activity{#if busy} · running{/if}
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
    grid-template-rows: minmax(0, 1fr) auto;
    height: 100%;
    min-height: 0;
  }
  .side {
    grid-row: 1 / span 2;
    border-right: 1px solid var(--line);
    background: var(--surface);
    overflow-y: auto;
  }
  .book-title {
    padding: 1.1rem 1.4rem 0;
    display: grid;
  }
  .book-title strong {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: 1.05rem;
  }
  .badge.test {
    justify-self: start;
    margin-top: 0.3rem;
    background: #fff3c4;
    color: #5c4400;
  }
  .main {
    overflow-y: auto;
    padding: 1.5rem 2rem;
    display: grid;
    gap: 1rem;
    align-content: start;
  }
  .hint {
    max-width: 56rem;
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
    display: grid;
    gap: 1rem;
    justify-items: center;
    align-content: center;
  }
  /* Narrow windows: the step list shrinks to icons and the activity panel starts closed. */
  @media (max-width: 1100px) {
    .workspace {
      grid-template-columns: 4.25rem minmax(0, 1fr);
    }
    .book-title {
      display: none;
    }
    .main {
      padding: 1.25rem;
    }
  }
</style>
