<script lang="ts">
  import { fileUrl } from '../lib/files'
  import type { IllustrationInfo } from '../lib/types'

  let { bookId, items }: { bookId: string; items: IllustrationInfo[] } = $props()
</script>

<section class="continuity" aria-label="Continuity view">
  <p class="muted">Every chosen picture in the order of the book. Look for characters that change from page to page.</p>
  <ul aria-label="Chosen pictures in reading order">
    {#each items as item (item.id)}
      <li aria-label={item.name} class:status-stale={item.status === 'stale'}>
        <div class="frame" style:aspect-ratio={Math.min(Math.max(item.aspect_ratio, 0.6), 1.8)}>
          {#if item.selected}
            <img src={fileUrl(bookId, item.selected.path, 512)} alt={item.name} loading="lazy" />
          {:else}
            <span class="muted">Not chosen yet</span>
          {/if}
        </div>
        <span class="name">{item.name}</span>
        {#if item.status === 'stale'}<span class="badge stale">Out of date</span>{/if}
      </li>
    {/each}
  </ul>
</section>

<style>
  .continuity {
    display: grid;
    gap: 0.6rem;
  }
  p {
    margin: 0;
  }
  ul {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(11rem, 1fr));
    gap: 0.75rem;
  }
  li {
    display: grid;
    gap: 0.3rem;
    align-content: start;
  }
  .frame {
    background: var(--surface-2);
    border-radius: var(--radius-sm);
    overflow: hidden;
    display: grid;
    place-items: center;
    text-align: center;
    font-size: 0.85rem;
  }
  img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .name {
    font-weight: 600;
    font-size: 0.9rem;
  }
</style>
