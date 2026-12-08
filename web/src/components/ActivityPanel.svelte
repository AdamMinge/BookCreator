<script lang="ts">
  import { onDestroy } from 'svelte'
  import { endNotice, isGoing, isLive, needsYou, runWord, waitNote } from '../lib/activity'
  import type { JobAction, JobRun } from '../lib/types'
  import RunActions from './RunActions.svelte'

  // The one-line bar under every step: what runs now and how far it is, and, for a few seconds when a
  // run ends, a word about it. The runs' history is in the activity drawer, which the button opens.
  let {
    runs,
    onaction,
    error = null,
    open = false,
    ontoggle,
    onnotice,
  }: {
    runs: JobRun[]
    onaction: (action: JobAction, runId: string) => void
    error?: string | null
    /** The drawer is open (the button then hides it). */
    open?: boolean
    ontoggle?: () => void
    /** Told when the notice of a run that ended appears (its words) and when it goes (null): the
     * drawer shows it where it covers this bar. */
    onnotice?: (text: string | null) => void
  } = $props()

  const NOTICE_MS = 6000

  // A run that was going and has ended is told once, here. Runs already over when the bar appears
  // are not news.
  let notice = $state<string | null>(null)
  let timer: ReturnType<typeof setTimeout> | undefined
  const setNotice = (text: string | null) => {
    notice = text
    onnotice?.(text)
  }
  const before = new Map<string, boolean>()
  $effect(() => {
    for (const run of runs) {
      const was = before.get(run.run_id)
      before.set(run.run_id, isGoing(run))
      const text = was && !isGoing(run) ? endNotice(run) : null
      if (text) {
        setNotice(text)
        clearTimeout(timer)
        timer = setTimeout(() => setNotice(null), NOTICE_MS)
      }
    }
  })
  onDestroy(() => clearTimeout(timer))

  // What the bar is about: what runs now, else what is waiting for the author.
  const lead = $derived(
    runs.find((r) => r.state === 'running') ??
      runs.find((r) => r.state === 'pending') ??
      runs.find((r) => r.state === 'paused') ??
      runs.findLast(needsYou) ??
      null,
  )
  const others = $derived(runs.filter((r) => r !== lead && (isGoing(r) || needsYou(r))).length)
</script>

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
          {#if waitNote(lead)}<span class="muted current">{waitNote(lead)}</span>
          {:else if lead.current && isLive(lead)}<span class="muted current">{lead.current}</span>{/if}
        {:else}
          <span class="badge" class:attention={needsYou(lead)}>{runWord(lead)}</span>
          {#if lead.error}<span class="error current">{lead.error}</span>{/if}
        {/if}
        {#if others > 0}<span class="muted">{' · '}{others} more</span>{/if}
      {:else}
        <span class="muted">Nothing is running.</span>
      {/if}
    </p>
    <!-- not while the notice has the bar: the buttons would act on a run that is not named now -->
    {#if lead && !notice}<span class="tools"><RunActions run={lead} {onaction} /></span>{/if}
    <button type="button" class="btn small quiet toggle" aria-expanded={open} onclick={() => ontoggle?.()}>
      {open ? 'Hide activity' : 'Show activity'}
    </button>
  </div>
  {#if error && !open}<p class="error alert" role="alert">{error}</p>{/if}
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
    position: relative;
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
    color: var(--text);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  /* empty, it stays in the page for a screen reader to find (a live region that appears with its
     text is often not read), but takes no room in the line */
  .notice:empty {
    position: absolute;
    width: 1px;
    height: 1px;
    margin: -1px;
    overflow: hidden;
    clip-path: inset(50%);
  }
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
  }
  .error {
    color: var(--tone-bad-fg);
  }
  .alert {
    margin: 0;
    padding-bottom: 0.5rem;
    font-size: 0.9rem;
  }
</style>
