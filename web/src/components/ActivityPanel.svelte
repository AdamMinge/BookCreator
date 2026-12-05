<script lang="ts">
  import type { JobRun } from '../lib/types'

  let {
    runs,
    onaction,
    error = null,
  }: {
    runs: JobRun[]
    onaction: (action: 'pause' | 'resume' | 'cancel') => void
    error?: string | null
  } = $props()

  const live = (run: JobRun) => run.state === 'running' || run.state === 'pending'
  const open = (run: JobRun) => live(run) || run.state === 'paused'
  const STATE_WORDS: Record<string, string> = {
    pending: 'Waiting',
    running: 'Running',
    paused: 'Paused',
    cancelled: 'Cancelled',
    complete: 'Finished',
    failed: 'Failed',
    unknown: 'Needs your review',
  }
</script>

<section class="activity" aria-label="Activity">
  <h2 class="visually-hidden">Activity</h2>
  {#if runs.length === 0}
    <p class="muted empty">Nothing is running.</p>
  {/if}
  {#each runs as run (run.run_id)}
    <div class="run" class:failed={run.state === 'failed'}>
      <div class="title">
        <strong>{run.label}</strong>
        <span class="badge" class:attention={run.state === 'failed' || run.state === 'unknown'}>
          {STATE_WORDS[run.state] ?? run.state}
        </span>
      </div>
      <div class="progress">
        <progress max={Math.max(run.total, 1)} value={run.done} aria-label="{run.label} progress"></progress>
        <span>{run.done} of {run.total} done</span>
        {#if run.current}<span class="muted current">{run.current}</span>{/if}
      </div>
      {#if run.error}<p class="error">{run.error}</p>{/if}
      {#if open(run)}
        <div class="buttons">
          {#if run.state === 'paused'}
            <button type="button" class="btn small" onclick={() => onaction('resume')}>Resume</button>
          {:else}
            <button type="button" class="btn small" onclick={() => onaction('pause')}>Pause</button>
          {/if}
          <button type="button" class="btn small danger" onclick={() => onaction('cancel')}>Cancel</button>
        </div>
      {/if}
    </div>
  {/each}
  {#if error}<p class="error" role="alert">{error}</p>{/if}
</section>

<style>
  .activity {
    display: flex;
    flex-wrap: wrap;
    gap: 0.75rem 1.5rem;
    align-items: center;
    padding: 0.6rem 1.25rem;
    min-height: 3rem;
  }
  .empty {
    font-size: 0.9rem;
  }
  .run {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.5rem 1rem;
  }
  .title {
    display: flex;
    gap: 0.5rem;
    align-items: center;
  }
  .progress {
    display: flex;
    gap: 0.6rem;
    align-items: center;
    font-size: 0.9rem;
  }
  progress {
    width: 9rem;
    accent-color: var(--accent);
  }
  .current {
    max-width: 16rem;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .buttons {
    display: flex;
    gap: 0.4rem;
  }
  .error {
    color: var(--danger);
    font-size: 0.9rem;
  }
</style>
