import { render, screen } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import FolderInput from './FolderInput.svelte'

const win = window as unknown as { pywebview?: unknown }
afterEach(() => {
  delete win.pywebview
})

describe('FolderInput', () => {
  it('is a plain text box without the desktop shell', async () => {
    render(FolderInput, { id: 'f', name: 'f', value: '/a' })
    expect(screen.getByRole('textbox')).toHaveValue('/a')
    expect(screen.queryByRole('button', { name: 'Browse…' })).toBeNull()
  })

  it('puts the picked folder in the box, starting where the box points', async () => {
    const choose = vi.fn().mockResolvedValue('/picked')
    win.pywebview = { api: { choose_folder: choose } }
    render(FolderInput, { id: 'f', name: 'f', value: '/start' })
    await userEvent.click(screen.getByRole('button', { name: 'Browse…' }))
    expect(choose).toHaveBeenCalledWith('/start')
    expect(screen.getByRole('textbox')).toHaveValue('/picked')
  })

  it('keeps the text when the picker is cancelled or fails', async () => {
    const choose = vi.fn().mockResolvedValueOnce(null).mockRejectedValueOnce(new Error('boom'))
    win.pywebview = { api: { choose_folder: choose } }
    render(FolderInput, { id: 'f', name: 'f', value: '/keep' })
    await userEvent.click(screen.getByRole('button', { name: 'Browse…' }))
    await userEvent.click(screen.getByRole('button', { name: 'Browse…' }))
    expect(screen.getByRole('textbox')).toHaveValue('/keep')
  })

  it('shows the button once the desktop shell reports ready', async () => {
    render(FolderInput, { id: 'f', name: 'f', value: '' })
    expect(screen.queryByRole('button', { name: 'Browse…' })).toBeNull()
    win.pywebview = { api: { choose_folder: vi.fn() } }
    window.dispatchEvent(new Event('pywebviewready'))
    expect(await screen.findByRole('button', { name: 'Browse…' })).toBeInTheDocument()
  })
})
