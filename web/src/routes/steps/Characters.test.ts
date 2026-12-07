import { render, screen, waitFor, within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn(), upload: vi.fn() },
}))

import { api, ApiError } from '../../lib/api'
import type { BookPayload, CandidateList, JobRun } from '../../lib/types'
import { makePayload, makeSpec } from '../../test-fixtures'
import Characters from './Characters.svelte'

const max = {
  id: 'max',
  name: 'Max',
  kind: 'human' as const,
  role: '',
  description: 'A tall boy with red hair',
  personality: '',
  outfits: { everyday: 'a green jumper', pyjamas: 'blue pyjamas' },
  default_outfit: 'everyday',
  photos: [] as string[],
  use_photos_with_openai: false,
}

function bookWith(overrides: Partial<BookPayload> = {}, character = max): BookPayload {
  return makePayload({
    spec: makeSpec({ characters: [character] }),
    statuses: { references: { max: 'missing' }, illustrations: {} },
    ...overrides,
  })
}

function list(target: string, ids: string[], selected: string | null, extra: object = {}): CandidateList {
  return {
    target,
    selected,
    candidates: ids.map((id) => ({
      id,
      path: `characters/max/${target.replace(/\//g, '-')}/${id}.png`,
      created_at: '2026-12-06T10:00:00',
      provider: 'fake',
      model: 'fake',
      stale: false,
      ...extra,
    })),
  }
}

/** What the candidates route answers, by target. */
function serve(lists: Record<string, CandidateList>): void {
  vi.mocked(api.get).mockImplementation(async (path: string) => {
    const target = decodeURIComponent(path.split('target=')[1] ?? '')
    return lists[target] ?? list(target, [], null)
  })
}

const everyRole = (extra: object = {}) => ({
  'design/max': list('design/max', ['d1', 'd2'], 'd2'),
  'view/max/face': list('view/max/face', ['f1'], 'f1', { from_design: 'd2' }),
  'view/max/body': list('view/max/body', ['b1'], 'b1', { from_design: 'd2' }),
  'view/max/three_quarter': list('view/max/three_quarter', ['t1'], 't1', { from_design: 'd2' }),
  ...extra,
})

function show(book: BookPayload, runs: JobRun[] = []) {
  const onbook = vi.fn()
  render(Characters, { bookId: 'moon-rabbit', book, runs, onbook })
  return onbook
}

beforeEach(() => {
  vi.resetAllMocks()
  serve({})
})

