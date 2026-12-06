import { render, screen, within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { LocalReadiness } from '../lib/types'

vi.mock('../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../lib/api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn() },
}))

let handler: ((event: Record<string, unknown>) => void) | null = null
vi.mock('../lib/events', () => ({
  subscribe: (_book: string | null, h: (event: Record<string, unknown>) => void) => {
    handler = h
    return () => (handler = null)
  },
}))

import { api } from '../lib/api'
import LocalEngineSection from './LocalEngineSection.svelte'

function readiness(overrides: Partial<LocalReadiness> = {}): LocalReadiness {
  return {
    deps: true,
    missing: [],
    gpu: 'NVIDIA GeForce RTX 4060 Laptop GPU',
    vram_gb: 8,
    models: { 'black-forest-labs/FLUX.2-klein-4B': 'missing' },
    ready: false,
    message: 'The local image engine is not ready: its model is not downloaded yet.',
    download_bytes: 15_980_131_745,
    install_command: 'uv sync --extra local',
    engine: 'FLUX.2 klein 4B',
    download: { state: 'idle', done: 0, total: 15_980_131_745, message: '' },
    ...overrides,
  }
}

beforeEach(() => {
  vi.resetAllMocks()
  handler = null
})

describe('Local GPU readiness', () => {
  it('checks only when asked (or when local is the provider)', async () => {
    render(LocalEngineSection)
    expect(api.get).not.toHaveBeenCalled()
    vi.mocked(api.get).mockResolvedValueOnce(readiness())
    await userEvent.click(screen.getByRole('button', { name: 'Check local GPU' }))
    expect(api.get).toHaveBeenCalledWith('/local/readiness')
    expect(await screen.findByText(/RTX 4060/)).toBeInTheDocument()
  })

  it('says what to run when packages are missing and offers no download', async () => {
    vi.mocked(api.get).mockResolvedValueOnce(
      readiness({
        deps: false,
        missing: ['torch', 'diffusers'],
        gpu: null,
        vram_gb: null,
        message: 'The local image engine is not ready: it needs extra packages. Or choose OpenAI as the image provider.',
      }),
    )
    render(LocalEngineSection, { auto: true })
    expect(await screen.findByText('uv sync --extra local')).toBeInTheDocument()
    expect(screen.getByText(/Missing: torch, diffusers/)).toBeInTheDocument()
    expect(screen.getByText(/choose OpenAI/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Download model…' })).toBeDisabled()
  })

  it('shows the size and downloads only after a confirmation, with progress and cancel', async () => {
    vi.mocked(api.get).mockResolvedValueOnce(readiness())
    render(LocalEngineSection, { auto: true })
    expect(await screen.findByText(/16\.0 GB download/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Download model…' }))
    const dialog = await screen.findByRole('dialog', { name: 'Download the local model?' })
    expect(within(dialog).getByText(/about 16\.0 GB/)).toBeInTheDocument()
    expect(api.post).not.toHaveBeenCalled() // nothing starts before the confirmation

    vi.mocked(api.post).mockResolvedValueOnce({ state: 'running', done: 0, total: 15_980_131_745, message: '' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Download 16.0 GB' }))
    expect(api.post).toHaveBeenCalledWith('/local/download', { size_bytes: 15_980_131_745 })

    handler?.({ type: 'local_download', state: 'running', done: 8_000_000_000, total: 15_980_131_745, message: '' })
    expect(await screen.findByText('8.0 GB of 16.0 GB')).toBeInTheDocument()
    expect(screen.getByRole('progressbar', { name: 'Model download' })).toBeInTheDocument()

    vi.mocked(api.post).mockResolvedValueOnce({ state: 'running', done: 8_000_000_000, total: 1, message: '' })
    vi.mocked(api.get).mockResolvedValueOnce(readiness({ models: { 'black-forest-labs/FLUX.2-klein-4B': 'partial' } }))
    await userEvent.click(screen.getByRole('button', { name: 'Cancel download' }))
    expect(api.post).toHaveBeenLastCalledWith('/local/download/cancel')
    handler?.({ type: 'local_download', state: 'cancelled', done: 8_000_000_000, total: 1, message: 'Download stopped.' })
    expect(await screen.findByRole('button', { name: 'Continue download…' })).toBeInTheDocument()
    expect(screen.getByText('Partly downloaded')).toBeInTheDocument()
  })

  it('shows no progress bar and no download button when the model is ready', async () => {
    vi.mocked(api.get).mockResolvedValueOnce(
      readiness({ ready: true, models: { 'black-forest-labs/FLUX.2-klein-4B': 'ready' }, message: 'Ready.' }),
    )
    render(LocalEngineSection, { auto: true })
    expect(await screen.findByText('Downloaded')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Download/ })).toBeNull()
    expect(screen.queryByRole('progressbar')).toBeNull()
  })
})
