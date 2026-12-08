<script lang="ts">
  import { onMount } from 'svelte'

  export interface CompareItem {
    id: string
    label: string
    src: string
  }

  let { items, onclose }: { items: CompareItem[]; onclose: () => void } = $props()

  // 2 to 4 pictures side by side; one zoom for all, so the same detail can be checked in each.
  let zoom = $state(1)
  let dialog: HTMLDivElement

  onMount(() => {
    const before = document.activeElement as HTMLElement | null
    dialog.querySelector<HTMLElement>('button')?.focus()
    return () => before?.focus?.()
  })

  function focusable(): HTMLElement[] {
    // in the order of the page (a list of selectors alone does not promise it everywhere)
    return [...dialog.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), [href]')].sort((a, b) =>
      a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1,
    )
  }

  // A modal keeps its keys: Escape closes it, Tab goes round its own controls, and nothing it
  // handles (or could mean something to) reaches a review or a dialog behind it.
  function keydown(event: KeyboardEvent): void {
    event.stopPropagation()
    if (event.key === 'Escape') {
      event.preventDefault()
      onclose()
    } else if (event.key === 'Tab') {
      const items = focusable()
      if (items.length === 0) return
      const first = items[0]
      const last = items[items.length - 1]
      const inside = dialog.contains(document.activeElement) && document.activeElement !== dialog
      if (event.shiftKey && (!inside || document.activeElement === first)) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && (!inside || document.activeElement === last)) {
        event.preventDefault()
        first.focus()
      }
    }
  }
</script>

<div class="backdrop" role="presentation">
  <div bind:this={dialog} class="compare card" role="dialog" aria-modal="true" aria-label="Compare pictures" tabindex="-1" onkeydown={keydown}>
    <header>
      <h2>Compare {items.length} pictures</h2>
      <label class="zoom">
        Zoom
        <input type="range" min="1" max="4" step="0.25" bind:value={zoom} aria-label="Zoom" />
        <span>{Math.round(zoom * 100)}%</span>
      </label>
      <button type="button" class="btn small" onclick={onclose}>Close</button>
    </header>
    <div class="panes" style:--count={items.length}>
      {#each items as item (item.id)}
        <figure>
          <figcaption>{item.label}</figcaption>
          <div class="frame">
            <img src={item.src} alt={item.label} style:width="{zoom * 100}%" />
          </div>
        </figure>
      {/each}
    </div>
  </div>
</div>

<style>
  .backdrop {
    position: fixed;
    inset: 0;
    background: var(--backdrop);
    backdrop-filter: blur(3px);
    display: grid;
    place-items: center;
    z-index: 30;
    padding: 1.5rem;
  }
  .compare {
    width: min(96vw, 90rem);
    max-height: 92vh;
    display: grid;
    grid-template-rows: auto minmax(0, 1fr);
    gap: 0.75rem;
    padding: 1rem 1.25rem;
  }
  header {
    display: flex;
    align-items: center;
    gap: 1.25rem;
  }
  h2 {
    margin: 0;
    flex: 1;
  }
  .zoom {
    display: flex;
    align-items: center;
    gap: 0.5rem;
  }
  .panes {
    display: grid;
    grid-template-columns: repeat(var(--count), minmax(0, 1fr));
    gap: 0.75rem;
    min-height: 0;
  }
  figure {
    margin: 0;
    display: grid;
    grid-template-rows: auto minmax(0, 1fr);
    gap: 0.3rem;
    min-height: 0;
  }
  figcaption {
    font-weight: 600;
  }
  .frame {
    overflow: auto;
    max-height: 70vh;
    background: var(--surface-2);
    border-radius: var(--radius-s);
  }
  img {
    display: block;
    max-width: none;
  }
</style>
