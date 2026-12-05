import { render, screen, waitFor } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { prefs, presets } from '../test-fixtures'

vi.mock('../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../lib/api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn() },
}))

import { api, ApiError } from '../lib/api'
import NewBook from './NewBook.svelte'

beforeEach(() => {
  window.location.hash = '#/new'
  vi.mocked(api.get).mockImplementation(async (path: string) => (path === '/presets' ? presets : prefs))
})

describe('NewBook', () => {
  it('submits the format and style chosen in the pickers, then opens the book', async () => {
    vi.mocked(api.post).mockResolvedValue({ book_id: 'moon-rabbit' })
    render(NewBook)
    await userEvent.type(await screen.findByLabelText('Title'), 'Moon Rabbit')
    await userEvent.click(screen.getByRole('radio', { name: /A4 comic/ }))
    await userEvent.click(screen.getByRole('radio', { name: /Storybook/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Create book' }))
    expect(api.post).toHaveBeenCalledWith('/books', {
      title: 'Moon Rabbit',
      format_id: 'a4-comic',
      style_id: 'storybook',
      language: 'en',
      audience: 'children',
      content_pages: 12,
    })
    await waitFor(() => expect(window.location.hash).toBe('#/book/moon-rabbit'))
  })

  it('starts from the preferences’ default format and style', async () => {
    render(NewBook)
    expect(await screen.findByRole('radio', { name: /Square picture book/ })).toBeChecked()
    expect(screen.getByRole('radio', { name: /Anime film/ })).toBeChecked()
  })

  it('asks for a title next to the field instead of sending', async () => {
    render(NewBook)
    await userEvent.click(await screen.findByRole('button', { name: 'Create book' }))
    expect(screen.getByText('Give your book a title.')).toBeInTheDocument()
    expect(api.post).not.toHaveBeenCalled()
  })

  it('shows a server error next to its field', async () => {
    vi.mocked(api.post).mockRejectedValue(
      new ApiError(422, 'Some values are not valid.', { fields: { content_pages: 'Input should be greater than 0' } }),
    )
    render(NewBook)
    await userEvent.type(await screen.findByLabelText('Title'), 'X')
    await userEvent.click(screen.getByRole('button', { name: 'Create book' }))
    expect(await screen.findByText('Input should be greater than 0')).toBeInTheDocument()
    expect(window.location.hash).toBe('#/new')
  })

  it('shows errors for fields the form does not display, so a failure is never silent', async () => {
    vi.mocked(api.post).mockRejectedValue(
      new ApiError(422, 'Some values are not valid.', {
        fields: { audience: 'Input should be a valid string', '': 'The book could not be set up' },
      }),
    )
    render(NewBook)
    await userEvent.type(await screen.findByLabelText('Title'), 'X')
    await userEvent.click(screen.getByRole('button', { name: 'Create book' }))
    expect(await screen.findByText(/Audience: Input should be a valid string/)).toBeInTheDocument()
    expect(screen.getByText('The book could not be set up')).toBeInTheDocument()
  })
})
