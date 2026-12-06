import { fireEvent, render, screen } from '@testing-library/svelte'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { PlanBubble } from '../lib/types'
import BubbleHandles from './BubbleHandles.svelte'

const first: PlanBubble = { id: 'bubble-1', line_index: 0, x: 0.1, y: 0.2, w: 0.4, h: 0.2, tail_x: 0.5, tail_y: 0.8 }
const second: PlanBubble = { id: 'bubble-2', line_index: 1, x: 0.5, y: 0.5, w: 0.4, h: 0.2, tail_x: 0.7, tail_y: 0.9 }

/** The panel is 200 x 100 on the screen, so that a pointer position means something. */
function sizePanel(): void {
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
    left: 0, top: 0, right: 200, bottom: 100, width: 200, height: 100, x: 0, y: 0, toJSON: () => ({}),
  })
}

function show(over: { disabled?: boolean; bubbles?: PlanBubble[] } = {}) {
  const onchange = vi.fn()
  const oncommit = vi.fn()
  render(BubbleHandles, { bubbles: over.bubbles ?? [first, second], label: 'page 2, panel 1', disabled: over.disabled ?? false, onchange, oncommit })
  return { onchange, oncommit }
}

const body = (n: number) => screen.getByRole('button', { name: new RegExp(`^Speech bubble ${n} on page 2, panel 1`) })
const tail = (n: number) => screen.getByRole('button', { name: new RegExp(`^Tail of speech bubble ${n} on page 2, panel 1`) })
const last = (fn: ReturnType<typeof vi.fn>): PlanBubble[] => fn.mock.calls.at(-1)![0]

beforeEach(() => {
  vi.restoreAllMocks()
  sizePanel()
})

describe('BubbleHandles', () => {
  it('a drag sends normalized coordinates, and the bubble keeps its place under the pointer', async () => {
    const { onchange, oncommit } = show()
    await fireEvent.pointerDown(body(1), { clientX: 60, clientY: 30, pointerId: 1 }) // 0.3, 0.3 in the panel
    await fireEvent.pointerMove(body(1), { clientX: 100, clientY: 50, pointerId: 1 }) // 0.5, 0.5
    expect(last(onchange)[0]).toMatchObject({ id: 'bubble-1', x: 0.3, y: 0.4, w: 0.4, h: 0.2 })
    expect(last(onchange)[1]).toEqual(second) // the others are untouched
    expect(oncommit).not.toHaveBeenCalled()
    await fireEvent.pointerUp(body(1), { clientX: 100, clientY: 50, pointerId: 1 })
    expect(oncommit).toHaveBeenCalledWith(true)
  })

  it('a drag past the panel edge stops at the edge: the whole body stays inside the panel', async () => {
    const { onchange } = show()
    await fireEvent.pointerDown(body(1), { clientX: 60, clientY: 30, pointerId: 1 })
    await fireEvent.pointerMove(body(1), { clientX: 900, clientY: 900, pointerId: 1 })
    expect(last(onchange)[0]).toMatchObject({ x: 0.6, y: 0.8 }) // 1 - w, 1 - h
    await fireEvent.pointerMove(body(1), { clientX: -900, clientY: -900, pointerId: 1 })
    expect(last(onchange)[0]).toMatchObject({ x: 0, y: 0 })
    await fireEvent.pointerUp(body(1), { clientX: -900, clientY: -900, pointerId: 1 })
  })

  it('moving the body leaves the tail target where it is, and dragging the tail leaves the body', async () => {
    const { onchange } = show()
    await fireEvent.pointerDown(body(1), { clientX: 60, clientY: 30, pointerId: 1 })
    await fireEvent.pointerMove(body(1), { clientX: 120, clientY: 60, pointerId: 1 })
    expect(last(onchange)[0]).toMatchObject({ tail_x: 0.5, tail_y: 0.8 })
    await fireEvent.pointerUp(body(1), { clientX: 120, clientY: 60, pointerId: 1 })

    await fireEvent.pointerDown(tail(2), { clientX: 140, clientY: 90, pointerId: 2 })
    await fireEvent.pointerMove(tail(2), { clientX: 20, clientY: 10, pointerId: 2 })
    expect(last(onchange)[1]).toMatchObject({ x: 0.5, y: 0.5, tail_x: 0.1, tail_y: 0.1 })
  })

  it('a tail can be put anywhere in the panel, outside its body too, but not past the panel', async () => {
    const { onchange, oncommit } = show()
    await fireEvent.pointerDown(tail(1), { clientX: 100, clientY: 80, pointerId: 1 })
    await fireEvent.pointerMove(tail(1), { clientX: 5000, clientY: -5000, pointerId: 1 })
    expect(last(onchange)[0]).toMatchObject({ tail_x: 1, tail_y: 0 })
    await fireEvent.pointerMove(tail(1), { clientX: 180, clientY: 95, pointerId: 1 })
    expect(last(onchange)[0]).toMatchObject({ x: 0.1, y: 0.2, tail_x: 0.9, tail_y: 0.95 })
    await fireEvent.pointerUp(tail(1), { clientX: 180, clientY: 95, pointerId: 1 })
    expect(oncommit).toHaveBeenCalledWith(true)
  })

  it('the arrow keys nudge the body, and the tail on its own handle, inside the panel', async () => {
    const { onchange, oncommit } = show({ bubbles: [{ ...first, x: 0.59, y: 0.01 }] })
    body(1).focus()
    await fireEvent.keyDown(body(1), { key: 'ArrowRight' })
    expect(last(onchange)[0].x).toBe(0.6) // clamped at 1 - w, not 0.61
    await fireEvent.keyDown(body(1), { key: 'ArrowUp' })
    expect(last(onchange)[0].y).toBe(0) // clamped at 0
    expect(oncommit).toHaveBeenCalledWith(false)
    await fireEvent.keyDown(tail(1), { key: 'ArrowLeft' })
    expect(last(onchange)[0]).toMatchObject({ tail_x: 0.48, x: 0.59 })
  })

  it('a disabled overlay can be seen but sends nothing', async () => {
    const { onchange, oncommit } = show({ disabled: true })
    expect(body(1)).toBeDisabled()
    expect(tail(2)).toBeDisabled()
    await fireEvent.pointerDown(body(1), { clientX: 60, clientY: 30, pointerId: 1 })
    await fireEvent.pointerMove(body(1), { clientX: 100, clientY: 50, pointerId: 1 })
    await fireEvent.keyDown(body(1), { key: 'ArrowRight' })
    await fireEvent.pointerUp(body(1), { clientX: 100, clientY: 50, pointerId: 1 })
    expect(onchange).not.toHaveBeenCalled()
    expect(oncommit).not.toHaveBeenCalled()
  })

  it('every tail handle is above every body, so a later bubble never covers an earlier bubble\'s tail', () => {
    show()
    const names = screen.getAllByRole('button').map((b) => (b.getAttribute('aria-label') ?? '').startsWith('Tail') ? 'tail' : 'body')
    expect(names).toEqual(['body', 'body', 'tail', 'tail'])
    expect(screen.getAllByRole('button', { name: /^Tail of speech bubble/ }).map((b) => b.getAttribute('aria-label'))).toEqual([
      expect.stringMatching(/^Tail of speech bubble 1 /),
      expect.stringMatching(/^Tail of speech bubble 2 /),
    ])
  })

  it('an empty panel shows nothing to grab', () => {
    show({ bubbles: [] })
    expect(screen.queryAllByRole('button')).toEqual([])
  })
})
