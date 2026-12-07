<script lang="ts">
  import { onMount } from 'svelte'
  import { api } from '../lib/api'

  // Development only: the server runs on fake text and image providers (see the README).
  let on = $state(false)

  onMount(async () => {
    try {
      on = (await api.get<{ test_mode?: boolean }>('/library')).test_mode === true
    } catch {
      // not being able to ask is not a reason to show a warning
    }
  })
</script>

{#if on}
  <div class="test-mode" role="status">Test mode: fake providers. Nothing here is real: text and pictures are made up.</div>
{/if}

<style>
  .test-mode {
    padding: 0.35rem 1.25rem;
    background: var(--test-soft);
    color: var(--test-ink);
    border-bottom: 1px solid var(--test-line);
    font-size: 0.9rem;
    font-weight: 600;
  }
</style>
