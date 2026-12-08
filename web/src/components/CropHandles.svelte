<script lang="ts">
  import type { Crop } from '../lib/types'

  let {
    src,
    aspect,
    crop,
    label,
    disabled = false,
    onchange,
    oncommit,
  }: {
    /** The chosen picture. */
    src: string
    /** Width over height of the picture's frame on the page. */
    aspect: number
    crop: Crop
    /** What page it is on ("page 3"), for the names. */
    label: string
    disabled?: boolean
    /** The crop is changing (shown at once). */
    onchange: (crop: Crop) => void
    /** The author is done for now: with `now`, save at once; without, after a short pause. */
    oncommit: (now: boolean) => void
  } = $props()

  const MIN_ZOOM = 1
  const MAX_ZOOM = 4
  const NUDGE = 0.02
  const unit = (v: number) => Math.round(Math.min(1, Math.max(0, v)) * 1000) / 1000
  const zoomed = (v: number) => Math.round(Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, v)) * 100) / 100

  let area = $state<HTMLDivElement | undefined>()
  let dragging = false

  function focusAt(event: PointerEvent): void {
    if (!area) return
    const box = area.getBoundingClientRect()
    if (box.width <= 0 || box.height <= 0) return
    onchange({
      ...crop,
      focus_x: unit((event.clientX - box.left) / box.width),
      focus_y: unit((event.clientY - box.top) / box.height),
    })
  }

  function down(event: PointerEvent): void {
    if (disabled) return
    dragging = true
    area?.setPointerCapture?.(event.pointerId)
    focusAt(event)
  }

  function move(event: PointerEvent): void {
    if (dragging) focusAt(event)
  }

  function up(): void {
    if (!dragging) return
    dragging = false
    oncommit(true)
  }

  function key(event: KeyboardEvent): void {
    if (disabled) return
    const step = { ArrowLeft: [-NUDGE, 0], ArrowRight: [NUDGE, 0], ArrowUp: [0, -NUDGE], ArrowDown: [0, NUDGE] }[event.key]
    if (step) {
      event.preventDefault()
      onchange({ ...crop, focus_x: unit(crop.focus_x + step[0]), focus_y: unit(crop.focus_y + step[1]) })
      oncommit(false)
    } else if (event.key === '+' || event.key === '-') {
      event.preventDefault()
      onchange({ ...crop, zoom: zoomed(crop.zoom + (event.key === '+' ? 0.1 : -0.1)) })
      oncommit(false)
    }
  }

  // The wheel zooms. It is listened to without `passive`, so that the page does not scroll too.
  $effect(() => {
    const node = area
    if (!node) return
    const wheel = (event: WheelEvent) => {
      if (disabled) return
      event.preventDefault()
      onchange({ ...crop, zoom: zoomed(crop.zoom * (event.deltaY < 0 ? 1.1 : 1 / 1.1)) })
      oncommit(false)
    }
    node.addEventListener('wheel', wheel, { passive: false })
    return () => node.removeEventListener('wheel', wheel)
  })

  const at = $derived(`${crop.focus_x * 100}% ${crop.focus_y * 100}%`)
</script>

<div class="crop">
  <!-- A group that can be dragged: the pointer and keys are how the focus is moved. -->
  <!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
  <div
    bind:this={area}
    class="frame"
    class:disabled
    role="group"
    tabindex={disabled ? -1 : 0}
    aria-label="Crop of the picture on {label}. Drag to move the focus, scroll to zoom, arrow keys nudge it."
    style:aspect-ratio={Math.min(Math.max(aspect, 0.4), 3)}
    onpointerdown={down}
    onpointermove={move}
    onpointerup={up}
    onpointercancel={up}
    onkeydown={key}
  >
    <img
      {src}
      alt="The chosen picture on {label}"
      draggable="false"
      style:object-position={at}
      style:transform-origin={at}
      style:transform={crop.zoom !== 1 ? `scale(${crop.zoom})` : undefined}
    />
    <span class="dot" style:left="{crop.focus_x * 100}%" style:top="{crop.focus_y * 100}%" aria-hidden="true"></span>
  </div>
  <label class="zoom">
    Zoom
    <input
      type="range"
      min={MIN_ZOOM}
      max={MAX_ZOOM}
      step="0.05"
      value={crop.zoom}
      {disabled}
      aria-label="Zoom, {label}"
      oninput={(e) => {
        onchange({ ...crop, zoom: zoomed(Number(e.currentTarget.value)) })
        oncommit(false)
      }}
    />
    <span class="value">{crop.zoom.toFixed(2)}×</span>
  </label>
  <button
    type="button"
    class="btn small quiet"
    disabled={disabled || (crop.zoom === 1 && crop.focus_x === 0.5 && crop.focus_y === 0.5)}
    onclick={() => {
      onchange({ focus_x: 0.5, focus_y: 0.5, zoom: 1 })
      oncommit(true)
    }}
  >
    Reset the crop
  </button>
</div>

<style>
  .crop {
    display: grid;
    gap: 0.5rem;
  }
  .frame {
    position: relative;
    overflow: hidden;
    border-radius: var(--radius-s);
    background: var(--surface-2);
    cursor: crosshair;
    touch-action: none;
    max-height: 22rem;
    width: 100%;
  }
  .frame.disabled {
    cursor: default;
    opacity: 0.7;
  }
  img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
    user-select: none;
    pointer-events: none;
  }
  .dot {
    position: absolute;
    width: 1.1rem;
    height: 1.1rem;
    margin: -0.55rem 0 0 -0.55rem;
    border-radius: 50%;
    border: 2px solid var(--surface);
    background: var(--accent); /* dot */
    box-shadow: 0 0 0 1px var(--handle-ring);
    pointer-events: none;
  }
  .zoom {
    display: grid;
    grid-template-columns: auto 1fr auto;
    gap: 0.6rem;
    align-items: center;
    font-size: 0.9rem;
  }
  .value {
    min-width: 3rem;
    text-align: right;
    color: var(--text-muted);
  }
</style>
