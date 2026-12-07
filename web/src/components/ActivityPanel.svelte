<script lang="ts">
  import { onDestroy } from 'svelte'
  import { endNotice, hasUnclear, isGoing, RUN_WORDS } from '../lib/activity'
  import type { JobAction, JobRun } from '../lib/types'

  // The one-line bar under every step: what runs now and how far it is, and, for a few seconds when a
  // run ends, a word about it. The runs' history is in the activity drawer, which the button opens.
  let {
    runs,
    onaction,
    error = null,
    open = false,
    ontoggle,
  }: {
    runs: JobRun[]
    onaction: (action: JobAction, runId: string) => void
    error?: string | null
    /** The drawer is open (the button then hides it). */
    open?: boolean
    ontoggle?: () => void
  } = $props()

  const NOTICE_MS = 6000

  const live = (run: JobRun) => run.state === 'running' || run.state === 'pending'

  // A run that was going and has ended is told once, here. Runs already over when the bar appears
  // are not news.
  let notice = $state<string | null>(null)
  let timer: ReturnType<typeof setTimeout> | undefined
  const before = new Map<string, boolean>()
  $effect(() => {
    for (const run of runs) {
      const was = before.get(run.run_id)
      before.set(run.run_id, isGoing(run))
      const text = was && !isGoing(run) ? endNotice(run) : null
      if (text) {
        notice = text
        clearTimeout(timer)
        timer = setTimeout(() => (notice = null), NOTICE_MS)
      }
    }
  })
  onDestroy(() => clearTimeout(timer))

  // What the bar is about: what runs now, else what is waiting for the author.
  const lead = $derived(
    runs.find((r) => r.state === 'running') ??
      runs.find((r) => r.state === 'pending') ??
      runs.find((r) => r.state === 'paused') ??
      runs.findLast((r) => r.state === 'failed' || r.state === 'unknown' || hasUnclear(r)) ??
      null,
  )
  const others = $derived(runs.filter((r) => r !== lead && (isGoing(r) || r.state === 'failed' || hasUnclear(r))).length)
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

<section class="activity" aria-label="Activity summary">
  <div class="bar">
    <p class="notice" aria-live="polite" data-testid="activity-notice">{#if notice}{notice}{/if}</p>
    <p class="line" class:gone={!!notice} aria-live="polite">
      {#if notice}
        <!-- the notice has the bar for a moment -->
      {:else if lead}
        <strong>{lead.label}</strong>
        {#if isGoing(lead)}
          <span>{lead.done} of {lead.total} done</span>
          {#if lead.state === 'paused'}<span class="badge">Paused</span>{/if}
          {#if lead.current && live(lead)}<span class="muted current">{lead.current}</span>{/if}
        {:else}
          <span class="badge" class:attention={lead.state === 'failed' || lead.state === 'unknown'}>{RUN_WORDS[lead.state] ?? lead.state}</span>
          {#if lead.error}<span class="error current">{lead.error}</span>{/if}
        {/if}
        {#if others > 0}<span class="muted">{' · '}{others} more</span>{/if}
      {:else}
        <span class="muted">Nothing is running.</span>
      {/if}
    </p>
    {#if lead}<span class="tools">{@render buttons(lead)}</span>{/if}
    <button type="button" class="btn small quiet toggle" aria-expanded={open} onclick={() => ontoggle?.()}>
      {open ? 'Hide activity' : 'Show all activity'}
    </button>
  </div>
  {#if error}<p class="error alert" role="alert">{error}</p>{/if}
</section>

<style>
  .activity {
    display: grid;
  }
  /* The column that holds the bar gives it its sides: its text starts and its last button ends at
     the column's edges, like the step above. */
  .bar {
    display: flex;
    align-items: center;
    gap: 0.75rem;
    padding-block: 0.35rem;
    min-height: 2.6rem;
    min-width: 0;
  }
  .notice {
    flex: 1;
    min-width: 0;
    margin: 0;
    font-size: 0.9rem;
    font-weight: 650;
    color: var(--ink);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .notice:empty,
  .line.gone {
    display: none;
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
    container-type: inline-size;
  }
  .line > * {
    flex: none;
  }
  /* what gives way when the line is short does so with an ellipsis, never mid-word */
  .line > strong,
  .line > .current {
    flex: 0 1 auto;
    overflow: hidden;
    text-overflow: ellipsis;
    min-width: 0;
  }
  /* a stump of an error says nothing: the badge says it */
  @container (max-width: 34rem) {
    .current {
      display: none;
    }
  }
  /* the last button's text ends at the column's edge, not its padding and border */
  .toggle {
    margin-inline-end: calc(-0.6rem - 1px);
  }
  .tools {
    display: flex;
    gap: 0.4rem;
  }
  .error {
    color: var(--danger);
  }
  .alert {
    margin: 0;
    padding-bottom: 0.5rem;
    font-size: 0.9rem;
  }
</style>
