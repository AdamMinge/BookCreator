<script lang="ts">
  import { onDestroy, tick } from 'svelte'
  import type { SelectOption } from '../lib/types'

  // A dropdown drawn by the page itself. A native select list opens as a separate popup window in Qt
  // WebEngine; on Wayland that window ignores the display scale (tiny items) and closes on mouse
  // release. This is the WAI-ARIA "select-only combobox": a button that holds the focus and names
  // the highlighted option with aria-activedescendant, and a listbox of options.
  let {
    id,
    value = $bindable(),
    options = [],
    invalid = false,
    describedby = undefined,
    disabled = false,
    searchable = false,
    placeholder = '',
    ariaLabel = undefined,
    compact = false,
    onchange = undefined,
  }: {
    /** The button's id: an external `<label for={id}>` names the control. */
    id: string
    value: string
    options?: SelectOption[]
    invalid?: boolean
    describedby?: string
    disabled?: boolean
    /** A text box at the top of the list filters it by name. */
    searchable?: boolean
    /** Shown when no option matches the value. */
    placeholder?: string
    /** For a control with no visible label. */
    ariaLabel?: string
    /** A small trigger that is as wide as its text (inside a line of other things). */
    compact?: boolean
    /** Called once with the new value after the author chose a different option. */
    onchange?: (value: string) => void
  } = $props()

  type Row = { option: SelectOption; index: number }

  let open = $state(false)
  let active = $state(-1)
  let query = $state('')
  let popupStyle = $state('')
  let placement = $state<'below' | 'above'>('below')

  let root: HTMLDivElement
  let trigger: HTMLButtonElement
  let popup = $state<HTMLDivElement>()
  let listbox = $state<HTMLDivElement>()
  let search = $state<HTMLInputElement>()

  const listId = $derived(`${id}-list`)
  const optionId = (index: number) => `${id}-opt-${index}`

  const selected = $derived(options.find((o) => o.value === value))

  // What the list shows: the options that match the search, numbered as one run.
  const flat = $derived.by((): Row[] => {
    const needle = searchable ? query.trim().toLowerCase() : ''
    const keep = (o: SelectOption) => needle === '' || o.label.toLowerCase().includes(needle)
    return options.filter(keep).map((option, index) => ({ option, index }))
  })

  const enabledFrom = (start: number, step: 1 | -1): number => {
    for (let i = start; i >= 0 && i < flat.length; i += step) if (!flat[i].option.disabled) return i
    return -1
  }

  function place(): void {
    const rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16
    const rect = trigger.getBoundingClientRect()
    const gap = 4
    const margin = 8
    const below = window.innerHeight - rect.bottom - gap - margin
    const above = rect.top - gap - margin
    // Flip above when there is less than 12rem below, if there is more room there.
    const flip = below < 12 * rem && above > below
    const room = flip ? above : below
    const height = Math.max(Math.min(20 * rem, room), Math.min(8 * rem, Math.max(above, below)))
    const left = Math.max(margin, Math.min(rect.left, window.innerWidth - margin - rect.width))
    placement = flip ? 'above' : 'below'
    popupStyle = [
      `left:${left}px`,
      `min-width:${rect.width}px`,
      `max-width:${Math.max(rect.width, window.innerWidth - 2 * margin)}px`,
      flip ? `bottom:${window.innerHeight - rect.top + gap}px` : `top:${rect.bottom + gap}px`,
      `max-height:${height}px`,
    ].join(';')
  }

  /** The popup can be wider than the trigger: keep its right edge inside the window. */
  function fit(): void {
    if (!popup) return
    const over = popup.getBoundingClientRect().right - (window.innerWidth - 8)
    if (over > 0) popup.style.left = `${Math.max(8, parseFloat(popup.style.left) - over)}px`
  }

  /** The trigger is out of sight: scrolled off the window, or out of a parent that clips it. */
  function scrolledOut(): boolean {
    const rect = trigger.getBoundingClientRect()
    const outside = (box: { top: number; bottom: number; left: number; right: number }) =>
      rect.bottom < box.top || rect.top > box.bottom || rect.right < box.left || rect.left > box.right
    if (outside({ top: 0, bottom: window.innerHeight, left: 0, right: window.innerWidth })) return true
    for (let el = root.parentElement; el && el !== document.documentElement; el = el.parentElement) {
      const style = getComputedStyle(el)
      const clips = [style.overflow, style.overflowX, style.overflowY].some((v) => v !== '' && v !== 'visible')
      if (!clips) continue
      if (outside(el.getBoundingClientRect())) return true
    }
    return false
  }

  /** The page or a parent moved, or the window changed size: the list goes where the button went. */
  async function follow(): Promise<void> {
    if (scrolledOut()) return hide(false)
    place()
    await tick()
    if (open) fit()
  }

  async function show(highlight?: 'first' | 'last'): Promise<void> {
    if (disabled || open) return
    query = ''
    place()
    open = true
    const current = flat.findIndex((r) => r.option.value === value && !r.option.disabled)
    active = highlight === 'last' ? enabledFrom(flat.length - 1, -1) : highlight === 'first' || current < 0 ? enabledFrom(0, 1) : current
    await tick()
    if (!open) return
    fit()
    if (searchable) search?.focus()
    reveal()
  }

  function hide(refocus = true): void {
    if (!open) return
    open = false
    active = -1
    typed = ''
    if (refocus) trigger.focus()
  }

  /** Keep the highlighted option in view inside the list (the page itself is never scrolled). */
  function reveal(): void {
    const el = listbox?.querySelector<HTMLElement>(`[id="${optionId(active)}"]`)
    if (!el || !listbox) return
    if (el.offsetTop < listbox.scrollTop) listbox.scrollTop = el.offsetTop
    else if (el.offsetTop + el.offsetHeight > listbox.scrollTop + listbox.clientHeight)
      listbox.scrollTop = el.offsetTop + el.offsetHeight - listbox.clientHeight
  }

  function move(to: number): void {
    if (to < 0) return
    active = to
    void tick().then(reveal)
  }

  function choose(option: SelectOption): void {
    if (option.disabled) return
    const changed = option.value !== value
    hide()
    if (!changed) return
    value = option.value
    onchange?.(option.value)
  }

  // Letters typed on the button jump to the first option that starts with them.
  let typed = ''
  let typedTimer: ReturnType<typeof setTimeout> | undefined
  function typeahead(key: string): void {
    typed += key.toLowerCase()
    clearTimeout(typedTimer)
    typedTimer = setTimeout(() => (typed = ''), 700)
    const at = flat.findIndex((r) => !r.option.disabled && r.option.label.toLowerCase().startsWith(typed))
    if (at >= 0) move(at)
  }
  onDestroy(() => clearTimeout(typedTimer))

  function keydown(event: KeyboardEvent): void {
    if (disabled) return
    const key = event.key
    const inSearch = event.target === search
    if (key === 'Tab') {
      // Chooses nothing. Focus leaves from the button, so the next Tab stop is the one after it.
      if (open) {
        trigger.focus()
        hide(false)
      }
      return
    }
    if (key === 'Escape') {
      if (!open) return // not ours: a dialog around the control closes on it
      event.preventDefault()
      event.stopPropagation()
      hide()
      return
    }
    const opening = !open && (key === 'ArrowDown' || key === 'ArrowUp' || key === 'Enter' || key === ' ' || key === 'Home' || key === 'End')
    if (opening) {
      event.preventDefault()
      event.stopPropagation()
      void show(key === 'Home' ? 'first' : key === 'End' ? 'last' : undefined)
      return
    }
    if (!open) {
      if (key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey && key !== ' ') {
        event.stopPropagation()
        if (searchable) {
          // the letter starts the search; the key's own insertion would double it in the box
          event.preventDefault()
          void show().then(() => {
            query = key
            filtered()
          })
        } else void show().then(() => typeahead(key))
      }
      return
    }
    // Open: the list owns the keys, so a drawer or dialog around it does not act on them.
    event.stopPropagation()
    if (key === 'ArrowDown') {
      event.preventDefault()
      move(enabledFrom(active + 1, 1) >= 0 ? enabledFrom(active + 1, 1) : active)
    } else if (key === 'ArrowUp') {
      event.preventDefault()
      move(active > 0 && enabledFrom(active - 1, -1) >= 0 ? enabledFrom(active - 1, -1) : active)
    } else if ((key === 'Home' || key === 'End') && !inSearch) {
      event.preventDefault()
      move(key === 'Home' ? enabledFrom(0, 1) : enabledFrom(flat.length - 1, -1))
    } else if (key === 'Enter' || (key === ' ' && !inSearch && typed === '')) {
      event.preventDefault()
      if (active >= 0 && flat[active]) choose(flat[active].option)
    } else if (key.length === 1 && !inSearch && !event.ctrlKey && !event.metaKey && !event.altKey) {
      event.preventDefault()
      typeahead(key)
    }
  }

  function filtered(): void {
    active = enabledFrom(0, 1)
    if (listbox) listbox.scrollTop = 0
  }

  // Outside the control: a press anywhere else closes the list. A scroll of the page or of any
  // parent, or a resize, does not: the list follows the button (a touchpad that is still gliding
  // after the click sends scrolls at once), and goes only when the button has left the view.
  $effect(() => {
    if (!open) return
    const outside = (event: PointerEvent) => {
      if (event.target instanceof Node && !root.contains(event.target)) hide(false)
    }
    const scrolled = (event: Event) => {
      if (event.target instanceof Node && popup?.contains(event.target)) return // the list's own
      void follow()
    }
    const resized = () => void follow()
    document.addEventListener('pointerdown', outside, true)
    window.addEventListener('scroll', scrolled, true)
    window.addEventListener('resize', resized)
    return () => {
      document.removeEventListener('pointerdown', outside, true)
      window.removeEventListener('scroll', scrolled, true)
      window.removeEventListener('resize', resized)
    }
  })

  // The control was disabled while open (a save began): the list goes.
  $effect(() => {
    if (disabled && open) hide(false)
  })
