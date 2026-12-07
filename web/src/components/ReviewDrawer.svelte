<script lang="ts">
  import { onMount, tick } from 'svelte'
  import { SvelteSet } from 'svelte/reactivity'
  import type { BookPayload, Character, IllustrationInfo, IllustrationsView, JobRun, Place } from '../lib/types'
  import IllustrationDetail from './IllustrationDetail.svelte'

  // Going through the pictures one by one: the picture's versions with the words printed with it,
  // Previous/Next, and "Choose & next", which goes on to the next picture that still needs a choice.
  // Keys: ← and → move, 1 to 9 choose that version, Enter is "Choose & next", Escape closes.
  let {
    bookId,
    items,
    openId = $bindable(),
    characters,
    places = [],
    staleBy = null,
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
    /** The book's places and things. */
    places?: Place[]
    /** Whose new look made which pictures out of date. */
    staleBy?: Record<string, string[]> | null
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
    // The picture shown is made anew: what had the focus in it is gone. The keys stay with the drawer.
    await tick()
    if (!drawer.contains(document.activeElement)) drawer.focus()
  }

  /** "Choose & next": on to the next picture that needs a choice. Only a real choice or an accept
   *  deals with a picture: an out-of-date one passed over stays out of date, and comes round again. */
  async function chooseAndNext(): Promise<void> {
    if (!current) return
    if (current.status === 'missing' && !handled.has(current.id)) {
      if (!detail?.chosen()) {
        notice = 'Choose a version first: click it, or press its number.'
        return
      }
      handled.add(current.id) // a version is chosen: the list has not caught up yet
    }
    const after = [...items.slice(index + 1), ...items.slice(0, index)]
    const next = after.find(needsChoice)
    if (next) {
      await go(items.indexOf(next))
      return
    }
    notice = needsChoice(current)
      ? 'This picture is still out of date: make new versions, or accept it as it is.'
      : 'Every picture has a version chosen.'
  }

  /** Tab goes round the drawer's own controls: the step behind it is out of reach while it is open. */
  function trapTab(event: KeyboardEvent): void {
    const items = [
      ...drawer.querySelectorAll<HTMLElement>(
        'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [href]',
      ),
    ]
    if (items.length === 0) return
    const first = items[0]
    const last = items[items.length - 1]
    const inside = drawer.contains(document.activeElement) && document.activeElement !== drawer
    if (event.shiftKey && (!inside || document.activeElement === first)) {
      event.preventDefault()
      last.focus()
    } else if (!event.shiftKey && (!inside || document.activeElement === last)) {
      event.preventDefault()
      first.focus()
    }
  }

  const typing = (target: EventTarget | null) =>
    target instanceof HTMLElement &&
    (target.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName) || target.getAttribute('role') === 'combobox')

  function keydown(event: KeyboardEvent): void {
    if (event.key === 'Escape') {
      event.preventDefault()
      onclose()
      return
    }
    if (event.key === 'Tab') {
      trapTab(event)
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
        {places}
        {staleBy}
        {readOnly}
        {runs}
        {onbook}
        {onview}
        {onchanged}
        {onmore}
        {onclose}
        onhandled={(id, done) => {
          if (done) handled.add(id)
          else handled.delete(id)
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
