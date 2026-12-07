import { render, screen, within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import CompareView from './CompareView.svelte'

const items = [
  { id: 'a', label: 'design 1', src: '/a.png' },
  { id: 'b', label: 'design 2', src: '/b.png' },
]

describe('CompareView', () => {
  const listeners: ((e: KeyboardEvent) => void)[] = []
  afterEach(() => listeners.splice(0).forEach((l) => document.removeEventListener('keydown', l)))

  function show() {
    const onclose = vi.fn()
    const outside = vi.fn()
    render(CompareView, { items, onclose })
    // what a dialog around it (a review drawer) would see: the app's handlers run when the event
    // reaches the document, so a key that is stopped inside never gets there
    document.addEventListener('keydown', outside)
    listeners.push(outside)
    return { onclose, outside, dialog: screen.getByRole('dialog', { name: 'Compare pictures' }) }
  }

  it('keeps its keys to itself: nothing behind it moves or chooses', async () => {
    const { outside } = show()
    for (const key of ['{ArrowLeft}', '{ArrowRight}', '1', '2', '{Enter}', '{Tab}']) await userEvent.keyboard(key)
    expect(outside).not.toHaveBeenCalled()
  })

  it('Escape closes it and nothing behind it', async () => {
    const { onclose, outside } = show()
    await userEvent.keyboard('{Escape}')
    expect(onclose).toHaveBeenCalledTimes(1)
    expect(outside).not.toHaveBeenCalled()
  })

  it('keeps Tab inside the dialog, both ways', async () => {
    const { dialog } = show()
    const close = within(dialog).getByRole('button', { name: 'Close' })
    const zoom = within(dialog).getByRole('slider', { name: 'Zoom' })
    expect(close).toHaveFocus() // the dialog takes the focus
    await userEvent.tab() // past the last control: round to the first
    expect(zoom).toHaveFocus()
    await userEvent.tab({ shift: true }) // before the first: round to the last
    expect(close).toHaveFocus()
  })
})
