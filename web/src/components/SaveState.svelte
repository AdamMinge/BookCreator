<script lang="ts">
  import type { SaveState } from '../lib/autosave'

  let { state, message = null }: { state: SaveState; message?: string | null } = $props()

  const WORDS: Record<SaveState, string> = {
    saved: 'Saved',
    saving: 'Saving…',
    unsaved: 'Unsaved changes',
    error: 'Could not save',
  }
</script>

<span class="save-state {state}" role="status" aria-live="polite">
  <span class="dot" aria-hidden="true"></span>
  {WORDS[state]}{#if state === 'error' && message}<span class="why">: {message}</span>{/if}
</span>

<style>
  .save-state {
    display: inline-flex;
    align-items: baseline;
    gap: 0.45rem;
    font-size: 0.875rem;
    color: var(--text-muted);
  }
  .dot {
    width: 0.55rem;
    height: 0.55rem;
    border-radius: 50%;
    background: var(--tone-done-fg); /* dot */
    align-self: center;
  }
  .saving .dot {
    background: var(--accent); /* dot */
  }
  .unsaved .dot {
    background: var(--tone-attention-fg); /* dot */
  }
  .error {
    color: var(--tone-bad-fg);
  }
  .error .dot {
    background: var(--tone-bad-fg); /* dot */
  }
</style>
