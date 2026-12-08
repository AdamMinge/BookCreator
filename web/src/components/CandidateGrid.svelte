<script lang="ts">
  import { fileUrl } from '../lib/files'
  import type { CandidateInfo } from '../lib/types'
  import CheckBadge from './CheckBadge.svelte'
  import CompareView from './CompareView.svelte'

  let {
    bookId,
    candidates,
    selectedId,
    label,
    onselect,
    disabled = false,
    size = 192,
    notices = {},
    staleBadges = true,
  }: {
    bookId: string
    candidates: CandidateInfo[]
    selectedId: string | null
    /** What one picture is called ("design", "face view"), for the buttons' names. */
    label: string
    onselect: (id: string) => void
    disabled?: boolean
    size?: number
    /** A short warning to show on a picture, by candidate id. */
    notices?: Record<string, string>
    /** Mark each out-of-date version. Off where the picture as a whole already says it is out of date. */
    staleBadges?: boolean
  } = $props()

  const MAX_COMPARE = 4
  // Comparing is a mode: off, each picture is only a picture to choose; on, each gets a box to
  // mark it for the side-by-side view.
  let picking = $state(false)
  let marked = $state<string[]>([])
  let comparing = $state(false)

  function compareMode(): void {
    picking = !picking
    if (!picking) marked = []
  }

  function toggle(id: string): void {
    marked = marked.includes(id) ? marked.filter((m) => m !== id) : marked.length < MAX_COMPARE ? [...marked, id] : marked
  }

  const compared = $derived(
    candidates
      .map((c, i) => ({ id: c.id, label: `${label} ${i + 1}`, src: fileUrl(bookId, c.path) }))
      .filter((c) => marked.includes(c.id)),
  )
</script>

{#if candidates.length === 0}
  <p class="muted empty">No {label}s yet.</p>
{:else}
  <ul class="grid" style:--size="{size}px">
    {#each candidates as candidate, i (candidate.id)}
      {@const chosen = candidate.id === selectedId}
      <li class="cell" class:chosen>
        <button
          type="button"
          class="pick"
          aria-pressed={chosen}
          aria-label="Choose {label} {i + 1}"
          {disabled}
          onclick={() => onselect(candidate.id)}
        >
          <img src={fileUrl(bookId, candidate.path, 256)} alt="{label} {i + 1}" loading="lazy" />
          {#if chosen}<span class="tick" aria-hidden="true">✓</span>{/if}
        </button>
        <div class="meta">
          {#if picking}
            <label class="mark">
              <input
                type="checkbox"
                checked={marked.includes(candidate.id)}
                disabled={!marked.includes(candidate.id) && marked.length >= MAX_COMPARE}
                onchange={() => toggle(candidate.id)}
              />
              Compare
            </label>
          {/if}
          {#if chosen}<span class="badge done">Chosen</span>{/if}
          {#if candidate.stale && staleBadges}<span class="badge stale" title="Made before the character changed">Out of date</span>{/if}
          <CheckBadge check={candidate.check} />
        </div>
        {#if notices[candidate.id]}<p class="notice">{notices[candidate.id]}</p>{/if}
      </li>
    {/each}
  </ul>
  {#if candidates.length >= 2}
    <div class="compare-tools">
      <button type="button" class="btn small quiet" onclick={compareMode}>{picking ? 'Stop comparing' : 'Compare…'}</button>
      {#if picking && marked.length < 2}<span class="muted hint">Mark 2 to {MAX_COMPARE} pictures.</span>{/if}
      {#if marked.length >= 2}
        <button type="button" class="btn small" onclick={() => (comparing = true)}>Compare {marked.length} side by side</button>
      {/if}
    </div>
  {/if}
{/if}

{#if comparing && compared.length >= 2}
  <CompareView items={compared} onclose={() => (comparing = false)} />
{/if}

<style>
  .grid {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(var(--size), 1fr));
    gap: 0.75rem;
  }
  .cell {
    display: grid;
    gap: 0.35rem;
    align-content: start;
  }
  .pick {
    position: relative;
    padding: 0;
    border: 3px solid transparent;
    border-radius: var(--radius-s);
    background: var(--surface-2);
    cursor: pointer;
    line-height: 0;
    overflow: hidden;
  }
  .pick:hover:not(:disabled) {
    border-color: var(--border-strong);
  }
  /* Chosen is a green frame with a tick on the corner, so it is not mistaken for the focus ring. */
  .chosen .pick {
    border-color: var(--tone-done-fg);
  }
  .tick {
    position: absolute;
    top: 0.4rem;
    right: 0.4rem;
    display: grid;
    place-items: center;
    width: 1.5rem;
    height: 1.5rem;
    border-radius: 50%;
    border: 1px solid var(--tone-done-border);
    background: var(--tone-done-bg);
    color: var(--tone-done-fg);
    font-size: 0.9rem;
    font-weight: 700;
    line-height: 1;
  }
  .pick:disabled {
    cursor: not-allowed;
  }
  img {
    width: 100%;
    aspect-ratio: 1;
    object-fit: contain;
  }
  .meta {
    display: flex;
    flex-wrap: wrap;
    gap: 0.4rem;
    align-items: center;
    font-size: 0.85rem;
  }
  .mark {
    display: inline-flex;
    gap: 0.3rem;
    align-items: center;
    color: var(--text-muted);
  }
  .meta .badge:not(.check-failed) {
    white-space: nowrap;
  }
  .compare-tools {
    display: flex;
    gap: 0.5rem;
    align-items: center;
    margin-top: 0.35rem;
  }
  .hint {
    font-size: 0.85rem;
  }
  .notice {
    margin: 0;
    font-size: 0.8rem;
    color: var(--tone-attention-fg);
  }
  .empty {
    margin: 0;
  }
</style>
