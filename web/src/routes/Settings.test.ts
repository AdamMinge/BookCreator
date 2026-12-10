import { render, screen, waitFor, within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { choose } from '../lib/testing/select'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { prefs, presets } from '../test-fixtures'

vi.mock('../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../lib/api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn() },
}))

import { api, ApiError } from '../lib/api'
import Settings from './Settings.svelte'

const engine = {
  state: 'not_installed',
  source: 'app',
  message: '',
  done: 0,
  total: 1_678_084_821,
  installed: false,
  version: '0.40.21',
  download_bytes: 1_678_084_821,
  models: [],
}

const readiness = {
  deps: true,
  missing: [],
  gpu: 'NVIDIA GeForce RTX 4060 Laptop GPU',
  vram_gb: 8,
  models: { 'black-forest-labs/FLUX.2-klein-4B': 'ready' },
  ready: true,
  message: 'The local image engine is ready.',
  download_bytes: 15_980_131_745,
  install_command: 'uv sync --extra local',
  engine: 'FLUX.2 klein 4B',
  download: { state: 'idle', done: 0, total: 0, message: '' },
}

function serve() {
  vi.mocked(api.get).mockImplementation(async (path: string) => {
    if (path === '/settings') return prefs
    if (path === '/presets') return presets
    if (path === '/engine') return engine
    if (path === '/local/readiness') return readiness
    if (path === '/openai-key') return { saved: false, where: null, hint: '' }
    throw new Error(`unexpected GET ${path}`)
  })
}

beforeEach(() => {
  serve()
})

describe('Settings, stories written locally', () => {
  it('asks for no key and never asks the server for one', async () => {
    render(Settings)
    await screen.findByRole('heading', { name: 'Local AI engine' })
    expect(screen.queryByRole('heading', { name: /keys/i })).not.toBeInTheDocument()
    expect(document.body).not.toHaveTextContent(/\bkeys?\b/i)
    expect(vi.mocked(api.get).mock.calls.map((c) => c[0])).not.toContain('/openai-key')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('has no provider to choose, and no model box for one', async () => {
    render(Settings)
    await screen.findByRole('heading', { name: 'Local AI engine' })
    expect(screen.queryByRole('combobox', { name: /provider/i })).not.toBeInTheDocument()
    expect(screen.queryByLabelText(/provider/i)).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Text model')).not.toBeInTheDocument()
    expect(screen.queryByLabelText(/image model/i)).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Image quality')).not.toBeInTheDocument()
    expect(document.body).not.toHaveTextContent(/provider/i)
  })

  it('says stories and pictures are made on this computer, and tests each', async () => {
    vi.mocked(api.post).mockResolvedValue({ ok: true, message: 'Connected.' })
    render(Settings)
    const stories = within(await screen.findByRole('region', { name: 'Stories' }))
    expect(stories.getByText(/written on this computer/)).toBeInTheDocument()
    await userEvent.click(stories.getByRole('button', { name: 'Test story model' }))
    expect(api.post).toHaveBeenCalledWith('/settings/test-text')
    const pictures = within(screen.getByRole('region', { name: 'Pictures' }))
    await userEvent.click(pictures.getByRole('button', { name: 'Test picture engine' }))
    expect(api.post).toHaveBeenCalledWith('/settings/test-images')
  })

  it('names the picture model field "Picture model", not one more "local engine"', async () => {
    render(Settings)
    const pictures = within(await screen.findByRole('region', { name: 'Pictures' }))
    const field = pictures.getByLabelText('Picture model')
    expect(field).toHaveAccessibleDescription('Leave empty for the default picture engine.')
    expect(screen.queryByLabelText('Local engine')).not.toBeInTheDocument()
  })

  it('offers OpenAI: the key, the model and what is sent show only once it is chosen', async () => {
    vi.mocked(api.put).mockImplementation(async (_p: string, body: unknown) => ({ ...prefs, ...(body as object) }))
    render(Settings)
    const stories = within(await screen.findByRole('region', { name: 'Stories' }))
    expect(stories.queryByLabelText('OpenAI API key')).not.toBeInTheDocument()
    await choose(document.body, 'Stories are written by', /^OpenAI/)
    expect(await stories.findByLabelText('OpenAI API key')).toBeInTheDocument()
    expect(stories.getByLabelText('OpenAI model')).toHaveValue('gpt-6-luna')
    expect(stories.getByText(/are sent to OpenAI/)).toHaveTextContent('Photos and pictures never are')
    expect(stories.queryByText(/written on this computer/)).not.toBeInTheDocument()
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/settings', { story_writer: 'openai' }), { timeout: 3000 })
  })

  it('opens at Stories when the missing key leads there', async () => {
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path === '/settings') return { ...prefs, story_writer: 'local' }
      if (path === '/presets') return presets
      if (path === '/engine') return engine
      if (path === '/local/readiness') return readiness
      return { saved: false, where: null, hint: '' }
    })
    render(Settings, { section: 'stories' })
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Stories' })).toHaveFocus())
    // the default writer is local, but a book asked for the key: it can be added here
    expect(await screen.findByLabelText('OpenAI API key')).toBeInTheDocument()
  })

  it('never sends a provider or a text model when the settings are saved', async () => {
    vi.mocked(api.put).mockImplementation(async (_p: string, body: unknown) => ({ ...prefs, ...(body as object) }))
    render(Settings)
    await screen.findByLabelText('Local quality')
    await choose(document.body, 'Local quality', /^Best/)
    await waitFor(() => expect(api.put).toHaveBeenCalled(), { timeout: 3000 })
    const sent = Object.assign({}, ...vi.mocked(api.put).mock.calls.map((c) => c[1]))
    expect(sent).toEqual({ local_quality: 'best' })
  })
})

