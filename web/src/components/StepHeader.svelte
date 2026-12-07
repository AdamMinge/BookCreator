<script lang="ts">
  import type { Snippet } from 'svelte'

  // The top of every step: its title, what it is for, and what it keeps track of (saving, undo).
  let { title, intro, tools }: { title: string; intro?: Snippet; tools?: Snippet } = $props()
</script>

<header class="step-header">
  <div class="text">
    <h1>{title}</h1>
    {#if intro}<p class="muted intro">{@render intro()}</p>{/if}
  </div>
  {#if tools}<div class="tools">{@render tools()}</div>{/if}
</header>

<style>
  .step-header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: var(--space-4);
  }
  h1 {
    margin: 0 0 var(--space-1);
  }
  .intro {
    margin: 0;
    max-width: 48rem;
  }
  .tools {
    display: flex;
    align-items: center;
    gap: var(--space-2);
    flex-shrink: 0;
  }
</style>
