import { render, screen, waitFor, within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn(), upload: vi.fn() },
}))

import { api, ApiError } from '../../lib/api'
import type { BookPayload, JobRun, StoryDraft, StoryView } from '../../lib/types'
import { choose } from '../../lib/testing/select'
import { makePayload, makeSpec } from '../../test-fixtures'
import Story from './Story.svelte'

const max = {
  id: 'max',
  name: 'Max',
  kind: 'human' as const,
  role: '',
  description: 'A boy',
  personality: '',
  outfits: { everyday: '' },
  default_outfit: 'everyday',
  photos: [] as string[],
  looks: '',
  animal_body: 'real' as const,
}
const zo = { ...max, id: 'zo', name: 'Zo', kind: 'animal' as const }

const book = (readOnly = false): BookPayload =>
  makePayload({ spec: makeSpec({ characters: [max, zo] }), read_only: readOnly })

function draft(overrides: Partial<StoryDraft> = {}): StoryDraft {
  return {
    outline: {
      title_suggestion: 'The Moon Rabbit',
      beats: [
        { id: 'b1', summary: 'Max finds a ladder' },
        { id: 'b2', summary: 'Max climbs it' },
      ],
      continuity: [],
    },
    beats: [
      { id: 'b1', narration: 'Max found a ladder.', lines: [{ speaker: 'max', text: 'Wow!' }], action: 'a boy looks up', location: 'garden', time: 'day', cast: [] },
      { id: 'b2', narration: 'He climbed.', lines: [], action: 'a boy climbs', location: 'sky', time: 'night', cast: [] },
    ],
    suggested_characters: [],
    ...overrides,
  }
}

function view(overrides: Partial<StoryView> = {}): StoryView {
  return {
    revision: 'r2',
    draft: draft(),
    revisions: [
      { rev: 'r2', created_at: '2026-12-06T10:05:00+00:00', current: true, approved: false, summary: '2 beats' },
      { rev: 'r1', created_at: '2026-12-06T10:00:00+00:00', current: false, approved: true, summary: 'Outline, 2 beats' },
    ],
    approval: { status: 'changes_not_approved', label: 'Changes not approved', revision: 'r1' },
    suggested_characters: [],
    missing_characters: [],
    book: book(),
    ...overrides,
  }
}

function show(options: { runs?: JobRun[]; readOnly?: boolean; view?: StoryView } = {}) {
  vi.mocked(api.get).mockResolvedValue(options.view ?? view())
  const onbook = vi.fn()
  render(Story, { bookId: 'moon-rabbit', book: book(options.readOnly), runs: options.runs ?? [], onbook })
  return onbook
}

const run = (state: JobRun['state'], extra: Partial<JobRun> = {}): JobRun => ({
  run_id: '20261206-100000-abcdef',
  label: 'Story',
  target: 'story',
  state,
  done: 0,
  total: 1,
  current: null,
  error: null,
  ...extra,
})


/** The server answers an action with the view, and has that view from then on (a load follows). */
function answersWith<T>(next: T): void {
  vi.mocked(api.post).mockImplementation(async () => {
    vi.mocked(api.get).mockResolvedValue(next)
    return next
  })
}

beforeEach(() => {
  vi.resetAllMocks()
})

