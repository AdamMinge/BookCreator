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

let secrets: unknown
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

function serve() {
  vi.mocked(api.get).mockImplementation(async (path: string) => {
    if (path === '/settings') return prefs
    if (path === '/secrets') return secrets
    if (path === '/presets') return presets
    if (path === '/engine') return engine
    throw new Error(`unexpected GET ${path}`)
  })
}

beforeEach(() => {
  secrets = {
    keyring_available: true,
    secrets: {
      openai_api_key: { source: 'env', hint: 'ab12' },
      anthropic_api_key: { source: null, hint: '' },
    },
  }
  serve()
})

describe('Settings keys', () => {
  it('shows a key from the environment as such and does not let it be edited', async () => {
    render(Settings)
    expect(await screen.findByText('from environment')).toBeInTheDocument()
    expect(screen.getByLabelText('OpenAI API key')).toBeDisabled()
    expect(screen.getByLabelText('Anthropic API key')).toBeEnabled()
  })

  it('offers a session-only key when there is no keyring', async () => {
    vi.mocked(api.put).mockImplementation(async (path: string, body: unknown) => {
      if ((body as { persist: boolean }).persist) {
        throw new ApiError(409, 'No keyring is available', { code: 'no_keyring' })
      }
      return { source: 'session', hint: 'wxyz' }
    })
    render(Settings)
    await userEvent.type(await screen.findByLabelText('Anthropic API key'), 'sk-test-wxyz')
    const group = within(screen.getByRole('group', { name: 'Anthropic API key settings' }))
    await userEvent.click(group.getByRole('button', { name: 'Save key' }))
    expect(api.put).toHaveBeenCalledWith('/secrets/anthropic_api_key', { value: 'sk-test-wxyz', persist: true })

    const session = await screen.findByRole('button', { name: 'Use for this session only' })
    expect(screen.getByText(/No keyring is available/)).toBeInTheDocument()
    await userEvent.click(session)
    expect(api.put).toHaveBeenLastCalledWith('/secrets/anthropic_api_key', { value: 'sk-test-wxyz', persist: false })
    expect(await screen.findByText('this session only')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Use for this session only' })).toBeNull()
  })

  it('shows a short key without a hint', async () => {
    secrets = {
      keyring_available: true,
      secrets: { openai_api_key: { source: 'keyring', hint: '' }, anthropic_api_key: { source: null, hint: '' } },
    }
    render(Settings)
    expect(await screen.findByText('saved in the system keyring')).toBeInTheDocument()
    expect(screen.queryByText(/ending in/)).toBeNull()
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

  it('has a local GPU check, which runs by itself for the local default', async () => {
    render(Settings)
    expect(await screen.findByRole('button', { name: 'Check local GPU' })).toBeInTheDocument()
    await waitFor(() => expect(vi.mocked(api.get).mock.calls.some((c) => c[0] === '/local/readiness')).toBe(true))
  })
})

describe('Settings, Local AI engine', () => {
  it('opens at the Local AI engine section when asked to', async () => {
    render(Settings, { section: 'local-ai' })
    const heading = await screen.findByRole('heading', { name: 'Local AI engine' })
    await waitFor(() => expect(document.activeElement).toBe(heading))
  })

  it('offers the local story model as the text provider, and it is the default', async () => {
    render(Settings)
    const select = await screen.findByRole('combobox', { name: 'Text provider' })
    expect(select).toHaveTextContent('Local (this computer)')
  })
})
