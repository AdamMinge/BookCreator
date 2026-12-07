import { render, screen, waitFor } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { get } from 'svelte/store'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { applySettings, makePayload, makeSpec } from '../test-fixtures'

vi.mock('./api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn() },
}))

import BookSettings from '../routes/steps/BookSettings.svelte'
import { api, ApiError } from './api'
import { createAutosave } from './autosave'
import type { SettingsPatch } from './types'

describe('createAutosave', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('waits for a pause and saves once for a burst of edits', async () => {
    const fn = vi.fn().mockResolvedValue(undefined)
    const saver = createAutosave(fn)
    expect(get(saver.state)).toBe('saved')
    saver.schedule()
    await vi.advanceTimersByTimeAsync(300)
    saver.schedule()
    await vi.advanceTimersByTimeAsync(500)
    expect(fn).not.toHaveBeenCalled()
    expect(get(saver.state)).toBe('unsaved')
    await vi.advanceTimersByTimeAsync(200)
    expect(fn).toHaveBeenCalledTimes(1)
    expect(get(saver.state)).toBe('saved')
  })

  it('shows saving while the request runs, and saves an edit made meanwhile afterwards', async () => {
    let finish!: () => void
    const fn = vi.fn(() => new Promise<void>((resolve) => (finish = resolve)))
    const saver = createAutosave(fn, 100)
    saver.schedule()
    await vi.advanceTimersByTimeAsync(100)
    expect(get(saver.state)).toBe('saving')
    saver.schedule()
    finish()
    await vi.advanceTimersByTimeAsync(0)
    expect(get(saver.state)).toBe('unsaved')
    await vi.advanceTimersByTimeAsync(100)
    expect(fn).toHaveBeenCalledTimes(2)
  })

  it('reports an error with its message, and a refusal to save as unsaved', async () => {
    const fn = vi.fn().mockRejectedValueOnce(new Error('disk full')).mockResolvedValueOnce(false)
    const saver = createAutosave(fn, 50)
    saver.schedule()
    await vi.advanceTimersByTimeAsync(50)
    expect(get(saver.state)).toBe('error')
    expect(get(saver.error)).toBe('disk full')
    saver.schedule()
    await vi.advanceTimersByTimeAsync(50)
    expect(get(saver.state)).toBe('unsaved')
    expect(get(saver.error)).toBeNull()
  })

  it('flush saves a pending edit now', async () => {
    const fn = vi.fn().mockResolvedValue(undefined)
    const saver = createAutosave(fn)
    saver.schedule()
    await saver.flush()
    expect(fn).toHaveBeenCalledTimes(1)
    await saver.flush()
    expect(fn).toHaveBeenCalledTimes(1)
  })
})

