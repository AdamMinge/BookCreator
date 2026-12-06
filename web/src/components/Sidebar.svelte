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
            {#if info.status === 'done'}✓{:else if info.status === 'attention'}!{:else}{index + 1}{/if}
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
    border-radius: var(--radius-sm);
    color: var(--ink);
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
    display: grid;
    place-items: center;
    width: 1.75rem;
    height: 1.75rem;
    border-radius: 50%;
    font-size: 0.8rem;
    font-weight: 700;
    border: 2px solid var(--line-strong);
    color: var(--ink-3);
    background: var(--surface);
  }
  .icon.done {
    background: var(--done);
    border-color: var(--done);
    color: #fff;
  }
  .icon.attention {
    background: var(--attention-soft);
    border-color: var(--attention);
    color: var(--attention);
  }

  /* Narrow windows: icons only; the title shows on hover and the name is still read aloud. */
  @media (max-width: 1100px) {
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
