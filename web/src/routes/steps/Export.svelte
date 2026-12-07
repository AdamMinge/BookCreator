<script lang="ts">
  import IssueList from '../../components/IssueList.svelte'
  import { api, ApiError } from '../../lib/api'
  import { isLive, lastFailure, runKey, runsFor } from '../../lib/stepRuns'
  import type { BookPayload, ChecksView, ExportInfo, JobRun } from '../../lib/types'

  // `onbook` is passed like to every step; exporting changes no part of the book itself.
  let { bookId, book, runs }: { bookId: string; book: BookPayload; runs: JobRun[]; onbook?: (payload: BookPayload) => void } = $props()

  const base = $derived(`/books/${encodeURIComponent(bookId)}`)
  const readOnly = $derived(book.read_only)
  const mine = $derived(runsFor(runs, 'export'))
  const exporting = $derived(isLive(mine))
  const running = $derived(mine.find((r) => ['pending', 'running', 'paused'].includes(r.state)))
  const failure = $derived(lastFailure(mine))

  let draft = $state(false)
  let checks = $state<ChecksView | null>(null)
  let exports = $state<ExportInfo[] | null>(null)
  let loadError = $state<string | null>(null)
  let actionError = $state<string | null>(null)
  let working = $state(false)

  // Each kind of answer has its own counter: one that started before the latest is out of date.
  let checksEpoch = 0
  let exportsEpoch = 0

  async function loadChecks(): Promise<void> {
    const started = ++checksEpoch
    try {
      const next = await api.get<ChecksView>(`${base}/checks?draft=${draft}`)
      if (started !== checksEpoch) return
      checks = next
      loadError = null
    } catch (e) {
      if (started === checksEpoch) loadError = e instanceof Error ? e.message : 'Could not check the book.'
    }
  }

  async function loadExports(): Promise<void> {
    const started = ++exportsEpoch
    try {
      const next = await api.get<{ exports: ExportInfo[] }>(`${base}/exports`)
      if (started !== exportsEpoch) return
      exports = next.exports
    } catch (e) {
      if (started === exportsEpoch) loadError = e instanceof Error ? e.message : 'Could not list the exports.'
    }
  }

  // Looks again when a run moves on (an export finished), the book changes, or the toggle is flipped.
  const key = $derived(
    `${runKey(mine)}|${book.state.current.story ?? ''}|${book.state.current.plan ?? ''}|` +
      Object.entries(book.statuses.illustrations).map(([id, s]) => `${id}:${s}`).join(','),
  )
  $effect(() => {
    key
    draft
    void loadChecks()
    void loadExports()
  })

  const errors = $derived(checks?.errors ?? 0)
  const blocked = $derived(!draft && errors > 0)
  const accepted = $derived((checks?.issues ?? []).filter((i) => i.code === 'accepted_image').length)
  const reason = $derived(
    readOnly
      ? 'This book is open read-only, so it cannot be exported here. You can still open the exports that exist.'
      : exporting
        ? 'An export is running.'
        : blocked
          ? `${errors} ${errors === 1 ? 'error must' : 'errors must'} be fixed before the final export. A draft can always be made.`
          : null,
  )

  async function start(): Promise<void> {
    actionError = null
    working = true
    try {
      await api.post(`${base}/export`, { draft, formats: ['pdf', 'html'] })
    } catch (e) {
      actionError = e instanceof Error ? e.message : 'Could not start the export.'
    } finally {
      working = false
    }
  }

  async function open(path: string): Promise<void> {
    actionError = null
    try {
      await api.post(`${base}/open-path`, { path })
    } catch (e) {
      actionError = e instanceof ApiError ? e.message : 'Could not open that.'
    }
  }

  const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : '')
</script>