describe('Story', () => {
  it('autosaves an edited narration through PUT story', async () => {
    vi.mocked(api.put).mockResolvedValue(view())
    show()
    const field = await screen.findByRole('textbox', { name: 'Narration, beat 1' })
    await userEvent.clear(field)
    await userEvent.type(field, 'Zażółć gęślą jaźń')
    await waitFor(
      () =>
        expect(api.put).toHaveBeenCalledWith(
          '/books/moon-rabbit/story',
          expect.objectContaining({
            beats: [expect.objectContaining({ id: 'b1', narration: 'Zażółć gęślą jaźń' }), expect.objectContaining({ id: 'b2' })],
          }),
        ),
      { timeout: 3000 },
    )
  })

  it('tells the book about a save, and keeps what is typed', async () => {
    const onbook = show()
    const saved = view({ revision: 'r3' })
    vi.mocked(api.put).mockResolvedValue(saved)
    const field = await screen.findByRole('textbox', { name: 'Narration, beat 1' })
    await userEvent.type(field, '!')
    await waitFor(() => expect(api.put).toHaveBeenCalled(), { timeout: 3000 })
    expect(await screen.findByText('Saved')).toBeInTheDocument()
    expect(field).toHaveValue('Max found a ladder.!')
    expect(onbook).toHaveBeenCalledWith(saved.book)
  })

  it('restores an older draft with POST restore and shows it', async () => {
    const restored = view({
      revision: 'r1',
      draft: draft({ beats: [{ ...draft().beats[0], narration: 'The first draft.' }, draft().beats[1]] }),
      approval: { status: 'approved', label: 'Approved', revision: 'r1' },
      revisions: [
        { rev: 'r2', created_at: '2026-12-06T10:05:00+00:00', current: false, approved: false, summary: '2 beats' },
        { rev: 'r1', created_at: '2026-12-06T10:00:00+00:00', current: true, approved: true, summary: 'Outline, 2 beats' },
      ],
    })
    answersWith(restored)
    const onbook = show()
    const history = await screen.findByRole('list', { name: 'Draft history' })
    expect(within(history).getAllByRole('button', { name: /Restore/ })).toHaveLength(1) // the current one has none
    await userEvent.click(within(history).getByRole('button', { name: /Restore/ }))
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/story/restore', { rev: 'r1' })
    expect(await screen.findByRole('textbox', { name: 'Narration, beat 1' })).toHaveValue('The first draft.')
    expect(within(screen.getByRole('region', { name: 'Approval' })).getByText('Approved')).toBeInTheDocument()
    expect(onbook).toHaveBeenCalledWith(restored.book)
  })

  it('says when changes are not approved, and approves with POST approve', async () => {
    const approved = view({ approval: { status: 'approved', label: 'Approved', revision: 'r2' } })
    answersWith(approved)
    show()
    const approval = await screen.findByRole('region', { name: 'Approval' })
    expect(within(approval).getByText('Changes not approved')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Approve story' }))
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/story/approve')
    expect(await within(approval).findByText('Approved')).toBeInTheDocument()
    // approval never blocks anything: the beats stay editable
    expect(screen.getByRole('textbox', { name: 'Narration, beat 1' })).toBeEnabled()
  })

  it('offers the characters in the speaker dropdown', async () => {
    show()
    const speaker = await screen.findByRole('combobox', { name: 'Speaker, beat 1 line 1' })
    expect(speaker).toHaveTextContent('Max')
    await userEvent.click(speaker)
    expect(within(screen.getByRole('listbox')).getAllByRole('option').map((o) => o.textContent)).toEqual(['Max', 'Zo'])
    expect(screen.getByRole('option', { name: 'Max' })).toHaveAttribute('aria-selected', 'true')
  })

  it('suggests missing characters: Add to Characters creates one, and Characters is one click away', async () => {
    const proposal = { ...zo, id: 'pip', name: 'Pip', kind: 'animal' as const, description: 'a small mouse' }
    const after = view({ suggested_characters: [], book: makePayload({ spec: makeSpec({ characters: [max, zo, { ...proposal }] }) }) })
    vi.mocked(api.post).mockResolvedValue({ ...after.book, character_id: 'pip' })
    const onbook = show({ view: view({ suggested_characters: [proposal], missing_characters: ['ghost'] }) })
    const suggestions = await screen.findByRole('region', { name: 'Suggested characters' })
    expect(within(suggestions).getByText('Pip')).toBeInTheDocument()
    expect(within(suggestions).getByRole('link', { name: 'Open Characters' })).toHaveAttribute('href', '#/book/moon-rabbit/characters')
    // an id the story uses without a card is offered too, under a readable name
    expect(within(suggestions).getByText(/ghost/)).toBeInTheDocument()

    vi.mocked(api.get).mockResolvedValue(after)
    await userEvent.click(within(suggestions).getByRole('button', { name: 'Add Pip to Characters' }))
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/characters', {
      name: 'Pip',
      kind: 'animal',
      role: '',
      description: 'a small mouse',
    })
    await waitFor(() => expect(onbook).toHaveBeenCalled())
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Add Pip to Characters' })).not.toBeInTheDocument())
  })

  it('starts the outline and the story as jobs, and the story needs an outline', async () => {
    vi.mocked(api.post).mockResolvedValue({ run_id: '20261206-100000-abcdef' })
    show({ view: view({ draft: null, revision: null, revisions: [], approval: { status: 'not_approved', label: 'Not approved', revision: null } }) })
    const write = await screen.findByRole('button', { name: 'Write story' })
    expect(write).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Generate outline' }))
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/story/outline')
  })

  it('writes the story from the current outline', async () => {
    vi.mocked(api.post).mockResolvedValue({ run_id: '20261206-100000-abcdef' })
    show()
    await userEvent.click(await screen.findByRole('button', { name: 'Write story' }))
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/story/write')
  })

  it('shows a failed run and says the draft was kept; a running one locks editing', async () => {
    // the server answers from the first request: a screen that asks before the mock is set takes
    // `undefined` and throws after the test (the unhandled rejection this used to leave)
    vi.mocked(api.get).mockResolvedValue(view())
    const { unmount } = render(Story, {
      bookId: 'moon-rabbit',
      book: book(),
      runs: [run('failed', { error: 'The model never gave a usable answer.' })],
      onbook: vi.fn(),
    })
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('The model never gave a usable answer.')
    expect(alert).toHaveTextContent('Your current draft was kept')
    unmount()

    show({ runs: [run('running')] })
    const field = await screen.findByRole('textbox', { name: 'Narration, beat 1' })
    expect(field).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Generate outline' })).toBeDisabled()
    expect(screen.getByRole('status', { name: 'Story progress' })).toHaveTextContent(/Working on the story/)
  })

  it('says which part of the story is being written', async () => {
    vi.mocked(api.get).mockResolvedValue(view())
    const { rerender } = render(Story, { bookId: 'moon-rabbit', book: book(), runs: [run('running')], onbook: vi.fn() })
    const status = await screen.findByRole('status', { name: 'Story progress' })
    expect(status).toHaveTextContent(/Working on the story/)
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run('running', { progress: { part: 2, parts: 4 } })], onbook: vi.fn() })
    expect(screen.getByRole('status', { name: 'Story progress' })).toHaveTextContent('Writing part 2 of 4…')
    expect(screen.getByRole('status', { name: 'Story progress' })).not.toHaveTextContent(/Working on the story/)
  })

  it('says which part of the language check is running', async () => {
    vi.mocked(api.get).mockResolvedValue(view())
    const pl = makePayload({ spec: makeSpec({ characters: [max, zo], language: 'pl' }) })
    const writing = run('running', { progress: { part: 2, parts: 2 } })
    const { rerender } = render(Story, { bookId: 'moon-rabbit', book: pl, runs: [writing], onbook: vi.fn() })
    const status = await screen.findByRole('status', { name: 'Story progress' })
    expect(status).toHaveTextContent('Writing part 2 of 2…')
    const checking = run('running', { progress: { part: 1, parts: 3, phase: 'language' } })
    await rerender({ bookId: 'moon-rabbit', book: pl, runs: [checking], onbook: vi.fn() })
    expect(screen.getByRole('status', { name: 'Story progress' })).toHaveTextContent('Checking the language, part 1 of 3…')
    expect(screen.getByRole('status', { name: 'Story progress' })).not.toHaveTextContent(/Writing part/)
  })

  it('says how many words are written, and when the story waits for the pictures', async () => {
    vi.mocked(api.get).mockResolvedValue(view())
    const writing = run('running', { progress: { part: 2, parts: 3, words: 140 } })
    const { rerender } = render(Story, { bookId: 'moon-rabbit', book: book(), runs: [writing], onbook: vi.fn() })
    const status = await screen.findByRole('status', { name: 'Story progress' })
    expect(status).toHaveTextContent('Writing part 2 of 3… 140 words written.')
    // waiting in another book's queue: the run shows it
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run('running', { progress: { part: 1, parts: 3, waiting: 'pictures' } })], onbook: vi.fn() })
    expect(screen.getByRole('status', { name: 'Story progress' })).toHaveTextContent('Waiting for the pictures to finish…')
    // waiting for another book's story: the run says what holds the card
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run('running', { progress: { part: 1, parts: 3, waiting: 'story' } })], onbook: vi.fn() })
    expect(screen.getByRole('status', { name: 'Story progress' })).toHaveTextContent('Waiting for the story to finish…')
    expect(screen.getByRole('status', { name: 'Story progress' })).not.toHaveTextContent(/pictures/)
    // waiting in this book's queue behind a picture batch
    const pictures = run('running', { run_id: 'p1', label: 'Illustrations', target: 'illustrations', kind: 'images' })
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [pictures, run('pending', { kind: 'text' })], onbook: vi.fn() })
    expect(screen.getByRole('status', { name: 'Story progress' })).toHaveTextContent('Waiting for the pictures to finish…')
    // an outline run (no parts) shows only the words
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run('running', { progress: { words: 12 } })], onbook: vi.fn() })
    expect(screen.getByRole('status', { name: 'Story progress' })).toHaveTextContent('Working on the story… 12 words written.')
  })

  it('says to install the local AI engine and a story model, with a button to that part of Settings', async () => {
    show({ view: view({ story_model_missing: true }) })
    const note = await screen.findByText(/^Install the local AI engine and a story model in Settings\./)
    expect(note).toHaveTextContent('Until then, Generate outline and Write story cannot be used.')
    for (const name of ['Generate outline', 'Write story']) {
      const button = screen.getByRole('button', { name })
      expect(button).toBeDisabled()
      expect(button).toHaveAccessibleDescription(note.textContent!.trim())
    }
    expect(screen.getByRole('button', { name: 'Approve story' })).toBeEnabled()
    await userEvent.click(screen.getByRole('button', { name: 'Open Local AI engine settings' }))
    expect(window.location.hash).toBe('#/settings?section=local-ai')
    window.location.hash = ''
  })

  it('asks for the OpenAI key instead when OpenAI writes the book', async () => {
    const payload = book()
    payload.spec.generation.story_writer = 'openai'
    vi.mocked(api.get).mockResolvedValue(view({ story_model_missing: true }))
    render(Story, { bookId: 'moon-rabbit', book: payload, runs: [], onbook: vi.fn() })
    const note = await screen.findByText(/^Add your OpenAI API key in Settings\./)
    expect(note).toHaveTextContent('Until then, Generate outline and Write story cannot be used.')
    expect(screen.queryByText(/Install the local AI engine/)).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Add the key in Settings' }))
    expect(window.location.hash).toBe('#/settings?section=stories')
    window.location.hash = ''
  })

  it('says nothing about installing when the story model is there', async () => {
    show({ view: view({ story_model_missing: false }) })
    await screen.findByRole('textbox', { name: 'Narration, beat 1' })
    expect(screen.queryByText(/Install the local AI engine and a story model/)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Generate outline' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Generate outline' })).not.toHaveAttribute('aria-describedby')
  })

  it('tells the author of a book not in English that its text is checked for language', async () => {
    const note = 'The text is checked for language once it is written. A read-through is still a good idea.'
    vi.mocked(api.get).mockResolvedValue(view())
    const pl = makePayload({ spec: makeSpec({ characters: [max, zo], language: 'pl' }) })
    const shown = render(Story, { bookId: 'moon-rabbit', book: pl, runs: [], onbook: vi.fn() })
    expect(await screen.findByText(note)).toBeInTheDocument()
    shown.unmount()
    const british = makePayload({ spec: makeSpec({ characters: [max, zo], language: 'en-GB' }) })
    render(Story, { bookId: 'moon-rabbit', book: british, runs: [], onbook: vi.fn() })
    await screen.findByRole('textbox', { name: 'Narration, beat 1' })
    expect(screen.queryByText(note)).not.toBeInTheDocument()
  })

  it('says how many parts the language check could not check, and nothing when it checked them all', async () => {
    vi.mocked(api.get).mockResolvedValue(view({ draft: draft({ unchecked_language_parts: 2 }) }))
    const pl = makePayload({ spec: makeSpec({ characters: [max, zo], language: 'pl' }) })
    const shown = render(Story, { bookId: 'moon-rabbit', book: pl, runs: [], onbook: vi.fn() })
    expect(await screen.findByText(/^2 parts could not be checked for language\./)).toBeInTheDocument()
    shown.unmount()
    vi.mocked(api.get).mockResolvedValue(view({ draft: draft({ unchecked_language_parts: 1 }) }))
    const one = render(Story, { bookId: 'moon-rabbit', book: pl, runs: [], onbook: vi.fn() })
    expect(await screen.findByText(/^1 part could not be checked for language\./)).toBeInTheDocument()
    one.unmount()
    for (const checked of [draft({ unchecked_language_parts: 0 }), draft()]) {
      vi.mocked(api.get).mockResolvedValue(view({ draft: checked }))
      const all = render(Story, { bookId: 'moon-rabbit', book: pl, runs: [], onbook: vi.fn() })
      await screen.findByRole('textbox', { name: 'Narration, beat 1' })
      expect(screen.queryByText(/could not be checked for language/)).not.toBeInTheDocument()
      all.unmount()
    }
  })

  it('matches runs by target, not by label', async () => {
    show({ runs: [run('running', { label: 'Pages', target: 'plan' })] })
    expect(await screen.findByRole('textbox', { name: 'Narration, beat 1' })).toBeEnabled()
  })

  it('leaves the genre to the book settings: nothing is sent unasked, and an edit sends no genre', async () => {
    vi.mocked(api.get).mockResolvedValue(view())
    vi.mocked(api.put).mockResolvedValue(book())
    const spec = makeSpec({ characters: [max, zo], story: { premise: 'A dog', tone: '', themes: [], must_include: [], avoid: [], genre: 'mystery' } })
    const shown = render(Story, { bookId: 'moon-rabbit', book: makePayload({ spec }), runs: [], onbook: vi.fn() })
    await screen.findByRole('textbox', { name: 'Premise' })
    shown.unmount() // leaving the step saves what waits: nothing was edited
    await new Promise((r) => setTimeout(r, 0))
    expect(api.put).not.toHaveBeenCalledWith('/books/moon-rabbit/story-inputs', expect.anything())

    render(Story, { bookId: 'moon-rabbit', book: makePayload({ spec }), runs: [], onbook: vi.fn() })
    await userEvent.type(await screen.findByRole('textbox', { name: 'Premise' }), ' and a cat')
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/books/moon-rabbit/story-inputs', expect.objectContaining({ premise: 'A dog and a cat' })), { timeout: 3000 })
    const sent = vi.mocked(api.put).mock.calls.find(([path]) => path === '/books/moon-rabbit/story-inputs')![1]
    expect(sent).not.toHaveProperty('genre')
  })

  it('saves the idea behind the story through PUT story-inputs', async () => {
    vi.mocked(api.put).mockResolvedValue(book())
    show()
    const premise = await screen.findByRole('textbox', { name: 'Premise' })
    await userEvent.type(premise, 'A rabbit on the moon')
    await userEvent.type(screen.getByRole('textbox', { name: 'Themes, one per line' }), 'friendship{Enter}courage')
    await waitFor(
      () =>
        expect(api.put).toHaveBeenCalledWith(
          '/books/moon-rabbit/story-inputs',
          expect.objectContaining({ premise: 'A rabbit on the moon', themes: ['friendship', 'courage'] }),
        ),
      { timeout: 3000 },
    )
  })

  it('disables everything that changes the book when it is read-only', async () => {
    show({ readOnly: true, view: view({ suggested_characters: [{ ...zo, id: 'pip', name: 'Pip' }] }) })
    expect(await screen.findByRole('textbox', { name: 'Narration, beat 1' })).toBeDisabled()
    for (const name of ['Generate outline', 'Write story', 'Approve story', 'Add Pip to Characters']) {
      expect(screen.getByRole('button', { name })).toBeDisabled()
    }
    expect(screen.getByRole('button', { name: /Restore/ })).toBeDisabled()
    expect(screen.getByRole('textbox', { name: 'Premise' })).toBeDisabled()
  })

  it('shows a refused save', async () => {
    show()
    vi.mocked(api.put).mockRejectedValue(new ApiError(409, 'The text for this step is being generated right now.', { code: 'job_running' }))
    await userEvent.type(await screen.findByRole('textbox', { name: 'Narration, beat 1' }), 'x')
    expect(await screen.findByText(/being generated right now/, {}, { timeout: 3000 })).toBeInTheDocument()
  })

  describe('edits are saved before an action, and nothing is dropped', () => {
    const order = (a: unknown, b: unknown) => {
      const first = vi.mocked(api.put).mock.invocationCallOrder[0]
      const second = vi.mocked(api.post).mock.invocationCallOrder[0]
      expect(first).toBeDefined()
      expect(second).toBeDefined()
      expect(first).toBeLessThan(second)
      return [a, b]
    }

    it('saves a narration edit as a revision before Write story starts the job', async () => {
      vi.mocked(api.put).mockResolvedValue(view({ revision: 'r3' }))
      vi.mocked(api.post).mockResolvedValue({ run_id: '20261206-100000-abcdef' })
      show()
      await userEvent.type(await screen.findByRole('textbox', { name: 'Narration, beat 1' }), '!')
      await userEvent.click(screen.getByRole('button', { name: 'Write story' })) // well inside the 600 ms pause
      expect(api.put).toHaveBeenCalledWith('/books/moon-rabbit/story', expect.objectContaining({ beats: expect.any(Array) }))
      expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/story/write')
      order(1, 2)
    })

    it('saves the premise before Generate outline starts the job', async () => {
      vi.mocked(api.put).mockResolvedValue(book())
      vi.mocked(api.post).mockResolvedValue({ run_id: '20261206-100000-abcdef' })
      show()
      await userEvent.type(await screen.findByRole('textbox', { name: 'Premise' }), 'A rabbit')
      await userEvent.click(screen.getByRole('button', { name: 'Generate outline' }))
      expect(api.put).toHaveBeenCalledWith('/books/moon-rabbit/story-inputs', expect.objectContaining({ premise: 'A rabbit' }))
      order(1, 2)
    })

    it('saves an outline edit before Restore, and Restore waits for a save in flight', async () => {
      let finish!: (v: StoryView) => void
      vi.mocked(api.put).mockReturnValue(new Promise((resolve) => (finish = resolve)))
      const restored = view({ revision: 'r1', approval: { status: 'approved', label: 'Approved', revision: 'r1' } })
      answersWith(restored)
      show()
      await userEvent.type(await screen.findByRole('textbox', { name: 'Outline, beat 1' }), '!')
      await userEvent.click(within(screen.getByRole('list', { name: 'Draft history' })).getByRole('button', { name: /Restore/ }))
      await waitFor(() => expect(api.put).toHaveBeenCalled())
      expect(api.post).not.toHaveBeenCalled() // the save has not come back yet
      finish(view({ revision: 'r3' }))
      await waitFor(() => expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/story/restore', { rev: 'r1' }))
      order(1, 2)
      expect(within(await screen.findByRole('region', { name: 'Approval' })).getByText('Approved')).toBeInTheDocument()
    })

    it('does not approve when the edit before it could not be saved', async () => {
      vi.mocked(api.put).mockRejectedValue(new ApiError(409, 'The text for this step is being generated right now.', { code: 'job_running' }))
      show()
      await userEvent.type(await screen.findByRole('textbox', { name: 'Narration, beat 1' }), '!')
      await userEvent.click(screen.getByRole('button', { name: 'Approve story' }))
      expect(api.post).not.toHaveBeenCalled()
      const alert = await screen.findByRole('alert')
      expect(alert).toHaveTextContent('could not be saved')
      expect(alert).toHaveTextContent('being generated right now')
      expect(screen.getByRole('textbox', { name: 'Narration, beat 1' })).toHaveValue('Max found a ladder.!')
    })

    it('keeps the text being saved when a load answers first, and takes the save\'s answer', async () => {
      // This replaces "ignores the answer of a save that a newer load has overtaken", which asserted
      // that the server's text from the load wins over the text being saved and that the save's
      // answer is dropped. That loses an edit (the PUT lands anyway, and the screen then shows the
      // older text with nothing unsaved); the UI freezes edits during runs, so there is no real
      // scenario where the server's text should beat what the author is saving.
      let finish!: (v: StoryView) => void
      vi.mocked(api.put).mockReturnValue(new Promise((resolve) => (finish = resolve)))
      vi.mocked(api.get).mockResolvedValue(view())
      const onbook = vi.fn()
      const { rerender } = render(Story, { bookId: 'moon-rabbit', book: book(), runs: [], onbook })
      await userEvent.type(await screen.findByRole('textbox', { name: 'Narration, beat 1' }), '!')
      await waitFor(() => expect(api.put).toHaveBeenCalled(), { timeout: 3000 })
      // meanwhile a load answers first, with the server's older text and another label
      vi.mocked(api.get).mockResolvedValue(
        view({ revision: 'r9', approval: { status: 'approved', label: 'Approved', revision: 'r9' }, draft: draft({ beats: [{ ...draft().beats[0], narration: 'From the server.' }, draft().beats[1]] }) }),
      )
      await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run('complete')], onbook })
      const approval = await screen.findByRole('region', { name: 'Approval' })
      await waitFor(() => expect(within(approval).getByText('Approved')).toBeInTheDocument())
      expect(screen.getByRole('textbox', { name: 'Narration, beat 1' })).toHaveValue('Max found a ladder.!')
      const saved = view({ revision: 'r8', approval: { status: 'not_approved', label: 'Not approved', revision: null } })
      finish(saved)
      await waitFor(() => expect(within(approval).getByText('Not approved')).toBeInTheDocument()) // the save's answer is taken
      expect(onbook).toHaveBeenCalledWith(saved.book)
      expect(screen.getByRole('textbox', { name: 'Narration, beat 1' })).toHaveValue('Max found a ladder.!')
      expect(screen.getByText('Saved')).toBeInTheDocument()
    })

    it('loses nothing when the author types again while a save runs and a load answers meanwhile', async () => {
      let finish!: (v: StoryView) => void
      vi.mocked(api.put).mockReturnValueOnce(new Promise((resolve) => (finish = resolve)))
      vi.mocked(api.put).mockResolvedValue(view())
      vi.mocked(api.get).mockResolvedValue(view())
      const { rerender } = render(Story, { bookId: 'moon-rabbit', book: book(), runs: [], onbook: vi.fn() })
      const field = await screen.findByRole('textbox', { name: 'Narration, beat 1' })
      await userEvent.type(field, '1') // T1
      await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1), { timeout: 3000 }) // the save is out
      await userEvent.type(field, '2') // T2, typed while it runs
      vi.mocked(api.get).mockResolvedValue(
        view({ draft: draft({ beats: [{ ...draft().beats[0], narration: 'From the server.' }, draft().beats[1]] }) }),
      )
      await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run('complete')], onbook: vi.fn() })
      await new Promise((r) => setTimeout(r, 30)) // the slow load answers before the save does
      finish(view())
      await waitFor(() => expect(screen.getByText('Unsaved changes')).toBeInTheDocument()) // T2 is not saved yet
      expect(screen.getByRole('textbox', { name: 'Narration, beat 1' })).toHaveValue('Max found a ladder.12')
      // the next autosave sends T1 and T2, not the server's older text
      await waitFor(() => expect(api.put).toHaveBeenCalledTimes(2), { timeout: 3000 })
      const sent = vi.mocked(api.put).mock.calls[1][1] as StoryDraft
      expect(sent.beats[0].narration).toBe('Max found a ladder.12')
    })
  })
})

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((r) => (resolve = r))
  return { promise, resolve }
}

