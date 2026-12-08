import { render, screen, waitFor, within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn(), upload: vi.fn() },
}))

import { api, ApiError } from '../../lib/api'
import Sidebar from '../../components/Sidebar.svelte'
import type { BookPayload, CandidateList, Place } from '../../lib/types'
import { makePayload, makeSpec } from '../../test-fixtures'
import Places from './Places.svelte'

const garden: Place = {
  id: 'garden',
  name: 'Garden',
  kind: 'place',
  description: 'A small garden with an apple tree',
  photos: [],
}
const teddy: Place = { ...garden, id: 'teddy', name: 'Teddy', kind: 'thing', description: 'A worn brown bear' }

function bookWith(places: Place[], references: Record<string, 'missing' | 'fresh' | 'stale' | 'accepted'> = {}, extra: Partial<BookPayload['statuses']> = {}): BookPayload {
  return makePayload({
    spec: makeSpec({ places }),
    statuses: { references: Object.fromEntries(places.map((p) => [p.id, references[p.id] ?? 'missing'])), illustrations: {}, ...extra },
  })
}

function list(target: string, ids: string[], selected: string | null): CandidateList {
  const id = target.split('/')[1]
  return {
    target,
    selected,
    candidates: ids.map((c) => ({ id: c, path: `characters/${id}/designs/${c}.png`, created_at: '2026-12-06T10:00:00', provider: 'fake', model: 'fake', stale: false })),
  }
}

type Scene = { illustration_id: string; label: string; uses: boolean; mentions: boolean }
const scenes: Scene[] = [
  { illustration_id: 'ill-3', label: 'Page 3', uses: false, mentions: true },
  { illustration_id: 'ill-1', label: 'Cover', uses: true, mentions: false },
  { illustration_id: 'ill-2', label: 'Page 2', uses: false, mentions: false },
  { illustration_id: 'ill-4', label: 'Page 4', uses: false, mentions: false },
]

/** What the routes answer: the looks of each subject by target, and the scenes of a subject. */
type Picture = { id: string; name: string; description: string; selected: { path: string } | null }
const pictures: Picture[] = [
  { id: 'ill-1', name: 'Cover', description: 'The cover: a boy at a gate', selected: { path: 'images/ill-1/chosen.png' } },
  { id: 'ill-2', name: 'Page 2', description: 'Max runs across the lawn under the apple tree', selected: null },
  { id: 'ill-3', name: 'Page 3', description: 'Grandma waters the garden', selected: null },
  { id: 'ill-4', name: 'Page 4', description: 'Bedtime', selected: { path: 'images/ill-4/chosen.png' } },
]

function serve(lists: Record<string, CandidateList> = {}, sceneList: Scene[] = scenes, shown: Picture[] = pictures): void {
  vi.mocked(api.get).mockImplementation(async (path: string) => {
    if (path.endsWith('/scenes')) return sceneList
    if (path.endsWith('/illustrations')) return { illustrations: shown }
    const target = decodeURIComponent(path.split('target=')[1] ?? '')
    return lists[target] ?? list(target, [], null)
  })
}

function show(book: BookPayload, runs = []) {
  const onbook = vi.fn()
  render(Places, { bookId: 'moon-rabbit', book, runs, onbook })
  return onbook
}

function deferred<T>() {
  let resolve!: (v: T) => void
  const promise = new Promise<T>((r) => (resolve = r))
  return { promise, resolve }
}

beforeEach(() => {
  vi.resetAllMocks()
  serve()
})

