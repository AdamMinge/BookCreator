import { render, screen, waitFor, within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn(), upload: vi.fn() },
}))

import { api, ApiError } from '../../lib/api'
import { makePayload } from '../../test-fixtures'
import BookSettings from './BookSettings.svelte'

function show(readOnly = false) {
  render(BookSettings, { bookId: 'moon-rabbit', book: makePayload({ read_only: readOnly }), onsaved: vi.fn() })
}

const PATHS = Array.from({ length: 12 }, (_, i) => `images/ill-1-1/c${i}.png`)

beforeEach(() => {
  vi.resetAllMocks()
})

describe('Clean up unused images', () => {
  it('counts first, then deletes only after a confirmation', async () => {
    show()
    vi.mocked(api.post).mockResolvedValueOnce({ count: 12, bytes: 4_718_592, deleted: false, paths: PATHS })
    await userEvent.click(screen.getByRole('button', { name: 'Clean up unused images…' }))

    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/images/cleanup', { dry_run: true })
    const dialog = await screen.findByRole('dialog', { name: 'Delete 12 unused pictures?' })
    expect(within(dialog).getByText(/4\.5 MB/)).toBeInTheDocument()
    expect(within(dialog).getByText(/never deleted/)).toBeInTheDocument()
    expect(api.post).toHaveBeenCalledTimes(1) // nothing deleted yet

    vi.mocked(api.post).mockResolvedValueOnce({ count: 11, bytes: 4_000_000, deleted: true, paths: PATHS.slice(0, 11) })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete 12 pictures' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/images/cleanup', { dry_run: false, paths: PATHS })
    expect(await screen.findByText('Deleted 11 unused pictures (3.8 MB).')).toBeInTheDocument()
  })

  it('keeps everything when the author cancels', async () => {
    show()
    vi.mocked(api.post).mockResolvedValueOnce({ count: 1, bytes: 2048, deleted: false, paths: ['images/a/c1.png'] })
    await userEvent.click(screen.getByRole('button', { name: 'Clean up unused images…' }))
    const dialog = await screen.findByRole('dialog', { name: 'Delete 1 unused picture?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Keep them' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(api.post).toHaveBeenCalledTimes(1)
  })

  it('says so when there is nothing to delete', async () => {
    show()
    vi.mocked(api.post).mockResolvedValueOnce({ count: 0, bytes: 0, deleted: false, paths: [] })
    await userEvent.click(screen.getByRole('button', { name: 'Clean up unused images…' }))
    expect(await screen.findByText('There are no unused pictures to delete.')).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('shows what went wrong', async () => {
    show()
    vi.mocked(api.post).mockRejectedValueOnce(new ApiError(409, 'This book is open read-only'))
    await userEvent.click(screen.getByRole('button', { name: 'Clean up unused images…' }))
    await waitFor(() => expect(screen.getByText('This book is open read-only')).toBeInTheDocument())
  })

  it('is off in a read-only book', () => {
    show(true)
    expect(screen.getByRole('button', { name: 'Clean up unused images…' })).toBeDisabled()
  })
})
