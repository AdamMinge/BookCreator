import { render, screen, waitFor, within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { choose } from '../lib/testing/select'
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
      genre: '',
    })
    await waitFor(() => expect(window.location.hash).toBe('#/book/moon-rabbit'))
  })

  it('asks a picture book how much text a page has and how often a picture, and a comic neither', async () => {
    vi.mocked(api.get).mockImplementation(async (path: string) =>
      path === '/presets' ? presets : { ...prefs, default_page_text: 'long', default_pictures_every: 1 },
    )
    vi.mocked(api.post).mockResolvedValue({ book_id: 'x' })
    render(NewBook)
    await userEvent.type(await screen.findByLabelText('Title'), 'X')
    expect(screen.getByRole('combobox', { name: 'Text on a page' })).toHaveTextContent('Long')
    await choose(document.body, 'Pictures', 'On every second page')
    await userEvent.click(screen.getByRole('button', { name: 'Create book' }))
    expect(vi.mocked(api.post).mock.lastCall?.[1]).toMatchObject({ page_text: 'long', pictures_every: 2 })
    await userEvent.click(screen.getByRole('radio', { name: /A4 comic/ }))
    expect(screen.queryByRole('combobox', { name: 'Text on a page' })).not.toBeInTheDocument()
  })

  it('language picker lists names and saves the code', async () => {
    vi.mocked(api.post).mockResolvedValue({ book_id: 'kot' })
    render(NewBook)
    const picker = await screen.findByRole('combobox', { name: 'Language' })
    expect(picker).toHaveTextContent('English') // the default from the settings, shown by name
    await userEvent.click(picker)
    expect(within(screen.getByRole('listbox')).getByRole('option', { name: 'English' })).toHaveAttribute('aria-selected', 'true')
    expect(within(screen.getByRole('listbox')).getByRole('option', { name: 'Polski' })).toHaveAttribute('aria-selected', 'false')
    await userEvent.keyboard('{Escape}')
    await choose(document.body, 'Language', 'Polski')
    expect(picker).toHaveTextContent('Polski')
    await userEvent.type(screen.getByLabelText('Title'), 'Kot')
    await userEvent.click(screen.getByRole('button', { name: 'Create book' }))
    expect(vi.mocked(api.post).mock.calls[0][1]).toMatchObject({ language: 'pl' })
  })

  it('keeps a language code that is not on the list, by its code', async () => {
    vi.mocked(api.get).mockImplementation(async (path: string) =>
      path === '/presets' ? presets : { ...prefs, default_language: 'xx-YY' },
    )
    render(NewBook)
    const picker = await screen.findByRole('combobox', { name: 'Language' })
    expect(picker).toHaveTextContent('xx-YY (other)')
    await userEvent.click(picker)
    expect(within(screen.getByRole('listbox')).getByRole('option', { name: 'xx-YY (other)' })).toHaveAttribute('aria-selected', 'true')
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

  it('takes a genre from the list, or the author\u2019s own words under “Other…”', async () => {
    vi.mocked(api.post).mockResolvedValue({ book_id: 'kot' })
    render(NewBook)
    await userEvent.type(await screen.findByLabelText('Title'), 'Kot')
    await userEvent.click(screen.getByRole('combobox', { name: 'Genre' }))
    const labels = within(screen.getByRole('listbox')).getAllByRole('option').map((o) => o.textContent?.trim())
    expect(labels).toEqual([
      'Bedtime story', 'Fairy tale', 'Adventure', 'Fantasy', 'Mystery', 'Comedy', 'Friendship & everyday life',
      'Science fiction', 'Drama', 'Horror / spooky', 'Romance', 'Myth & legend', 'Other…',
    ])
    await userEvent.keyboard('{Escape}')
    await choose(document.body, 'Genre', 'Mystery')
    expect(screen.queryByLabelText('Your genre')).not.toBeInTheDocument()
    await choose(document.body, 'Genre', 'Other…')
    await userEvent.type(screen.getByLabelText('Your genre'), 'Cosy crime')
    expect(screen.getByLabelText('Your genre')).toHaveAttribute('maxlength', '60') // what the server takes
    await userEvent.click(screen.getByRole('button', { name: 'Create book' }))
    expect(vi.mocked(api.post).mock.calls[0][1]).toMatchObject({ genre: 'Cosy crime' })
  })
})
