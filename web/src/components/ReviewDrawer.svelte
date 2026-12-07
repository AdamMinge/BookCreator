<script lang="ts">
  import { onMount } from 'svelte'
  import { SvelteSet } from 'svelte/reactivity'
  import type { BookPayload, Character, IllustrationInfo, IllustrationsView, JobRun } from '../lib/types'
  import IllustrationDetail from './IllustrationDetail.svelte'

  // Going through the pictures one by one: the picture's versions with the words printed with it,
  // Previous/Next, and "Choose & next", which goes on to the next picture that still needs a choice.
  // Keys: ← and → move, 1 to 9 choose that version, Enter is "Choose & next", Escape closes.
  let {
    bookId,
    items,
    openId = $bindable(),
    characters,
    readOnly,
    runs,
    onbook,
    onview,
    onchanged,
    onmore,
    onclose,
  }: {
    bookId: string
    /** Every picture, in reading order. */
    items: IllustrationInfo[]
    /** The picture shown. */
    openId: string | null
    characters: Character[]
    readOnly: boolean
    runs: JobRun[]
    onbook: (payload: BookPayload) => void
    onview: (view: IllustrationsView) => void
    onchanged: () => void
    onmore: (id: string) => void
    onclose: () => void
  } = $props()

  let drawer: HTMLDivElement
  let detail = $state<IllustrationDetail | undefined>()
  let notice = $state<string | null>(null)
  // Pictures chosen (or accepted) here: done, even before the list has caught up with it.
  const handled = new SvelteSet<string>()

  const index = $derived(Math.max(0, items.findIndex((i) => i.id === openId)))
  const current = $derived(items[index] as IllustrationInfo | undefined)

  const needsChoice = (i: IllustrationInfo) =>
    !handled.has(i.id) && ((i.status === 'missing' && i.candidate_count > 0) || i.status === 'stale')

  /** Save what is waiting in the picture shown (its description, who is in it). */
  export async function flush(): Promise<boolean> {
    return detail ? await detail.flush() : true
  }

  async function go(to: number): Promise<void> {
    if (to < 0 || to >= items.length || to === index) return
    if (!(await flush())) return // an edit that could not be saved stays in view, with its reason
    notice = null
    openId = items[to].id
  }

  /** "Choose & next": once this picture has a version chosen, on to the next that needs one. */
  async function chooseAndNext(): Promise<void> {
    if (!current) return
    if (!detail?.chosen() && current.status === 'missing') {
      notice = 'Choose a version first: click it, or press its number.'
      return
    }
    handled.add(current.id)
    const after = [...items.slice(index + 1), ...items.slice(0, index)]
    const next = after.find(needsChoice)
    if (!next) {
      notice = 'Every picture has a version chosen.'
      return
    }
    await go(items.indexOf(next))
  }

  const typing = (target: EventTarget | null) =>
    target instanceof HTMLElement &&
    (target.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName))

  function keydown(event: KeyboardEvent): void {
    if (event.key === 'Escape') {
      event.preventDefault()
      onclose()
      return
    }
    if (typing(event.target) || event.ctrlKey || event.metaKey || event.altKey) return
    if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      event.preventDefault()
      void go(index + (event.key === 'ArrowLeft' ? -1 : 1))
    } else if (/^[1-9]$/.test(event.key)) {
      event.preventDefault()
      notice = null
      void detail?.pick(Number(event.key))
    } else if (event.key === 'Enter') {
      const target = event.target as HTMLElement | null
      if (target && target !== drawer && ['BUTTON', 'A'].includes(target.tagName)) return // the button's own action
      event.preventDefault()
      void chooseAndNext()
    }
  }

  onMount(() => {
    const before = document.activeElement as HTMLElement | null
    drawer.focus()
    return () => before?.focus?.()
  })

  // The picture went away (the pages were planned again): nothing to review here any more.
  $effect(() => {
    if (!items.some((i) => i.id === openId)) onclose()
  })
</script>

<div class="scrim" role="presentation" onclick={onclose}></div>
<div
  bind:this={drawer}
  class="drawer"
  role="dialog"
  aria-modal="true"
  aria-label="Review pictures"
  tabindex="-1"
  onkeydown={keydown}
>
  <div class="bar">
    <button type="button" class="btn small" disabled={index === 0} onclick={() => go(index - 1)}>‹ Previous</button>
    <span class="where">{index + 1} of {items.length}</span>
    <button type="button" class="btn small" disabled={index >= items.length - 1} onclick={() => go(index + 1)}>Next ›</button>
    <span class="keys muted">← → move · 1–9 choose · Enter: next to choose · Esc: close</span>
    <button type="button" class="btn primary" disabled={readOnly} onclick={chooseAndNext}>Choose & next</button>
  </div>
  {#if notice}<p class="notice" role="status">{notice}</p>{/if}

  {#if current}
    <section class="page-text" aria-label="On the page">
      <h3>On the page</h3>
      {#if current.text}
        <p>{current.text}</p>
      {:else}
        <p class="muted">{current.kind === 'back_cover' ? 'The back cover has no story text.' : 'No text on this page.'}</p>
      {/if}
    </section>
    {#key current.id}
      <IllustrationDetail
        bind:this={detail}
        {bookId}
        info={current}
        {characters}
        {readOnly}
        {runs}
        {onbook}
        {onview}
        {onchanged}
        {onmore}
        {onclose}
        onhandled={(done) => {
          if (done) handled.add(current.id)
          else handled.delete(current.id)
        }}
      />
    {/key}
  {/if}
</div>

<style>
  .scrim {
    position: fixed;
    inset: 0;
    z-index: 40;
    background: rgb(31 36 48 / 35%);
  }
  .drawer {
    position: fixed;
    top: 0;
    right: 0;
    bottom: 0;
    z-index: 50;
    width: min(62rem, 94vw);
    overflow-y: auto;
    background: var(--bg);
    box-shadow: -8px 0 24px rgb(31 36 48 / 18%);
    padding: var(--space-4) var(--space-5) var(--space-5);
    display: grid;
    align-content: start;
    gap: var(--space-3);
  }
  .drawer:focus {
    outline: none;
  }
  .bar {
    display: flex;
    align-items: center;
    gap: var(--space-2);
    flex-wrap: wrap;
  }
  .where {
    font-weight: 600;
    min-width: 4.5rem;
    text-align: center;
  }
  .keys {
    flex: 1;
    font-size: 0.85rem;
    text-align: right;
  }
  .notice {
    margin: 0;
    padding: var(--space-2) var(--space-3);
    border-radius: var(--radius-sm);
    background: var(--surface-2);
  }
  .page-text {
    padding: var(--space-3) var(--space-4);
    border-left: 4px solid var(--accent-line);
    background: var(--surface);
    border-radius: var(--radius-sm);
  }
  .page-text h3 {
    margin: 0 0 var(--space-1);
    font-size: 0.85rem;
    color: var(--ink-2);
  }
  .page-text p {
    margin: 0;
    white-space: pre-line;
  }
</style>