describe('Who is in the story', () => {
  const owl = { ...max, id: 'hoot', name: 'Hoot', kind: 'animal' as const, description: 'A brown owl' }
  const meadow = { id: 'meadow', name: 'Meadow', kind: 'place' as const, description: 'Tall grass', photos: [] }

  function open(v: StoryView, spec = makeSpec({ characters: [max, owl], places: [meadow] })) {
    vi.mocked(api.get).mockResolvedValue(v)
    const onbook = vi.fn()
    render(Story, { bookId: 'moon-rabbit', book: makePayload({ spec }), runs: [], onbook })
    return onbook
  }

  it('adds a main character with a few words before the story, a talking animal too', async () => {
    const added = makePayload()
    vi.mocked(api.post).mockReset().mockResolvedValue(added)
    const onbook = open(view({ draft: null, revision: null }), makeSpec({ characters: [] }))
    const main = screen.getByRole('region', { name: 'Main characters' })
    expect(main).toHaveTextContent('optional')
    await userEvent.type(within(main).getByLabelText('Name'), 'Ruby')
    await choose(main, 'Kind', 'Animal that talks')
    await userEvent.type(within(main).getByLabelText('A few words'), 'A golden retriever')
    await userEvent.click(within(main).getByRole('button', { name: 'Add character' }))
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/characters', {
      name: 'Ruby',
      kind: 'animal',
      animal_body: 'storybook',
      description: 'A golden retriever',
    })
    await waitFor(() => expect(onbook).toHaveBeenCalledWith(added))
    expect(within(main).getByLabelText('Name')).toHaveValue('')
  })

  it('adds a main character that was typed but not added before the outline is made', async () => {
    vi.mocked(api.post).mockReset().mockResolvedValue(makePayload())
    open(view({ draft: null, revision: null }), makeSpec({ characters: [] }))
    await userEvent.type(screen.getByLabelText('Name'), 'Wika')
    await userEvent.click(await screen.findByRole('button', { name: 'Generate outline' }))
    await waitFor(() =>
      expect(vi.mocked(api.post).mock.calls.map(([path]) => path)).toEqual(['/books/moon-rabbit/characters', '/books/moon-rabbit/story/outline']),
    )
  })

  it('needs no characters: the outline starts without any', async () => {
    vi.mocked(api.post).mockReset().mockResolvedValue({})
    open(view({ draft: null, revision: null }), makeSpec({ characters: [] }))
    await userEvent.click(await screen.findByRole('button', { name: 'Generate outline' }))
    await waitFor(() => expect(vi.mocked(api.post).mock.calls.map(([path]) => path)).toEqual(['/books/moon-rabbit/story/outline']))
  })

  it('lists who and what the story has, with the way to each card, and finds them again', async () => {
    vi.mocked(api.post).mockReset().mockResolvedValue({})
    open(view({ draft: draft({ found_characters: [owl], found_places: [meadow] }) }))
    const cast = await screen.findByRole('region', { name: 'Who and what is in the story' })
    expect(within(cast).getByRole('link', { name: 'Hoot' })).toHaveAttribute('href', '#/book/moon-rabbit/characters?focus=character%2Fhoot')
    expect(within(cast).getByRole('link', { name: 'Meadow' })).toHaveAttribute('href', '#/book/moon-rabbit/places?focus=place%2Fmeadow')
    expect(within(cast).getAllByText('From the story')).toHaveLength(2)
    // the author's own are above, without the one that came from the story
    const main = screen.getByRole('region', { name: 'Main characters' })
    expect(main).toHaveTextContent('Max')
    expect(main).not.toHaveTextContent('Hoot')
    await userEvent.click(within(cast).getByRole('button', { name: 'Find again' }))
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/story/cast')
  })

  it('says when they could not be read out of the story', async () => {
    open(view({ draft: draft({ cast_not_found: true }) }))
    expect(await screen.findByText(/could not be read out of this story/)).toBeInTheDocument()
  })

  it('says that they are being listed', () => {
    show({ runs: [run('running', { progress: { part: 1, parts: 2, phase: 'cast' } })] })
    expect(screen.getByRole('status', { name: 'Story progress' })).toHaveTextContent('Listing the characters and places of the story')
  })

  it('has no separate lines in a picture book written as prose', async () => {
    const prose = draft()
    prose.beats[0].lines = []
    open(view({ draft: prose }))
    await screen.findByLabelText('Narration, beat 1')
    expect(screen.queryByRole('button', { name: 'Add a line' })).not.toBeInTheDocument()
  })
})

