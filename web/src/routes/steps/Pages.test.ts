import { render, screen, waitFor, within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { pick } from '../../lib/testing/select'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn(), upload: vi.fn() },
}))

import { api, ApiError } from '../../lib/api'
import type { BookPayload, JobRun, PagePlan, PlanView } from '../../lib/types'
import { makePayload, makeSpec } from '../../test-fixtures'
import Pages from './Pages.svelte'

const max = {
  id: 'max',
  name: 'Max',
  kind: 'human' as const,
  role: '',
  description: 'A boy',
  personality: '',
  outfits: { everyday: '', pyjamas: 'blue pyjamas' },
  default_outfit: 'everyday',
  photos: [] as string[],
  looks: '',
  animal_body: 'real' as const,
}

function book(readOnly = false): BookPayload {
  const payload = makePayload({ spec: makeSpec({ characters: [max], content_pages: 3 }), read_only: readOnly })
  payload.spec.format.templates = ['image_above_text', 'image_beside_text', 'full_page_caption', 'spread']
  return payload
}

function plan(order = [1, 2, 3]): PagePlan {
  return {
    pages: order.map((n) => ({
      id: `page-${n}`,
      template: 'image_above_text',
      panels: [{ id: `panel-${n}-1`, beat_ids: [`b${n}`], illustration_id: `ill-${n}-1`, narration: '', lines: [] }],
    })),
    illustrations: [
      ...[1, 2, 3].map((n) => ({
        id: `ill-${n}-1`,
        kind: 'scene' as const,
        description: `Scene ${n}`,
        cast: [{ character_id: 'max', outfit: 'everyday' }],
        aspect_ratio: 1.6,
      })),
      { id: 'cover', kind: 'cover' as const, description: 'The cover', cast: [], aspect_ratio: 1 },
    ],
  }
}

function view(overrides: Partial<PlanView> = {}): PlanView {
  return {
    revision: 'p2',
    plan: plan(),
    revisions: [
      { rev: 'p2', created_at: '2026-12-06T10:05:00+00:00', current: true, approved: false, summary: '3 pages' },
      { rev: 'p1', created_at: '2026-12-06T10:00:00+00:00', current: false, approved: true, summary: '3 pages' },
    ],
    approval: { status: 'changes_not_approved', label: 'Changes not approved', revision: 'p1' },
    problems: [],
    story_revision: 'r1',
    story_beats: 3,
    out_of_date_pages: [],
    book: book(),
    ...overrides,
  }
}

function show(options: { runs?: JobRun[]; readOnly?: boolean; view?: PlanView } = {}) {
  vi.mocked(api.get).mockResolvedValue(options.view ?? view())
  const onbook = vi.fn()
  render(Pages, { bookId: 'moon-rabbit', book: book(options.readOnly), runs: options.runs ?? [], onbook })
  return onbook
}

const descriptions = () => screen.getAllByRole('textbox', { name: /^Picture description, page/ }).map((el) => (el as HTMLTextAreaElement).value)

