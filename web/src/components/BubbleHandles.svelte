<script lang="ts">
  import type { PlanBubble } from '../lib/types'

  let {
    bubbles,
    label,
    disabled = false,
    onchange,
    oncommit,
  }: {
    bubbles: PlanBubble[]
    /** What panel it is on ("page 3, panel 2"), for the names. */
    label: string
    disabled?: boolean
    /** A bubble is moving (shown at once); `bubbles` is the whole new list. */
    onchange: (bubbles: PlanBubble[]) => void
    /** The author is done for now: with `now`, save at once; without, after a short pause. */
    oncommit: (now: boolean) => void
  } = $props()

  const NUDGE = 0.02
  const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v))
  const round = (v: number) => Math.round(v * 1000) / 1000

  let area = $state<HTMLDivElement | undefined>()
  // What is being dragged, and where the pointer was inside the bubble when it was picked up.
  let drag: { index: number; part: 'body' | 'tail'; dx: number; dy: number } | null = null

  /** The pointer in the panel, as 0 to 1 either way. */
  function at(event: PointerEvent): { x: number; y: number } | null {
    if (!area) return null
    const box = area.getBoundingClientRect()
    if (box.width <= 0 || box.height <= 0) return null
    return { x: (event.clientX - box.left) / box.width, y: (event.clientY - box.top) / box.height }
  }

  function replace(index: number, change: Partial<PlanBubble>): void {
    onchange(bubbles.map((b, i) => (i === index ? { ...b, ...change } : b)))
  }

  function moveBody(index: number, x: number, y: number): void {
    const b = bubbles[index]
    replace(index, { x: round(clamp(x, 0, 1 - b.w)), y: round(clamp(y, 0, 1 - b.h)) })
  }

  function moveTail(index: number, x: number, y: number): void {
    replace(index, { tail_x: round(clamp(x, 0, 1)), tail_y: round(clamp(y, 0, 1)) })
  }

  function down(event: PointerEvent, index: number, part: 'body' | 'tail'): void {
    if (disabled) return
    const p = at(event)
    if (!p) return
    const b = bubbles[index]
    drag = part === 'body' ? { index, part, dx: p.x - b.x, dy: p.y - b.y } : { index, part, dx: 0, dy: 0 }
    ;(event.currentTarget as HTMLElement).setPointerCapture?.(event.pointerId)
    event.preventDefault()
  }

  function move(event: PointerEvent): void {
    if (!drag || disabled) return
    const p = at(event)
    if (!p) return
    if (drag.part === 'body') moveBody(drag.index, p.x - drag.dx, p.y - drag.dy)
    else moveTail(drag.index, p.x, p.y)
  }

  function up(): void {
    if (!drag) return
    drag = null
    oncommit(true)
  }

  function key(event: KeyboardEvent, index: number, part: 'body' | 'tail'): void {
    if (disabled) return
    const step = { ArrowLeft: [-NUDGE, 0], ArrowRight: [NUDGE, 0], ArrowUp: [0, -NUDGE], ArrowDown: [0, NUDGE] }[event.key]
    if (!step) return
    event.preventDefault()
    const b = bubbles[index]
    if (part === 'body') moveBody(index, b.x + step[0], b.y + step[1])
    else moveTail(index, b.tail_x + step[0], b.tail_y + step[1])
    oncommit(false)
  }
</script>

<!-- Fills the panel it is put in. Only the handles take the pointer, so the panel's picture stays reachable. -->
<div bind:this={area} class="overlay" class:disabled>
  {#each bubbles as b, i (b.id)}
    <button
      type="button"
      class="body"
      {disabled}
      aria-label="Speech bubble {i + 1} on {label}. Drag to move it, arrow keys nudge it."
      style:left="{b.x * 100}%"
      style:top="{b.y * 100}%"
      style:width="{b.w * 100}%"
      style:height="{b.h * 100}%"
      onpointerdown={(e) => down(e, i, 'body')}
      onpointermove={move}
      onpointerup={up}
      onpointercancel={up}
      onkeydown={(e) => key(e, i, 'body')}
    ></button>
  {/each}
  <!-- Tails come after all bodies, so that a later bubble's body never covers an earlier bubble's tail. -->
  {#each bubbles as b, i (b.id)}
    <button
      type="button"
      class="tail"
      {disabled}
      aria-label="Tail of speech bubble {i + 1} on {label}. Drag to point it at the speaker, arrow keys nudge it."
      style:left="{b.tail_x * 100}%"
      style:top="{b.tail_y * 100}%"
      onpointerdown={(e) => down(e, i, 'tail')}
      onpointermove={move}
      onpointerup={up}
      onpointercancel={up}
      onkeydown={(e) => key(e, i, 'tail')}
    ></button>
  {/each}
</div>

<style>
  .overlay {
    position: absolute;
    inset: 0;
    pointer-events: none;
  }
  .body,
  .tail {
    position: absolute;
    padding: 0;
    pointer-events: auto;
    touch-action: none;
  }
  .body {
    border: 2px dashed var(--accent);
    border-radius: 0.4rem;
    background: var(--handle-wash);
    cursor: move;
  }
  .tail {
    width: 1rem;
    height: 1rem;
    margin: -0.5rem 0 0 -0.5rem;
    border-radius: 50%;
    border: 2px solid var(--surface);
    background: var(--accent); /* dot */
    box-shadow: 0 0 0 1px var(--handle-ring);
    cursor: crosshair;
  }
  .body:focus-visible,
  .tail:focus-visible {
    outline: 3px solid var(--accent);
    outline-offset: 2px;
  }
  .disabled .body,
  .disabled .tail {
    opacity: 0.45;
    cursor: default;
    pointer-events: none;
  }
</style>