</script>

<div class="root" class:compact bind:this={root} onkeydown={keydown} role="presentation">
  <button
    bind:this={trigger}
    type="button"
    {id}
    class="select trigger"
    role="combobox"
    aria-haspopup="listbox"
    aria-expanded={open}
    aria-controls={listId}
    aria-activedescendant={open && active >= 0 ? optionId(active) : undefined}
    aria-invalid={invalid ? 'true' : undefined}
    aria-describedby={describedby}
    aria-label={ariaLabel}
    {disabled}
    onclick={() => (open ? hide() : void show())}
  >
    <span class="current" class:placeholder={!selected}>{selected ? selected.label : placeholder}</span>
    <span class="chevron" aria-hidden="true"></span>
  </button>

  {#if open}
    <!-- Fixed to the window and placed from the button, so a card or a scrolling parent with
         overflow hidden cannot cut it off. -->
    <!-- svelte-ignore a11y_no_static_element_interactions, a11y_click_events_have_key_events -->
    <div
      bind:this={popup}
      class="popup"
      data-placement={placement}
      style={popupStyle}
      onmousedown={(e) => {
        if (e.target !== search) e.preventDefault() // the button keeps the focus
      }}
      onclick={(e) => {
        // a label around the control must not click the button again; but the search box's own
        // "x" acts in the default handler of its click
        if (e.target !== search) e.preventDefault()
      }}
    >
      {#if searchable}
        <input
          bind:this={search}
          bind:value={query}
          type="search"
          class="input find"
          aria-label="Search the list"
          aria-controls={listId}
          aria-activedescendant={active >= 0 ? optionId(active) : undefined}
          autocomplete="off"
          spellcheck="false"
          oninput={(event) => {
            event.stopPropagation() // not a field of the form around the control: no save
            filtered()
          }}
          onchange={(event) => event.stopPropagation()}
        />
      {/if}
      <div bind:this={listbox} class="list" id={listId} role="listbox" aria-label={ariaLabel} aria-labelledby={ariaLabel ? undefined : id}>
        {@render rows(flat)}
      </div>
      {#if searchable && flat.length === 0}<p class="empty" role="status">No match</p>{/if}
    </div>
  {/if}
</div>

{#snippet rows(list: Row[])}
  {#each list as row (row.index)}
    <div
      id={optionId(row.index)}
      class="option"
      class:active={row.index === active}
      class:chosen={row.option.value === value}
      role="option"
      tabindex="-1"
      aria-selected={row.option.value === value}
      aria-disabled={row.option.disabled ? 'true' : undefined}
      onclick={() => choose(row.option)}
      onkeydown={() => {}}
      onpointermove={() => {
        if (!row.option.disabled && active !== row.index) active = row.index
      }}
    >
      <span class="text">{row.option.label}</span>
    </div>
  {/each}
{/snippet}

<style>
  .root {
    position: relative;
    min-width: 0;
  }
  .root.compact {
    display: inline-block;
  }
  .trigger {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--space-2);
    min-height: 2.25rem;
    text-align: left;
    cursor: pointer;
  }
  .trigger:disabled {
    cursor: default;
  }
  .compact .trigger {
    width: auto;
    min-height: 0;
    padding: 0.15rem 0.4rem;
  }
  .current {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .placeholder {
    color: var(--text-muted);
  }
  .chevron {
    flex: none;
    width: 0.5rem;
    height: 0.5rem;
    margin-top: -0.2rem;
    border-right: 2px solid var(--text-muted);
    border-bottom: 2px solid var(--text-muted);
    transform: rotate(45deg);
  }
  .trigger[aria-expanded='true'] .chevron {
    margin-top: 0.2rem;
    transform: rotate(-135deg);
  }

  .popup {
    position: fixed;
    z-index: 1000; /* above the review drawer (50) and dialogs */
    display: flex;
    flex-direction: column;
    gap: var(--space-2);
    padding: var(--space-1);
    border: 1px solid var(--input-border);
    border-radius: var(--radius-s);
    background: var(--surface);
    color: var(--text);
    box-shadow: var(--shadow-2);
    width: max-content;
  }
  .find {
    flex: none;
    min-height: 2.25rem;
  }
  .list {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    overscroll-behavior: contain;
    position: relative;
  }
  .option {
    display: flex;
    align-items: center;
    gap: var(--space-2);
    min-height: 2.25rem;
    padding: var(--space-1) var(--space-3) var(--space-1) var(--space-2);
    border-radius: 6px;
    cursor: pointer;
    user-select: none;
  }
  .option:focus {
    outline: none;
  }
  .option.active {
    background: var(--accent-soft);
  }
  .option.chosen .text {
    font-weight: 650;
  }
  .option[aria-disabled='true'] {
    color: var(--text-muted);
    cursor: default;
  }
  .option::before {
    content: '';
    flex: none;
    width: 1rem;
    color: var(--accent);
    font-weight: 700;
  }
  .option.chosen::before {
    content: '✓';
  }
  .text {
    min-width: 0;
    overflow-wrap: anywhere;
  }
  .empty {
    margin: 0;
    padding: var(--space-2) var(--space-3);
    color: var(--text-muted);
  }
</style>
