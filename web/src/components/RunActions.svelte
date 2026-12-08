<script lang="ts">
  import { hasUnclear, isGoing, unclearNote } from '../lib/activity'
  import type { JobAction, JobRun } from '../lib/types'

  // What the author can do with a run: pause, resume, cancel, or try again the items that may not
  // have been made. The bar and the drawer share it, and so the warning that trying again may make
  // some of them twice.
  let {
    run,
    onaction,
    note = false,
  }: {
    run: JobRun
    onaction: (action: JobAction, runId: string) => void
    /** Show the warning as text under the buttons. Otherwise (a one-line bar) only the button has it,
     * as its description and its tooltip. */
    note?: boolean
  } = $props()

  const noteId = $props.id()
  const unclear = $derived(hasUnclear(run))
  const warning = $derived(unclearNote(run))
</script>

{#if isGoing(run) || unclear}
  <div class="actions" class:roomy={note}>
    {#if isGoing(run)}
      {#if run.state === 'paused'}
        <button type="button" class="btn small" onclick={() => onaction('resume', run.run_id)}>Resume</button>
      {:else}
        <button type="button" class="btn small" onclick={() => onaction('pause', run.run_id)}>Pause</button>
      {/if}
      <button type="button" class="btn small danger" onclick={() => onaction('cancel', run.run_id)}>Cancel</button>
    {/if}
    {#if unclear}
      <button
        type="button"
        class="btn small"
        aria-describedby="{noteId}-note"
        title={note ? undefined : warning}
        onclick={() => onaction('retry-unknown', run.run_id)}
      >Try again</button>
      <p id="{noteId}-note" class="note" class:visually-hidden={!note}>{warning}</p>
    {/if}
  </div>
{/if}

<style>
  .actions {
    display: flex;
    align-items: center;
    gap: 0.4rem;
  }
  .actions.roomy {
    flex-wrap: wrap;
  }
  .note {
    flex-basis: 100%;
    margin: 0;
    font-size: 0.85rem;
    color: var(--text-muted);
  }
  .note.visually-hidden {
    flex-basis: auto;
  }
</style>