describe('Answers that arrive out of order', () => {
  it('ends with the newest draft when an older load answers first', async () => {
    const withText = (text: string) => view({ draft: draft({ beats: [{ ...draft().beats[0], narration: text }, draft().beats[1]] }) })
    const onbook = vi.fn()
    vi.mocked(api.get).mockResolvedValue(view())
    const { rerender } = render(Story, { bookId: 'moon-rabbit', book: book(), runs: [run('running', { done: 0 })], onbook })
    await screen.findByRole('textbox', { name: 'Narration, beat 1' })
    const older = deferred<StoryView>()
    const newer = deferred<StoryView>()
    vi.mocked(api.get).mockReset()
    vi.mocked(api.get).mockReturnValueOnce(older.promise).mockReturnValueOnce(newer.promise)
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run('running', { done: 1 })], onbook })
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run('complete', { done: 2 })], onbook })
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2))
    older.resolve(withText('Old words.'))
    await new Promise((r) => setTimeout(r, 20))
    newer.resolve(withText('Newest words.'))
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Narration, beat 1' })).toHaveValue('Newest words.'))
  })
})

describe('Story, actions and loads', () => {
  const withText = (text: string, over: Partial<StoryView> = {}) =>
    view({ draft: draft({ beats: [{ ...draft().beats[0], narration: text }, draft().beats[1]] }), ...over })

  it('shows no error when an older load fails after a newer one succeeded', async () => {
    const onbook = vi.fn()
    vi.mocked(api.get).mockResolvedValue(view())
    const { rerender } = render(Story, { bookId: 'moon-rabbit', book: book(), runs: [run('running', { done: 0 })], onbook })
    await screen.findByRole('textbox', { name: 'Narration, beat 1' })
    let failOld!: (e: Error) => void
    const older = new Promise<StoryView>((_, reject) => (failOld = reject))
    vi.mocked(api.get).mockReset()
    vi.mocked(api.get).mockReturnValueOnce(older).mockResolvedValueOnce(withText('Newest words.'))
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run('running', { done: 1 })], onbook })
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run('complete', { done: 2 })], onbook })
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Narration, beat 1' })).toHaveValue('Newest words.'))
    failOld(new Error('the old request failed'))
    await new Promise((r) => setTimeout(r, 20))
    expect(screen.queryByText('the old request failed')).not.toBeInTheDocument()
  })

  it('settles on the server\'s truth when an action answers after a newer load', async () => {
    const onbook = vi.fn()
    vi.mocked(api.get).mockResolvedValue(view())
    const { rerender } = render(Story, { bookId: 'moon-rabbit', book: book(), runs: [run('complete', { done: 0 })], onbook })
    const history = await screen.findByRole('list', { name: 'Draft history' })
    const action = deferred<StoryView>()
    vi.mocked(api.post).mockReturnValue(action.promise)
    await userEvent.click(within(history).getByRole('button', { name: /Restore/ }))
    vi.mocked(api.get).mockResolvedValue(withText('Server truth'))
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run('complete', { done: 1 })], onbook })
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Narration, beat 1' })).toHaveValue('Server truth'))
    action.resolve(withText('The action\'s own answer'))
    await new Promise((r) => setTimeout(r, 50))
    expect(screen.getByRole('textbox', { name: 'Narration, beat 1' })).toHaveValue('Server truth')
  })

  it('keeps a load that started after the action\'s answer', async () => {
    const onbook = vi.fn()
    vi.mocked(api.get).mockResolvedValue(view())
    render(Story, { bookId: 'moon-rabbit', book: book(), runs: [], onbook })
    const history = await screen.findByRole('list', { name: 'Draft history' })
    const after = deferred<StoryView>()
    vi.mocked(api.get).mockReset()
    vi.mocked(api.get).mockReturnValue(after.promise)
    vi.mocked(api.post).mockResolvedValue(withText('The action\'s own answer'))
    await userEvent.click(within(history).getByRole('button', { name: /Restore/ }))
    await waitFor(() => expect(api.get).toHaveBeenCalled())
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Narration, beat 1' })).toHaveValue('The action\'s own answer'))
    after.resolve(withText('Newer on the server'))
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Narration, beat 1' })).toHaveValue('Newer on the server'))
  })
})