describe('book settings autosave', () => {
  beforeEach(() => {
    vi.mocked(api.put).mockImplementation(async (_path: string, patch: unknown) =>
      makePayload({ spec: applySettings(makeSpec(), patch as SettingsPatch) }),
    )
  })

  it('does not send an invalid value, keeps it in the form and stays unsaved', async () => {
    render(BookSettings, { bookId: 'moon-rabbit', book: makePayload(), onsaved: vi.fn() })
    const pages = screen.getByLabelText('Youngest reader (years)')
    await userEvent.clear(pages)
    await userEvent.type(pages, 'abc')
    expect(await screen.findByText('Enter both ages as whole numbers, or leave both empty.')).toBeInTheDocument()
    await new Promise((r) => setTimeout(r, 900))
    expect(api.put).not.toHaveBeenCalled()
    expect(pages).toHaveValue('abc')
    expect(screen.getByRole('status')).toHaveTextContent('Unsaved changes')
  })

  it('sends one request after the pause for a valid edit', async () => {
    const onsaved = vi.fn()
    render(BookSettings, { bookId: 'moon-rabbit', book: makePayload(), onsaved })
    const title = screen.getByLabelText('Title')
    await userEvent.clear(title)
    await userEvent.type(title, 'Moon Rabbit 2')
    expect(api.put).not.toHaveBeenCalled()
    await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1), { timeout: 3000 })
    const [path, patch] = vi.mocked(api.put).mock.calls[0]
    expect(path).toBe('/books/moon-rabbit/settings')
    expect(patch).toEqual({ title: 'Moon Rabbit 2' })
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Saved'))
    expect(onsaved).toHaveBeenCalledTimes(1)
  })

  it('sends the valid edits but keeps the old value for the field that is invalid', async () => {
    render(BookSettings, { bookId: 'moon-rabbit', book: makePayload(), onsaved: vi.fn() })
    await userEvent.clear(screen.getByLabelText('Youngest reader (years)'))
    await userEvent.type(screen.getByLabelText('Youngest reader (years)'), 'x')
    await userEvent.clear(screen.getByLabelText('Dedication'))
    await userEvent.type(screen.getByLabelText('Dedication'), 'For Mia')
    await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1), { timeout: 3000 })
    const patch = vi.mocked(api.put).mock.calls[0][1] as Record<string, unknown>
    expect(patch).toEqual({ dedication: 'For Mia' }) // the invalid age is not sent
    expect(screen.getByLabelText('Youngest reader (years)')).toHaveValue('x')
    expect(screen.getByRole('status')).toHaveTextContent('Unsaved changes')
  })

  it('shows the server’s field errors beside the field', async () => {
    vi.mocked(api.put).mockRejectedValue(
      new ApiError(422, 'Some values are not valid.', { fields: { 'generation.design_versions': 'Input should be greater than 0' } }),
    )
    render(BookSettings, { bookId: 'moon-rabbit', book: makePayload(), onsaved: vi.fn() })
    const box = screen.getByLabelText('Versions per character design')
    await userEvent.clear(box)
    await userEvent.type(box, '5')
    expect(await screen.findByText('Input should be greater than 0', {}, { timeout: 3000 })).toBeInTheDocument()
  })

  it('offers to reload after the book changed on disk, then saves again', async () => {
    const book = makePayload()
    vi.mocked(api.put).mockRejectedValueOnce(
      new ApiError(409, 'book.yaml changed on disk since it was loaded', { code: 'changed_on_disk' }),
    )
    const outside = makePayload({ spec: makeSpec({ title: 'Edited Outside' }) })
    vi.mocked(api.post).mockResolvedValue(outside)
    const onsaved = vi.fn()
    render(BookSettings, { bookId: 'moon-rabbit', book, onsaved })

    await userEvent.type(screen.getByLabelText('Dedication'), 'For Mia')
    expect(await screen.findByText(/changed outside BookCreator/, {}, { timeout: 3000 })).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Could not save')

    await userEvent.click(screen.getByRole('button', { name: 'Reload book' }))
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/reload')
    await waitFor(() => expect(screen.getByLabelText('Title')).toHaveValue('Edited Outside'))
    expect(screen.queryByText(/changed outside BookCreator/)).toBeNull()
    expect(screen.getByRole('status')).toHaveTextContent('Saved')
    expect(onsaved).toHaveBeenCalledWith(outside)

    vi.mocked(api.put).mockClear()
    await userEvent.type(screen.getByLabelText('Dedication'), 'Again')
    await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1), { timeout: 3000 })
    expect(vi.mocked(api.put).mock.calls[0][1]).toEqual({ dedication: 'Again' }) // from the disk's version
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Saved'))
  })

  it('says so when the reload itself fails', async () => {
    vi.mocked(api.put).mockRejectedValueOnce(new ApiError(409, 'changed', { code: 'changed_on_disk' }))
    vi.mocked(api.post).mockRejectedValue(new ApiError(400, 'book.yaml is damaged'))
    render(BookSettings, { bookId: 'moon-rabbit', book: makePayload(), onsaved: vi.fn() })
    await userEvent.type(screen.getByLabelText('Dedication'), 'x')
    await userEvent.click(await screen.findByRole('button', { name: 'Reload book' }, { timeout: 3000 }))
    expect(await screen.findByText('book.yaml is damaged')).toBeInTheDocument()
  })

  it('is read-only when another window has the book', () => {
    render(BookSettings, { bookId: 'moon-rabbit', book: makePayload({ read_only: true }), onsaved: vi.fn() })
    expect(screen.getByLabelText('Title')).toBeDisabled()
  })
})
