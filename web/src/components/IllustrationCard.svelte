<script lang="ts">
  import { fileUrl } from '../lib/files'
  import type { IllustrationInfo } from '../lib/types'
  import CheckBadge from './CheckBadge.svelte'

  let {
    bookId,
    info,
    open = false,
    making = false,
    onopen,
  }: {
    bookId: string
    info: IllustrationInfo
    /** The review shows this picture now. */
    open?: boolean
    /** A run that is still going makes it (or more versions of it). */
    making?: boolean
    onopen: (id: string) => void
  } = $props()

  const STRIP = 4
  const versions = $derived(info.versions ?? [])
  const badge = $derived(
    making
      ? { text: 'Making…', kind: 'attention' }
      : info.status === 'fresh'
        ? { text: 'Chosen', kind: 'done' }
        : info.status === 'accepted'
          ? { text: 'Accepted as is', kind: '' }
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
    {:else if versions.length > 0}
      <!-- nothing chosen yet: the versions side by side, so the choice can be seen coming -->
      <ul class="strip" style:--n={Math.min(versions.length, STRIP)}>
        {#each versions.slice(0, STRIP) as version, i (version.id)}
          <li><img src={fileUrl(bookId, version.path, 128)} alt="{info.name}, version {i + 1}" loading="lazy" /></li>
        {/each}
      </ul>
      {#if versions.length > STRIP}<span class="more">+{versions.length - STRIP}</span>{/if}
    {:else}
      <span class="blank muted" aria-hidden="true">{making ? 'Being made…' : 'No picture yet'}</span>
    {/if}
  </div>
  <div class="meta">
    <strong>{info.name}</strong>
    <span class="badge {badge.kind}">{badge.text}</span>
  </div>
  {#if info.selected?.check}<div class="checked"><CheckBadge check={info.selected.check} /></div>{/if}
  <p class="muted small">
    {info.candidate_count === 1 ? '1 version' : `${info.candidate_count} versions`}{#if info.pilot}{' · '}Pilot{/if}
  </p>
  <button type="button" class="btn small" aria-label="Open {info.name}" aria-haspopup="dialog" onclick={() => onopen(info.id)}>Open</button>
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
    position: relative;
    background: var(--surface-2);
    border-radius: var(--radius-sm);
    overflow: hidden;
    display: grid;
    place-items: center;
  }
  .frame > img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .strip {
    list-style: none;
    margin: 0;
    padding: 0.25rem;
    width: 100%;
    height: 100%;
    display: grid;
    grid-template-columns: repeat(min(var(--n), 2), 1fr);
    grid-auto-rows: 1fr;
    gap: 0.25rem;
  }
  .strip li {
    min-height: 0;
  }
  .strip img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    border-radius: 4px;
  }
  .more {
    position: absolute;
    right: 0.4rem;
    bottom: 0.4rem;
    padding: 0 0.4rem;
    border-radius: 999px;
    background: var(--surface);
    font-size: 0.8rem;
    font-weight: 600;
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