const run = (state: JobRun['state'], extra: Partial<JobRun> = {}): JobRun => ({
  run_id: '20261206-100000-abcdef',
  label: 'Pages',
  target: 'plan',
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

describe('Pages', () => {
  it('shows a refused move, with its message, and puts the pages back in their order', async () => {
    let refuse!: (error: unknown) => void
    vi.mocked(api.post).mockReturnValue(new Promise((_, reject) => (refuse = reject)))
    show()
    await screen.findAllByRole('textbox', { name: /^Picture description, page/ })
    await userEvent.click(screen.getByRole('button', { name: 'Move page 3 up' }))
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/plan/pages/move', { page_id: 'page-3', to_index: 1 })
    expect(descriptions()).toEqual(['Scene 1', 'Scene 3', 'Scene 2']) // shown at once

    refuse(
      new ApiError(422, 'Some values are not valid.', {
        fields: {},
        detail: [{ loc: ['body', 'pages', 'page-2'], msg: 'panel panel-3-1: beat b3 is out of order; beats must appear in story order', page_id: 'page-2' }],
      }),
    )
    await waitFor(() => expect(descriptions()).toEqual(['Scene 1', 'Scene 2', 'Scene 3']))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Page 3 could not be moved')
    expect(alert).toHaveTextContent('beat b3 is out of order')
  })

  it('takes the order the server answers after a move', async () => {
    const moved = view({ plan: plan([1, 3, 2]) })
    answersWith(moved)
    const onbook = show()
    await screen.findAllByRole('textbox', { name: /^Picture description, page/ })
    await userEvent.click(screen.getByRole('button', { name: 'Move page 3 up' }))
    await waitFor(() => expect(onbook).toHaveBeenCalledWith(moved.book))
    expect(descriptions()).toEqual(['Scene 1', 'Scene 3', 'Scene 2'])
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('cannot move the first page up or the last one down', async () => {
    show()
    await screen.findAllByRole('textbox', { name: /^Picture description, page/ })
    expect(screen.getByRole('button', { name: 'Move page 1 up' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Move page 3 down' })).toBeDisabled()
  })

  it('lists the covers apart from the pages, without any way to reorder them', async () => {
    show()
    const cover = await screen.findByRole('region', { name: 'Front cover' })
    expect(within(cover).getByRole('textbox', { name: 'Picture description, front cover' })).toHaveValue('The cover')
    expect(within(cover).queryByRole('button')).not.toBeInTheDocument()
    expect(descriptions()).toEqual(['Scene 1', 'Scene 2', 'Scene 3'])
  })

  it('changes a template with the chips', async () => {
    const changed = view()
    changed.plan!.pages[0].template = 'full_page_caption'
    answersWith(changed)
    show()
    const first = (await screen.findAllByRole('group', { name: /^Template, page/ }))[0]
    expect(within(first).getByRole('button', { name: 'Image above text' })).toHaveAttribute('aria-pressed', 'true')
    await userEvent.click(within(first).getByRole('button', { name: 'Full page with caption' }))
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/plan/pages/page-1/template', { template: 'full_page_caption' })
    await waitFor(() => expect(within(first).getByRole('button', { name: 'Full page with caption' })).toHaveAttribute('aria-pressed', 'true'))
  })

  it('shows a refused template change at its page and keeps the old template', async () => {
    vi.mocked(api.post).mockRejectedValue(
      new ApiError(422, 'x', {
        detail: [{ loc: ['body', 'plan'], msg: 'the plan has 4 content pages but the book needs 3 (a spread counts as 2)', page_id: null }],
      }),
    )
    show()
    const second = (await screen.findAllByRole('group', { name: /^Template, page/ }))[1]
    await userEvent.click(within(second).getByRole('button', { name: 'Two-page spread' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('4 content pages but the book needs 3')
    expect(within(second).getByRole('button', { name: 'Image above text' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('autosaves an edited description through PUT plan', async () => {
    const saved = view()
    vi.mocked(api.put).mockResolvedValue(saved)
    show()
    const field = (await screen.findAllByRole('textbox', { name: /^Picture description, page/ }))[0]
    await userEvent.clear(field)
    await userEvent.type(field, 'Zażółć gęślą jaźń')
    await waitFor(
      () =>
        expect(api.put).toHaveBeenCalledWith(
          '/books/moon-rabbit/plan',
          expect.objectContaining({
            illustrations: expect.arrayContaining([expect.objectContaining({ id: 'ill-1-1', description: 'Zażółć gęślą jaźń' })]),
          }),
        ),
      { timeout: 3000 },
    )
  })

  it('shows what the server refuses at its page, and keeps the text being edited', async () => {
    vi.mocked(api.put).mockRejectedValue(
      new ApiError(422, 'x', {
        detail: [{ loc: ['body', 'pages', 'page-1'], msg: 'illustration ill-1-1: unknown character ghost', page_id: 'page-1' }],
      }),
    )
    show()
    const field = (await screen.findAllByRole('textbox', { name: /^Picture description, page/ }))[0]
    await userEvent.type(field, '!')
    const problems = await screen.findByRole('list', { name: 'Problems on page 1' }, { timeout: 3000 })
    expect(problems).toHaveTextContent('unknown character ghost')
    expect(field).toHaveValue('Scene 1!')
  })

  it('puts the problems the plan has at their pages', async () => {
    show({
      view: view({
        problems: [
          { page_id: 'page-2', message: 'page page-2: template spread is not available in this format' },
          { page_id: null, message: 'beat b3 does not appear in any panel' },
        ],
      }),
    })
    expect(await screen.findByRole('list', { name: 'Problems on page 2' })).toHaveTextContent('template spread is not available')
    expect(screen.getByRole('list', { name: 'Problems with the plan' })).toHaveTextContent('beat b3 does not appear in any panel')
    expect(screen.getByRole('button', { name: 'Approve pages' })).toBeDisabled()
  })

  it('shows a speaker who is not in the picture at the page, without blocking approval', async () => {
    show({
      view: view({ problems: [{ page_id: 'page-1', message: 'panel panel-1: zo speaks but is not in the picture', warning: true }] }),
    })
    expect(await screen.findByRole('list', { name: 'Problems on page 1' })).toHaveTextContent('zo speaks but is not in the picture')
    expect(screen.getByRole('button', { name: 'Approve pages' })).toBeEnabled()
  })

  it('edits who is in a picture and in which outfit', async () => {
    vi.mocked(api.put).mockResolvedValue(view())
    show()
    const outfit = (await screen.findAllByRole('combobox', { name: 'Max outfit, page 1' }))[0]
    expect(outfit).toHaveTextContent('everyday')
    await pick(outfit, 'pyjamas')
    await waitFor(
      () =>
        expect(api.put).toHaveBeenCalledWith(
          '/books/moon-rabbit/plan',
          expect.objectContaining({
            illustrations: expect.arrayContaining([
              expect.objectContaining({ id: 'ill-1-1', cast: [{ character_id: 'max', outfit: 'pyjamas' }] }),
            ]),
          }),
        ),
      { timeout: 3000 },
    )
  })

  it('plans the pages as a job, once there is a story', async () => {
    vi.mocked(api.post).mockResolvedValue({ run_id: '20261206-100000-abcdef' })
    show()
    await userEvent.click(await screen.findByRole('button', { name: 'Plan pages again' }))
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/plan/generate')
  })

  it('cannot plan without a story, and says why', async () => {
    show({ view: view({ plan: null, revision: null, revisions: [], story_beats: 0, approval: { status: 'not_approved', label: 'Not approved', revision: null } }) })
    expect(await screen.findByRole('button', { name: 'Plan pages' })).toBeDisabled()
    expect(screen.getByRole('link', { name: 'Write the story' })).toHaveAttribute('href', '#/book/moon-rabbit/story')
  })

  it('shows a failed run and says the plan was kept; a running one locks editing', async () => {
    // the server answers from the first request: a screen that asks before the mock is set takes
    // `undefined` and throws after the test (the unhandled rejection this used to leave)
    vi.mocked(api.get).mockResolvedValue(view())
    const { unmount } = render(Pages, {
      bookId: 'moon-rabbit',
      book: book(),
      runs: [run('failed', { error: 'The model never gave a usable answer.' })],
      onbook: vi.fn(),
    })
    expect(await screen.findByRole('alert')).toHaveTextContent('Your current plan was kept')
    unmount()

    show({ runs: [run('running')] })
    expect((await screen.findAllByRole('textbox', { name: /^Picture description, page/ }))[0]).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Plan pages again' })).toBeDisabled()
  })

  it('says which part of the plan is being made', async () => {
    vi.mocked(api.get).mockResolvedValue(view())
    const onbook = vi.fn()
    const { rerender } = render(Pages, { bookId: 'moon-rabbit', book: book(), runs: [run('running')], onbook })
    const status = await screen.findByRole('status', { name: 'Plan progress' })
    expect(status).toHaveTextContent('Planning the pages… They appear here when they are ready.')
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run('running', { progress: { part: 2, parts: 5 } })], onbook })
    expect(screen.getByRole('status', { name: 'Plan progress' })).toHaveTextContent('Planning the pages, part 2 of 5…')
    expect(screen.getByRole('status', { name: 'Plan progress' })).not.toHaveTextContent(/Writing part/)
  })

  it('says to install the local AI engine and a story model before Plan pages can be used', async () => {
    show({ view: view({ plan: null, revision: null, story_model_missing: true }) })
    const note = await screen.findByText(/^Install the local AI engine and a story model in Settings\./)
    expect(note).toHaveTextContent('Until then, Plan pages cannot be used.')
    const button = screen.getByRole('button', { name: 'Plan pages' })
    expect(button).toBeDisabled()
    expect(button).toHaveAccessibleDescription(note.textContent!.trim())
    await userEvent.click(screen.getByRole('button', { name: 'Open Local AI engine settings' }))
    expect(window.location.hash).toBe('#/settings?section=local-ai')
    window.location.hash = ''
  })

  it('says nothing about installing when the story model is there', async () => {
    show({ view: view({ plan: null, revision: null, story_model_missing: false }) })
    const button = await screen.findByRole('button', { name: 'Plan pages' })
    await waitFor(() => expect(button).toBeEnabled())
    expect(button).not.toHaveAttribute('aria-describedby')
    expect(screen.queryByText(/Install the local AI engine/)).not.toBeInTheDocument()
  })

  it('says what holds the graphics card while the plan waits for it', async () => {
    vi.mocked(api.get).mockResolvedValue(view())
    const onbook = vi.fn()
    const waitingFor = (holder: 'pictures' | 'story') => [run('running', { progress: { part: 1, parts: 5, waiting: holder } })]
    const { rerender } = render(Pages, { bookId: 'moon-rabbit', book: book(), runs: waitingFor('pictures'), onbook })
    const status = await screen.findByRole('status', { name: 'Plan progress' })
    expect(status).toHaveTextContent('Waiting for the pictures to finish…')
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: waitingFor('story'), onbook })
    expect(screen.getByRole('status', { name: 'Plan progress' })).toHaveTextContent('Waiting for the story to finish…')
    expect(screen.getByRole('status', { name: 'Plan progress' })).not.toHaveTextContent(/pictures/)
  })

  it('changes the page count through the book settings', async () => {
    vi.mocked(api.put).mockResolvedValue(book())
    show()
    const count = await screen.findByRole('textbox', { name: 'Number of story pages' })
    await userEvent.clear(count)
    await userEvent.type(count, '4')
    await waitFor(
      () => expect(api.put).toHaveBeenCalledWith('/books/moon-rabbit/settings', { content_pages: 4 }),
      { timeout: 3000 },
    )
  })

  it('splits and merges pages', async () => {
    vi.mocked(api.post).mockResolvedValue(view())
    show()
    await screen.findAllByRole('textbox', { name: /^Picture description, page/ })
    await userEvent.click(screen.getAllByRole('button', { name: /^Split page 1/ })[0])
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/plan/pages/page-1/split', {})
    await userEvent.click(screen.getByRole('button', { name: 'Merge page 1 with page 2' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/plan/pages/merge', { page_id: 'page-1', with_page_id: 'page-2' })
    expect(screen.queryByRole('button', { name: /Merge page 3/ })).not.toBeInTheDocument()
  })

  it('approves the plan and restores an older one', async () => {
    const approved = view({ approval: { status: 'approved', label: 'Approved', revision: 'p2' } })
    answersWith(approved)
    show()
    const approval = await screen.findByRole('region', { name: 'Approval' })
    expect(within(approval).getByText('Changes not approved')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Approve pages' }))
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/plan/approve')
    expect(await within(approval).findByText('Approved')).toBeInTheDocument()
    await userEvent.click(within(screen.getByRole('list', { name: 'Plan history' })).getByRole('button', { name: /Restore/ }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/plan/restore', { rev: 'p1' })
  })

  it('disables everything that changes the book when it is read-only', async () => {
    show({ readOnly: true })
    expect((await screen.findAllByRole('textbox', { name: /^Picture description, page/ }))[0]).toBeDisabled()
    for (const name of ['Plan pages again', 'Approve pages', 'Move page 2 up', 'Merge page 1 with page 2', 'Image above text']) {
      for (const button of screen.getAllByRole('button', { name })) expect(button).toBeDisabled()
    }
    expect(screen.getByRole('textbox', { name: 'Number of story pages' })).toBeDisabled()
    expect(screen.getByRole('button', { name: /Restore/ })).toBeDisabled()
  })

  it('saves a description typed just before the page count changes, and keeps it', async () => {
    let saved = 'Scene 1'
    vi.mocked(api.get).mockImplementation(async () => {
      const v = view()
      v.plan!.illustrations[0].description = saved // the server returns what it was sent
      return v
    })
    vi.mocked(api.put).mockImplementation(async (path: string, body: unknown) => {
      if (path.endsWith('/plan')) saved = (body as PagePlan).illustrations[0].description
      return path.endsWith('/settings') ? book() : view()
    })
    render(Pages, { bookId: 'moon-rabbit', book: book(), runs: [], onbook: vi.fn() })
    const field = (await screen.findAllByRole('textbox', { name: /^Picture description, page/ }))[0]
    const count = screen.getByRole('textbox', { name: 'Number of story pages' })
    await userEvent.clear(count)
    await userEvent.type(count, '4')
    await userEvent.type(field, ' at night') // typed last: still waiting when the count is saved
    await waitFor(() => expect(api.put).toHaveBeenCalledWith('/books/moon-rabbit/settings', { content_pages: 4 }), { timeout: 3000 })
    expect(api.put).toHaveBeenCalledWith('/books/moon-rabbit/plan', expect.anything())
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2))
    expect((await screen.findAllByRole('textbox', { name: /^Picture description, page/ }))[0]).toHaveValue('Scene 1 at night')
  })

  it('says which pages have text that is out of date', async () => {
    show({ view: view({ out_of_date_pages: ['page-2', 'page-3'] }) })
    const note = await screen.findByRole('status', { name: 'Out of date text' })
    expect(note).toHaveTextContent('page 2, 3')
    expect(note).toHaveTextContent('Plan pages again')
  })

  it('says nothing about out of date text when the pages follow the story', async () => {
    show()
    await screen.findAllByRole('textbox', { name: /^Picture description, page/ })
    expect(screen.queryByRole('status', { name: 'Out of date text' })).not.toBeInTheDocument()
  })
})

describe('Pages: a cover that is missing from the plan', () => {
  const withoutCover = () => view({ plan: { ...plan(), illustrations: plan().illustrations.filter((i) => i.kind !== 'cover') } })

  it('has an entry an issue can lead to, which says the picture is missing', async () => {
    show({ view: withoutCover() })
    await screen.findAllByRole('textbox', { name: /^Picture description, page/ })
    const entry = document.querySelector<HTMLElement>('[data-focus="illustration/cover"]')
    expect(entry).not.toBeNull()
    expect(entry).toHaveTextContent(/no picture planned/i)
    expect(entry).toHaveTextContent(/Plan the pages again/)
  })

  it('a missing-cover link focuses that entry', async () => {
    vi.mocked(api.get).mockResolvedValue(withoutCover())
    render(Pages, { bookId: 'moon-rabbit', book: book(), runs: [], onbook: vi.fn(), focus: 'illustration/cover' })
    await screen.findAllByRole('textbox', { name: /^Picture description, page/ })
    await waitFor(() => expect(document.querySelector('[data-focus="illustration/cover"]')).toHaveFocus())
  })

  it('shows a back-cover entry only when the format has a back cover', async () => {
    const payload = book()
    payload.spec.format.front_matter = { cover: true, title_page: true, dedication: false, end_page: false, back_cover: true }
    vi.mocked(api.get).mockResolvedValue(withoutCover())
    render(Pages, { bookId: 'moon-rabbit', book: payload, runs: [], onbook: vi.fn() })
    await screen.findAllByRole('textbox', { name: /^Picture description, page/ })
    expect(document.querySelector('[data-focus="illustration/back-cover"]')).not.toBeNull()
  })
})

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((r) => (resolve = r))
  return { promise, resolve }
}

describe('Answers that arrive out of order', () => {
  it('ends with the newest plan when an older load answers first', async () => {
    const withScene = (text: string) => {
      const next = view()
      next.plan!.illustrations[0].description = text
      return next
    }
    const onbook = vi.fn()
    vi.mocked(api.get).mockResolvedValue(view())
    const { rerender } = render(Pages, { bookId: 'moon-rabbit', book: book(), runs: [run('running', { done: 0 })], onbook })
    await screen.findAllByRole('textbox', { name: /^Picture description, page/ })
    const older = deferred<PlanView>()
    const newer = deferred<PlanView>()
    vi.mocked(api.get).mockReset()
    vi.mocked(api.get).mockReturnValueOnce(older.promise).mockReturnValueOnce(newer.promise)
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run('running', { done: 1 })], onbook })
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run('complete', { done: 2 })], onbook })
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2))
    older.resolve(withScene('Old scene 1'))
    await new Promise((r) => setTimeout(r, 20))
    newer.resolve(withScene('Newest scene 1'))
    await waitFor(() => expect(descriptions()[0]).toBe('Newest scene 1'))
  })
})

describe('Pages, actions and loads', () => {
  const sceneOne = (text: string) => {
    const next = view()
    next.plan!.illustrations[0].description = text
    return next
  }

  it('shows no error when an older load fails after a newer one succeeded', async () => {
    const onbook = vi.fn()
    vi.mocked(api.get).mockResolvedValue(view())
    const { rerender } = render(Pages, { bookId: 'moon-rabbit', book: book(), runs: [run('running', { done: 0 })], onbook })
    await screen.findAllByRole('textbox', { name: /^Picture description, page/ })
    let failOld!: (e: Error) => void
    const older = new Promise<PlanView>((_, reject) => (failOld = reject))
    vi.mocked(api.get).mockReset()
    vi.mocked(api.get).mockReturnValueOnce(older).mockResolvedValueOnce(sceneOne('Newest scene 1'))
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run('running', { done: 1 })], onbook })
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run('complete', { done: 2 })], onbook })
    await waitFor(() => expect(descriptions()[0]).toBe('Newest scene 1'))
    failOld(new Error('the old request failed'))
    await new Promise((r) => setTimeout(r, 20))
    expect(screen.queryByText('the old request failed')).not.toBeInTheDocument()
  })

  it('settles on the server\'s truth when an action answers after a newer load', async () => {
    const onbook = vi.fn()
    vi.mocked(api.get).mockResolvedValue(view())
    const { rerender } = render(Pages, { bookId: 'moon-rabbit', book: book(), runs: [run('complete', { done: 0 })], onbook })
    await screen.findAllByRole('textbox', { name: /^Picture description, page/ })
    const action = deferred<PlanView>()
    vi.mocked(api.post).mockReturnValue(action.promise)
    await userEvent.click(screen.getAllByRole('button', { name: /^Split page 1/ })[0])
    // while the action is out, a run finishes and the plan is loaded: the server already has more
    vi.mocked(api.get).mockResolvedValue(sceneOne('Server truth'))
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run('complete', { done: 1 })], onbook })
    await waitFor(() => expect(descriptions()[0]).toBe('Server truth'))
    action.resolve(sceneOne('The action\'s own answer'))
    await new Promise((r) => setTimeout(r, 50))
    expect(descriptions()[0]).toBe('Server truth') // the load after the action put it back
  })

  it('keeps a load that started after the action\'s answer', async () => {
    const onbook = vi.fn()
    vi.mocked(api.get).mockResolvedValue(view())
    render(Pages, { bookId: 'moon-rabbit', book: book(), runs: [], onbook })
    await screen.findAllByRole('textbox', { name: /^Picture description, page/ })
    const after = deferred<PlanView>()
    vi.mocked(api.get).mockReset()
    vi.mocked(api.get).mockReturnValue(after.promise)
    vi.mocked(api.post).mockResolvedValue(sceneOne('The action\'s own answer'))
    await userEvent.click(screen.getAllByRole('button', { name: /^Split page 1/ })[0])
    await waitFor(() => expect(api.get).toHaveBeenCalled()) // the load that follows the action
    await waitFor(() => expect(descriptions()[0]).toBe('The action\'s own answer'))
    after.resolve(sceneOne('Newer on the server'))
    await waitFor(() => expect(descriptions()[0]).toBe('Newer on the server'))
  })
})

