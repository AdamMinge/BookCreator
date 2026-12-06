import { render, screen, waitFor } from '@testing-library/svelte'
import { describe, expect, it, vi } from 'vitest'

vi.mock('../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../lib/api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn(), upload: vi.fn(), text: vi.fn() },
}))

import { api } from '../lib/api'
import TestModeBanner from './TestModeBanner.svelte'

describe('TestModeBanner', () => {
  it('says so when the app runs on fake providers', async () => {
    vi.mocked(api.get).mockResolvedValue({ books: [], test_mode: true })
    render(TestModeBanner)
    expect(await screen.findByRole('status')).toHaveTextContent('Test mode: fake providers')
    expect(api.get).toHaveBeenCalledWith('/library')
  })

  it('shows nothing in a normal run, or when the server cannot be asked', async () => {
    vi.mocked(api.get).mockResolvedValueOnce({ books: [], test_mode: false })
    const first = render(TestModeBanner)
    await waitFor(() => expect(api.get).toHaveBeenCalled())
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    first.unmount()
    vi.mocked(api.get).mockRejectedValueOnce(new Error('down'))
    render(TestModeBanner)
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2))
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })
})
