<script lang="ts">
  import { onMount, tick, untrack } from 'svelte'
  import {
    countRuns,
    durationOf,
    FILTERS,
    firstFilter,
    formatTime,
    hasUnclear,
    groupOf,
    inFilter,
    isGoing,
    ITEM_WORDS,
    openHref,
    OVERLAY_QUERY,
    RUN_WORDS,
    type FilterId,
  } from '../lib/activity'
  import { api, ApiError } from '../lib/api'
  import { message } from '../lib/errors'
  import { navigate, parseRoute } from '../lib/stores'
  import type { JobAction, JobRun, RunDetails, RunItem } from '../lib/types'
  import { createViewSync } from '../lib/viewSync'

  // The activity side panel: every run of this book with its history. A region beside the step,
  // not a dialog: the step stays usable and Tab walks on out of it. The parent shows it or not.
  let {
    bookId,
    runs,
    onaction,
    onclose,
    initialFilter,
    takeFocus = true,
  }: {
    bookId: string
    runs: JobRun[]
    onaction: (action: JobAction, runId: string) => void
    onclose: () => void
    /** Where it starts (default: what is going, else what needs the author, else everything). */
    initialFilter?: FilterId
    /** Move the focus into the drawer when it appears (the author opened it). Not when it is only
     * there because it was left open. */
    takeFocus?: boolean
  } = $props()

  // svelte-ignore state_referenced_locally
  let filter = $state<FilterId>(initialFilter ?? firstFilter(runs))
  let selectedId = $state<string | null>(null)
  let details = $state<RunDetails | null>(null)
  let detailsError = $state<string | null>(null)
  let now = $state(Date.now())
  let region: HTMLElement
  let heading: HTMLElement
  let backButton = $state<HTMLButtonElement | undefined>()

  const counts = $derived(countRuns(runs))
  const shown = $derived(runs.filter((r) => inFilter(filter, r)).reverse()) // newest first
  const selected = $derived(selectedId ? (runs.find((r) => r.run_id === selectedId) ?? details?.run ?? null) : null)

  const EMPTY: Record<FilterId, string> = {
    running: 'Nothing is running.',
    needs: 'Nothing needs you.',
    finished: 'Nothing has finished yet.',
    all: 'No activity yet.',
  }

  // The duration of work that goes on counts up, once a second, while the drawer is open.
  const ticking = $derived(runs.some(isGoing))
  $effect(() => {
    if (!ticking) return
    now = Date.now()
    const timer = setInterval(() => (now = Date.now()), 1000)
    return () => clearInterval(timer)
  })

  // The history of the run that is open. The newest answer wins; the run's own news (it moved on, it
  // ended) fetches it again, and the answer replaces what is shown, in place.
  const sync = createViewSync<RunDetails>({
    fetch: () => api.get<RunDetails>(`/books/${encodeURIComponent(bookId)}/jobs/${encodeURIComponent(selectedId ?? '')}`),
    take: (next) => {
      details = next
      detailsError = null
    },
    fail: (e) => {
      detailsError =
        e instanceof ApiError && e.status === 404
          ? 'This run is no longer available.'
          : message(e, 'Could not load the history of this run.')
    },
  })
  $effect(() => {
    const run = selectedId ? runs.find((r) => r.run_id === selectedId) : null
    if (!selectedId) return
    void `${run?.seq}:${run?.state}:${run?.done}:${run?.failed}:${run?.unknown}`
    untrack(() => void sync.load())
  })

  async function select(id: string): Promise<void> {
    sync.answered() // an answer for another run is no longer wanted
    details = null
    detailsError = null
    selectedId = id
    await tick()
    backButton?.focus() // the row that was clicked is gone: the keys (Esc) stay with the drawer
  }

  async function back(): Promise<void> {
    const id = selectedId
    const run = runs.find((r) => r.run_id === id)
    selectedId = null
    sync.answered()
    // the run may have ended while it was open, and so be in another list than the one shown
    if (run && !inFilter(filter, run)) filter = groupOf(run)
    await tick()
    ;(region.querySelector<HTMLElement>(`[data-run="${id}"]`) ?? heading).focus()
  }

  function keydown(event: KeyboardEvent): void {
    if (event.key !== 'Escape' || event.defaultPrevented) return
    event.preventDefault()
    if (selectedId) void back()
    else onclose()
  }

  const overlay = () => window.matchMedia?.(OVERLAY_QUERY).matches ?? false

  /** An item's "Open": to its picture or card. Where the address already says so, the step is left
   * for a moment first, so that it takes the focus anew (the picture may have been closed since).
   * Over a narrow window the drawer covers the step, so it closes to let the picture be seen. */
  function open(event: MouseEvent, item: RunItem & { open: NonNullable<RunItem['open']> }): void {
    const href = openHref(bookId, item.open)
    if (window.location.hash === href) {
      event.preventDefault()
      const route = parseRoute(href)
      if (route.name === 'book') {
        navigate({ ...route, focus: undefined }, true)
        setTimeout(() => navigate(route, true))
      }
    }
    if (overlay()) onclose()
  }

  onMount(() => {
    const before = document.activeElement as HTMLElement | null
    if (takeFocus) heading.focus()
    return () => {
      if (before?.isConnected) before.focus()
    }
  })

  const tone = (run: JobRun) => (run.state === 'failed' || run.state === 'unknown' || hasUnclear(run) ? 'attention' : run.state === 'complete' ? 'done' : '')
  const ICONS: Record<JobRun['state'], string> = { pending: '○', running: '●', paused: '⏸', cancelled: '⊘', complete: '✓', failed: '✕', unknown: '!' }
  const ITEM_ICONS: Record<RunItem['state'], string> = { complete: '✓', failed: '✕', unknown: '!', pending: '○', running: '●', cancelled: '⊘' }
  const wordOf = (run: JobRun) => (hasUnclear(run) && run.state !== 'unknown' ? 'Needs your review' : (RUN_WORDS[run.state] ?? run.state))
