<script lang="ts">
  import type { RevisionInfo } from '../lib/types'

  let {
    revisions,
    label,
    disabled = false,
    onrestore,
  }: {
    revisions: RevisionInfo[]
    /** The list's name, for example "Draft history". */
    label: string
    disabled?: boolean
    onrestore: (rev: string) => void
  } = $props()

  function when(iso: string): string {
    const date = new Date(iso)
    return Number.isNaN(date.getTime()) ? iso : date.toLocaleString()
  }
</script>

<section class="history">
  <h2>{label}</h2>
  <p class="muted note">Every change is kept. Restoring one brings it back as the current version and keeps the newer ones too.</p>
  {#if revisions.length === 0}
    <p class="muted">Nothing here yet.</p>
  {:else}
    <ul aria-label={label}>
      {#each revisions as item (item.rev)}
        <li class:current={item.current}>
          <span class="when">{when(item.created_at)}</span>
          <span class="muted">{item.summary}</span>
          {#if item.current}<span class="badge done">Current</span>{/if}
          {#if item.approved}<span class="badge">Approved</span>{/if}
          {#if !item.current}
            <button
              type="button"
              class="btn small"
              aria-label="Restore the version from {when(item.created_at)}"
              {disabled}
              onclick={() => onrestore(item.rev)}
            >
              Restore
            </button>
          {/if}
        </li>
      {/each}
    </ul>
  {/if}
</section>

<style>
  .history {
    display: grid;
    gap: 0.5rem;
  }
  h2 {
    font-size: 1.05rem;
  }
  .note {
    font-size: 0.875rem;
  }
  ul {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 0.35rem;
    max-height: 16rem;
    overflow-y: auto;
  }
  li {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.4rem 0.75rem;
    padding: 0.4rem 0.7rem;
    border: 1px solid var(--border);
    border-radius: var(--radius-s);
    background: var(--surface);
  }
  li.current {
    border-color: var(--tone-done-fg);
  }
  .when {
    font-weight: 600;
  }
  li button {
    margin-left: auto;
  }
</style>
