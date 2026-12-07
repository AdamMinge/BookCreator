import { render, screen, within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { EngineModelStatus, EngineStatus } from '../lib/types'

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
import LocalAiSection from './LocalAiSection.svelte'

const HINT = 'Checks each new picture for the right characters and remakes it if they are wrong (up to 2 more times).'

function checker(overrides: Partial<EngineModelStatus> = {}): EngineModelStatus {
  return {
    id: 'checker',
    tag: 'qwen3-vl:4b-instruct',
    name: 'Picture checker',
    bytes: 3_337_225_651,
    purpose: 'checker',
    state: 'not_installed',
    installed: false,
    done: 0,
    total: 3_337_225_651,
    message: '',
    ...overrides,
  }
}

function engine(overrides: Partial<EngineStatus> = {}): EngineStatus {
  return {
    state: 'not_installed',
    source: 'app',
    message: '',
    done: 0,
    total: 1_678_084_821,
    installed: false,
    version: '0.40.21',
    download_bytes: 1_678_084_821,
    models: [checker()],
    ...overrides,
  }
}

function story(overrides: Partial<EngineModelStatus> = {}): EngineModelStatus {
  return {
    id: 'qwen3.5:9b',
    tag: 'qwen3.5:9b',
    name: 'Qwen3.5 9B — recommended',
    bytes: 6_550_825_550,
    purpose: 'story',
    state: 'not_installed',
    installed: false,
    done: 0,
    total: 6_550_825_550,
    message: '',
    ...overrides,
  }
}

beforeEach(() => {
  vi.resetAllMocks()
  handler = null
})

describe('Local AI engine', () => {
  it('shows the state and an Install button with the size, and installs with progress', async () => {
    vi.mocked(api.get).mockResolvedValueOnce(engine())
    render(LocalAiSection, { checkPictures: true })
    expect(await screen.findByRole('heading', { name: 'Local AI engine' })).toBeInTheDocument()
    expect(screen.getByText('Not installed')).toBeInTheDocument()
    expect(screen.queryByText('Picture checker')).toBeNull() // models come after the engine

    vi.mocked(api.post).mockResolvedValueOnce(engine({ state: 'installing' }))
    await userEvent.click(screen.getByRole('button', { name: 'Install (1.7 GB)' }))
    expect(api.post).toHaveBeenCalledWith('/engine/install')
    handler?.({ type: 'engine', state: 'installing', source: 'app', message: '', done: 839_000_000, total: 1_678_084_821, installed: false })
    expect(await screen.findByText('0.8 GB of 1.7 GB')).toBeInTheDocument()
    expect(screen.getByRole('progressbar', { name: 'Engine download' })).toBeInTheDocument()

    vi.mocked(api.del).mockResolvedValueOnce(engine({ message: 'Install cancelled. Nothing was kept.' }))
    await userEvent.click(screen.getByRole('button', { name: 'Cancel install' }))
    expect(api.del).toHaveBeenCalledWith('/engine/install')
    expect(await screen.findByText('Install cancelled. Nothing was kept.')).toBeInTheDocument()
  })

  it('after install, lists the picture checker with its size and Install', async () => {
    vi.mocked(api.get).mockResolvedValueOnce(engine())
    render(LocalAiSection, { checkPictures: true })
    await screen.findByText('Not installed')
    vi.mocked(api.get).mockResolvedValueOnce(engine({ state: 'stopped', installed: true }))
    handler?.({ type: 'engine', state: 'stopped', source: 'app', message: '', done: 0, total: 1, installed: true })
    const row = (await screen.findByText('Picture checker')).closest('li') as HTMLElement
    expect(within(row).getByText('3.3 GB')).toBeInTheDocument()
    expect(screen.getByText('Installed (starts when needed)')).toBeInTheDocument()
    expect(screen.queryByRole('switch')).toBeNull() // no checker yet, nothing to switch

    vi.mocked(api.post).mockResolvedValueOnce(engine({ state: 'running', installed: true, models: [checker({ state: 'pulling' })] }))
    await userEvent.click(within(row).getByRole('button', { name: 'Install (3.3 GB)' }))
    expect(api.post).toHaveBeenCalledWith('/engine/models/checker')
    handler?.({ type: 'engine_model', model: 'checker', ...checker({ state: 'pulling', done: 1_000_000_000 }) })
    const pulling = (await screen.findByText('1.0 GB of 3.3 GB')).closest('li') as HTMLElement
    expect(within(pulling).getByRole('progressbar', { name: 'Picture checker download' })).toBeInTheDocument()
    handler?.({ type: 'engine_model', model: 'checker', ...checker({ state: 'installed', installed: true }) })
    expect(await screen.findByRole('switch', { name: 'Check pictures' })).toBeChecked()
  })

  it('when the checker is installed, shows the Check pictures switch (on) with its hint, and saves it', async () => {
    vi.mocked(api.get).mockResolvedValueOnce(
      engine({ state: 'running', installed: true, models: [checker({ state: 'installed', installed: true })] }),
    )
    render(LocalAiSection, { checkPictures: true })
    const toggle = await screen.findByRole('switch', { name: 'Check pictures' })
    expect(toggle).toBeChecked()
    expect(screen.getByText(HINT)).toBeInTheDocument()
    expect(toggle).toHaveAccessibleDescription(HINT)
    const row = screen.getByText('Picture checker').closest('li') as HTMLElement
    expect(within(row).getByText('Installed')).toBeInTheDocument()
    expect(within(row).getByRole('button', { name: 'Remove' })).toBeInTheDocument()

    vi.mocked(api.put).mockResolvedValueOnce({ check_pictures: false })
    await userEvent.click(toggle)
    expect(api.put).toHaveBeenCalledWith('/settings', { check_pictures: false })
    expect(toggle).not.toBeChecked()
  })

  it('says when it uses the Ollama already on this computer', async () => {
    vi.mocked(api.get).mockResolvedValueOnce(
      engine({
        state: 'running',
        source: 'system',
        message: 'Using the Ollama already running on this computer; its own settings decide what it sends online.',
      }),
    )
    render(LocalAiSection, { checkPictures: true })
    expect(
      await screen.findByText('Using the Ollama already running on this computer; its own settings decide what it sends online.'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Install \(1\.7/ })).toBeNull()
    expect(screen.getByText('Picture checker')).toBeInTheDocument()
  })

  it('shows a failure in words, with Install to try again', async () => {
    vi.mocked(api.get).mockResolvedValueOnce(
      engine({ state: 'failed', message: 'The engine download is not the expected file (its size or checksum does not match).' }),
    )
    render(LocalAiSection, { checkPictures: true })
    expect(await screen.findByText(/checksum does not match/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Install (1.7 GB)' })).toBeInTheDocument()
  })

  it('Cancel download stops the download only; Remove removes the model', async () => {
    vi.mocked(api.get).mockResolvedValueOnce(
      engine({ state: 'running', installed: true, models: [checker({ state: 'pulling', done: 1_000_000_000 })] }),
    )
    render(LocalAiSection, { checkPictures: true })
    const pulling = (await screen.findByText('1.0 GB of 3.3 GB')).closest('li') as HTMLElement
    vi.mocked(api.del).mockResolvedValueOnce(engine({ state: 'running', installed: true, models: [checker({ state: 'installed', installed: true })] }))
    await userEvent.click(within(pulling).getByRole('button', { name: 'Cancel download' }))
    expect(api.del).toHaveBeenCalledTimes(1)
    expect(api.del).toHaveBeenLastCalledWith('/engine/models/checker/pull')

    const row = screen.getByText('Picture checker').closest('li') as HTMLElement
    vi.mocked(api.del).mockResolvedValueOnce(engine({ state: 'running', installed: true, models: [checker()] }))
    await userEvent.click(await within(row).findByRole('button', { name: 'Remove' }))
    expect(api.del).toHaveBeenCalledTimes(2)
    expect(api.del).toHaveBeenLastCalledWith('/engine/models/checker')
  })

  it('lists the story model with its label and size, and installs and removes it', async () => {
    vi.mocked(api.get).mockResolvedValueOnce(engine({ installed: true, state: 'stopped', models: [checker(), story()] }))
    render(LocalAiSection, { checkPictures: true, storyModel: 'qwen3.5:9b' })
    const models = await screen.findByRole('list', { name: 'Models' })
    const row = within(models).getByText('Qwen3.5 9B — recommended').closest('li') as HTMLElement
    expect(within(row).getByText('Writes the stories')).toBeInTheDocument()
    expect(within(row).getByText('6.6 GB')).toBeInTheDocument()
    expect(screen.queryByRole('combobox', { name: 'Story model' })).toBeNull() // none installed yet

    vi.mocked(api.post).mockResolvedValueOnce(engine({ installed: true, state: 'stopped', models: [checker(), story({ state: 'installed', installed: true })] }))
    await userEvent.click(within(row).getByRole('button', { name: 'Install (6.6 GB)' }))
    expect(api.post).toHaveBeenCalledWith('/engine/models/qwen3.5%3A9b')
    const installed = (await within(screen.getByRole('list', { name: 'Models' })).findByText('Qwen3.5 9B — recommended')).closest('li') as HTMLElement
    vi.mocked(api.del).mockResolvedValueOnce(engine({ installed: true, state: 'stopped', models: [checker(), story()] }))
    await userEvent.click(within(installed).getByRole('button', { name: 'Remove' }))
    expect(api.del).toHaveBeenCalledWith('/engine/models/qwen3.5%3A9b')
  })

  it('offers a Story model choice of the installed story models, and saves it', async () => {
    const other = story({ id: 'other:7b', tag: 'other:7b', name: 'Other 7B — faster', state: 'installed', installed: true })
    vi.mocked(api.get).mockResolvedValueOnce(
      engine({ installed: true, state: 'stopped', models: [checker(), story({ state: 'installed', installed: true }), other, story({ id: 'gone:1b', name: 'Gone 1B' })] }),
    )
    vi.mocked(api.put).mockResolvedValue({})
    render(LocalAiSection, { checkPictures: true, storyModel: 'qwen3.5:9b' })
    const select = await screen.findByRole('combobox', { name: 'Story model' })
    expect(select).toHaveTextContent('Qwen3.5 9B — recommended')
    await userEvent.click(select)
    const options = screen.getAllByRole('option').map((o) => o.textContent)
    expect(options).toEqual(['Qwen3.5 9B — recommended', 'Other 7B — faster']) // only the installed ones
    await userEvent.click(screen.getByRole('option', { name: 'Other 7B — faster' }))
    expect(api.put).toHaveBeenCalledWith('/settings', { story_model: 'other:7b' })
  })

  it('with one story model installed, the Story model choice shows it', async () => {
    vi.mocked(api.get).mockResolvedValueOnce(engine({ installed: true, state: 'stopped', models: [checker(), story({ state: 'installed', installed: true })] }))
    render(LocalAiSection, { checkPictures: true, storyModel: 'qwen3.5:9b' })
    expect(await screen.findByRole('combobox', { name: 'Story model' })).toHaveTextContent('Qwen3.5 9B — recommended')
  })
})
