<script lang="ts">
  import { STEPS, hrefFor } from '../lib/stores'
  import { STATUS_WORDS, stepInfo } from '../lib/steps'
  import type { BookPayload, Step, StepStatus } from '../lib/types'

  // The book's steps, listed in the app sidebar. `compact` (the sidebar is a rail of icons): numbers only; the name
  // shows on hover and is still read aloud.
  let {
    bookId,
    step,
    book,
    stepStatus = null,
    compact = false,
  }: { bookId: string; step: Step; book: BookPayload; stepStatus?: StepStatus | null; compact?: boolean } = $props()
</script>

<nav class="sidebar" class:compact aria-label="Book steps">
  <ol>
    {#each STEPS as item, index (item.id)}
      {@const info = stepInfo(book, item.id, stepStatus)}
      <li>
        <a
          href={hrefFor({ name: 'book', id: bookId, step: item.id })}
          class:current={item.id === step}
          aria-current={item.id === step ? 'page' : undefined}
          title={item.label}
        >
          <span class="icon {info.status}" aria-hidden="true">
            {index + 1}
            {#if info.status === 'done'}<span class="tick">✓</span>{:else if info.status === 'attention'}<span class="tick bang">!</span>{/if}
          </span>
          <span class="label" class:visually-hidden={compact}>{item.label}</span>
          <span class="visually-hidden">{', ' + STATUS_WORDS[info.status]}</span>
          {#if info.stale > 0}
            <span class="badge stale">{info.stale}<span class="visually-hidden">{' stale'}</span></span>
          {/if}
        </a>
      </li>
    {/each}
  </ol>
</nav>

<style>
  ol {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 2px;
  }
  a {
    position: relative;
    display: grid;
    grid-template-columns: 24px 1fr auto;
    align-items: center;
    gap: var(--space-2);
    padding: 5px var(--space-2);
    border-radius: var(--radius-s);
    color: var(--text);
    text-decoration: none;
    transition: background-color var(--dur-fast) var(--ease);
  }
  a:hover {
    background: var(--hover-bg);
  }
  a.current {
    background: var(--selected-bg);
    box-shadow: var(--inset-hi), 0 0 0 1px var(--selected-border);
    font-weight: 650;
  }
  .compact a {
    grid-template-columns: 24px;
    justify-content: center;
    padding-inline: 0;
  }
  .compact .badge {
    position: absolute;
    top: -2px;
    right: 2px;
    padding: 0 5px;
    line-height: 1.4;
  }
  .icon {
    position: relative;
    display: grid;
    place-items: center;
    width: 24px;
    height: 24px;
    border-radius: 50%;
    font-size: var(--text-xs);
    font-weight: 700;
    font-variant-numeric: tabular-nums;
    border: 2px solid var(--input-border);
    color: var(--text-muted);
    background: var(--surface);
  }
  /* You are here: the accent ring and its soft glow. */
  .current .icon {
    border-color: var(--accent);
    color: var(--accent);
    box-shadow: 0 0 0 3px var(--accent-ring);
  }
  /* Finished and approved: the number stays, a small tick sits on the corner. */
  .icon.done {
    border-color: var(--tone-done-fg);
    color: var(--tone-done-fg);
  }
  /* There is a draft, not approved: a half ring. */
  .icon.draft {
    border-color: var(--input-border);
    border-top-color: var(--text);
    border-left-color: var(--text);
    color: var(--text);
  }
  .icon.attention {
    background: var(--tone-attention-bg);
    border-color: var(--tone-attention-fg);
    color: var(--tone-attention-fg);
  }
  /* A step that may be skipped: a dashed ring. */
  .icon.optional {
    border-style: dashed;
  }
  .tick {
    position: absolute;
    top: -6px;
    right: -7px;
    display: grid;
    place-items: center;
    width: 14px;
    height: 14px;
    border-radius: 50%;
    background: var(--tone-done-bg);
    color: var(--tone-done-fg);
    font-size: 9px;
    line-height: 1;
    border: 1px solid var(--tone-done-border);
  }
  .tick.bang {
    background: var(--tone-attention-bg);
    color: var(--tone-attention-fg);
    border-color: var(--tone-attention-border);
  }
</style>
