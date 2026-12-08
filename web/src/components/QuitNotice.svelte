<script lang="ts">
  let { mode }: { mode: 'finish' | 'cancel' } = $props()
</script>

<div class="overlay">
  <div class="notice" role="status" aria-live="polite">
    {#if mode === 'finish'}
      <strong>Finishing the current item…</strong>
      <p>BookCreator closes as soon as it is done. The rest is kept, and you can resume it next time.</p>
    {:else}
      <strong>Stopping the work…</strong>
      <p>BookCreator is closing. What is already done is kept.</p>
    {/if}
  </div>
</div>

<style>
  .overlay {
    position: fixed;
    inset: 0;
    display: grid;
    place-items: center;
    background: var(--backdrop);
    z-index: 100;
  }
  .notice {
    background: var(--surface);
    border-radius: var(--radius-s);
    padding: 1.25rem 1.5rem;
    max-width: 28rem;
    display: grid;
    gap: 0.5rem;
  }
  p {
    margin: 0;
    color: var(--text-muted);
  }
</style>
