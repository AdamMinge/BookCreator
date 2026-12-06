import { render, screen, waitFor } from '@testing-library/svelte'
import { describe, expect, it, vi } from 'vitest'

vi.mock('../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../lib/api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn(), upload: vi.fn(), text: vi.fn() },
}))

import { api, ApiError } from '../lib/api'
import PagePreview from './PagePreview.svelte'

function later<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

const frame = () => screen.getByTitle('Preview of page 1') as HTMLIFrameElement

describe('PagePreview', () => {
  it('shows the page in a frame that may not run scripts', async () => {
    vi.mocked(api.text).mockResolvedValue('<p>one</p>')
    render(PagePreview, { bookId: 'a b', page: 3, version: 0, label: 'page 1' })
    await waitFor(() => expect(frame().srcdoc).toBe('<p>one</p>'))
    expect(api.text).toHaveBeenCalledWith('/books/a%20b/preview?page=3')
    expect(frame().getAttribute('sandbox')).toBe('allow-same-origin')
    expect(screen.queryByText('Updating preview…')).not.toBeInTheDocument()
  })

  it('dims the old preview and says so while the next one loads', async () => {
    const next = later<string>()
    vi.mocked(api.text).mockResolvedValueOnce('<p>one</p>').mockReturnValueOnce(next.promise)
    const { rerender } = render(PagePreview, { bookId: 'a', page: 3, version: 0, label: 'page 1' })
    await waitFor(() => expect(frame().srcdoc).toBe('<p>one</p>'))
    await rerender({ bookId: 'a', page: 3, version: 1, label: 'page 1' })
    expect(await screen.findByText('Updating preview…')).toBeInTheDocument()
    expect(frame().srcdoc).toBe('<p>one</p>') // the old one stays until the new one is there
    expect(frame().closest('.stage')).toHaveClass('dim')
    next.resolve('<p>two</p>')
    await waitFor(() => expect(frame().srcdoc).toBe('<p>two</p>'))
    expect(screen.queryByText('Updating preview…')).not.toBeInTheDocument()
  })

  it('ignores an answer that arrives after a newer one', async () => {
    const slow = later<string>()
    const fast = later<string>()
    vi.mocked(api.text).mockReturnValueOnce(slow.promise).mockReturnValueOnce(fast.promise)
    const { rerender } = render(PagePreview, { bookId: 'a', page: 3, version: 0, label: 'page 1' })
    await rerender({ bookId: 'a', page: 4, version: 0, label: 'page 1' })
    fast.resolve('<p>new</p>')
    await waitFor(() => expect(frame().srcdoc).toBe('<p>new</p>'))
    slow.resolve('<p>old</p>')
    await new Promise((r) => setTimeout(r, 20))
    expect(frame().srcdoc).toBe('<p>new</p>')
    expect(screen.queryByText('Updating preview…')).not.toBeInTheDocument()
  })

  it('says why the preview could not be made, and keeps the last one', async () => {
    vi.mocked(api.text).mockResolvedValueOnce('<p>one</p>').mockRejectedValueOnce(new ApiError(409, 'Plan the pages first'))
    const { rerender } = render(PagePreview, { bookId: 'a', page: 3, version: 0, label: 'page 1' })
    await waitFor(() => expect(frame().srcdoc).toBe('<p>one</p>'))
    await rerender({ bookId: 'a', page: 3, version: 1, label: 'page 1' })
    expect(await screen.findByRole('alert')).toHaveTextContent('Plan the pages first')
    expect(frame().srcdoc).toBe('<p>one</p>')
  })

  it('shows nothing to load without a page', () => {
    render(PagePreview, { bookId: 'a', page: null, version: 0, label: 'page 1' })
    expect(api.text).not.toHaveBeenCalled()
    expect(screen.getByText('Choose a page to preview.')).toBeInTheDocument()
  })
})