</script>

{#snippet buttons(run: JobRun)}
  {#if isGoing(run)}
    {#if run.state === 'paused'}
      <button type="button" class="btn small" onclick={() => onaction('resume', run.run_id)}>Resume</button>
    {:else}
      <button type="button" class="btn small" onclick={() => onaction('pause', run.run_id)}>Pause</button>
    {/if}
    <button type="button" class="btn small danger" onclick={() => onaction('cancel', run.run_id)}>Cancel</button>
  {/if}
  {#if hasUnclear(run)}
    <button type="button" class="btn small" onclick={() => onaction('retry-unknown', run.run_id)}>Try again</button>
  {/if}
{/snippet}

{#snippet stateWord(run: JobRun)}
  <span class="state {tone(run)}"><span aria-hidden="true">{ICONS[run.state]}</span> {wordOf(run)}</span>
{/snippet}

<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
<aside bind:this={region} class="drawer" aria-label="Activity" onkeydown={keydown}>
  <header class="head">
    <h2 bind:this={heading} tabindex="-1">Activity</h2>
    <button type="button" class="btn small quiet" aria-label="Close activity" onclick={onclose}>Close</button>
  </header>

  {#if !selected}
    <div class="filters" role="group" aria-label="Show runs">
      {#each FILTERS as f (f.id)}
        <button type="button" class="chip" aria-pressed={filter === f.id} onclick={() => (filter = f.id)}>{f.label} ({counts[f.id]})</button>
      {/each}
    </div>
    <div class="body">
      {#if shown.length === 0}
        <p class="muted empty">{EMPTY[filter]}</p>
      {:else}
        <ul class="runs" aria-label="Runs">
          {#each shown as run (run.run_id)}
            {@const took = durationOf(run, now)}
            <li class="row">
              <button type="button" class="row-main" data-run={run.run_id} onclick={() => select(run.run_id)}>
                <span class="top">{@render stateWord(run)}<strong class="label" title={run.label}>{run.label}</strong></span>
                <span class="meta">
                  {#if run.created_at}<time datetime={run.created_at}>{formatTime(run.created_at)}</time>{/if}
                  {#if took}<span>{took}</span>{/if}
                </span>
                <span class="progress">
                  <span class="track" aria-hidden="true"><span class="fill" style:width="{run.total ? Math.round((run.done / run.total) * 100) : 0}%"></span></span>
                  <span>{run.done} of {run.total}</span>
                </span>
              </button>
              {#if isGoing(run) || hasUnclear(run)}<div class="tools">{@render buttons(run)}</div>{/if}
              {#if run.error && !isGoing(run)}<p class="error why">{run.error}</p>{/if}
            </li>
          {/each}
        </ul>
      {/if}
    </div>
  {:else}
    {@const took = durationOf(selected, now)}
    <div class="body">
      <button type="button" bind:this={backButton} class="btn small quiet back" onclick={back}>‹ All runs</button>
      <div class="title">
        <h3>{selected.label}</h3>
        {@render stateWord(selected)}
      </div>
      <dl class="facts">
        {#if selected.created_at}<div><dt>Started</dt><dd><time datetime={selected.created_at}>{formatTime(selected.created_at)}</time></dd></div>{/if}
        {#if took}<div><dt>{isGoing(selected) ? 'Running for' : 'Took'}</dt><dd>{took}</dd></div>{/if}
        {#if selected.limit}<div><dt>Used</dt><dd>{selected.requests ?? 0} of {selected.limit} requests</dd></div>{/if}
      </dl>
      {#if isGoing(selected) || hasUnclear(selected)}<div class="tools">{@render buttons(selected)}</div>{/if}
      {#if selected.error && !isGoing(selected) && !details}<p class="error">{selected.error}</p>{/if}

      {#if detailsError}
        <p class="error" role="alert">{detailsError}</p>
      {:else if !details}
        <p class="muted" role="status">Loading…</p>
      {:else}
        <h4>History</h4>
        <ol class="timeline" aria-label="Timeline">
          {#each details.timeline as entry, i (i)}
            <li class={entry.kind}>
              <span class="when">{#if entry.at}<time datetime={entry.at}>{formatTime(entry.at)}</time>{/if}</span>
              <span class="what">{entry.text}</span>
            </li>
          {/each}
        </ol>
        <h4>Items</h4>
        <ul class="items" aria-label="Items">
          {#each details.items as item (item.index)}
            <li class="item {item.state}">
              <span class="name">{item.label}</span>
              <span class="item-state"><span aria-hidden="true">{ITEM_ICONS[item.state]}</span> {ITEM_WORDS[item.state]}</span>
              {#if item.open}
                {@const target = { ...item, open: item.open }}
                <a class="btn small open" href={openHref(bookId, item.open)} aria-label="Open {item.label}" onclick={(e) => open(e, target)}>Open</a>
              {/if}
              {#if item.state === 'failed' && item.error}<span class="error why">{item.error}</span>{/if}
            </li>
          {/each}
        </ul>
      {/if}
    </div>
  {/if}
</aside>

<style>
  .drawer {
    display: flex;
    flex-direction: column;
    height: 100%;
    min-height: 0;
    background: var(--surface);
    border-left: 1px solid var(--line-strong);
    font-size: 0.9rem;
  }
  .head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.5rem;
    padding: 0.7rem 1rem 0.5rem;
  }
  .head h2:focus {
    outline: none; /* it only receives the focus when the drawer opens, to say where it is */
  }
  .filters {
    display: flex;
    flex-wrap: wrap;
    gap: 0.35rem;
    padding: 0 1rem 0.6rem;
    border-bottom: 1px solid var(--line);
  }
  .chip {
    padding: 0.2rem 0.65rem;
    border: 1px solid var(--input-border);
    border-radius: 999px;
    background: var(--surface);
    color: var(--ink);
    font-size: 0.85rem;
    cursor: pointer;
  }
  .chip:hover {
    background: var(--surface-2);
  }
  .chip[aria-pressed='true'] {
    background: var(--accent);
    border-color: var(--accent);
    color: var(--accent-ink);
  }
  .body {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    padding: 0.75rem 1rem 1rem;
    display: grid;
    align-content: start;
    gap: 0.6rem;
  }
  .empty {
    margin: 0;
  }
  .runs,
  .items,
  .timeline {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 0.5rem;
  }
  .row {
    border: 1px solid var(--line-strong);
    border-radius: var(--radius-sm);
    background: var(--surface);
    display: grid;
    gap: 0.3rem;
    padding-bottom: 0.4rem;
  }
  .row-main {
    display: grid;
    gap: 0.25rem;
    width: 100%;
    padding: 0.55rem 0.7rem 0.15rem;
    border: 0;
    border-radius: var(--radius-sm);
    background: transparent;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
  }
  .row-main:hover {
    background: var(--surface-2);
  }
  .top {
    display: flex;
    gap: 0.5rem;
    align-items: baseline;
    min-width: 0;
  }
  .label {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .meta {
    display: flex;
    gap: 0.75rem;
    color: var(--ink-2);
    font-size: 0.85rem;
  }
  .progress {
    display: flex;
    gap: 0.6rem;
    align-items: center;
    color: var(--ink-2);
    font-size: 0.85rem;
  }
  .track {
    flex: 1;
    max-width: 10rem;
    height: 0.4rem;
    border-radius: 999px;
    background: var(--line-strong);
    overflow: hidden;
  }
  .fill {
    display: block;
    height: 100%;
    background: var(--accent);
  }
  .tools {
    display: flex;
    flex-wrap: wrap;
    gap: 0.4rem;
    padding-inline: 0.7rem;
  }
  .body > .tools {
    padding-inline: 0;
  }
  .state {
    font-size: 0.8rem;
    font-weight: 650;
    color: var(--ink-2);
    white-space: nowrap;
  }
  .state.done {
    color: var(--done);
  }
  .state.attention {
    color: var(--attention);
  }
  .error {
    color: var(--danger);
  }
  .why {
    margin: 0;
    padding-inline: 0.7rem;
    font-size: 0.85rem;
  }
  .back {
    justify-self: start;
    margin-left: -0.6rem;
  }
  .title {
    display: flex;
    gap: 0.6rem;
    align-items: baseline;
    flex-wrap: wrap;
  }
  .facts {
    margin: 0;
    display: grid;
    gap: 0.15rem;
  }
  .facts div {
    display: flex;
    gap: 0.5rem;
  }
  .facts dt {
    width: 6rem;
    color: var(--ink-2);
  }
  .facts dd {
    margin: 0;
  }
  h4 {
    margin: 0.4rem 0 0;
    font-size: 0.8rem;
    letter-spacing: 0.04em;
    text-transform: uppercase;
    color: var(--ink-2);
  }
  .timeline li {
    display: grid;
    grid-template-columns: 3rem 1fr;
    gap: 0.5rem;
  }
  .timeline .when {
    color: var(--ink-2);
    font-variant-numeric: tabular-nums;
  }
  .timeline .failed .what {
    color: var(--danger);
  }
  .item {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.25rem 0.6rem;
    padding: 0.4rem 0;
    border-bottom: 1px solid var(--line);
  }
  .item .name {
    flex: 1 1 8rem;
    min-width: 0;
  }
  .item-state {
    color: var(--ink-2);
    font-size: 0.85rem;
  }
  .item.failed .item-state {
    color: var(--danger);
  }
  .item.unknown .item-state {
    color: var(--attention);
  }
  .item.complete .item-state {
    color: var(--done);
  }
  .item .why {
    flex-basis: 100%;
    padding: 0;
  }
</style>