describe('Characters', () => {
  it('chooses a candidate with POST select and offers Undo', async () => {
    serve({ 'design/max': list('design/max', ['d1', 'd2'], null) })
    const updated = bookWith()
    vi.mocked(api.post).mockImplementation(async () => {
      serve({ 'design/max': list('design/max', ['d1', 'd2'], 'd2') }) // what the server has after the choice
      return updated
    })
    const onbook = show(bookWith())

    await userEvent.click(await screen.findByRole('button', { name: 'Choose design 2' }))

    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/select', { target: 'design/max', candidate_id: 'd2' })
    expect(await screen.findByRole('button', { name: 'Undo' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Choose design 2' })).toHaveAttribute('aria-pressed', 'true')
    expect(onbook).toHaveBeenCalledWith(updated)

    vi.mocked(api.post).mockResolvedValue(bookWith())
    await userEvent.click(screen.getByRole('button', { name: 'Undo' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/undo-selection', { target: 'design/max' })
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Undo' })).not.toBeInTheDocument())
  })

  it('undoes the choice its own button names, not a later one in another card', async () => {
    const zoe = { ...max, id: 'zoe', name: 'Zoe' }
    const book = makePayload({
      spec: makeSpec({ characters: [max, zoe] }),
      statuses: { references: { max: 'missing', zoe: 'missing' }, illustrations: {} },
    })
    serve({
      'design/max': list('design/max', ['m1'], null),
      'design/zoe': list('design/zoe', ['z1'], null),
    })
    vi.mocked(api.post).mockResolvedValue(book)
    show(book)
    const [maxCard, zoeCard] = await screen.findAllByRole('article')
    await userEvent.click(await within(maxCard).findByRole('button', { name: 'Choose design 1' }))
    await userEvent.click(await within(zoeCard).findByRole('button', { name: 'Choose design 1' }))
    // each card still offers the undo of its own choice
    expect(within(maxCard).getByRole('button', { name: 'Undo' })).toBeInTheDocument()
    await userEvent.click(within(maxCard).getByRole('button', { name: 'Undo' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/undo-selection', { target: 'design/max' })
    expect(within(zoeCard).getByRole('button', { name: 'Undo' })).toBeInTheDocument()
    await userEvent.click(within(zoeCard).getByRole('button', { name: 'Undo' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/undo-selection', { target: 'design/zoe' })
  })

  it('keeps Approve disabled until the design and all three views are chosen', async () => {
    serve(everyRole({ 'view/max/three_quarter': list('view/max/three_quarter', ['t1'], null, { from_design: 'd2' }) }))
    const first = show(bookWith())
    const approve = await screen.findByRole('button', { name: 'Approve references' })
    await screen.findByRole('button', { name: 'Choose face view 1' })
    expect(approve).toBeDisabled()
    expect(screen.getByText(/Choose a design and a picture for each of the three views/)).toBeInTheDocument()
    expect(first).not.toHaveBeenCalled()
  })

  it('enables Approve once everything is chosen, and approving posts', async () => {
    serve(everyRole())
    const approved = bookWith({ statuses: { references: { max: 'fresh' }, illustrations: {} } })
    vi.mocked(api.post).mockResolvedValue(approved)
    const onbook = show(bookWith())
    const approve = await screen.findByRole('button', { name: 'Approve references' })
    await waitFor(() => expect(approve).toBeEnabled())
    await userEvent.click(approve)
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/characters/max/approve')
    await waitFor(() => expect(onbook).toHaveBeenCalledWith(approved))
  })

  it('does not allow approving views that were made from another design', async () => {
    serve(everyRole({ 'view/max/body': list('view/max/body', ['b1'], 'b1', { from_design: 'd1' }) }))
    show(bookWith())
    const approve = await screen.findByRole('button', { name: 'Approve references' })
    expect(await screen.findByText('Made from a different design')).toBeInTheDocument()
    expect(approve).toBeDisabled()
  })

  it('shows the reason a character is out of date', async () => {
    const book = bookWith({
      statuses: {
        references: { max: 'stale' },
        reference_reasons: { max: 'The description and outfits changed after these references were approved.' },
        illustrations: {},
      },
    })
    show(book)
    expect(screen.getByText('Out of date', { selector: '.badge' })).toBeInTheDocument()
    expect(screen.getByText(/The description and outfits changed after these references were approved\./)).toBeInTheDocument()
  })

  it('generates designs and views from the chosen design', async () => {
    serve(everyRole())
    vi.mocked(api.post).mockResolvedValue({ run_id: 'r1', ...bookWith() })
    show(bookWith())
    await userEvent.click(await screen.findByRole('button', { name: 'Generate designs' }))
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/characters/max/designs', {})

    const views = screen.getByRole('button', { name: 'Generate views from the chosen design' })
    await waitFor(() => expect(views).toBeEnabled())
    await userEvent.click(views)
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/characters/max/views', { canonical_candidate_id: 'd2' })
    await userEvent.click(screen.getByRole('button', { name: 'Make another face view' }))
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/characters/max/views', {
      canonical_candidate_id: 'd2',
      roles: ['face'],
    })
  })

  it('cannot make views before a design is chosen', async () => {
    serve({ 'design/max': list('design/max', ['d1'], null) })
    show(bookWith())
    await screen.findByRole('button', { name: 'Choose design 1' })
    expect(screen.getByRole('button', { name: 'Generate views from the chosen design' })).toBeDisabled()
  })

  it('refreshes the pictures when a run finishes', async () => {
    serve({ 'design/max': list('design/max', [], null) })
    const book = bookWith()
    const { rerender } = render(Characters, { bookId: 'moon-rabbit', book, runs: [], onbook: vi.fn() })
    await screen.findByText('No designs yet.')
    serve({ 'design/max': list('design/max', ['d1'], null) })
    const run: JobRun = { run_id: 'r1', label: 'Designs for Max', state: 'complete', done: 1, total: 1, current: null, error: null, target: 'character:max' }
    await rerender({ bookId: 'moon-rabbit', book, runs: [run], onbook: vi.fn() })
    expect(await screen.findByRole('button', { name: 'Choose design 1' })).toBeInTheDocument()
  })

  it('finds its own runs by their target, never by their label', async () => {
    const zoe = { ...max, id: 'zoe', name: 'Zoe' }
    const twin = { ...max, id: 'max-2', name: 'Max' } // the same name, another character
    const book = makePayload({
      spec: makeSpec({ characters: [max, twin, zoe] }),
      statuses: { references: { max: 'missing', 'max-2': 'missing', zoe: 'missing' }, illustrations: {} },
    })
    const run: JobRun = { run_id: 'r1', label: 'Designs for Max', state: 'running', done: 0, total: 3, current: null, error: null, target: 'character:max-2' }
    show(book, [run])
    const cards = await screen.findAllByRole('article')
    // only the character the run is for is busy, although another one has the same name
    await waitFor(() => expect(within(cards[1]).getByText('Making pictures…')).toBeInTheDocument())
    expect(within(cards[0]).queryByText('Making pictures…')).not.toBeInTheDocument()
    expect(within(cards[2]).queryByText('Making pictures…')).not.toBeInTheDocument()
    expect(within(cards[0]).getByRole('button', { name: 'Generate designs' })).toBeEnabled()
    expect(within(cards[1]).getByRole('button', { name: 'Generate designs' })).toBeDisabled()
    expect(within(cards[2]).getByRole('button', { name: 'Generate designs' })).toBeEnabled()
  })

  it('compares two to four candidates side by side', async () => {
    serve({ 'design/max': list('design/max', ['d1', 'd2', 'd3'], null) })
    show(bookWith())
    await screen.findByRole('button', { name: 'Choose design 1' })
    const marks = screen.getAllByRole('checkbox', { name: 'Compare' })
    await userEvent.click(marks[0])
    expect(screen.queryByRole('button', { name: /side by side/ })).not.toBeInTheDocument()
    await userEvent.click(marks[2])
    await userEvent.click(screen.getByRole('button', { name: 'Compare 2 side by side' }))
    const dialog = screen.getByRole('dialog', { name: 'Compare pictures' })
    expect(within(dialog).getAllByRole('img')).toHaveLength(2)
    expect(within(dialog).getByRole('slider', { name: 'Zoom' })).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog', { name: 'Compare pictures' })).not.toBeInTheDocument()
  })

  it('edits a card and saves the changed field', async () => {
    vi.mocked(api.put).mockResolvedValue(bookWith())
    const onbook = show(bookWith())
    const box = screen.getByLabelText('What they look like')
    await userEvent.clear(box)
    await userEvent.type(box, 'Short hair')
    await userEvent.tab()
    expect(api.put).toHaveBeenCalledWith('/books/moon-rabbit/characters/max', { description: 'Short hair' })
    await waitFor(() => expect(onbook).toHaveBeenCalled())
  })

  it('edits outfits: adds one, and cannot remove the default', async () => {
    vi.mocked(api.put).mockResolvedValue(bookWith())
    show(bookWith())
    expect(screen.getByRole('button', { name: 'Remove outfit everyday' })).toBeDisabled()
    await userEvent.type(screen.getByLabelText('Name of a new outfit'), 'raincoat')
    await userEvent.click(screen.getByRole('button', { name: 'Add outfit' }))
    expect(api.put).toHaveBeenCalledWith('/books/moon-rabbit/characters/max', {
      outfits: { everyday: 'a green jumper', pyjamas: 'blue pyjamas', raincoat: '' },
      default_outfit: 'everyday',
    })
    await userEvent.click(screen.getByRole('button', { name: 'Remove outfit pyjamas' }))
    expect(api.put).toHaveBeenLastCalledWith('/books/moon-rabbit/characters/max', {
      outfits: { everyday: 'a green jumper', raincoat: '' },
      default_outfit: 'everyday',
    })
  })

  it('has the OpenAI photo switch per character, and saves it', async () => {
    vi.mocked(api.put).mockResolvedValue(bookWith())
    show(bookWith())
    const toggle = screen.getByRole('checkbox', { name: 'Use photos with OpenAI' })
    expect(toggle).not.toBeChecked()
    expect(screen.getByText(/The photos stay on this computer/)).toBeInTheDocument()
    await userEvent.click(toggle)
    expect(api.put).toHaveBeenCalledWith('/books/moon-rabbit/characters/max', { use_photos_with_openai: true })
  })

  it('does not offer the OpenAI switch for a local book', () => {
    const local = bookWith()
    local.spec.generation.image_provider = 'local'
    show(local)
    expect(screen.queryByRole('checkbox', { name: 'Use photos with OpenAI' })).not.toBeInTheDocument()
  })

  it('uploads photos', async () => {
    vi.mocked(api.upload).mockResolvedValue(bookWith())
    show(bookWith())
    const file = new File(['x'], 'me.png', { type: 'image/png' })
    await userEvent.upload(screen.getByLabelText('Add photos…'), file)
    expect(api.upload).toHaveBeenCalledTimes(1)
    const [path, form] = vi.mocked(api.upload).mock.calls[0]
    expect(path).toBe('/books/moon-rabbit/characters/max/photos')
    expect((form as FormData).get('file')).toBe(file)
  })

  it('imports a package', async () => {
    const imported = bookWith()
    vi.mocked(api.upload).mockResolvedValue({ ...imported, character_id: 'max' })
    const onbook = show(bookWith({ spec: makeSpec({ characters: [] }) }))
    const file = new File(['zip'], 'max.zip', { type: 'application/zip' })
    await userEvent.upload(screen.getByLabelText('Import…'), file)
    expect(vi.mocked(api.upload).mock.calls[0][0]).toBe('/books/moon-rabbit/characters/import')
    expect(await screen.findByText('Imported Max.')).toBeInTheDocument()
    expect(onbook).toHaveBeenCalled()
  })

  it('shows a refusal from the server', async () => {
    vi.mocked(api.upload).mockRejectedValue(new Error('That file is not a BookCreator character package.'))
    show(bookWith())
    await userEvent.upload(screen.getByLabelText('Import…'), new File(['x'], 'bad.zip'))
    expect(await screen.findByRole('alert')).toHaveTextContent('not a BookCreator character package')
  })

  it('adds a character by name', async () => {
    vi.mocked(api.post).mockResolvedValue({ ...bookWith(), character_id: 'zed' })
    const onbook = show(bookWith())
    await userEvent.type(screen.getByLabelText('New character'), 'Zed')
    await userEvent.click(screen.getByRole('button', { name: 'Add character' }))
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/characters', { name: 'Zed' })
    await waitFor(() => expect(onbook).toHaveBeenCalled())
  })

  it('removes a character only after confirming', async () => {
    vi.mocked(api.del).mockResolvedValue(bookWith())
    show(bookWith())
    await userEvent.click(screen.getByRole('button', { name: 'Remove…' }))
    expect(api.del).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Remove' }))
    expect(api.del).toHaveBeenCalledWith('/books/moon-rabbit/characters/max')
  })

  it('exports with the desktop folder picker when there is one', async () => {
    ;(window as any).pywebview = { api: { choose_folder: vi.fn().mockResolvedValue('/picked') } }
    vi.mocked(api.post).mockResolvedValue({ path: '/picked/max.bookcreator-character.zip' })
    try {
      show(bookWith({ statuses: { references: { max: 'fresh' }, illustrations: {} } }))
      await userEvent.click(screen.getByRole('button', { name: 'Export…' }))
      expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/characters/max/export', { folder: '/picked' })
      expect(await screen.findByText(/Saved to \/picked\/max/)).toBeInTheDocument()
    } finally {
      delete (window as any).pywebview
    }
  })

  it('only offers Export once there is an approved set', () => {
    show(bookWith())
    expect(screen.getByRole('button', { name: 'Export…' })).toBeDisabled()
  })

  it('is read-only when another window has the book', async () => {
    serve(everyRole())
    show(bookWith({ read_only: true }))
    await screen.findByRole('button', { name: 'Choose design 1' })
    const controls = [
      screen.getByRole('button', { name: 'Generate designs' }),
      screen.getByRole('button', { name: 'Choose design 1' }),
      screen.getByRole('button', { name: 'Approve references' }),
      screen.getByRole('button', { name: 'Add character' }),
      screen.getByRole('button', { name: 'Remove…' }),
      screen.getByLabelText('Name'),
      screen.getByLabelText('What they look like'),
      screen.getByLabelText('New character'),
      screen.getByLabelText('Add photos…'),
      screen.getByLabelText('Import…'),
      screen.getByRole('checkbox', { name: 'Use photos with OpenAI' }),
      screen.getByRole('button', { name: 'Remove outfit pyjamas' }),
    ]
    for (const control of controls) expect(control).toBeDisabled()
  })
})

describe('Pictures that arrive out of order', () => {
  it('keeps the newest lists when an older refresh answers last', async () => {
    serve({ 'design/max': list('design/max', ['d1'], null) })
    const book = bookWith()
    const runOf = (done: number): JobRun => ({ run_id: 'r1', label: 'Designs for Max', state: 'complete', done, total: 3, current: null, error: null, target: 'character:max' })
    const { rerender } = render(Characters, { bookId: 'moon-rabbit', book, runs: [runOf(0)], onbook: vi.fn() })
    await screen.findByRole('button', { name: 'Choose design 1' })

    let releaseOld!: () => void
    const oldGate = new Promise<void>((r) => (releaseOld = r))
    let started = 0
    vi.mocked(api.get).mockReset()
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      const target = decodeURIComponent(path.split('target=')[1] ?? '')
      const mine = started++ < 4 // the first four requests belong to the older refresh
      if (mine) {
        await oldGate
        return list(target, target.startsWith('design/') ? ['d1'] : [], null)
      }
      return list(target, target.startsWith('design/') ? ['d1', 'd2', 'd3'] : [], null)
    })
    await rerender({ bookId: 'moon-rabbit', book, runs: [runOf(1)], onbook: vi.fn() })
    await rerender({ bookId: 'moon-rabbit', book, runs: [runOf(2)], onbook: vi.fn() })
    expect(await screen.findByRole('button', { name: 'Choose design 3' })).toBeInTheDocument()
    releaseOld() // the older refresh answers last
    await new Promise((r) => setTimeout(r, 30))
    expect(screen.getByRole('button', { name: 'Choose design 3' })).toBeInTheDocument()
  })
})

describe('A choice and a refresh on their way', () => {
  it('keeps the choice when a refresh that started before it answers after it', async () => {
    serve({ 'design/max': list('design/max', ['d1', 'd2'], null) })
    const book = bookWith()
    const runOf = (done: number): JobRun => ({ run_id: 'r1', label: 'Designs for Max', state: 'complete', done, total: 3, current: null, error: null, target: 'character:max' })
    const { rerender } = render(Characters, { bookId: 'moon-rabbit', book, runs: [runOf(0)], onbook: vi.fn() })
    await screen.findByRole('button', { name: 'Choose design 2' })

    let releaseOld!: () => void
    const oldGate = new Promise<void>((r) => (releaseOld = r))
    let started = 0
    vi.mocked(api.get).mockReset()
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      const target = decodeURIComponent(path.split('target=')[1] ?? '')
      const old = started++ < 4 // the first four requests belong to the refresh that is already out
      if (old) await oldGate
      return list(target, target.startsWith('design/') ? ['d1', 'd2'] : [], old ? null : target.startsWith('design/') ? 'd2' : null)
    })
    vi.mocked(api.post).mockResolvedValue(bookWith())
    await rerender({ bookId: 'moon-rabbit', book, runs: [runOf(1)], onbook: vi.fn() })
    await userEvent.click(screen.getByRole('button', { name: 'Choose design 2' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Choose design 2' })).toHaveAttribute('aria-pressed', 'true'))
    releaseOld() // the older refresh still says nothing is chosen
    await new Promise((r) => setTimeout(r, 30))
    expect(screen.getByRole('button', { name: 'Choose design 2' })).toHaveAttribute('aria-pressed', 'true')
  })
})

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((r) => (resolve = r))
  return { promise, resolve }
}

describe('A card waits for its own saves', () => {
  it('generates designs only after the description save resolves', async () => {
    serve(everyRole())
    const save = deferred<BookPayload>()
    vi.mocked(api.put).mockReturnValue(save.promise)
    vi.mocked(api.post).mockResolvedValue({ run_id: 'r1' })
    show(bookWith())
    const box = screen.getByLabelText('What they look like')
    await userEvent.clear(box)
    await userEvent.type(box, 'Short hair')
    // the click takes the focus from the box, which starts its save
    await userEvent.click(screen.getByRole('button', { name: 'Generate designs' }))
    expect(api.put).toHaveBeenCalledWith('/books/moon-rabbit/characters/max', { description: 'Short hair' })
    await new Promise((r) => setTimeout(r, 30))
    expect(api.post).not.toHaveBeenCalled() // the designs would be made from the old description
    save.resolve(bookWith())
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/characters/max/designs', {}))
    expect(vi.mocked(api.put).mock.invocationCallOrder[0]).toBeLessThan(vi.mocked(api.post).mock.invocationCallOrder[0])
  })

  it('sends the card\'s saves one after another', async () => {
    const first = deferred<BookPayload>()
    vi.mocked(api.put).mockReturnValueOnce(first.promise).mockResolvedValue(bookWith())
    show(bookWith())
    const role = screen.getByLabelText('Role in the story')
    await userEvent.type(role, 'The brave one')
    await userEvent.tab()
    const personality = screen.getByLabelText('Personality')
    await userEvent.type(personality, 'Kind')
    await userEvent.tab()
    await new Promise((r) => setTimeout(r, 30))
    expect(api.put).toHaveBeenCalledTimes(1) // the second waits for the first
    first.resolve(bookWith())
    await waitFor(() => expect(api.put).toHaveBeenCalledTimes(2))
    expect(api.put).toHaveBeenLastCalledWith('/books/moon-rabbit/characters/max', { personality: 'Kind' })
  })

  it('does not generate when the edit before it could not be saved', async () => {
    serve(everyRole())
    vi.mocked(api.put).mockRejectedValue(new ApiError(409, 'Another window changed this book.'))
    show(bookWith())
    const box = screen.getByLabelText('What they look like')
    await userEvent.type(box, '!')
    await userEvent.click(screen.getByRole('button', { name: 'Generate designs' }))
    const card = screen.getByRole('region', { name: 'How Max looks' })
    expect(await within(card).findByRole('alert')).toHaveTextContent('could not be saved')
    expect(api.post).not.toHaveBeenCalled()
  })
})

describe('A failed edit is not forgotten by a later one', () => {
  /** The description's PUT answers with `description`; every other field saves. */
  function putsWith(description: () => Promise<BookPayload>) {
    vi.mocked(api.put).mockImplementation(async (_path, body) =>
      body && typeof body === 'object' && 'description' in body ? description() : bookWith(),
    )
  }

  async function failDescriptionThenSaveRole() {
    const box = screen.getByLabelText('What they look like')
    await userEvent.clear(box)
    await userEvent.type(box, 'Short hair')
    await userEvent.type(screen.getByLabelText('Role in the story'), 'The brave one') // the box loses the focus: its save fails
    await userEvent.tab() // the role saves
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/books/moon-rabbit/characters/max', { role: 'The brave one' }))
    await new Promise((r) => setTimeout(r, 30))
  }

  it('refuses to generate designs when an earlier edit still fails, although a later one saved', async () => {
    serve(everyRole())
    putsWith(() => Promise.reject(new ApiError(409, 'Another window changed this book.')))
    vi.mocked(api.post).mockResolvedValue({ run_id: 'r1' })
    show(bookWith())
    await failDescriptionThenSaveRole()
    const card = screen.getByRole('article', { name: 'Max' })
    expect(within(card).queryByText('Saved')).not.toBeInTheDocument() // the description is not saved
    expect(within(card).getByText(/Could not save/)).toBeInTheDocument()
    const before = vi.mocked(api.put).mock.calls.filter(([, b]) => 'description' in (b as object)).length
    await userEvent.click(screen.getByRole('button', { name: 'Generate designs' }))
    const look = screen.getByRole('region', { name: 'How Max looks' })
    expect(await within(look).findByRole('alert')).toHaveTextContent('could not be saved')
    // it was sent again before refusing
    expect(vi.mocked(api.put).mock.calls.filter(([, b]) => 'description' in (b as object)).length).toBeGreaterThan(before)
    expect(api.post).not.toHaveBeenCalled()
  })

  it('sends the failed edit again, and generates designs after it saved', async () => {
    serve(everyRole())
    let tries = 0
    putsWith(() => (tries++ === 0 ? Promise.reject(new ApiError(409, 'Another window changed this book.')) : Promise.resolve(bookWith())))
    vi.mocked(api.post).mockResolvedValue({ run_id: 'r1' })
    show(bookWith())
    await failDescriptionThenSaveRole()
    await userEvent.click(screen.getByRole('button', { name: 'Generate designs' }))
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/characters/max/designs', {}))
    const resent = vi.mocked(api.put).mock.calls.findLastIndex(([, b]) => (b as { description?: string }).description === 'Short hair')
    expect(tries).toBe(2)
    expect(vi.mocked(api.put).mock.invocationCallOrder[resent]).toBeLessThan(vi.mocked(api.post).mock.invocationCallOrder[0])
    const card = screen.getByRole('article', { name: 'Max' })
    expect(within(card).getByText('Saved')).toBeInTheDocument()
  })
})

describe('Keeping the old look', () => {
  const staleBook = () =>
    bookWith({
      statuses: {
        references: { max: 'stale' },
        reference_reasons: { max: 'The description changed after these references were approved.' },
        illustrations: {},
      },
    })

  it('offers Keep the old look on a stale character and posts accept-stale references/<id>', async () => {
    serve(everyRole())
    const kept = bookWith({ statuses: { references: { max: 'accepted' }, illustrations: {} } })
    vi.mocked(api.post).mockResolvedValue(kept)
    const onbook = show(staleBook())
    await screen.findByRole('button', { name: 'Choose design 1' })
    const asked = vi.mocked(api.get).mock.calls.length
    await userEvent.click(screen.getByRole('button', { name: 'Keep the old look' }))
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/accept-stale', { target: 'references/max' })
    await waitFor(() => expect(onbook).toHaveBeenCalledWith(kept))
    await waitFor(() => expect(vi.mocked(api.get).mock.calls.length).toBeGreaterThan(asked)) // the pictures are fetched again
  })

  it('offers it only when the references are out of date, not when there are none', async () => {
    serve(everyRole())
    show(bookWith())
    await screen.findByRole('button', { name: 'Choose design 1' })
    expect(screen.queryByRole('button', { name: 'Keep the old look' })).not.toBeInTheDocument()
  })

  it('shows why approving was refused when the chosen pictures are older than the character', async () => {
    serve(everyRole())
    const refusal = 'The chosen pictures of Max were made before Max or the art style last changed, so they are already out of date. To go on, make new versions or keep the old look (Accept as is).'
    vi.mocked(api.post).mockRejectedValue(new ApiError(409, refusal, { code: 'made_from_old_inputs' }))
    show(staleBook())
    const approve = await screen.findByRole('button', { name: 'Approve references' })
    await waitFor(() => expect(approve).toBeEnabled())
    await userEvent.click(approve)
    expect(await screen.findByRole('alert')).toHaveTextContent(refusal)
  })
})

describe('Photos', () => {
  it('removes one photo by its name with DELETE, never by sending the whole list', async () => {
    const withPhotos = { ...max, photos: ['characters/max/photos/me.png', 'characters/max/photos/you.png'] }
    vi.mocked(api.del).mockResolvedValue(bookWith({}, { ...withPhotos, photos: ['characters/max/photos/you.png'] }))
    const onbook = show(bookWith({}, withPhotos))
    await userEvent.click(screen.getAllByRole('button', { name: 'Remove photo' })[0])
    expect(api.del).toHaveBeenCalledWith('/books/moon-rabbit/characters/max/photos/me.png')
    expect(api.put).not.toHaveBeenCalled()
    await waitFor(() => expect(onbook).toHaveBeenCalled())
  })
})