describe('Pages, text typed while the follow-up load is out', () => {
  const sceneTwo = (text: string) => {
    const next = view()
    next.plan!.illustrations[1].description = text
    return next
  }

  it('keeps what the author types between the action\'s answer and the load that follows it', async () => {
    const onbook = vi.fn()
    vi.mocked(api.get).mockResolvedValue(view())
    render(Pages, { bookId: 'moon-rabbit', book: book(), runs: [], onbook })
    await screen.findAllByRole('textbox', { name: /^Picture description, page/ })
    const after = deferred<PlanView>()
    vi.mocked(api.get).mockReset()
    vi.mocked(api.get).mockReturnValue(after.promise)
    vi.mocked(api.post).mockResolvedValue(view())
    await userEvent.click(screen.getAllByRole('button', { name: /^Split page 1/ })[0])
    await waitFor(() => expect(api.get).toHaveBeenCalled()) // the load that follows the action is out
    const field = screen.getAllByRole('textbox', { name: /^Picture description, page/ })[1]
    await userEvent.type(field, ' and more')
    expect(field).toHaveValue('Scene 2 and more')
    after.resolve(sceneTwo('Scene 2 on the server'))
    await new Promise((r) => setTimeout(r, 30))
    expect(screen.getAllByRole('textbox', { name: /^Picture description, page/ })[1]).toHaveValue('Scene 2 and more')
    expect(screen.getByText('Unsaved changes')).toBeInTheDocument()
  })

  it('drops a load that started before a save answered, and keeps the save\'s labels', async () => {
    const onbook = vi.fn()
    vi.mocked(api.get).mockResolvedValue(view())
    const { rerender } = render(Pages, { bookId: 'moon-rabbit', book: book(), runs: [run('complete', { done: 0 })], onbook })
    const fields = await screen.findAllByRole('textbox', { name: /^Picture description, page/ })
    const save = deferred<PlanView>()
    vi.mocked(api.put).mockReturnValue(save.promise)
    await userEvent.type(fields[1], '!')
    await waitFor(() => expect(api.put).toHaveBeenCalled(), { timeout: 3000 }) // the save is out
    // meanwhile a load starts: it will answer with what the server had before the save
    const load = deferred<PlanView>()
    vi.mocked(api.get).mockReset()
    vi.mocked(api.get).mockReturnValue(load.promise)
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run('complete', { done: 1 })], onbook })
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(1))
    save.resolve(view({ approval: { status: 'approved', label: 'Approved', revision: 'p2' } })) // the save's answer first
    const approval = await screen.findByRole('region', { name: 'Approval' })
    await waitFor(() => expect(within(approval).getByText('Approved')).toBeInTheDocument())
    load.resolve(view()) // older than the save's answer: "Changes not approved"
    await new Promise((r) => setTimeout(r, 30))
    expect(within(approval).getByText('Approved')).toBeInTheDocument()
  })
})

describe('Pages, a save that a load overtakes', () => {
  it('still takes the save\'s answer when a load answered while the edit was being saved', async () => {
    const onbook = vi.fn()
    vi.mocked(api.get).mockResolvedValue(view())
    const { rerender } = render(Pages, { bookId: 'moon-rabbit', book: book(), runs: [run('complete', { done: 0 })], onbook })
    const fields = await screen.findAllByRole('textbox', { name: /^Picture description, page/ })
    const save = deferred<PlanView>()
    vi.mocked(api.put).mockReturnValue(save.promise)
    await userEvent.type(fields[1], '!')
    await waitFor(() => expect(api.put).toHaveBeenCalled(), { timeout: 3000 })
    // a load answers while the save is out: the edit stays on screen
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run('complete', { done: 1 })], onbook })
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2))
    await new Promise((r) => setTimeout(r, 30))
    const saved = view({ book: { ...book(), spec: { ...book().spec, title: 'Saved by the save' } } })
    save.resolve(saved)
    await waitFor(() => expect(onbook).toHaveBeenCalledWith(saved.book)) // its answer was not thrown away
    expect(descriptions()[1]).toBe('Scene 2!')
    expect(screen.getByText('Saved')).toBeInTheDocument()
  })
})
