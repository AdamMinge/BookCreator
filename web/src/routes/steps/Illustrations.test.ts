import { render, screen, waitFor, within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { pick } from '../../lib/testing/select'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn(), upload: vi.fn() },
}))

import { api, ApiError } from '../../lib/api'
import type {
  BatchEstimate,
  BookPayload,
  CandidateList,
  IllustrationInfo,
  IllustrationsView,
  ItemStatus,
  JobRun,
} from '../../lib/types'
import { makePayload, makeSpec } from '../../test-fixtures'
import Illustrations from './Illustrations.svelte'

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
  use_photos_with_openai: false,
  looks: '',
  animal_body: 'real' as const,
}

function book(readOnly = false, provider: 'openai' | 'local' = 'openai'): BookPayload {
  const payload = makePayload({ spec: makeSpec({ characters: [max], content_pages: 3 }), read_only: readOnly })
  payload.spec.generation.image_provider = provider
  return payload
}

function ill(id: string, name: string, over: Partial<IllustrationInfo> = {}): IllustrationInfo {
  return {
    id,
    kind: id === 'cover' ? 'cover' : 'scene',
    name,
    description: `${name} scene`,
    cast: [{ character_id: 'max', outfit: 'everyday' }],
    aspect_ratio: 1,
    status: 'missing',
    stale_reason: null,
    selected: null,
    candidate_count: 0,
    stale_candidates: 0,
    pilot: false,
    ...over,
  }
}

const chosen = (id: string) => ({ id, path: `images/x/${id}.png`, created_at: '2026-12-06T10:00:00', provider: 'fake', model: 'fake' })

function view(over: Partial<IllustrationsView> = {}): IllustrationsView {
  return {
    plan_revision: 'p1',
    illustrations: [ill('cover', 'Cover'), ill('ill-1-1', 'Page 1'), ill('ill-2-1', 'Page 2'), ill('ill-3-1', 'Page 3')],
    pilot: { ids: [], ok: false, count: 3 },
    remaining: ['cover', 'ill-1-1', 'ill-2-1', 'ill-3-1'],
    image_provider: 'openai',
    paid: true,
    versions: 3,
    limit: 100,
    approvals: { needed: false, story: 'approved', plan: 'approved' },
    book: book(),
    ...over,
  }
}

function estimate(over: Partial<BatchEstimate> = {}): BatchEstimate {
  return {
    ids: ['ill-1-1', 'ill-2-1', 'ill-3-1'],
    scenes: 3,
    versions: 3,
    requests: 9,
    provider: 'openai',
    paid: true,
    checked: false,
    limit: 100,
    over_limit: false,
    after_limit: 0,
    approvals: { needed: false, story: 'approved', plan: 'approved' },
    pilot_ok: false,
    story_revision: 'r1',
    plan_revision: 'p1',
    ...over,
  }
}

/** What a start sends back: the pictures and revisions of the estimate that was shown. */
const sentWith = (ids: string[], more: object = {}) => ({
  ids,
  story_revision: 'r1',
  plan_revision: 'p1',
  versions: 3,
  approve: false,
  ...more,
})
const ALL = ['ill-1-1', 'ill-2-1', 'ill-3-1']

function candidates(target: string, ids: string[], selected: string | null): CandidateList {
  return {
    target,
    selected,
    candidates: ids.map((id) => ({
      id,
      path: `images/${target.split('/')[1]}/${id}.png`,
      created_at: '2026-12-06T10:00:00',
      provider: 'fake',
      model: 'fake',
      stale: false,
    })),
  }
}

/** What the server answers: the grid, and the versions of whichever picture is asked for. */
function serve(current: IllustrationsView, lists: Record<string, CandidateList> = {}) {
  vi.mocked(api.get).mockImplementation(async (path: string) => {
    if (path.includes('/candidates')) {
      const target = decodeURIComponent(path.split('target=')[1] ?? '')
      return lists[target] ?? candidates(target, [], null)
    }
    return current
  })
}

function show(options: { view?: IllustrationsView; runs?: JobRun[]; readOnly?: boolean; lists?: Record<string, CandidateList>; focus?: string } = {}) {
  const current = options.view ?? view()
  serve(current, options.lists)
  const onbook = vi.fn()
  const result = render(Illustrations, {
    bookId: 'moon-rabbit',
    book: book(options.readOnly, current.image_provider),
    runs: options.runs ?? [],
    onbook,
    focus: options.focus ?? null,
  })
  return { onbook, ...result }
}

const run = (over: Partial<JobRun> = {}): JobRun => ({
  run_id: 'r1',
  label: 'Illustrations',
  state: 'running',
  done: 2,
  total: 9,
  current: null,
  error: null,
  target: 'illustrations',
  ...over,
})

beforeEach(() => {
  vi.resetAllMocks()
})