describe('Story, text typed while the follow-up load is out', () => {
  const withText = (text: string) => view({ draft: draft({ beats: [{ ...draft().beats[0], narration: text }, draft().beats[1]] }) })

  it('keeps what the author types between the action\'s answer and the load that follows it', async () => {
    const onbook = vi.fn()
    vi.mocked(api.get).mockResolvedValue(view())
    render(Story, { bookId: 'moon-rabbit', book: book(), runs: [], onbook })
    const history = await screen.findByRole('list', { name: 'Draft history' })
    const after = deferred<StoryView>()
    vi.mocked(api.get).mockReset()
    vi.mocked(api.get).mockReturnValue(after.promise)
    vi.mocked(api.post).mockResolvedValue(view())
    await userEvent.click(within(history).getByRole('button', { name: /Restore/ }))
    await waitFor(() => expect(api.get).toHaveBeenCalled())
    const field = screen.getByRole('textbox', { name: 'Narration, beat 1' })
    await userEvent.type(field, ' and more')
    expect(field).toHaveValue('Max found a ladder. and more')
    after.resolve(withText('From the server.'))
    await new Promise((r) => setTimeout(r, 30))
    expect(screen.getByRole('textbox', { name: 'Narration, beat 1' })).toHaveValue('Max found a ladder. and more')
    expect(screen.getByText('Unsaved changes')).toBeInTheDocument()
  })

  it('drops a load that started before a save answered, and keeps the save\'s labels', async () => {
    const onbook = vi.fn()
    vi.mocked(api.get).mockResolvedValue(view())
    const { rerender } = render(Story, { bookId: 'moon-rabbit', book: book(), runs: [run('complete', { done: 0 })], onbook })
    const save = deferred<StoryView>()
    vi.mocked(api.put).mockReturnValue(save.promise)
    await userEvent.type(await screen.findByRole('textbox', { name: 'Narration, beat 1' }), '!')
    await waitFor(() => expect(api.put).toHaveBeenCalled(), { timeout: 3000 })
    const load = deferred<StoryView>()
    vi.mocked(api.get).mockReset()
    vi.mocked(api.get).mockReturnValue(load.promise)
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run('complete', { done: 1 })], onbook })
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(1))
    save.resolve(view({ approval: { status: 'approved', label: 'Approved', revision: 'r2' } }))
    const approval = await screen.findByRole('region', { name: 'Approval' })
    await waitFor(() => expect(within(approval).getByText('Approved')).toBeInTheDocument())
    load.resolve(view()) // older than the save's answer: "Changes not approved"
    await new Promise((r) => setTimeout(r, 30))
    expect(within(approval).getByText('Approved')).toBeInTheDocument()
  })
})
