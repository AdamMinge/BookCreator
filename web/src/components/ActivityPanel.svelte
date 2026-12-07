<script lang="ts">
  import { SvelteSet } from 'svelte/reactivity'
  import type { JobAction, JobRun } from '../lib/types'

  let {
    runs,
    onaction,
    error = null,
    open = $bindable(false),
  }: {
    runs: JobRun[]
    onaction: (action: JobAction, runId: string) => void
    error?: string | null
    /** The list of runs is shown under the one-line bar. */
    open?: boolean
  } = $props()

  const live = (run: JobRun) => run.state === 'running' || run.state === 'pending'
  const going = (run: JobRun) => live(run) || run.state === 'paused'
  const unclear = (run: JobRun) => (run.unknown ?? 0) > 0 && !live(run)
  const ended = (run: JobRun) => run.state === 'complete' || run.state === 'cancelled'
  const STATE_WORDS: Record<string, string> = {
    pending: 'Waiting',
    running: 'Running',
    paused: 'Paused',
    cancelled: 'Cancelled',
    complete: 'Finished',
    failed: 'Failed',
    unknown: 'Needs your review',
  }

  // Runs seen going while this book is open. One of them that finishes stays in view; a run that
  // had finished before (in another step, an hour ago) waits behind the "N finished" toggle.
  const seen = new SvelteSet<string>()
  $effect.pre(() => {
    for (const run of runs) if (going(run)) seen.add(run.run_id)
  })
  let showFinished = $state(false)

  const older = $derived(runs.filter((r) => ended(r) && !seen.has(r.run_id) && !unclear(r)))
  const shown = $derived(runs.filter((r) => !older.includes(r)))
  // What the bar is about: what runs now, else what is waiting for the author, else what just ended.
  const lead = $derived(
    runs.find((r) => r.state === 'running') ??
      runs.find((r) => r.state === 'pending') ??
      runs.find((r) => r.state === 'paused') ??
      runs.findLast((r) => r.state === 'failed' || r.state === 'unknown' || unclear(r)) ??
      runs.findLast((r) => ended(r) && seen.has(r.run_id)) ??
      null,
  )
  const others = $derived(runs.filter((r) => r !== lead && (going(r) || r.state === 'failed' || unclear(r))).length)
</script>

{#snippet buttons(run: JobRun)}
  {#if going(run)}
    {#if run.state === 'paused'}
      <button type="button" class="btn small" onclick={() => onaction('resume', run.run_id)}>Resume</button>
    {:else}
      <button type="button" class="btn small" onclick={() => onaction('pause', run.run_id)}>Pause</button>
    {/if}
    <button type="button" class="btn small danger" onclick={() => onaction('cancel', run.run_id)}>Cancel</button>
  {/if}
  {#if unclear(run)}
    <button type="button" class="btn small" onclick={() => onaction('retry-unknown', run.run_id)}>Try again</button>
  {/if}
{/snippet}

{#snippet row(run: JobRun)}
  <li class="row" class:failed={run.state === 'failed'}>
    <strong class="label" title={run.label}>{run.label}</strong>
    <span class="badge" class:attention={run.state === 'failed' || run.state === 'unknown'}>{STATE_WORDS[run.state] ?? run.state}</span>
    <span class="progress">
      <progress max={Math.max(run.total, 1)} value={run.done} aria-label="{run.label} progress"></progress>
      <span>{run.done} of {run.total} done</span>
    </span>
    <span class="tools">{@render buttons(run)}</span>
    {#if run.current && going(run)}<span class="muted more">{run.current}</span>{/if}
    {#if run.error}<p class="error more">{run.error}</p>{/if}
    {#if unclear(run)}
      <p class="muted more">{run.unknown} may or may not have been made. Trying again may be charged again.</p>
    {/if}
  </li>
{/snippet}

<section class="activity" aria-label="Activity">
  <h2 class="visually-hidden">Activity</h2>
  <div class="bar">
    <p class="line" aria-live="polite">
      {#if lead}
        <strong>{lead.label}</strong>
        {#if going(lead)}
          <span>{lead.done} of {lead.total} done</span>
          {#if lead.state === 'paused'}<span class="badge">Paused</span>{/if}
          {#if lead.current}<span class="muted current">{lead.current}</span>{/if}
        {:else}
          <span class="badge" class:attention={lead.state === 'failed' || lead.state === 'unknown'}>{STATE_WORDS[lead.state] ?? lead.state}</span>
          {#if lead.error}<span class="error current">{lead.error}</span>{/if}
        {/if}
        {#if others > 0}<span class="muted">{' · '}{others} more</span>{/if}
      {:else}
        <span class="muted">Nothing is running.</span>
      {/if}
    </p>
    {#if lead && !open}<span class="tools">{@render buttons(lead)}</span>{/if}
    <button type="button" class="btn small quiet toggle" aria-expanded={open} onclick={() => (open = !open)}>
      {open ? 'Hide activity' : 'Show all activity'}
    </button>
  </div>
  {#if open}
    <div class="runs-wrap">
      <ul class="runs" aria-label="Runs">
        {#each shown as run (run.run_id)}{@render row(run)}{/each}
        {#if showFinished}
          {#each older as run (run.run_id)}{@render row(run)}{/each}
        {/if}
      </ul>
      {#if shown.length === 0 && !showFinished}<p class="muted empty">Nothing is running.</p>{/if}
      {#if older.length > 0}
        <button type="button" class="btn small quiet" aria-expanded={showFinished} onclick={() => (showFinished = !showFinished)}>
          {older.length} finished
        </button>
      {/if}
    </div>
  {/if}
  {#if error}<p class="error alert" role="alert">{error}</p>{/if}
</section>

<style>
  .activity {
    display: grid;
  }
  .bar {
    display: flex;
    align-items: center;
    gap: 0.75rem;
    padding: 0.35rem 1.25rem;
    min-height: 2.6rem;
    min-width: 0;
  }
  .line {
    flex: 1;
    min-width: 0;
    margin: 0;
    display: flex;
    align-items: center;
    gap: 0.6rem;
    white-space: nowrap;
    overflow: hidden;
    font-size: 0.9rem;
  }
  .current {
    overflow: hidden;
    text-overflow: ellipsis;
    min-width: 0;
  }
  .tools {
    display: flex;
    gap: 0.4rem;
  }
  .runs-wrap {
    border-top: 1px solid var(--line);
    padding: 0.4rem 1.25rem 0.6rem;
    display: grid;
    gap: 0.4rem;
    justify-items: start;
  }
  .runs {
    list-style: none;
    margin: 0;
    padding: 0;
    width: 100%;
    max-height: 30vh;
    overflow-y: auto;
    display: grid;
    gap: 0.35rem;
  }
  /* Fixed columns: the label, the state, the progress and the buttons line up from row to row. */
  .row {
    display: grid;
    grid-template-columns: minmax(8rem, 16rem) 8.5rem minmax(10rem, 15rem) auto;
    gap: 0.25rem 1rem;
    align-items: center;
    font-size: 0.9rem;
  }
  .label {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .badge {
    justify-self: start;
  }
  .progress {
    display: flex;
    gap: 0.6rem;
    align-items: center;
  }
  progress {
    width: 6rem;
    accent-color: var(--accent);
  }
  .more {
    grid-column: 1 / -1;
    margin: 0;
    font-size: 0.85rem;
  }
  .empty {
    margin: 0;
    font-size: 0.9rem;
  }
  .error {
    color: var(--danger);
  }
  .alert {
    margin: 0;
    padding: 0 1.25rem 0.5rem;
    font-size: 0.9rem;
  }
</style>
