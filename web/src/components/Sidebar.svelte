<script lang="ts">
  import { STEPS, hrefFor } from '../lib/stores'
  import { STATUS_WORDS, stepInfo } from '../lib/steps'
  import type { BookPayload, Step, StepStatus } from '../lib/types'

  let {
    bookId,
    step,
    book,
    stepStatus = null,
  }: { bookId: string; step: Step; book: BookPayload; stepStatus?: StepStatus | null } = $props()
</script>

<nav class="sidebar" aria-label="Book steps">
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
          <span class="label">{item.label}</span>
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
  .sidebar {
    padding: 1rem 0.75rem;
  }
  ol {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 0.2rem;
  }
  a {
    display: grid;
    grid-template-columns: 1.75rem 1fr auto;
    align-items: center;
    gap: 0.6rem;
    padding: 0.55rem 0.65rem;
    border-radius: var(--radius-s);
    color: var(--text);
    text-decoration: none;
    font-weight: 550;
  }
  a:hover {
    background: var(--surface-2);
  }
  a.current {
    background: var(--accent-soft);
    color: var(--accent);
  }
  .icon {
    position: relative;
    display: grid;
    place-items: center;
    width: 1.75rem;
    height: 1.75rem;
    border-radius: 50%;
    font-size: 0.8rem;
    font-weight: 700;
    border: 2px solid var(--input-border);
    color: var(--text-muted);
    background: var(--surface);
  }
  /* Finished and approved: the number stays, a small tick sits on the corner. */
  .icon.done {
    border-color: var(--tone-done-fg);
    color: var(--tone-done-fg);
  }
  /* There is a draft, not approved: a half ring. */
  .icon.draft {
    border-color: var(--input-border);
    border-top-color: var(--text-muted);
    border-left-color: var(--text-muted);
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
    top: -0.35rem;
    right: -0.4rem;
    display: grid;
    place-items: center;
    width: 0.95rem;
    height: 0.95rem;
    border-radius: 50%;
    background: var(--tone-done-bg);
    color: var(--tone-done-fg);
    font-size: 0.6rem;
    line-height: 1;
    border: 1px solid var(--tone-done-border);
  }
  .tick.bang {
    background: var(--tone-attention-bg);
    color: var(--tone-attention-fg);
    border-color: var(--tone-attention-border);
  }

  /* Narrower windows: the same list, a little tighter, with the names still showing. */
  @media (max-width: 1100px) {
    a {
      gap: 0.45rem;
      padding: 0.55rem 0.5rem;
    }
  }
  /* Very narrow: numbers only; the title shows on hover and the name is still read aloud. */
  @media (max-width: 880px) {
    .label {
      position: absolute;
      width: 1px;
      height: 1px;
      overflow: hidden;
      clip-path: inset(50%);
    }
    a {
      grid-template-columns: 1.75rem auto;
      justify-content: center;
      padding: 0.55rem 0.4rem;
    }
  }
</style>
