<script lang="ts">
  import { fileUrl } from '../lib/files'
  import type { IllustrationInfo } from '../lib/types'

  let {
    bookId,
    info,
    open = false,
    onopen,
  }: { bookId: string; info: IllustrationInfo; open?: boolean; onopen: (id: string) => void } = $props()

  const badge = $derived(
    info.status === 'fresh'
      ? { text: 'Chosen', kind: 'done' }
      : info.status === 'accepted'
        ? { text: 'Accepted as is', kind: 'done' }
        : info.status === 'stale'
          ? { text: 'Out of date', kind: 'stale' }
          : info.candidate_count > 0
            ? { text: 'Choose one', kind: 'attention' }
            : { text: 'Not made', kind: '' },
  )
</script>

<article class="card" class:open aria-label={info.name} data-focus="illustration/{info.id}" tabindex="-1">
  <div class="frame" style:aspect-ratio={Math.min(Math.max(info.aspect_ratio, 0.6), 1.8)}>
    {#if info.selected}
      <img src={fileUrl(bookId, info.selected.path, 256)} alt="{info.name}, the chosen version" loading="lazy" />
    {:else}
      <span class="blank muted" aria-hidden="true">No picture yet</span>
    {/if}
  </div>
  <div class="meta">
    <strong>{info.name}</strong>
    <span class="badge {badge.kind}">{badge.text}</span>
  </div>
  <p class="muted small">
    {info.candidate_count === 1 ? '1 version' : `${info.candidate_count} versions`}{#if info.pilot}{' · '}Pilot{/if}
  </p>
  <button type="button" class="btn small" aria-label="Open {info.name}" aria-expanded={open} onclick={() => onopen(info.id)}>
    {open ? 'Close' : 'Open'}
  </button>
</article>

<style>
  .card {
    padding: 0.7rem;
    display: grid;
    gap: 0.45rem;
    align-content: start;
  }
  .card.open {
    outline: 2px solid var(--accent);
  }
  .frame {
    background: var(--surface-2);
    border-radius: var(--radius-sm);
    overflow: hidden;
    display: grid;
    place-items: center;
  }
  img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .blank {
    font-size: 0.85rem;
    padding: 1.5rem 0;
  }
  .meta {
    display: flex;
    gap: 0.5rem;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
  }
  p {
    margin: 0;
  }
  .small {
    font-size: 0.85rem;
  }
</style>
