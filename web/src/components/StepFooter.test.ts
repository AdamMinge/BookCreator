import { render, screen } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { continueTo } from '../lib/steps'
import StepFooter from './StepFooter.svelte'

describe('StepFooter', () => {
  it('has the status on the left, the other actions, and one primary button', async () => {
    const approve = vi.fn()
    const again = vi.fn()
    render(StepFooter, {
      label: 'Approval',
      status: 'Changes not approved',
      statusKind: 'attention',
      primary: { label: 'Approve story', onclick: approve },
      secondary: [{ label: 'Write story', onclick: again }, { label: 'Generate outline', onclick: vi.fn(), disabled: true }],
    })
    const footer = screen.getByRole('region', { name: 'Approval' })
    expect(footer).toHaveTextContent('Changes not approved')
    expect(footer.querySelectorAll('.btn.primary')).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Approve story' })).toHaveClass('primary')
    expect(screen.getByRole('button', { name: 'Write story' })).not.toHaveClass('primary')
    expect(screen.getByRole('button', { name: 'Generate outline' })).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Approve story' }))
    await userEvent.click(screen.getByRole('button', { name: 'Write story' }))
    expect(approve).toHaveBeenCalledOnce()
    expect(again).toHaveBeenCalledOnce()
  })

  it('after approval the primary is the next step, and it goes there', async () => {
    window.location.hash = '#/book/moon-rabbit/story'
    render(StepFooter, { status: 'Approved', statusKind: 'done', primary: continueTo('moon-rabbit', 'story') })
    await userEvent.click(screen.getByRole('button', { name: 'Continue to Pages →' }))
    expect(window.location.hash).toBe('#/book/moon-rabbit/pages')
  })

  it('sticks to the bottom of the step', async () => {
    const { readFileSync } = await import('node:fs')
    const { resolve } = await import('node:path')
    const css = readFileSync(resolve(process.cwd(), 'src/components/StepFooter.svelte'), 'utf8')
    expect(css).toMatch(/\.step-footer\s*{[^}]*position:\s*sticky[^}]*bottom:\s*0/)
  })
})

describe('StepFooter height', () => {
  it('tells the page how tall it is (it may wrap to two rows), and forgets it when it goes', () => {
    let notify: () => void = () => {}
    const original = globalThis.ResizeObserver
    globalThis.ResizeObserver = class {
      constructor(callback: () => void) {
        notify = callback
      }
      observe(): void {}
      unobserve(): void {}
      disconnect(): void {}
    } as unknown as typeof ResizeObserver
    try {
      const { unmount } = render(StepFooter, { status: 'Ready', label: 'Approval' })
      const footer = screen.getByRole('region', { name: 'Approval' })
      Object.defineProperty(footer, 'offsetHeight', { configurable: true, value: 144 })
      notify()
      expect(document.documentElement.style.getPropertyValue('--footer-h')).toBe('144px')
      unmount()
      expect(document.documentElement.style.getPropertyValue('--footer-h')).toBe('')
    } finally {
      globalThis.ResizeObserver = original
    }
  })
})