describe('Settings preferences', () => {
  it('shows a server error next to its field and keeps the value', async () => {
    vi.mocked(api.put).mockRejectedValue(
      new ApiError(422, 'Some values are not valid.', { fields: { books_dir: 'The folder cannot be created' } }),
    )
    render(Settings)
    const box = await screen.findByLabelText('New books are created in')
    await userEvent.clear(box)
    await userEvent.type(box, '/nope')
    await waitFor(() => expect(screen.getByText('The folder cannot be created')).toBeInTheDocument(), { timeout: 3000 })
    expect(box).toHaveValue('/nope')
  })

  it('browses for the books and cache folders and saves the pick', async () => {
    const choose = vi.fn().mockResolvedValueOnce('/picked/books').mockResolvedValueOnce('/picked/cache')
    ;(window as any).pywebview = { api: { choose_folder: choose } }
    vi.mocked(api.put).mockImplementation(async (_p: string, body: unknown) => ({ ...prefs, ...(body as object) }))
    try {
      render(Settings)
      const books = await screen.findByLabelText('New books are created in')
      const browse = screen.getAllByRole('button', { name: 'Browse…' })
      expect(browse).toHaveLength(2)
      await userEvent.click(browse[0])
      expect(books).toHaveValue('/picked/books')
      expect(choose).toHaveBeenCalledWith(prefs.books_dir)
      await userEvent.click(browse[1])
      expect(screen.getByLabelText('Cache folder')).toHaveValue('/picked/cache')
      await waitFor(() => expect(api.put).toHaveBeenCalled(), { timeout: 3000 })
      const sent = Object.assign({}, ...vi.mocked(api.put).mock.calls.map((c) => c[1]))
      expect(sent).toMatchObject({ books_dir: '/picked/books', cache_dir: '/picked/cache' })
    } finally {
      delete (window as any).pywebview
    }
  })

  it('has no Browse button in a plain browser', async () => {
    render(Settings)
    await screen.findByLabelText('New books are created in')
    expect(screen.queryByRole('button', { name: 'Browse…' })).toBeNull()
  })
})

describe('Settings language search', () => {
  it('does not count typing in the language search as an edit: no "Unsaved changes", no save', async () => {
    render(Settings)
    await userEvent.click(await screen.findByRole('combobox', { name: 'Language' }))
    await userEvent.type(screen.getByRole('searchbox'), 'pol')
    expect(screen.queryByText('Unsaved changes')).not.toBeInTheDocument()
    expect(api.put).not.toHaveBeenCalled()
  })
})

describe('Settings local quality', () => {
  it('offers Fast / Balanced / Best and shows the advanced values only for Custom', async () => {
    vi.mocked(api.put).mockImplementation(async (_p: string, body: unknown) => ({ ...prefs, ...(body as object) }))
    render(Settings)
    const quality = await screen.findByLabelText('Local quality')
    expect(quality).toHaveTextContent('Balanced')
    await userEvent.click(quality)
    expect(screen.getByRole('option', { name: 'Best: slower, more detail' })).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByLabelText('Local steps')).toBeNull()
    await choose(document.body, 'Local quality', /^Custom/)
    expect(screen.getByLabelText('Local steps')).toHaveValue('4')
    expect(screen.getByLabelText('Local picture size (px)')).toHaveValue('1024')
    await waitFor(() => expect(api.put).toHaveBeenCalled(), { timeout: 3000 })
    const sent = Object.assign({}, ...vi.mocked(api.put).mock.calls.map((c) => c[1]))
    expect(sent).toMatchObject({ local_quality: 'custom' })
  })

  it('checks the local GPU by itself, and offers to check again', async () => {
    render(Settings)
    expect(await screen.findByRole('button', { name: 'Check again' })).toBeInTheDocument()
    expect(vi.mocked(api.get).mock.calls.some((c) => c[0] === '/local/readiness')).toBe(true)
  })
})

describe('Settings, Local AI engine', () => {
  it('opens at the Local AI engine section when asked to', async () => {
    render(Settings, { section: 'local-ai' })
    const heading = await screen.findByRole('heading', { name: 'Local AI engine' })
    await waitFor(() => expect(document.activeElement).toBe(heading))
  })
})
