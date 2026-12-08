import { render, screen } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it } from 'vitest'
import ThemeToggle from './ThemeToggle.svelte'
import { theme } from '../lib/theme'

beforeEach(() => theme.set('dark'))

describe('ThemeToggle', () => {
  it('offers Auto, Light and Dark and applies the choice', async () => {
    render(ThemeToggle)
    await userEvent.click(screen.getByRole('button', { name: 'Theme: Dark' }))
    expect(screen.getAllByRole('menuitemradio').map((item) => item.textContent?.trim())).toEqual(['Auto', 'Light', 'Dark'])
    await userEvent.click(screen.getByRole('menuitemradio', { name: 'Light' }))
    expect(document.documentElement.dataset.theme).toBe('light')
    expect(screen.queryByRole('menu')).toBeNull()
    expect(screen.getByRole('button', { name: 'Theme: Light' })).toHaveFocus()
  })

  it('shows only the icon when compact, keeping its name', () => {
    render(ThemeToggle, { compact: true })
    const button = screen.getByRole('button', { name: 'Theme: Dark' })
    expect(button.textContent?.trim()).toBe('')
  })
})