describe('Places & things', () => {
  it('says what the step is for when there is nothing yet', () => {
    show(bookWith([]))
    expect(screen.getByRole('heading', { level: 1, name: 'Places & things' })).toBeInTheDocument()
    expect(
      screen.getByText(
        'Places and things that should look the same on every page, such as your garden or a favourite toy. A photo helps; a description is enough.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByText(/Optional/)).toBeInTheDocument()
  })

  it('adds a place and a thing', async () => {
    const added = bookWith([garden])
    vi.mocked(api.post).mockResolvedValue({ ...added, place_id: 'garden' })
    const onbook = show(bookWith([]))
    expect(screen.getByRole('radio', { name: 'Place' })).toBeChecked()
    await userEvent.type(screen.getByLabelText('New place or thing'), 'Garden')
    await userEvent.click(screen.getByRole('button', { name: 'Add' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/places', { name: 'Garden', kind: 'place' })
    await waitFor(() => expect(onbook).toHaveBeenCalled())
    expect(screen.getByLabelText('New place or thing')).toHaveValue('')

    await userEvent.click(screen.getByRole('radio', { name: 'Thing' }))
    await userEvent.type(screen.getByLabelText('New place or thing'), 'Teddy')
    await userEvent.click(screen.getByRole('button', { name: 'Add' }))
    expect(api.post).toHaveBeenLastCalledWith('/books/moon-rabbit/places', { name: 'Teddy', kind: 'thing' })
  })

  it('shows each card with its kind and saves a field that changed', async () => {
    vi.mocked(api.put).mockResolvedValue(bookWith([garden, teddy]))
    show(bookWith([garden, teddy]))
    const card = screen.getByRole('article', { name: 'Garden' })
    expect(within(card).getByText('Place', { selector: '.badge' })).toBeInTheDocument()
    expect(within(screen.getByRole('article', { name: 'Teddy' })).getByText('Thing', { selector: '.badge' })).toBeInTheDocument()
    const box = within(card).getByLabelText('What it looks like')
    await userEvent.clear(box)
    await userEvent.type(box, 'A big garden')
    await userEvent.tab()
    expect(api.put).toHaveBeenCalledWith('/books/moon-rabbit/places/garden', { description: 'A big garden' })
    // the photos stay on this computer: there is no switch to send them anywhere
    expect(within(screen.getByRole('article', { name: 'Teddy' })).getByText(/^The photos of this thing stay on this computer\./)).toBeInTheDocument()
    expect(within(card).getByText(/^The photos of this place stay on this computer\./)).toBeInTheDocument()
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
  })

  it('generates looks after the description save resolves', async () => {
    serve({ 'design/garden': list('design/garden', ['d1', 'd2'], null) })
    const save = deferred<BookPayload>()
    vi.mocked(api.put).mockReturnValue(save.promise)
    vi.mocked(api.post).mockResolvedValue({ run_id: 'r1' })
    show(bookWith([garden]))
    const box = screen.getByLabelText('What it looks like')
    await userEvent.clear(box)
    await userEvent.type(box, 'A big garden')
    await userEvent.click(screen.getByRole('button', { name: 'Generate looks' }))
    expect(api.put).toHaveBeenCalledWith('/books/moon-rabbit/places/garden', { description: 'A big garden' })
    await new Promise((r) => setTimeout(r, 30))
    expect(api.post).not.toHaveBeenCalled() // the looks would be made from the old description
    save.resolve(bookWith([garden]))
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/places/garden/designs', {}))
    expect(vi.mocked(api.put).mock.invocationCallOrder[0]).toBeLessThan(vi.mocked(api.post).mock.invocationCallOrder[0])
  })

  it('approves a look', async () => {
    serve({ 'design/garden': list('design/garden', ['d1', 'd2'], 'd2') })
    const approved = bookWith([garden], { garden: 'fresh' })
    vi.mocked(api.post).mockResolvedValue(approved)
    const onbook = show(bookWith([garden]))
    const approve = await screen.findByRole('button', { name: 'Approve look' })
    await waitFor(() => expect(approve).toBeEnabled())
    await userEvent.click(approve)
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/places/garden/approve')
    await waitFor(() => expect(onbook).toHaveBeenCalledWith(approved))
    expect(await screen.findByText("Garden's look is approved.")).toBeInTheDocument()
  })

  it('cannot approve before a look is chosen', async () => {
    serve({ 'design/garden': list('design/garden', ['d1'], null) })
    show(bookWith([garden]))
    await screen.findByRole('button', { name: 'Choose look 1' })
    expect(screen.getByRole('button', { name: 'Approve look' })).toBeDisabled()
    expect(screen.getByText('Choose a look to approve it.')).toBeInTheDocument()
  })

  it('keeps the old look on a stale place', async () => {
    serve({ 'design/garden': list('design/garden', ['d1'], 'd1') })
    const kept = bookWith([garden], { garden: 'accepted' })
    vi.mocked(api.post).mockResolvedValue(kept)
    const book = bookWith([garden], { garden: 'stale' }, { reference_reasons: { garden: 'The description changed after this look was approved.' } })
    const onbook = show(book)
    expect(screen.getByRole('article', { name: 'Garden' })).toHaveTextContent('The description changed after this look was approved.')
    await userEvent.click(await screen.findByRole('button', { name: 'Keep the old look' }))
    expect(api.post).toHaveBeenCalledWith('/books/moon-rabbit/accept-stale', { target: 'references/garden' })
    await waitFor(() => expect(onbook).toHaveBeenCalledWith(kept))
  })

  it('folds an approved place to one row with its look and how many pictures use it', async () => {
    const book = bookWith([garden], { garden: 'fresh' }, { used_in: { garden: ['ill-1', 'ill-2'] } })
    book.state.references = { garden: { revision: 'r1', files: { canonical: 'characters/garden/references/canonical.png' } } }
    show(book)
    const card = screen.getByRole('article', { name: 'Garden' })
    expect(within(card).getByText('Approved')).toBeInTheDocument()
    expect(within(card).getByRole('img', { name: 'Garden, design' })).toBeInTheDocument()
    expect(within(card).getByText('in 2 pictures')).toBeInTheDocument()
    expect(within(card).queryByLabelText('What it looks like')).not.toBeInTheDocument()
    await userEvent.click(within(card).getByRole('button', { name: 'Edit' }))
    expect(within(card).getByLabelText('What it looks like')).toBeInTheDocument()
  })

  it('goes on to the story when every place is approved, and while there is none', async () => {
    window.location.hash = '#/book/moon-rabbit/places'
    show(bookWith([]))
    await userEvent.click(screen.getByRole('button', { name: 'Continue to Story →' }))
    expect(window.location.hash).toBe('#/book/moon-rabbit/story')
  })

  it('still offers Continue to Story, as a secondary action, while a place needs its look', async () => {
    window.location.hash = '#/book/moon-rabbit/places'
    serve({})
    show(bookWith([garden]))
    const next = screen.getByRole('button', { name: 'Continue to Story →' })
    expect(next).not.toHaveClass('primary') // the card's action is the one primary
    expect(await screen.findByRole('button', { name: 'Generate looks' })).toHaveClass('primary')
    expect(screen.getAllByRole('button').filter((b) => b.classList.contains('primary'))).toHaveLength(1)
    await userEvent.click(next)
    expect(window.location.hash).toBe('#/book/moon-rabbit/story')
  })

  it('focuses the card a link points at', async () => {
    render(Places, { bookId: 'moon-rabbit', book: bookWith([garden, teddy], { garden: 'fresh', teddy: 'fresh' }), runs: [], onbook: vi.fn(), focus: 'place/teddy' })
    await waitFor(() => expect(screen.getByRole('article', { name: 'Teddy' })).toHaveFocus())
  })
})

describe('Use in scenes', () => {
  async function open() {
    serve({ 'design/garden': list('design/garden', ['d1'], 'd1') })
    const onbook = show(bookWith([garden], { garden: 'fresh' }, { used_in: { garden: ['ill-1'] } }))
    const card = screen.getByRole('article', { name: 'Garden' })
    await userEvent.click(within(card).getByRole('button', { name: 'Edit' }))
    return { card, onbook }
  }

  it('lists pictures with mentions first and saves only on Save', async () => {
    const { card, onbook } = await open()
    const toggle = await within(card).findByRole('button', { name: /Use in scenes/ })
    expect(toggle).toHaveTextContent('Use in scenes (1 of 4)')
    await userEvent.click(toggle)
    const group = await within(card).findByRole('group', { name: 'Use in scenes' })
    const boxes = within(group).getAllByRole('checkbox')
    expect(boxes.map((b) => (b as HTMLInputElement).labels?.[0]?.textContent?.replace(/\s+/g, ' ').trim())).toEqual([
      'Page 3 may mention Garden',
      'Cover',
      'Page 2',
      'Page 4',
    ])
    expect(boxes.map((b) => (b as HTMLInputElement).checked)).toEqual([false, true, false, false])
    // nothing is ticked for the author, and nothing is sent by ticking
    await userEvent.click(boxes[0])
    await userEvent.click(boxes[3])
    await userEvent.click(boxes[1]) // untick the cover
    expect(api.put).not.toHaveBeenCalled()
    const save = within(group).getByRole('button', { name: 'Save' })
    const saved = bookWith([garden], { garden: 'fresh' }, { used_in: { garden: ['ill-3', 'ill-4'] } })
    vi.mocked(api.put).mockResolvedValue(saved)
    await userEvent.click(save)
    expect(api.put).toHaveBeenCalledTimes(1)
    expect(api.put).toHaveBeenCalledWith('/books/moon-rabbit/places/garden/scenes', { illustration_ids: ['ill-3', 'ill-4'] })
    await waitFor(() => expect(onbook).toHaveBeenCalledWith(saved))
  })

  it('does not claim a picture mentions the item; it says why it is shown first', async () => {
    const { card } = await open()
    await userEvent.click(await within(card).findByRole('button', { name: /Use in scenes/ }))
    const group = await within(card).findByRole('group', { name: 'Use in scenes' })
    expect(group).toHaveTextContent(/guess from the words/)
    expect(group).not.toHaveTextContent(/\bmentions Garden/)
    expect(within(group).getByText('may mention Garden')).toBeInTheDocument()
  })

  it('keeps Save off until a tick changed, and says what a refusal was', async () => {
    const { card } = await open()
    await userEvent.click(await within(card).findByRole('button', { name: /Use in scenes/ }))
    const group = await within(card).findByRole('group', { name: 'Use in scenes' })
    expect(within(group).getByRole('button', { name: 'Save' })).toBeDisabled()
    await userEvent.click(within(group).getAllByRole('checkbox')[2])
    vi.mocked(api.put).mockRejectedValue(new ApiError(409, 'There are no pages planned yet.', { code: 'no_plan' }))
    await userEvent.click(within(group).getByRole('button', { name: 'Save' }))
    expect(await within(group).findByRole('alert')).toHaveTextContent('There are no pages planned yet.')
  })

  it('shows the chosen picture as a small thumbnail, and the scene description when there is none', async () => {
    const { card } = await open()
    await userEvent.click(await within(card).findByRole('button', { name: /Use in scenes/ }))
    const group = await within(card).findByRole('group', { name: 'Use in scenes' })
    const row = (label: string) => within(group).getByRole('checkbox', { name: new RegExp(`^${label}`) }).closest('li') as HTMLElement
    await waitFor(() => expect(row('Cover').querySelector('img')).not.toBeNull())
    const thumb = row('Cover').querySelector('img') as HTMLImageElement
    expect(thumb.getAttribute('src')).toContain('images/ill-1/chosen.png')
    expect(thumb).toHaveAttribute('alt', '') // decorative: the checkbox names the page, the description describes it
    // a picture with none chosen has no thumbnail, and its scene description tells it apart (one line, clipped)
    expect(row('Page 3').querySelector('img')).toBeNull()
    const text = within(row('Page 3')).getByText('Grandma waters the garden')
    expect(text).toHaveAttribute('title', 'Grandma waters the garden')
    expect(within(row('Cover')).getByText('The cover: a boy at a gate')).toBeInTheDocument()
  })

  it('keeps the checkbox name to the page and ties the scene description to it', async () => {
    const { card } = await open()
    await userEvent.click(await within(card).findByRole('button', { name: /Use in scenes/ }))
    const group = await within(card).findByRole('group', { name: 'Use in scenes' })
    const box = await within(group).findByRole('checkbox', { name: 'Page 2' })
    await waitFor(() => expect(box).toHaveAccessibleDescription('Max runs across the lawn under the apple tree'))
  })

  it('still lists the pictures when their descriptions cannot be loaded', async () => {
    const { card } = await open()
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path.endsWith('/illustrations')) throw new Error('nope')
      return scenes
    })
    await userEvent.click(await within(card).findByRole('button', { name: /Use in scenes/ }))
    const group = await within(card).findByRole('group', { name: 'Use in scenes' })
    expect(await within(group).findByRole('checkbox', { name: 'Page 2' })).toBeInTheDocument()
    expect(within(group).queryByRole('alert')).not.toBeInTheDocument()
  })

  it('says so when there are no pictures yet', async () => {
    serve({}, [])
    show(bookWith([garden], { garden: 'fresh' }))
    await userEvent.click(within(screen.getByRole('article', { name: 'Garden' })).getByRole('button', { name: 'Edit' }))
    await userEvent.click(await screen.findByRole('button', { name: /Use in scenes/ }))
    expect(await screen.findByText(/Plan the pages first/)).toBeInTheDocument()
  })
})

describe('Removing a place that is in use', () => {
  it('explains a picture that uses it and says where to untick it', async () => {
    vi.mocked(api.del).mockRejectedValue(
      new ApiError(409, 'Garden is used in picture ill-2.', { code: 'in_use', usages: ['picture ill-2'] }),
    )
    show(bookWith([garden]))
    await userEvent.click(screen.getByRole('button', { name: 'Remove…' }))
    await userEvent.click(screen.getByRole('button', { name: 'Remove' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Garden is in 1 picture, so it cannot be removed yet.')
    expect(alert).toHaveTextContent('Untick it under Use in scenes')
  })

  it('points up to Use in scenes, which is above the note', async () => {
    vi.mocked(api.del).mockRejectedValue(
      new ApiError(409, 'Garden is used in picture ill-2.', { code: 'in_use', usages: ['picture ill-2'] }),
    )
    show(bookWith([garden]))
    await userEvent.click(screen.getByRole('button', { name: 'Remove…' }))
    await userEvent.click(screen.getByRole('button', { name: 'Remove' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Untick it under Use in scenes above.')
    expect(alert).not.toHaveTextContent('below')
    expect(within(alert).queryByRole('button', { name: 'Remove it from the story too' })).not.toBeInTheDocument()
  })

  it('says the story names it and offers to take it out of the story, without suggesting a rewrite', async () => {
    vi.mocked(api.del).mockRejectedValueOnce(
      new ApiError(409, 'Garden is used in beat b3.', { code: 'in_use', usages: ['beat b1', 'beat b3'] }),
    )
    show(bookWith([garden]))
    await userEvent.click(screen.getByRole('button', { name: 'Remove…' }))
    await userEvent.click(screen.getByRole('button', { name: 'Remove' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Garden is in 2 story beats, so it cannot be removed yet.')
    expect(alert).toHaveTextContent('The story names it')
    expect(alert).toHaveTextContent('No words of the story change')
    expect(alert).not.toHaveTextContent('Write the story again')
    expect(alert).not.toHaveTextContent('Use in scenes')
    expect(api.del).toHaveBeenCalledTimes(1)
    expect(within(alert).getByRole('button', { name: 'Remove it from the story too' })).toBeInTheDocument()
  })

  it('removes it from the story too only when the author presses the button', async () => {
    vi.mocked(api.del)
      .mockRejectedValueOnce(new ApiError(409, 'in use', { code: 'in_use', usages: ['beat b3'] }))
      .mockResolvedValueOnce(bookWith([]))
    const onbook = show(bookWith([garden]))
    await userEvent.click(screen.getByRole('button', { name: 'Remove…' }))
    await userEvent.click(screen.getByRole('button', { name: 'Remove' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Remove it from the story too' }))
    expect(api.del).toHaveBeenLastCalledWith('/books/moon-rabbit/places/garden?from_story=true')
    await waitFor(() => expect(onbook).toHaveBeenCalledWith(bookWith([])))
  })

  it('shows why, and offers it again, when the story step is busy', async () => {
    vi.mocked(api.del)
      .mockRejectedValueOnce(new ApiError(409, 'in use', { code: 'in_use', usages: ['beat b3'] }))
      .mockRejectedValueOnce(new ApiError(409, 'The text for this step is being generated right now.', { code: 'job_running' }))
    show(bookWith([garden]))
    await userEvent.click(screen.getByRole('button', { name: 'Remove…' }))
    await userEvent.click(screen.getByRole('button', { name: 'Remove' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Remove it from the story too' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('being generated right now')
  })

  it('with a picture and a beat, asks to untick the picture first and mentions the story', async () => {
    vi.mocked(api.del).mockRejectedValue(
      new ApiError(409, 'in use', { code: 'in_use', usages: ['picture ill-2', 'beat b3'] }),
    )
    show(bookWith([garden]))
    await userEvent.click(screen.getByRole('button', { name: 'Remove…' }))
    await userEvent.click(screen.getByRole('button', { name: 'Remove' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('1 picture and 1 story beat')
    expect(alert).toHaveTextContent('Untick it under Use in scenes above.')
    expect(within(alert).queryByRole('button', { name: 'Remove it from the story too' })).not.toBeInTheDocument()
  })

  it('removes an unused place only after confirming', async () => {
    vi.mocked(api.del).mockResolvedValue(bookWith([]))
    show(bookWith([garden]))
    await userEvent.click(screen.getByRole('button', { name: 'Remove…' }))
    expect(api.del).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Remove' }))
    expect(api.del).toHaveBeenCalledWith('/books/moon-rabbit/places/garden')
  })
})

describe('Places & things in the sidebar', () => {
  const link = () => screen.getByRole('link', { name: /Places & things/ })

  it('sidebar shows Places & things as optional when empty', () => {
    render(Sidebar, { bookId: 'x', step: 'settings', book: bookWith([]) })
    expect(link()).toHaveAttribute('href', '#/book/x/places')
    expect(link()).toHaveTextContent('optional')
    expect(link()).not.toHaveTextContent('not started')
    expect(link().querySelector('.icon')).toHaveClass('optional')
    // right after Characters, before Story
    const names = screen.getAllByRole('link').map((a) => a.textContent ?? '')
    expect(names.findIndex((n) => /Places & things/.test(n))).toBe(names.findIndex((n) => /Characters/.test(n)) + 1)
  })

  it('counts stale places, not as characters', () => {
    const book = bookWith([garden, teddy], { garden: 'stale', teddy: 'fresh' })
    render(Sidebar, { bookId: 'x', step: 'settings', book })
    expect(link()).toHaveTextContent('1 stale')
    expect(link()).toHaveTextContent('needs attention')
    expect(screen.getByRole('link', { name: /Characters/ })).not.toHaveTextContent('stale')
  })

  it('is done once every place is approved, and a draft before', () => {
    const done = bookWith([garden], { garden: 'accepted' })
    const { unmount } = render(Sidebar, { bookId: 'x', step: 'settings', book: done })
    expect(link()).toHaveTextContent('done')
    unmount()
    render(Sidebar, { bookId: 'x', step: 'settings', book: bookWith([garden]) })
    expect(link()).toHaveTextContent('draft, not approved')
  })
})
