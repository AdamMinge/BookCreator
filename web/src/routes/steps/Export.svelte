<script lang="ts">
  import IssueList from '../../components/IssueList.svelte'
  import StepFooter from '../../components/StepFooter.svelte'
  import StepHeader from '../../components/StepHeader.svelte'
  import { createAction } from '../../lib/action.svelte'
  import { api } from '../../lib/api'
  import { message } from '../../lib/errors'
  import { isLive, lastFailure, runKey, runsFor } from '../../lib/stepRuns'
  import type { BookPayload, ChecksView, ExportInfo, JobRun } from '../../lib/types'
  import { createViewSync } from '../../lib/viewSync'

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
  let checksError = $state<string | null>(null)
  let exportsError = $state<string | null>(null)
  const loadError = $derived(checksError ?? exportsError)
  const act = createAction()

  // The checks and the list of exports each keep only their newest answer (and its error).
  const checking = createViewSync<ChecksView>({
    fetch: () => api.get<ChecksView>(`${base}/checks?draft=${draft}`),
    take: (next) => {
      checks = next
      checksError = null
    },
    fail: (e) => (checksError = message(e, 'Could not check the book.')),
  })
  const listing = createViewSync<ExportInfo[]>({
    fetch: async () => (await api.get<{ exports: ExportInfo[] }>(`${base}/exports`)).exports,
    take: (next) => {
      exports = next
      exportsError = null
    },
    fail: (e) => (exportsError = message(e, 'Could not list the exports.')),
  })

  // Looks again when a run moves on (an export finished), the book changes, or the toggle is flipped.
  const key = $derived(
    `${runKey(mine)}|${book.state.current.story ?? ''}|${book.state.current.plan ?? ''}|` +
      Object.entries(book.statuses.illustrations).map(([id, s]) => `${id}:${s}`).join(','),
  )
  $effect(() => {
    key
    draft
    void checking.load()
    void listing.load()
  })

  const errors = $derived(checks?.errors ?? 0)
  const warnings = $derived(checks?.warnings ?? 0)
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
  // An export's row counts what the footer counts: warnings. Accepted pictures are not warnings.
  const word = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`
  const warningsOf = (item: ExportInfo) => item.issues.filter((i) => i.severity === 'warning').length
  const acceptedOf = (item: ExportInfo) => item.issues.filter((i) => i.code === 'accepted_image').length
  const status = $derived(
    reason ??
      (!checks
        ? 'Checking the book…'
        : warnings > 0
          ? `Ready to export, with ${warnings} ${warnings === 1 ? 'warning' : 'warnings'} below.`
          : 'Ready to export.'),
  )

  const start = () => act.run(() => api.post(`${base}/export`, { draft, formats: ['pdf', 'html'] }))
  const open = (path: string) => act.run(() => api.post(`${base}/open-path`, { path }))

  // The newest export, shown right under the button once it is there.
  const latest = $derived(exports?.[0] ?? null)
  const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : '')
</script>

<section class="export">
  <StepHeader title="Export">
    {#snippet intro()}
      Check the book, then make the PDF. A draft shows placeholders where a picture is missing, so you can look at the pages before they are all done.
    {/snippet}
  </StepHeader>

  {#if loadError}<div class="banner error" role="alert">{loadError}</div>{/if}
  {#if act.error}<div class="banner error" role="alert">{act.error}</div>{/if}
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
              {#if warningsOf(item) > 0}<span class="muted">{word(warningsOf(item), 'warning', 'warnings')}</span>{/if}
              {#if acceptedOf(item) > 0}<span class="muted">{word(acceptedOf(item), 'picture accepted as it is', 'pictures accepted as they are')}</span>{/if}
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

  <StepFooter
    label="Make the PDF"
    {status}
    primary={{
      label: draft ? 'Export a draft' : 'Export the book',
      onclick: start,
      disabled: readOnly || exporting || act.working || blocked || !checks,
    }}
  >
    <div class="result" aria-live="polite">
      {#if running}
        <div class="progress">
          <progress max={Math.max(running.total, 1)} value={running.done} aria-label="Export progress"></progress>
          <span>{running.done} of {running.total} done</span>
          {#if running.current}<span class="muted">{running.current}</span>{/if}
        </div>
      {:else if latest}
        <p class="latest" class:old={!latest.up_to_date}>
          {#if latest.up_to_date}
            <strong>{latest.draft ? 'Your draft PDF is ready' : 'Your PDF is ready'}</strong>
          {:else}
            <span>Your last PDF is out of date: the book changed after {when(latest.created_at) || 'it was made'}.</span>
          {/if}
          {#if latest.files.pdf}
            <span aria-hidden="true">·</span>
            <button type="button" class="btn small" onclick={() => open(latest.files.pdf)}>Open the PDF</button>
          {/if}
          <span aria-hidden="true">·</span>
          <button type="button" class="btn small quiet" onclick={() => open(latest.dir)}>Show in folder</button>
        </p>
      {/if}
    </div>
  </StepFooter>
</section>

<style>
  .export {
    display: grid;
    gap: 1.1rem;
    max-width: var(--page-narrow);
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
  .latest {
    margin: 0;
    display: flex;
    gap: 0.6rem;
    align-items: center;
    flex-wrap: wrap;
  }
  .latest strong {
    color: var(--done);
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