describe('Illustrations grid', () => {
  it('shows the cover first, with a status badge on every picture', async () => {
    const statuses: [string, ItemStatus][] = [['ill-1-1', 'fresh'], ['ill-2-1', 'stale'], ['ill-3-1', 'accepted']]
    show({
      view: view({
        illustrations: [
          ill('cover', 'Cover'),
          ill('ill-1-1', 'Page 1', { status: statuses[0][1], selected: chosen('a'), candidate_count: 3 }),
          ill('ill-2-1', 'Page 2', { status: statuses[1][1], selected: chosen('b'), candidate_count: 2, stale_reason: 'The scene description changed after this picture was made.' }),
          ill('ill-3-1', 'Page 3', { status: statuses[2][1], selected: chosen('c'), candidate_count: 1 }),
        ],
      }),
    })
    const cards = await screen.findAllByRole('article')
    expect(cards.map((c) => c.getAttribute('aria-label'))).toEqual(['Cover', 'Page 1', 'Page 2', 'Page 3'])
    expect(within(cards[0]).getByText('Not made')).toBeInTheDocument()
    expect(within(cards[1]).getByText('Chosen')).toBeInTheDocument()
    expect(within(cards[2]).getByText('Out of date')).toBeInTheDocument()
    expect(within(cards[3]).getByText('Accepted as is')).toBeInTheDocument()
    expect(within(cards[1]).getByRole('img', { name: 'Page 1, the chosen version' })).toBeInTheDocument()
  })

  it('says "Choose one" for a picture with versions and none chosen', async () => {
    show({ view: view({ illustrations: [ill('ill-1-1', 'Page 1', { candidate_count: 2 })] }) })
    expect(await screen.findByText('Choose one')).toBeInTheDocument()
  })

  it('works without a cover', async () => {
    show({ view: view({ illustrations: [ill('ill-1-1', 'Page 1')] }) })
    expect(await screen.findAllByRole('article')).toHaveLength(1)
  })

  it('tells the author to plan the pages when there is no plan', async () => {
    show({ view: view({ plan_revision: null, illustrations: [], remaining: [] }) })
    expect(await screen.findByText(/No pictures to make yet/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Plan the pages' })).toHaveAttribute('href', '#/book/moon-rabbit/pages')
    expect(screen.getByRole('button', { name: 'Generate pilot' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Generate all' })).toBeDisabled()
  })
})

describe('Batches ask first, and tell the truth about the cost', () => {
  it('shows the request count and "paid" for OpenAI before the pilot starts', async () => {
    show()
    vi.mocked(api.post).mockResolvedValueOnce(estimate())
    await userEvent.click(await screen.findByRole('button', { name: 'Generate pilot' }))

    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/illustrations/estimate', { scope: 'pilot' })
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('This will make 9 image requests to OpenAI (paid).')).toBeInTheDocument()
    expect(within(dialog).getByText(/3 pictures, 3 versions each/)).toBeInTheDocument()
    expect(within(dialog).getByText(/A run stops after 100 requests/)).toBeInTheDocument()
    expect(api.post).toHaveBeenCalledTimes(1) // nothing was started yet

    vi.mocked(api.post).mockResolvedValueOnce({ run_id: 'r1', ids: [], requests: 9 })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Make 9 images' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/illustrations/pilot', sentWith(ALL))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('names the unit in the title the same way as the body', async () => {
    show()
    vi.mocked(api.post).mockResolvedValueOnce(estimate())
    await userEvent.click(await screen.findByRole('button', { name: 'Generate pilot' }))
    const dialog = await screen.findByRole('dialog', { name: 'Make 9 images?' })
    expect(within(dialog).getByText(/That is 3 pictures, 3 versions each/)).toBeInTheDocument()
  })

  it('shows a fresh estimate when the book changed while the dialog was open', async () => {
    show()
    vi.mocked(api.post).mockResolvedValueOnce(estimate())
    await userEvent.click(await screen.findByRole('button', { name: 'Generate pilot' }))
    vi.mocked(api.post)
      .mockRejectedValueOnce(new ApiError(409, 'The story or the pages changed while you were deciding.', { code: 'estimate_changed' }))
      .mockResolvedValueOnce(estimate({ requests: 15, scenes: 5, plan_revision: 'p2' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Make 9 images' }))
    // nothing was started: the same question again, with the new count
    expect(await screen.findByRole('dialog', { name: 'Make 15 images?' })).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('changed while you were deciding')
    vi.mocked(api.post).mockResolvedValueOnce({ run_id: 'r1', ids: [], requests: 15 })
    await userEvent.click(screen.getByRole('button', { name: 'Make 15 images' }))
    expect(api.post).toHaveBeenLastCalledWith(
      '/books/moon-rabbit/illustrations/pilot',
      sentWith(ALL, { plan_revision: 'p2' }),
    )
  })

  it('says it is free when the images are made on this computer', async () => {
    show({ view: view({ image_provider: 'local', paid: false }) })
    vi.mocked(api.post).mockResolvedValueOnce(estimate({ provider: 'local', paid: false }))
    await userEvent.click(await screen.findByRole('button', { name: 'Generate pilot' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('This will make 9 image requests on this computer (free).')).toBeInTheDocument()
    expect(within(dialog).queryByText(/paid/)).not.toBeInTheDocument()
  })

  it('says one request in the singular', async () => {
    show()
    vi.mocked(api.post).mockResolvedValueOnce(estimate({ ids: ['ill-1-1'], scenes: 1, versions: 1, requests: 1 }))
    await userEvent.click(await screen.findByRole('button', { name: 'Generate pilot' }))
    expect(await screen.findByText('This will make 1 image request to OpenAI (paid).')).toBeInTheDocument()
  })

  it('warns before starting when the count is over the run limit', async () => {
    show()
    vi.mocked(api.post).mockResolvedValueOnce(estimate({ requests: 9, limit: 5, over_limit: true, after_limit: 4 }))
    await userEvent.click(await screen.findByRole('button', { name: 'Generate pilot' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByRole('alert')).toHaveTextContent(
      'This is more than the limit of 5 requests for one run. The run will stop after 5 requests and the other 4 will not be made.',
    )
  })

  it('cancelling starts nothing', async () => {
    show()
    vi.mocked(api.post).mockResolvedValueOnce(estimate())
    await userEvent.click(await screen.findByRole('button', { name: 'Generate pilot' }))
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(api.post).toHaveBeenCalledTimes(1)
  })

  it('asks once to approve the changes, and sends the answer with the request', async () => {
    const unapproved = { needed: true, story: 'changes_not_approved' as const, plan: 'not_approved' as const }
    show({ view: view({ approvals: unapproved }) })
    vi.mocked(api.post).mockResolvedValueOnce(estimate({ approvals: unapproved }))
    await userEvent.click(await screen.findByRole('button', { name: 'Generate pilot' }))
    const dialog = await screen.findByRole('dialog', { name: 'Approve these changes and generate?' })
    expect(within(dialog).getByText(/The story has changes you have not approved/)).toBeInTheDocument()
    expect(within(dialog).getByText(/The page plan has not been approved/)).toBeInTheDocument()

    vi.mocked(api.post).mockResolvedValueOnce({ run_id: 'r1', ids: [], requests: 9 })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Approve and generate' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/illustrations/pilot', sentWith(ALL, { approve: true }))
  })

  it('can generate without approving', async () => {
    const unapproved = { needed: true, story: 'not_approved' as const, plan: 'not_approved' as const }
    show({ view: view({ approvals: unapproved }) })
    vi.mocked(api.post).mockResolvedValueOnce(estimate({ approvals: unapproved }))
    await userEvent.click(await screen.findByRole('button', { name: 'Generate pilot' }))
    vi.mocked(api.post).mockResolvedValueOnce({ run_id: 'r1', ids: [], requests: 9 })
    await userEvent.click(await screen.findByRole('button', { name: 'Generate without approving' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/illustrations/pilot', sentWith(ALL))
  })

  it('shows what the server refused and keeps the screen usable', async () => {
    show()
    vi.mocked(api.post).mockResolvedValueOnce(estimate())
    await userEvent.click(await screen.findByRole('button', { name: 'Generate pilot' }))
    vi.mocked(api.post).mockRejectedValueOnce(new ApiError(400, 'Page 2 (ill-2-1): This picture needs 12 reference images'))
    await userEvent.click(await screen.findByRole('button', { name: 'Make 9 images' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Page 2 (ill-2-1): This picture needs 12 reference images')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Generate pilot' })).toBeEnabled()
  })
})

describe('The pilot', () => {
  it('keeps Generate all off until the pilot is marked OK', async () => {
    show({ view: view({ pilot: { ids: ['ill-1-1'], ok: false, count: 3 } }) })
    expect(await screen.findByRole('button', { name: 'Generate all' })).toBeDisabled()
    expect(screen.getByText(/Choose the picture you like for each pilot scene/)).toBeInTheDocument()
  })

  it('marks the pilot OK, then Generate all asks for the rest', async () => {
    const pending = view({ pilot: { ids: ['ill-1-1'], ok: false, count: 3 } })
    show({ view: pending })
    const ok = view({ pilot: { ids: ['ill-1-1'], ok: true, count: 3 } })
    vi.mocked(api.post).mockResolvedValueOnce(ok)
    const click = userEvent.click(await screen.findByRole('button', { name: 'The pilot looks right' }))
    vi.mocked(api.get).mockImplementation(async () => ok) // the server knows it from now on
    await click
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/illustrations/pilot-ok')
    await waitFor(() => expect(screen.getByRole('button', { name: 'Generate all' })).toBeEnabled())

    vi.mocked(api.post).mockResolvedValueOnce(estimate({ ids: ['cover', 'ill-2-1'], scenes: 2, requests: 6, pilot_ok: true }))
    await userEvent.click(screen.getByRole('button', { name: 'Generate all' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/illustrations/estimate', { scope: 'remaining' })
    expect(await screen.findByText('This will make 6 image requests to OpenAI (paid).')).toBeInTheDocument()
    vi.mocked(api.post).mockResolvedValueOnce({ run_id: 'r2', ids: [], requests: 6 })
    await userEvent.click(screen.getByRole('button', { name: 'Make 6 images' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/illustrations/remaining', sentWith(['cover', 'ill-2-1'], { skip_pilot: false }))
  })

  it('shows the server\'s reason when the pilot cannot be marked OK yet', async () => {
    show({ view: view({ pilot: { ids: ['ill-1-1'], ok: false, count: 3 } }) })
    vi.mocked(api.post).mockRejectedValueOnce(new ApiError(409, 'Choose the version you like for Page 1 (ill-1-1) before marking the pilot OK.', { code: 'pilot_unchosen' }))
    await userEvent.click(await screen.findByRole('button', { name: 'The pilot looks right' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Choose the version you like for Page 1')
  })

  it('skipping the pilot needs a confirmation that says so', async () => {
    show()
    vi.mocked(api.post).mockResolvedValueOnce(estimate({ ids: ['cover', 'ill-1-1', 'ill-2-1', 'ill-3-1'], scenes: 4, requests: 12 }))
    await userEvent.click(await screen.findByRole('button', { name: 'Skip the pilot…' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/You are skipping the pilot/)).toBeInTheDocument()
    vi.mocked(api.post).mockResolvedValueOnce({ run_id: 'r2', ids: [], requests: 12 })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Make 12 images' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/illustrations/remaining', sentWith(['cover', 'ill-1-1', 'ill-2-1', 'ill-3-1'], { skip_pilot: true }))
  })

  it('has nothing to generate when every picture already has versions', async () => {
    show({ view: view({ remaining: [], pilot: { ids: ['ill-1-1'], ok: true, count: 3 } }) })
    expect(await screen.findByRole('button', { name: 'Generate all' })).toBeDisabled()
  })
})

describe('While pictures are being made', () => {
  it('shows the progress of the batch and keeps the batch buttons off', async () => {
    show({ runs: [run()] })
    expect(await screen.findByRole('status')).toHaveTextContent('Making pictures: 2 of 9 done')
    expect(screen.getByRole('button', { name: 'Generate pilot' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Generate all' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Skip the pilot…' })).toBeDisabled()
  })

  it('refreshes the grid when a run moves on', async () => {
    const { rerender } = show({ runs: [run({ done: 1 })] })
    await screen.findAllByRole('article')
    const calls = vi.mocked(api.get).mock.calls.length
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run({ done: 2 })], onbook: vi.fn() })
    await waitFor(() => expect(vi.mocked(api.get).mock.calls.length).toBeGreaterThan(calls))
  })
})

describe('Answers that arrive out of order', () => {
  function deferred<T>() {
    let resolve!: (value: T) => void
    const promise = new Promise<T>((r) => (resolve = r))
    return { promise, resolve }
  }
  const grid = (last: Partial<IllustrationInfo>) =>
    view({
      illustrations: [ill('ill-1-1', 'Page 1'), ill('ill-2-1', 'Page 2'), ill('ill-3-1', 'Page 3', last)],
      pilot: { ids: ['ill-1-1'], ok: false, count: 3 },
    })

  it('ends with the newest list when an older request answers first', async () => {
    const { rerender } = show({ runs: [run({ done: 1 })], view: grid({}) })
    await screen.findAllByRole('article')
    const older = deferred<IllustrationsView>()
    const newer = deferred<IllustrationsView>()
    vi.mocked(api.get).mockReset()
    vi.mocked(api.get).mockReturnValueOnce(older.promise).mockReturnValueOnce(newer.promise)
    // the pictures keep arriving: two more loads start while the first is still out
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run({ done: 2 })], onbook: vi.fn() })
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run({ done: 3 })], onbook: vi.fn() })
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2))
    older.resolve(grid({})) // Page 3 not made yet
    await waitFor(() => expect(screen.getByRole('article', { name: 'Page 3' })).toBeInTheDocument())
    newer.resolve(grid({ candidate_count: 3 })) // the last picture arrived
    await waitFor(() => expect(within(screen.getByRole('article', { name: 'Page 3' })).getByText('Choose one')).toBeInTheDocument())
  })

  it('never lets an old answer overwrite what a later action showed', async () => {
    const { rerender } = show({ runs: [run({ done: 1, state: 'complete' })], view: grid({}) })
    await screen.findAllByRole('article')
    const late = deferred<IllustrationsView>()
    vi.mocked(api.get).mockReset()
    vi.mocked(api.get).mockReturnValueOnce(late.promise).mockResolvedValue({ ...grid({ candidate_count: 3 }), pilot: { ids: ['ill-1-1'], ok: true, count: 3 } })
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run({ done: 2, state: 'complete' })], onbook: vi.fn() })
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(1))
    // the author marks the pilot OK: the server's answer to that is shown at once
    vi.mocked(api.post).mockResolvedValueOnce({ ...grid({ candidate_count: 3 }), pilot: { ids: ['ill-1-1'], ok: true, count: 3 } })
    await userEvent.click(screen.getByRole('button', { name: 'The pilot looks right' }))
    await waitFor(() => expect(within(screen.getByRole('article', { name: 'Page 3' })).getByText('Choose one')).toBeInTheDocument())
    late.resolve(grid({})) // started before the action: it is old
    await new Promise((r) => setTimeout(r, 30))
    expect(within(screen.getByRole('article', { name: 'Page 3' })).getByText('Choose one')).toBeInTheDocument()
  })
})

describe('Read-only books', () => {
  it('disables every control that changes something', async () => {
    show({
      readOnly: true,
      view: view({
        pilot: { ids: ['ill-1-1'], ok: false, count: 3 },
        illustrations: [
          ill('ill-1-1', 'Page 1', { status: 'stale', selected: chosen('a'), candidate_count: 2, stale_reason: 'The scene description changed after this picture was made.' }),
          ill('ill-2-1', 'Page 2'), // not made yet: the pilot is still under way
        ],
      }),
      lists: { 'illustration/ill-1-1': candidates('illustration/ill-1-1', ['a', 'b'], 'a') },
    })
    expect(await screen.findByRole('button', { name: 'Generate pilot' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'The pilot looks right' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Generate all' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Skip the pilot…' })).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Open Page 1' }))
    const detail = await screen.findByRole('region', { name: 'Page 1 in detail' })
    expect(within(detail).getByRole('textbox', { name: 'Scene description' })).toBeDisabled()
    expect(within(detail).getByRole('button', { name: 'Accept as is' })).toBeDisabled()
    expect(within(detail).getByRole('button', { name: 'Generate more' })).toBeDisabled()
    expect(await within(detail).findByRole('button', { name: 'Choose version 2' })).toBeDisabled()
  })
})

describe('A picture in detail', () => {
  const stale = () =>
    view({
      illustrations: [
        ill('ill-1-1', 'Page 1', {
          status: 'stale',
          selected: chosen('a'),
          candidate_count: 2,
          stale_reason: 'The scene description changed after this picture was made.',
        }),
      ],
    })
  const lists = () => ({ 'illustration/ill-1-1': candidates('illustration/ill-1-1', ['a', 'b'], 'a') })

  it('explains why it is out of date and accepts it as it is', async () => {
    show({ view: stale(), lists: lists() })
    await userEvent.click(await screen.findByRole('button', { name: 'Open Page 1' }))
    const detail = await screen.findByRole('region', { name: 'Page 1 in detail' })
    expect(within(detail).getByText(/The scene description changed after this picture was made/)).toBeInTheDocument()

    const accepted = view({
      illustrations: [
        ill('ill-1-1', 'Page 1', { status: 'accepted', selected: chosen('a'), candidate_count: 2 }),
      ],
    })
    vi.mocked(api.post).mockResolvedValueOnce(book())
    serve(accepted, lists())
    await userEvent.click(within(detail).getByRole('button', { name: 'Accept as is' }))
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/accept-stale', { target: 'illustration/ill-1-1' })
    await waitFor(() => expect(screen.getAllByText('Accepted as is').length).toBeGreaterThan(0))
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Accept as is' })).not.toBeInTheDocument())
  })

  it('chooses a version with POST select and undoes it by its target', async () => {
    const { onbook } = show({ view: stale(), lists: lists() })
    await userEvent.click(await screen.findByRole('button', { name: 'Open Page 1' }))
    const updated = book()
    vi.mocked(api.post).mockResolvedValueOnce(updated)
    await userEvent.click(await screen.findByRole('button', { name: 'Choose version 2' }))
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/select', { target: 'illustration/ill-1-1', candidate_id: 'b' })
    expect(onbook).toHaveBeenCalledWith(updated)
    vi.mocked(api.post).mockResolvedValueOnce(updated)
    await userEvent.click(await screen.findByRole('button', { name: 'Undo' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/undo-selection', { target: 'illustration/ill-1-1' })
  })

  it('asks before making more versions of one picture, and sends the shown count', async () => {
    show({ view: stale(), lists: lists() })
    await userEvent.click(await screen.findByRole('button', { name: 'Open Page 1' }))
    vi.mocked(api.post).mockResolvedValueOnce(estimate({ ids: ['ill-1-1'], scenes: 1, versions: 3, requests: 3 }))
    await userEvent.click(await screen.findByRole('button', { name: 'Generate more' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/illustrations/estimate', { scope: 'ids', ids: ['ill-1-1'] })
    expect(await screen.findByText('This will make 3 image requests to OpenAI (paid).')).toBeInTheDocument()
    vi.mocked(api.post).mockResolvedValueOnce({ run_id: 'r3', ids: ['ill-1-1'], requests: 3 })
    await userEvent.click(screen.getByRole('button', { name: 'Make 3 images' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/illustrations/generate', sentWith(['ill-1-1']))
  })

  it('saves an edit of the description before it asks to make more', async () => {
    show({ view: stale(), lists: lists() })
    await userEvent.click(await screen.findByRole('button', { name: 'Open Page 1' }))
    const box = await screen.findByRole('textbox', { name: 'Scene description' })
    await userEvent.clear(box)
    await userEvent.type(box, 'Max waves from the hill')
    vi.mocked(api.put).mockResolvedValueOnce(view())
    vi.mocked(api.post).mockResolvedValueOnce(estimate({ ids: ['ill-1-1'], scenes: 1, requests: 3 }))
    await userEvent.click(screen.getByRole('button', { name: 'Generate more' }))
    expect(api.put).toHaveBeenCalledWith('/books/moon-rabbit/illustrations/ill-1-1', { description: 'Max waves from the hill' })
    expect(vi.mocked(api.put).mock.invocationCallOrder[0]).toBeLessThan(vi.mocked(api.post).mock.invocationCallOrder[0])
  })

  it('says why an edit was refused, and does not start anything', async () => {
    show({ view: stale(), lists: lists() })
    await userEvent.click(await screen.findByRole('button', { name: 'Open Page 1' }))
    const box = await screen.findByRole('textbox', { name: 'Scene description' })
    await userEvent.type(box, '!')
    vi.mocked(api.put).mockRejectedValueOnce(new ApiError(400, 'The text for this step is being generated right now.'))
    await userEvent.click(screen.getByRole('button', { name: 'Generate more' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Your last edit could not be saved')
    expect(api.post).not.toHaveBeenCalled()
  })

  it('edits who is in the picture', async () => {
    show({ view: stale(), lists: lists() })
    await userEvent.click(await screen.findByRole('button', { name: 'Open Page 1' }))
    vi.mocked(api.put).mockResolvedValue(view())
    await pick(await screen.findByRole('combobox', { name: 'Outfit of Max' }), 'pyjamas')
    await userEvent.click(screen.getByRole('button', { name: 'Generate more' })) // flushes the edit
    expect(api.put).toHaveBeenCalledWith('/books/moon-rabbit/illustrations/ill-1-1', {
      cast: [{ character_id: 'max', outfit: 'pyjamas' }],
    })
  })

  it('takes the answer to an edit at once, then settles on the server once, a moment later', async () => {
    show({ view: stale(), lists: lists() })
    await userEvent.click(await screen.findByRole('button', { name: 'Open Page 1' }))
    const grid = () => vi.mocked(api.get).mock.calls.filter(([path]) => !String(path).includes('/candidates')).length
    vi.mocked(api.put).mockResolvedValue(view())
    await pick(await screen.findByRole('combobox', { name: 'Outfit of Max' }), 'pyjamas')
    await waitFor(() => expect(api.put).toHaveBeenCalledTimes(1), { timeout: 2000 })
    const before = grid()
    await new Promise((r) => setTimeout(r, 100))
    expect(grid()).toBe(before) // not straight away
    await waitFor(() => expect(grid()).toBe(before + 1), { timeout: 1000 })
    await new Promise((r) => setTimeout(r, 400))
    expect(grid()).toBe(before + 1) // and only once
  })

  it('an issue link opens the picture in the review, with the focus in it', async () => {
    show({ view: stale(), lists: lists(), focus: 'illustration/ill-1-1' })
    const drawer = await screen.findByRole('dialog', { name: 'Review pictures' })
    await within(drawer).findByRole('region', { name: 'Page 1 in detail' })
    await new Promise((r) => setTimeout(r, 20))
    expect(drawer.contains(document.activeElement)).toBe(true)
  })

  it('opens the same picture again when a link asks for it again after the review was closed', async () => {
    const { rerender } = show({ view: stale(), lists: lists(), focus: 'illustration/ill-1-1' })
    const drawer = await screen.findByRole('dialog', { name: 'Review pictures' })
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(drawer).not.toBeInTheDocument())
    // the address left the picture, then named it again (the activity drawer's "Open")
    await rerender({ bookId: 'moon-rabbit', book: book(false, 'openai'), runs: [], onbook: vi.fn(), focus: null })
    await rerender({ bookId: 'moon-rabbit', book: book(false, 'openai'), runs: [], onbook: vi.fn(), focus: 'illustration/ill-1-1' })
    expect(await screen.findByRole('dialog', { name: 'Review pictures' })).toBeInTheDocument()
  })

  it('shows that more versions are being made for this picture', async () => {
    show({ view: stale(), lists: lists(), runs: [run({ target: 'illustration:ill-1-1', total: 3, done: 1 })] })
    await userEvent.click(await screen.findByRole('button', { name: 'Open Page 1' }))
    const detail = await screen.findByRole('region', { name: 'Page 1 in detail' })
    expect(within(detail).getByRole('status')).toHaveTextContent('Making more versions: 1 of 3 done')
    expect(within(detail).getByRole('button', { name: 'Generate more' })).toBeDisabled()
  })
})

describe('Continuity view', () => {
  it('shows the chosen pictures in reading order, and what is still missing', async () => {
    show({
      view: view({
        illustrations: [
          ill('cover', 'Cover', { status: 'fresh', selected: chosen('c0') }),
          ill('ill-1-1', 'Page 1'),
          ill('ill-2-1', 'Page 2', { status: 'accepted', selected: chosen('c2') }),
        ],
      }),
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Continuity view' }))
    const list = await screen.findByRole('list', { name: 'Chosen pictures in reading order' })
    const items = within(list).getAllByRole('listitem')
    expect(items.map((i) => i.getAttribute('aria-label'))).toEqual(['Cover', 'Page 1', 'Page 2'])
    expect(within(items[0]).getByRole('img', { name: 'Cover' })).toBeInTheDocument()
    expect(within(items[1]).getByText('Not chosen yet')).toBeInTheDocument()
    expect(within(items[2]).getByRole('img', { name: 'Page 2' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Continuity view' }))
    expect(screen.queryByRole('list', { name: 'Chosen pictures in reading order' })).not.toBeInTheDocument()
  })
})

describe('Versions that arrive out of order', () => {
  it('keeps the newest list of versions when an older request answers last', async () => {
    const current = view({ illustrations: [ill('ill-1-1', 'Page 1', { candidate_count: 2 })] })
    const lists = { 'illustration/ill-1-1': candidates('illustration/ill-1-1', ['a', 'b'], null) }
    const { rerender } = show({ view: current, lists, runs: [run({ done: 0, state: 'complete' })] })
    await userEvent.click(await screen.findByRole('button', { name: 'Open Page 1' }))
    const detail = await screen.findByRole('region', { name: 'Page 1 in detail' })
    await within(detail).findByRole('button', { name: 'Choose version 2' })

    let resolveOld!: (v: CandidateList) => void
    let resolveNew!: (v: CandidateList) => void
    const old = new Promise<CandidateList>((r) => (resolveOld = r))
    const fresh = new Promise<CandidateList>((r) => (resolveNew = r))
    const answers = [old, fresh]
    vi.mocked(api.get).mockReset()
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path.includes('/candidates')) return answers.shift() ?? fresh
      return current
    })
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run({ done: 1, state: 'complete' })], onbook: vi.fn() })
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run({ done: 2, state: 'complete' })], onbook: vi.fn() })
    await waitFor(() => expect(answers).toHaveLength(0))
    resolveNew(candidates('illustration/ill-1-1', ['a', 'b', 'c'], null))
    await within(detail).findByRole('button', { name: 'Choose version 3' })
    resolveOld(candidates('illustration/ill-1-1', ['a', 'b'], null)) // the older request, answering last
    await new Promise((r) => setTimeout(r, 30))
    expect(within(detail).getByRole('button', { name: 'Choose version 3' })).toBeInTheDocument()
  })
})

describe('Illustrations, errors and actions', () => {
  it('shows no error when an older load fails after a newer one succeeded', async () => {
    const { rerender } = show({ runs: [run({ done: 0, state: 'complete' })] })
    await screen.findAllByRole('article')
    let failOld!: (e: Error) => void
    const older = new Promise<IllustrationsView>((_, reject) => (failOld = reject))
    vi.mocked(api.get).mockReset()
    vi.mocked(api.get).mockReturnValueOnce(older).mockResolvedValueOnce(view())
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run({ done: 1, state: 'complete' })], onbook: vi.fn() })
    await rerender({ bookId: 'moon-rabbit', book: book(), runs: [run({ done: 2, state: 'complete' })], onbook: vi.fn() })
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2))
    failOld(new Error('the old request failed'))
    await new Promise((r) => setTimeout(r, 20))
    expect(screen.queryByText('the old request failed')).not.toBeInTheDocument()
  })

  it('settles on the server after the pilot is marked OK', async () => {
    const pending = view({
      illustrations: [ill('ill-1-1', 'Page 1', { candidate_count: 2 }), ill('ill-2-1', 'Page 2')],
      pilot: { ids: ['ill-1-1'], ok: false, count: 3 },
    })
    show({ view: pending })
    const button = await screen.findByRole('button', { name: 'The pilot looks right' })
    // the answer to the click is what the server knew a moment ago; a picture has arrived since
    const newer = view({
      illustrations: [ill('ill-1-1', 'Page 1', { candidate_count: 2 }), ill('ill-2-1', 'Page 2', { candidate_count: 3 })],
      pilot: { ids: ['ill-1-1'], ok: true, count: 3 },
    })
    vi.mocked(api.get).mockImplementation(async () => newer)
    vi.mocked(api.post).mockResolvedValue({ ...pending, pilot: { ids: ['ill-1-1'], ok: true, count: 3 } })
    await userEvent.click(button)
    await waitFor(() => expect(within(screen.getByRole('article', { name: 'Page 2' })).getByText('Choose one')).toBeInTheDocument())
  })
})

describe('Going back: the pictures a new look made out of date', () => {
  const zo = { ...max, id: 'zo', name: 'Zo' }
  const staleView = (staleBy: Record<string, string[]>) =>
    view({
      illustrations: [
        ill('cover', 'Cover', { status: 'fresh', selected: chosen('c0'), candidate_count: 1 }),
        ill('ill-1-1', 'Page 1', { status: 'stale', selected: chosen('a'), candidate_count: 2, stale_reason: 'The look of Max changed after this picture was made.' }),
        ill('ill-2-1', 'Page 2', { status: 'fresh', selected: chosen('b'), candidate_count: 1 }),
        ill('ill-3-1', 'Page 3', { status: 'stale', selected: chosen('c'), candidate_count: 1, stale_reason: 'The look of Max changed after this picture was made.' }),
      ],
      pilot: { ids: ['ill-1-1'], ok: true, count: 3 },
      remaining: [],
      stale_by: staleBy,
    })

  it('after going back there is no pilot: the banner has the actions, the footer one primary', async () => {
    show({ view: { ...staleView({ max: ['ill-1-1', 'ill-3-1'] }), pilot: { ids: ['ill-1-1'], ok: false, count: 3 } } })
    await screen.findByRole('region', { name: 'Out of date pictures' })
    const footer = screen.getByRole('region', { name: 'Step actions' })
    for (const name of ['The pilot looks right', 'Generate pilot', 'Skip the pilot…', 'Generate all']) {
      expect(screen.queryByRole('button', { name })).not.toBeInTheDocument()
    }
    expect(screen.queryByText(/pilot/i, { selector: '.hint' })).not.toBeInTheDocument()
    expect(within(footer).getAllByRole('button')).toHaveLength(1)
    expect(within(footer).getByRole('button', { name: 'Review pictures →' })).toHaveClass('primary')
  })

  it('banner offers redraw, keep all and review for stale pictures', async () => {
    show({ view: staleView({ max: ['ill-1-1', 'ill-3-1'] }), lists: { 'illustration/ill-1-1': candidates('illustration/ill-1-1', ['a', 'b'], 'a') } })
    const banner = await screen.findByRole('region', { name: 'Out of date pictures' })
    expect(banner).toHaveTextContent("2 pictures were drawn with Max's old look.")
    expect(within(banner).getByRole('button', { name: 'Keep all as they are' })).toBeEnabled()

    // Redraw: the cost first, then exactly those pictures
    vi.mocked(api.post).mockResolvedValueOnce(estimate({ ids: ['ill-1-1', 'ill-3-1'], scenes: 2, requests: 6 }))
    await userEvent.click(within(banner).getByRole('button', { name: 'Redraw 2 pictures…' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/illustrations/estimate', { scope: 'ids', ids: ['ill-1-1', 'ill-3-1'] })
    vi.mocked(api.post).mockResolvedValueOnce({ run_id: 'r9', ids: ['ill-1-1', 'ill-3-1'], requests: 6 })
    await userEvent.click(await screen.findByRole('button', { name: 'Make 6 images' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/illustrations/generate', sentWith(['ill-1-1', 'ill-3-1']))

    // Review one by one: the review opens on the first of them
    await userEvent.click(within(banner).getByRole('button', { name: 'Review one by one →' }))
    const drawer = await screen.findByRole('dialog', { name: 'Review pictures' })
    expect(within(drawer).getByRole('region', { name: 'Page 1 in detail' })).toBeInTheDocument()
  })

  it('names every subject, and says plainly when nobody is to blame', async () => {
    const two = makePayload({ spec: makeSpec({ characters: [max, zo] }) })
    serve(staleView({ max: ['ill-1-1'], zo: ['ill-3-1'] }))
    render(Illustrations, { bookId: 'moon-rabbit', book: two, runs: [], onbook: vi.fn() })
    expect(await screen.findByRole('region', { name: 'Out of date pictures' })).toHaveTextContent(
      "2 pictures were drawn with Max's and Zo's old looks.",
    )
  })

  it('says how many are out of date when no look changed', async () => {
    show({ view: staleView({ _other: ['ill-1-1', 'ill-3-1'] }) })
    const banner = await screen.findByRole('region', { name: 'Out of date pictures' })
    expect(banner).toHaveTextContent('2 pictures are out of date.')
    expect(banner).not.toHaveTextContent('old look')
  })

  it('keep all posts one accept-stale with every stale target', async () => {
    const { onbook } = show({ view: staleView({ max: ['ill-1-1'], _other: ['ill-1-1', 'ill-3-1'] }) })
    const banner = await screen.findByRole('region', { name: 'Out of date pictures' })
    const kept = book()
    vi.mocked(api.post).mockResolvedValueOnce(kept)
    serve(view({ illustrations: [ill('ill-1-1', 'Page 1', { status: 'accepted', selected: chosen('a'), candidate_count: 2 })], stale_by: {} }))
    await userEvent.click(within(banner).getByRole('button', { name: 'Keep all as they are' }))
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/accept-stale', { targets: ['illustration/ill-1-1', 'illustration/ill-3-1'] })
    expect(onbook).toHaveBeenCalledWith(kept)
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Out of date pictures' })).not.toBeInTheDocument())
  })

  it('has no banner when nothing is out of date', async () => {
    show({ view: staleView({}) })
    await screen.findAllByRole('article')
    expect(screen.queryByRole('region', { name: 'Out of date pictures' })).not.toBeInTheDocument()
  })
})

describe('The cards', () => {
  it('cards show a version strip when nothing is chosen', async () => {
    const versions = ['a', 'b', 'c'].map((id) => ({ id, path: `images/ill-1-1/${id}.png` }))
    show({ view: view({ illustrations: [ill('ill-1-1', 'Page 1', { candidate_count: 3, versions })] }) })
    const card = await screen.findByRole('article', { name: 'Page 1' })
    expect(within(card).getAllByRole('img', { name: /^Page 1, version \d$/ })).toHaveLength(3)
    expect(within(card).queryByText('No picture yet')).not.toBeInTheDocument()
    expect(within(card).getByText('Choose one')).toBeInTheDocument()
  })

  it('a card being made says Making', async () => {
    show({
      view: view({ illustrations: [ill('ill-1-1', 'Page 1', { making: true }), ill('ill-2-1', 'Page 2'), ill('ill-3-1', 'Page 3', { candidate_count: 1 })] }),
      runs: [run({ target: 'illustration:ill-3-1', state: 'running' })],
    })
    expect(within(await screen.findByRole('article', { name: 'Page 1' })).getByText('Making…')).toBeInTheDocument()
    expect(within(screen.getByRole('article', { name: 'Page 2' })).getByText('Not made')).toBeInTheDocument()
    expect(within(screen.getByRole('article', { name: 'Page 3' })).getByText('Making…')).toBeInTheDocument() // more versions on their way
  })

  it('shows accepted pictures with a neutral badge', async () => {
    show({ view: view({ illustrations: [ill('ill-1-1', 'Page 1', { status: 'accepted', selected: chosen('a'), candidate_count: 1 })] }) })
    const badge = within(await screen.findByRole('article', { name: 'Page 1' })).getByText('Accepted as is')
    expect(badge).not.toHaveClass('done')
  })
})

describe('One primary action', () => {
  it('has one primary button: the pilot first, then the rest, then the next step', async () => {
    const { unmount } = show()
    await screen.findAllByRole('article')
    const primaries = () => Array.from(document.querySelectorAll('.btn.primary')).map((b) => b.textContent?.trim())
    expect(primaries()).toEqual(['Generate pilot'])
    unmount()
    show({ view: view({ pilot: { ids: ['ill-1-1'], ok: true, count: 3 } }) })
    await screen.findAllByRole('article')
    expect(primaries()).toEqual(['Generate all'])
  })

  it('does not ask to mark the pilot OK once every picture is chosen or kept', async () => {
    const all = ['cover', 'ill-1-1'].map((id, i) => ill(id, i ? 'Page 1' : 'Cover', { status: i ? 'accepted' : 'fresh', selected: chosen(id), candidate_count: 1 }))
    show({ view: view({ illustrations: all, remaining: [], pilot: { ids: ['ill-1-1'], ok: false, count: 3 } }) })
    expect(await screen.findByRole('button', { name: 'Continue to Layout →' })).toBeInTheDocument()
    expect(screen.queryByText(/mark the pilot OK/)).not.toBeInTheDocument()
  })

  it('goes on to Layout once every picture is chosen', async () => {
    window.location.hash = '#/book/moon-rabbit/illustrations'
    const all = ['cover', 'ill-1-1'].map((id, i) => ill(id, i ? 'Page 1' : 'Cover', { status: 'fresh', selected: chosen(id), candidate_count: 1 }))
    show({ view: view({ illustrations: all, remaining: [], pilot: { ids: ['ill-1-1'], ok: true, count: 3 } }) })
    await userEvent.click(await screen.findByRole('button', { name: 'Continue to Layout →' }))
    expect(window.location.hash).toBe('#/book/moon-rabbit/layout')
  })
})

describe('Places and things in a picture', () => {
  const garden = { id: 'garden', name: 'Garden', kind: 'place' as const, description: 'A garden', photos: [] as string[], use_photos_with_openai: false }
  const teddy = { ...garden, id: 'teddy', name: 'Teddy', kind: 'thing' as const }
  const withPlaces = (): BookPayload => {
    const payload = book()
    payload.spec.places = [garden, teddy]
    return payload
  }
  const one = (over: Partial<IllustrationInfo> = {}) =>
    view({
      illustrations: [ill('ill-1-1', 'Page 1', { status: 'fresh', selected: chosen('a'), candidate_count: 1, places: [], reference_detail: 'full', needed: 2, limit: 6, ...over })],
    })
  const lists = () => ({ 'illustration/ill-1-1': candidates('illustration/ill-1-1', ['a'], 'a') })

  function open(current: IllustrationsView) {
    serve(current, lists())
    const onbook = vi.fn()
    render(Illustrations, { bookId: 'moon-rabbit', book: withPlaces(), runs: [], onbook })
    return onbook
  }
  const detail = async () => {
    await userEvent.click(await screen.findByRole('button', { name: 'Open Page 1' }))
    return screen.findByRole('region', { name: 'Page 1 in detail' })
  }

  it('toggles a place on a picture', async () => {
    open(one({ places: ['teddy'] }))
    const where = await detail()
    const chips = within(where).getByRole('group', { name: 'Who and what is in it' })
    expect(within(chips).getByRole('button', { name: 'Garden' })).toHaveAttribute('aria-pressed', 'false')
    expect(within(chips).getByRole('button', { name: 'Teddy' })).toHaveAttribute('aria-pressed', 'true')
    vi.mocked(api.put).mockResolvedValue(one({ places: ['teddy', 'garden'] }))
    await userEvent.click(within(chips).getByRole('button', { name: 'Garden' }))
    expect(within(chips).getByRole('button', { name: 'Garden' })).toHaveAttribute('aria-pressed', 'true')
    await userEvent.click(within(where).getByRole('button', { name: 'Generate more' })) // saves the edit first
    expect(api.put).toHaveBeenCalledWith('/books/moon-rabbit/illustrations/ill-1-1', { places: ['teddy', 'garden'] })
    // and off again
    await userEvent.click(within(chips).getByRole('button', { name: 'Teddy' }))
    expect(within(chips).getByRole('button', { name: 'Teddy' })).toHaveAttribute('aria-pressed', 'false')
  })

  it('shows a place the book no longer declares, named by its id and marked removed, and lets it be unticked', async () => {
    open(one({ places: ['teddy', 'shed'] }))
    const where = await detail()
    const chips = within(where).getByRole('group', { name: 'Who and what is in it' })
    const stray = within(chips).getByRole('button', { name: 'shed (removed)' })
    expect(stray).toHaveAttribute('aria-pressed', 'true')
    vi.mocked(api.put).mockResolvedValue(one({ places: ['teddy'] }))
    await userEvent.click(stray)
    expect(within(chips).queryByRole('button', { name: 'shed (removed)' })).not.toBeInTheDocument()
    await userEvent.click(within(where).getByRole('button', { name: 'Generate more' })) // saves the edit first
    expect(api.put).toHaveBeenCalledWith('/books/moon-rabbit/illustrations/ill-1-1', { places: ['teddy'] })
  })

  it('shows the removed place even when the book declares no place at all', async () => {
    serve(one({ places: ['shed'] }), lists())
    const payload = book() // no places declared
    render(Illustrations, { bookId: 'moon-rabbit', book: payload, runs: [], onbook: vi.fn() })
    const where = await detail()
    expect(within(where).getByRole('button', { name: 'shed (removed)' })).toHaveAttribute('aria-pressed', 'true')
  })

  describe('a picture that is out of date because a look changed', () => {
    const staleView = (staleBy: Record<string, string[]>) =>
      view({
        illustrations: [ill('ill-1-1', 'Page 1', { status: 'stale', selected: chosen('a'), candidate_count: 1, places: ['garden'], stale_reason: 'The look of Garden changed after this picture was made.' })],
        stale_by: staleBy,
      })

    it('links to the place or thing, in Places & things, focused on its card', async () => {
      open(staleView({ garden: ['ill-1-1'] }))
      const where = await detail()
      const link = within(where).getByRole('link', { name: 'Open Garden in Places & things' })
      expect(link).toHaveAttribute('href', '#/book/moon-rabbit/places?focus=place%2Fgarden')
    })

    it('links to the character, in Characters, focused on their card', async () => {
      open(staleView({ max: ['ill-1-1'] }))
      const where = await detail()
      const link = within(where).getByRole('link', { name: 'Open Max in Characters' })
      expect(link).toHaveAttribute('href', '#/book/moon-rabbit/characters?focus=character%2Fmax')
    })

    it('has no link when no look is named, or the name is for another picture', async () => {
      open(staleView({ garden: ['ill-2-1'], _other: ['ill-1-1'] }))
      const where = await detail()
      expect(within(where).queryByRole('link')).not.toBeInTheDocument()
    })
  })

  it('names the cast and the places in one group, with the cast first', async () => {
    open(one())
    const where = await detail()
    const group = within(where).getByRole('group', { name: 'Who and what is in it' })
    expect(within(group).getByRole('combobox', { name: 'Outfit of Max' })).toBeInTheDocument()
    expect(within(group).getAllByRole('button', { name: /^(Garden|Teddy)$/ })).toHaveLength(2)
  })

  it('shows how many reference images a picture uses against what the engine takes', async () => {
    open(one({ needed: 5, limit: 6 }))
    const where = await detail()
    expect(within(where).getByText('Uses 5 of 6 reference images')).toBeInTheDocument()
    expect(within(where).queryByRole('alert')).not.toBeInTheDocument()
    expect(within(where).queryByRole('button', { name: /one image per character/ })).not.toBeInTheDocument()
  })

  it('shows Uses 7 of 6 as a warning with a one-click lighter mode that saves reference_detail light', async () => {
    open(one({ needed: 7, limit: 6, cast: [{ character_id: 'max', outfit: 'everyday' }] }))
    const where = await detail()
    const warning = within(where).getByRole('alert')
    expect(warning).toHaveTextContent('Uses 7 of 6 reference images')
    vi.mocked(api.put).mockResolvedValue(one({ needed: 3, limit: 6, reference_detail: 'light' }))
    await userEvent.click(within(warning).getByRole('button', { name: 'Use one image per character for this picture' }))
    expect(api.put).toHaveBeenCalledWith('/books/moon-rabbit/illustrations/ill-1-1', { reference_detail: 'light' })
    expect(await within(where).findByText('Uses 3 of 6 reference images')).toBeInTheDocument()
    expect(within(where).queryByRole('alert')).not.toBeInTheDocument()
    // and a way back to the full set
    expect(within(where).getByText(/one image per character/)).toBeInTheDocument()
    vi.mocked(api.put).mockResolvedValue(one({ needed: 5, limit: 6, reference_detail: 'full' }))
    await userEvent.click(within(where).getByRole('button', { name: 'Use all the images of each character again' }))
    expect(api.put).toHaveBeenLastCalledWith('/books/moon-rabbit/illustrations/ill-1-1', { reference_detail: 'full' })
  })

  it('says what is left to do when the lighter mode is already on and it is still too much', async () => {
    open(one({ needed: 8, limit: 6, reference_detail: 'light' }))
    const where = await detail()
    const warning = within(where).getByRole('alert')
    expect(warning).toHaveTextContent('Uses 8 of 6 reference images')
    expect(warning).toHaveTextContent('Take a character, place or thing out of this picture')
    expect(within(warning).queryByRole('button', { name: 'Use one image per character for this picture' })).not.toBeInTheDocument()
  })

  it('does not warn when the engine cannot be read, and does not say "of"', async () => {
    open(one({ needed: 9, limit: null }))
    const where = await detail()
    expect(within(where).getByText('Uses 9 reference images')).toBeInTheDocument()
    expect(within(where).queryByRole('alert')).not.toBeInTheDocument()
    expect(within(where).queryByRole('button', { name: /one image per character/ })).not.toBeInTheDocument()
  })

  it('names a place or thing in the going-back banner', async () => {
    const stale = view({
      illustrations: [ill('ill-1-1', 'Page 1', { status: 'stale', selected: chosen('a'), candidate_count: 1, stale_reason: 'The look of Garden changed after this picture was made.' })],
      stale_by: { garden: ['ill-1-1'] },
    })
    serve(stale, lists())
    render(Illustrations, { bookId: 'moon-rabbit', book: withPlaces(), runs: [], onbook: vi.fn() })
    expect(await screen.findByRole('region', { name: 'Out of date pictures' })).toHaveTextContent("1 picture was drawn with Garden's old look.")
  })

  it('lists the pictures that are over budget before a batch, and does not offer to make them', async () => {
    const current = view({
      illustrations: [
        ill('ill-1-1', 'Page 1', { needed: 7, limit: 6 }),
        ill('ill-2-1', 'Page 2', { needed: 3, limit: 6 }),
      ],
    })
    serve(current)
    render(Illustrations, { bookId: 'moon-rabbit', book: withPlaces(), runs: [], onbook: vi.fn() })
    vi.mocked(api.post).mockResolvedValueOnce(estimate({ ids: ['ill-1-1', 'ill-2-1'], scenes: 2, requests: 6, over_budget: ['ill-1-1'] }))
    await userEvent.click(await screen.findByRole('button', { name: 'Generate pilot' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByRole('alert')).toHaveTextContent('Page 1')
    expect(within(dialog).queryByText('Page 2', { selector: 'li' })).not.toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Make 6 images' })).toBeDisabled()
  })
})