<section class="export">
  <header>
    <h1>Export</h1>
    <p class="muted">Check the book, then make the PDF. A draft shows placeholders where a picture is missing, so you can look at the pages before they are all done.</p>
  </header>

  {#if loadError}<div class="banner error" role="alert">{loadError}</div>{/if}
  {#if actionError}<div class="banner error" role="alert">{actionError}</div>{/if}
  {#if failure && !exporting}
    <div class="banner error" role="alert">The last export did not work: {failure} Nothing was changed.</div>
  {/if}

  <div class="card make">
    <div class="toggle">
      <input id="export-draft" type="checkbox" bind:checked={draft} disabled={readOnly || exporting} aria-describedby="export-draft-hint" />
      <div>
        <label for="export-draft"><strong>Draft</strong></label>
        <p id="export-draft-hint" class="muted hint">Missing or out of date pictures become placeholders. The PDF is marked as a draft.</p>
      </div>
    </div>
    <div class="go">
      <button type="button" class="btn primary" disabled={readOnly || exporting || working || blocked || !checks} onclick={start}>
        {draft ? 'Export a draft' : 'Export the book'}
      </button>
      {#if reason}<p class="muted" role="status">{reason}</p>{/if}
    </div>
    {#if running}
      <div class="progress">
        <progress max={Math.max(running.total, 1)} value={running.done} aria-label="Export progress"></progress>
        <span>{running.done} of {running.total} done</span>
        {#if running.current}<span class="muted">{running.current}</span>{/if}
      </div>
    {/if}
  </div>

  <section class="card" aria-label="Checks">
    <h2>{draft ? 'Checks for a draft' : 'Checks for the final book'}</h2>
    {#if accepted > 0}
      <p class="notice">
        {accepted === 1 ? '1 picture is accepted as it is' : `${accepted} pictures are accepted as they are`}: out of date, but you chose to keep {accepted === 1 ? 'it' : 'them'}. They are printed.
      </p>
    {/if}
    {#if checks}
      <IssueList {bookId} issues={checks.issues} />
    {:else if !loadError}
      <p class="muted" aria-live="polite">Checking the book…</p>
    {/if}
  </section>

  <section class="card" aria-label="Exports made">
    <h2>Exports</h2>
    {#if exports === null}
      <p class="muted">Looking for exports…</p>
    {:else if exports.length === 0}
      <p class="muted">Nothing has been exported yet.</p>
    {:else}
      <ol class="list" aria-label="Exports">
        {#each exports as item (item.name)}
          <li>
            <div class="what">
              <strong>{when(item.created_at) || item.name}</strong>
              {#if item.draft}<span class="badge attention">Draft</span>{/if}
              <span class="badge" class:done={item.up_to_date}>{item.up_to_date ? 'Up to date' : 'Out of date'}</span>
              {#if item.issues.length > 0}<span class="muted">{item.issues.length === 1 ? '1 problem noted' : `${item.issues.length} problems noted`}</span>{/if}
            </div>
            <div class="buttons">
              {#if item.files.pdf}<button type="button" class="btn small" onclick={() => open(item.files.pdf)}>Open the PDF</button>{/if}
              {#if item.files.html}<button type="button" class="btn small" onclick={() => open(item.files.html)}>Open the HTML</button>{/if}
              <button type="button" class="btn small quiet" onclick={() => open(item.dir)}>Show in folder</button>
            </div>
          </li>
        {/each}
      </ol>
    {/if}
  </section>
</section>

<style>
  .export {
    display: grid;
    gap: 1.1rem;
    max-width: var(--page-narrow);
  }
  h1 {
    margin: 0 0 0.25rem;
  }
  h2 {
    margin: 0 0 0.6rem;
    font-size: 1.1rem;
  }
  .card {
    padding: 1rem 1.25rem;
    display: grid;
    gap: 0.8rem;
  }
  .toggle {
    display: flex;
    gap: 0.6rem;
    align-items: flex-start;
  }
  .toggle input {
    margin: 0.3rem 0 0;
  }
  .toggle label {
    display: block;
  }
  .toggle .hint {
    margin: 0.1rem 0 0;
    font-size: 0.9rem;
  }
  .go {
    display: flex;
    gap: 1rem;
    align-items: center;
    flex-wrap: wrap;
  }
  .go p {
    margin: 0;
  }
  .progress {
    display: flex;
    gap: 0.75rem;
    align-items: center;
    flex-wrap: wrap;
  }
  .notice {
    margin: 0;
  }
  .list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 0.6rem;
  }
  .list li {
    display: flex;
    gap: 1rem;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    padding: 0.5rem 0;
    border-top: 1px solid var(--line);
  }
  .what {
    display: flex;
    gap: 0.6rem;
    align-items: center;
    flex-wrap: wrap;
  }
  .buttons {
    display: flex;
    gap: 0.4rem;
  }
</style>
