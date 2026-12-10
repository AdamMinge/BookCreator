import { render, screen, waitFor, within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { choose } from '../../lib/testing/select'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn(), upload: vi.fn() },
}))

import { api, ApiError } from '../../lib/api'
import { makePayload, makeSpec } from '../../test-fixtures'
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

describe('Saving the settings', () => {
  it('BookSettings saves through PUT settings without characters', async () => {
    vi.mocked(api.put).mockImplementation(async () => makePayload())
    show()
    const title = screen.getByLabelText('Title')
    await userEvent.clear(title)
    await userEvent.type(title, 'Moon Rabbit 2')
    await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1), { timeout: 3000 })
    const [path, body] = vi.mocked(api.put).mock.calls[0]
    expect(path).toBe('/books/moon-rabbit/settings')
    expect(body).toEqual({ title: 'Moon Rabbit 2' }) // only what changed: no characters, style, format
    expect(body).not.toHaveProperty('characters')
    expect(body).not.toHaveProperty('style')
  })

  it('sends only the changed keys of the text and generation settings', async () => {
    vi.mocked(api.put).mockImplementation(async () => makePayload())
    show()
    const body = screen.getByLabelText('Text size (pt)')
    await userEvent.clear(body)
    await userEvent.type(body, '18')
    await waitFor(() => expect(api.put).toHaveBeenCalled(), { timeout: 3000 })
    expect(vi.mocked(api.put).mock.calls.at(-1)![1]).toEqual({ typography: { body_pt: 18 } })
  })
})

describe('Local quality', () => {
  it('saves the chosen quality with the book, and checks custom values', async () => {
    vi.mocked(api.put).mockImplementation(async () => makePayload())
    show()
    const quality = screen.getByLabelText('Local quality')
    expect(quality).toHaveTextContent('Balanced')
    await choose(document.body, 'Local quality', /^Best/)
    await waitFor(() => expect(api.put).toHaveBeenCalled(), { timeout: 3000 })
    const patch = vi.mocked(api.put).mock.calls.at(-1)![1] as { generation: { local_quality: string } }
    expect(patch.generation).toEqual({ local_quality: 'best' })

    await choose(document.body, 'Local quality', /^Custom/)
    const size = screen.getByLabelText('Local picture size (px)')
    await userEvent.clear(size)
    await userEvent.type(size, '1000')
    expect(await screen.findByText('Enter a multiple of 64 from 512 to 1536.')).toBeInTheDocument()
  })

  it('is off in a read-only book', () => {
    show(true)
    expect(screen.getByLabelText('Local quality')).toBeDisabled()
  })
})

// -------------------------------------------------------------------- based on a preset

const answer = (over: Record<string, unknown> = {}) => ({
  kind: 'style',
  preset_id: 'storybook',
  preset_name: 'Storybook',
  exists: true,
  differs: true,
  changes: ['prompt', 'palette'],
  blocked: null,
  applied: false,
  token: 'token-1',
  stale: { characters: [{ id: 'max', name: 'Max' }], places: [], illustrations: [{ id: 'ill-1', name: 'Page 1' }, { id: 'cover', name: 'Cover' }] },
  ...over,
})

function presetStatus(style: unknown, format: unknown) {
  vi.mocked(api.get).mockImplementation(async (path: string) => {
    if (path.endsWith('/preset-update/style')) return style
    if (path.endsWith('/preset-update/format')) return format
    return undefined
  })
}

describe('Based on a preset', () => {
  it('says what each setting is based on, and whether the preset has moved on', async () => {
    presetStatus(answer(), answer({ kind: 'format', preset_id: 'square-picture-book', preset_name: 'Square picture book', differs: false, changes: [], stale: { characters: [], places: [], illustrations: [] } }))
    show()
    const section = await screen.findByRole('group', { name: 'Presets' })
    expect(await within(section).findByText(/Art style: Storybook/)).toBeInTheDocument()
    expect(within(section).getByText(/based on the preset “storybook”/i)).toBeInTheDocument()
    expect(within(section).getByText(/The preset has changed since this book took its copy/)).toBeInTheDocument()
    expect(within(section).getByText(/Format: Square picture book/)).toBeInTheDocument()
    expect(within(section).getByText(/matches its preset/i)).toBeInTheDocument()
    expect(within(section).getByRole('button', { name: 'Update art style from preset' })).toBeEnabled()
    expect(within(section).getByRole('button', { name: 'Update format from preset' })).toBeDisabled()
  })

  it('says so when the preset is gone, and offers nothing', async () => {
    presetStatus(answer({ exists: false, differs: false, changes: [], stale: { characters: [], places: [], illustrations: [] } }), answer({ kind: 'format', differs: false, changes: [] }))
    show()
    const section = await screen.findByRole('group', { name: 'Presets' })
    expect(await within(section).findByText(/no longer exists.*keeps its own copy/i)).toBeInTheDocument()
    expect(within(section).getByRole('button', { name: 'Update art style from preset' })).toBeDisabled()
  })

  it('names what would go out of date before anything is changed, then updates only on the click', async () => {
    presetStatus(answer(), answer({ kind: 'format', differs: false, changes: [] }))
    const onsaved = vi.fn()
    render(BookSettings, { bookId: 'moon-rabbit', book: makePayload(), onsaved })
    await userEvent.click(await screen.findByRole('button', { name: 'Update art style from preset' }))
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/preset-update', { kind: 'style', dry_run: true })
    // the answer to the dry run is what the dialog shows
    vi.mocked(api.post).mockReset()
    vi.mocked(api.post).mockResolvedValueOnce(answer())
    await userEvent.click(await screen.findByRole('button', { name: 'Update art style from preset' }))
    const dialog = await screen.findByRole('dialog', { name: 'Update the art style from its preset?' })
    expect(within(dialog).getByText(/prompt/)).toBeInTheDocument()
    expect(within(dialog).getByText(/Max/)).toBeInTheDocument()
    expect(within(dialog).getByText(/Page 1/)).toBeInTheDocument()
    expect(within(dialog).getByText(/Cover/)).toBeInTheDocument()
    expect(api.post).toHaveBeenCalledTimes(1) // nothing was changed yet

    const payload = makePayload()
    vi.mocked(api.post).mockResolvedValueOnce({ ...answer({ applied: true }), book: payload })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Update and mark 3 items out of date' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/preset-update', { kind: 'style', dry_run: false, token: 'token-1' })
    await waitFor(() => expect(onsaved).toHaveBeenCalledWith(payload))
  })

  it('names the places and things that would go out of date, and counts them', async () => {
    const stale = { characters: [], places: [{ id: 'garden', name: 'Grandma\u2019s garden' }, { id: 'bike', name: 'Red bike' }], illustrations: [] }
    presetStatus(answer({ stale }), answer({ kind: 'format', differs: false, changes: [] }))
    const onsaved = vi.fn()
    render(BookSettings, { bookId: 'moon-rabbit', book: makePayload(), onsaved })
    vi.mocked(api.post).mockResolvedValueOnce(answer({ stale }))
    await userEvent.click(await screen.findByRole('button', { name: 'Update art style from preset' }))
    const dialog = await screen.findByRole('dialog', { name: 'Update the art style from its preset?' })
    expect(within(dialog).queryByText('Nothing will go out of date.')).not.toBeInTheDocument()
    expect(within(dialog).getByText('Grandma\u2019s garden (look of a place or thing)')).toBeInTheDocument()
    expect(within(dialog).getByText('Red bike (look of a place or thing)')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Update and mark 2 items out of date' })).toBeInTheDocument()
  })

  it('shows a fresh look when the preset changed while the dialog was open', async () => {
    presetStatus(answer(), answer({ kind: 'format', differs: false, changes: [] }))
    const onsaved = vi.fn()
    render(BookSettings, { bookId: 'moon-rabbit', book: makePayload(), onsaved })
    vi.mocked(api.post).mockResolvedValueOnce(answer())
    await userEvent.click(await screen.findByRole('button', { name: 'Update art style from preset' }))
    const dialog = await screen.findByRole('dialog', { name: 'Update the art style from its preset?' })
    // the preset was edited meanwhile: the server refuses, and the author sees what would happen now
    vi.mocked(api.post).mockRejectedValueOnce(new ApiError(409, 'The preset or the book changed while you were looking at this.', { code: 'preset_changed' }))
    vi.mocked(api.post).mockResolvedValueOnce(answer({ token: 'token-2', changes: ['prompt', 'palette', 'description'] }))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Update and mark 3 items out of date' }))
    const again = await screen.findByRole('dialog', { name: 'Update the art style from its preset?' })
    expect(within(again).getByText(/the preset changed while you were looking/i)).toBeInTheDocument()
    expect(within(again).getByText(/description/)).toBeInTheDocument()
    expect(onsaved).not.toHaveBeenCalled()
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/preset-update', { kind: 'style', dry_run: true })
    // and only that new look can be confirmed
    vi.mocked(api.post).mockResolvedValueOnce({ ...answer({ applied: true, token: 'token-2' }), book: makePayload() })
    await userEvent.click(within(again).getByRole('button', { name: 'Update and mark 3 items out of date' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/preset-update', { kind: 'style', dry_run: false, token: 'token-2' })
  })

  it('changes nothing when the author keeps the book as it is', async () => {
    presetStatus(answer(), answer({ kind: 'format', differs: false, changes: [] }))
    show()
    vi.mocked(api.post).mockResolvedValueOnce(answer())
    await userEvent.click(await screen.findByRole('button', { name: 'Update art style from preset' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Keep this book as it is' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(api.post).toHaveBeenCalledTimes(1)
  })

  it('says plainly when nothing would go out of date', async () => {
    presetStatus(answer({ changes: ['name'], stale: { characters: [], places: [], illustrations: [] } }), answer({ kind: 'format', differs: false, changes: [] }))
    show()
    vi.mocked(api.post).mockResolvedValueOnce(answer({ changes: ['name'], stale: { characters: [], places: [], illustrations: [] } }))
    await userEvent.click(await screen.findByRole('button', { name: 'Update art style from preset' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/Nothing will go out of date/)).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Update' })).toBeInTheDocument()
  })

  it('explains a refusal instead of offering the update', async () => {
    presetStatus(answer(), answer({ kind: 'format', differs: true, changes: ['bleed_mm'] }))
    show()
    vi.mocked(api.post).mockResolvedValueOnce(answer({ kind: 'format', blocked: 'The page size A4 is not in the preset any more.' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Update format from preset' }))
    const dialog = await screen.findByRole('dialog', { name: 'This book cannot take that format' })
    expect(within(dialog).getByText(/A4 is not in the preset/)).toBeInTheDocument()
    expect(within(dialog).queryByRole('button', { name: /^Update/ })).not.toBeInTheDocument()
  })

  it('is off in a read-only book', async () => {
    presetStatus(answer(), answer({ kind: 'format', differs: true }))
    show(true)
    expect(await screen.findByRole('button', { name: 'Update art style from preset' })).toBeDisabled()
  })
})

describe('Book settings wording and layout', () => {
  beforeEach(() => {
    vi.mocked(api.get).mockResolvedValue(null)
  })

  it('shows the language by name and saves its code', async () => {
    vi.mocked(api.put).mockImplementation(async (_path: string, patch: unknown) => makePayload({ spec: { ...makePayload().spec, ...(patch as object) } }))
    show()
    const language = screen.getByRole('combobox', { name: 'Language' })
    expect(language).toHaveTextContent('English')
    await choose(document.body, 'Language', 'Polski')
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/books/moon-rabbit/settings', { language: 'pl' }), { timeout: 3000 })
  })

  it('shows the number of story pages read-only, with a link to Pages', () => {
    show()
    expect(screen.queryByRole('textbox', { name: 'Number of story pages' })).not.toBeInTheDocument()
    expect(screen.getByTestId('page-count')).toHaveTextContent('12')
    expect(screen.getByRole('link', { name: /Change it in Pages/ })).toHaveAttribute('href', '#/book/moon-rabbit/pages')
  })

  it('keeps the AI and picture settings in a closed Advanced section', () => {
    show()
    const advanced = screen.getByText('Advanced').closest('details')!
    expect(advanced).not.toHaveAttribute('open')
    expect(within(advanced).getByText('AI for this book')).toBeInTheDocument()
    expect(within(advanced).getByRole('button', { name: 'Clean up unused images…' })).toBeInTheDocument()
    expect(screen.getByLabelText('Title').closest('details')).toBeNull()
  })

  it('opens Advanced when one of its fields has a server error, and lets the author close it afterwards', async () => {
    vi.mocked(api.put).mockRejectedValue(
      new ApiError(422, 'Some values are not valid.', { fields: { 'generation.design_versions': 'Input should be greater than 0' } }),
    )
    show()
    const advanced = screen.getByText('Advanced').closest('details')!
    expect(advanced).not.toHaveAttribute('open')
    await userEvent.type(screen.getByLabelText('Dedication'), 'For Mia')
    expect(await screen.findByText('Input should be greater than 0', {}, { timeout: 3000 })).toBeInTheDocument()
    await waitFor(() => expect(advanced).toHaveAttribute('open'))
    // it cannot be closed on top of an error
    await userEvent.click(screen.getByText('Advanced'))
    expect(advanced).toHaveAttribute('open')
  })

  it('opens Advanced for a mistake in one of its fields, and the author can close it when there is none', async () => {
    show()
    const advanced = screen.getByText('Advanced').closest('details')!
    const field = screen.getByLabelText('Versions per character design')
    await userEvent.clear(field)
    await userEvent.type(field, 'x')
    await waitFor(() => expect(advanced).toHaveAttribute('open'))
    await userEvent.clear(field)
    await userEvent.type(field, '3')
    await waitFor(() => expect(advanced).toHaveAttribute('open')) // still open: the author did not close it
    await userEvent.click(screen.getByText('Advanced'))
    await waitFor(() => expect(advanced).not.toHaveAttribute('open'))
  })
})

describe('Genre', () => {
  const GENRE_LABELS = [
    'Bedtime story', 'Fairy tale', 'Adventure', 'Fantasy', 'Mystery', 'Comedy', 'Friendship & everyday life',
    'Science fiction', 'Drama', 'Horror / spooky', 'Romance', 'Myth & legend', 'Other…',
  ]

  it('offers the genres of the design, in order, and saves the chosen one', async () => {
    vi.mocked(api.put).mockImplementation(async () => makePayload())
    show()
    await userEvent.click(screen.getByRole('combobox', { name: 'Genre' }))
    const options = within(screen.getByRole('listbox')).getAllByRole('option')
    expect(options.map((o) => o.textContent?.trim())).toEqual(GENRE_LABELS)
    await userEvent.keyboard('{Escape}')
    await choose(document.body, 'Genre', 'Horror / spooky')
    await waitFor(() => expect(api.put).toHaveBeenCalled(), { timeout: 3000 })
    expect(vi.mocked(api.put).mock.calls.at(-1)![1]).toEqual({ genre: 'horror' })
  })

  it('“Other…” shows a text box, and what is typed there is the genre', async () => {
    vi.mocked(api.put).mockImplementation(async () => makePayload())
    show()
    expect(screen.queryByLabelText('Your genre')).not.toBeInTheDocument()
    await choose(document.body, 'Genre', 'Other…')
    await userEvent.type(screen.getByLabelText('Your genre'), 'Space western')
    await waitFor(() => expect(vi.mocked(api.put).mock.calls.at(-1)?.[1]).toEqual({ genre: 'Space western' }), { timeout: 3000 })
  })

  it('a book with its own genre opens with “Other…” and its words', () => {
    const spec = makeSpec({ story: { premise: '', tone: '', themes: [], must_include: [], avoid: [], genre: 'Space western' } })
    render(BookSettings, { bookId: 'moon-rabbit', book: makePayload({ spec }), onsaved: vi.fn() })
    expect(screen.getByRole('combobox', { name: 'Genre' })).toHaveTextContent('Other…')
    expect(screen.getByLabelText('Your genre')).toHaveValue('Space western')
  })

  it('a book with a listed genre shows it by name', () => {
    const spec = makeSpec({ story: { premise: '', tone: '', themes: [], must_include: [], avoid: [], genre: 'myth' } })
    render(BookSettings, { bookId: 'moon-rabbit', book: makePayload({ spec }), onsaved: vi.fn() })
    expect(screen.getByRole('combobox', { name: 'Genre' })).toHaveTextContent('Myth & legend')
    expect(screen.queryByLabelText('Your genre')).not.toBeInTheDocument()
  })
})

describe('AI for this book, local only', () => {
  const story = (id: string, name: string, installed: boolean) => ({
    id, tag: id, name, bytes: 6_600_000_000, purpose: 'story', state: installed ? 'installed' : 'not_installed',
    installed, done: 0, total: 0, message: '',
  })
  const engine = {
    state: 'stopped', source: 'app', message: '', done: 0, total: 0, installed: true, version: '0.40.21', download_bytes: 0,
    models: [
      { ...story('checker', 'Picture checker', true), purpose: 'checker' },
      story('qwen3.5:9b', 'Qwen3.5 9B', true),
      story('other:4b', 'Other 4B', false),
    ],
  }

  beforeEach(() => {
    vi.mocked(api.get).mockImplementation(async (path: string) => (path === '/engine' ? engine : null))
  })

  it('has no provider to choose, and no fields for one', () => {
    show()
    expect(screen.queryByLabelText(/provider/i)).not.toBeInTheDocument()
    expect(screen.queryByLabelText(/image model/i)).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Image quality')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Text model')).not.toBeInTheDocument()
    expect(document.body).not.toHaveTextContent(/provider/i)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('offers the story models, the one chosen in Settings first, and saves a choice for this book', async () => {
    vi.mocked(api.put).mockImplementation(async () => makePayload())
    show()
    const select = screen.getByRole('combobox', { name: 'Story model' })
    expect(select).toHaveTextContent('The one chosen in Settings')
    await userEvent.click(select)
    const options = await screen.findAllByRole('option')
    expect(options.map((o) => o.textContent?.trim())).toEqual(['The one chosen in Settings', 'Qwen3.5 9B', 'Other 4B (not installed)'])
    await userEvent.keyboard('{Escape}')
    await choose(document.body, 'Story model', 'Qwen3.5 9B')
    await waitFor(() => expect(api.put).toHaveBeenCalled(), { timeout: 3000 })
    expect(vi.mocked(api.put).mock.calls.at(-1)![1]).toEqual({ generation: { text_model: 'qwen3.5:9b' } })
  })

  it('lets OpenAI write this book, and then has no local story model to choose', async () => {
    vi.mocked(api.put).mockImplementation(async () => makePayload())
    show()
    expect(screen.getByRole('combobox', { name: 'Text is written by' })).toHaveTextContent('This computer')
    await choose(document.body, 'Text is written by', /^OpenAI/)
    expect(screen.queryByRole('combobox', { name: 'Story model' })).not.toBeInTheDocument()
    await waitFor(() => expect(api.put).toHaveBeenCalled(), { timeout: 3000 })
    expect(vi.mocked(api.put).mock.calls.at(-1)![1]).toEqual({ generation: { story_writer: 'openai' } })
  })

  it('still shows the book’s own story model when the engine cannot be read', async () => {
    vi.mocked(api.get).mockRejectedValue(new Error('down'))
    const payload = makePayload()
    payload.spec.generation.text_model = 'qwen3.5:9b'
    render(BookSettings, { bookId: 'moon-rabbit', book: payload, onsaved: vi.fn() })
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Story model' })).toHaveTextContent('qwen3.5:9b'))
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })
})
