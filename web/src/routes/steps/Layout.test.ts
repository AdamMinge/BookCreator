import { fireEvent, render, screen, waitFor, within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../lib/api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn(), upload: vi.fn(), text: vi.fn() },
}))

import { api, ApiError } from '../../lib/api'
import type { BookPayload, JobRun, LayoutView } from '../../lib/types'
import { makePayload, makeSpec } from '../../test-fixtures'
import Layout from './Layout.svelte'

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
  use_photos_with_openai: false,
}

function book(readOnly = false): BookPayload {
  const payload = makePayload({
    spec: makeSpec({ characters: [max], content_pages: 4, language: 'pl' }),
    read_only: readOnly,
    state: { current: { story: 's1', plan: 'p1' } },
  })
  payload.spec.format.templates = ['image_above_text', 'image_beside_text', 'full_page_caption', 'spread']
  payload.statuses.illustrations = { 'ill-1': 'fresh', 'ill-2': 'fresh', 'ill-3': 'missing', cover: 'fresh' }
  return payload
}

const crop = { focus_x: 0.5, focus_y: 0.5, zoom: 1 }

function view(over: Partial<LayoutView> = {}): LayoutView {
  const page = (n: number, template = 'image_above_text') => ({
    id: `page-${n}`,
    template,
    panels: [{ id: `panel-${n}`, beat_ids: [`b${n}`], illustration_id: `ill-${n}`, narration: `Narracja ${n}`, lines: [], crop: { ...crop } }],
  })
  return {
    revision: 'p1',
    plan: {
      pages: [page(1), page(2), page(3, 'spread')],
      illustrations: [
        ...[1, 2, 3].map((n) => ({ id: `ill-${n}`, kind: 'scene' as const, description: `Scene ${n}`, cast: [], aspect_ratio: 1.6 })),
        { id: 'cover', kind: 'cover' as const, description: 'Cover', cast: [], aspect_ratio: 1 },
      ],
    },
    revisions: [],
    approval: { status: 'approved', label: 'Approved', revision: 'p1' },
    problems: [],
    story_revision: 's1',
    story_beats: 3,
    out_of_date_pages: [],
    beats: {
      'panel-1': [{ id: 'b1', narration: 'Zażółć gęślą jaźń', lines: [{ speaker: 'max', text: 'Cześć!' }] }],
      'panel-2': [
        { id: 'b2', narration: 'Druga', lines: [] },
        { id: 'b2b', narration: 'Trzecia', lines: [] },
      ],
      'panel-3': [{ id: 'b3', narration: 'Rozkładówka', lines: [] }],
    },
    pages: [
      { number: 1, kind: 'cover', page_id: 'cover', side: 'right', half: null },
      { number: 2, kind: 'title', page_id: 'title-page', side: 'left', half: null },
      { number: 3, kind: 'content', page_id: 'page-1', side: 'right', half: null },
      { number: 4, kind: 'content', page_id: 'page-2', side: 'left', half: null },
      { number: 5, kind: 'content', page_id: 'page-3', side: 'right', half: 'left' },
      { number: 6, kind: 'content', page_id: 'page-3', side: 'left', half: 'right' },
    ],
    pictures: {
      'ill-1': { path: 'images/illustration-ill-1/c1.png', status: 'fresh' },
      'ill-2': { path: 'images/illustration-ill-2/c1.png', status: 'fresh' },
      'ill-3': null,
      cover: null,
    },
    story_approval: { status: 'approved', label: 'Approved', revision: 's1' },
    book: book(),
    ...over,
  }
}

const HTML = '<html><body><section class="page">x</section></body></html>'

function show(options: { runs?: JobRun[]; readOnly?: boolean; view?: LayoutView } = {}) {
  vi.mocked(api.get).mockResolvedValue(options.view ?? view())
  vi.mocked(api.text).mockResolvedValue(HTML)
  const onbook = vi.fn()
  render(Layout, { bookId: 'moon-rabbit', book: book(options.readOnly), runs: options.runs ?? [], onbook })
  return onbook
}

/** The crop frame of a panel gets a size, so that a pointer position means something. */
function sizeFrames(): void {
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
    left: 0, top: 0, right: 200, bottom: 100, width: 200, height: 100, x: 0, y: 0, toJSON: () => ({}),
  })
}

const puts = () => vi.mocked(api.put).mock.calls.map(([path, body]) => ({ path, body }))
const cropArea = () => screen.getByRole('group', { name: /^Crop of the picture on page 1/ })

beforeEach(() => {
  vi.mocked(api.get).mockReset()
  vi.mocked(api.put).mockReset()
  vi.mocked(api.text).mockReset()
})

describe('Layout', () => {
  it('shows the first page of the story in the preview', async () => {
    show()
    await screen.findByRole('heading', { name: 'Layout' })
    await waitFor(() => expect(api.text).toHaveBeenCalledWith('/books/moon-rabbit/preview?page=3'))
    expect(await screen.findByTitle('Preview of page 1')).toHaveAttribute('sandbox', 'allow-same-origin')
  })

  it('lists the pages, a spread once, and previews the one chosen', async () => {
    show()
    await screen.findByRole('heading', { name: 'Layout' })
    const list = screen.getByRole('list', { name: 'Pages' })
    expect(within(list).getByRole('button', { name: /Cover/ })).toBeInTheDocument()
    expect(within(list).getByRole('button', { name: /Page 1/ })).toBeInTheDocument()
    expect(within(list).getByRole('button', { name: /Pages 3 and 4|Page 3.*spread/i })).toBeInTheDocument()
    expect(within(list).queryAllByRole('button', { name: /Page 3/ })).toHaveLength(1)
    await userEvent.click(within(list).getByRole('button', { name: /Page 3/ }))
    await waitFor(() => expect(api.text).toHaveBeenLastCalledWith('/books/moon-rabbit/preview?page=5'))
  })

  it('a drag on the crop sends the normalized focus, and Ctrl+Z puts the old crop back', async () => {
    sizeFrames()
    vi.mocked(api.put).mockResolvedValue(view())
    show()
    const area = await screen.findByRole('group', { name: /^Crop of the picture on page 1/ })
    await fireEvent.pointerDown(area, { clientX: 50, clientY: 75, pointerId: 1 })
    await fireEvent.pointerMove(area, { clientX: 50, clientY: 75, pointerId: 1 })
    await fireEvent.pointerUp(area, { clientX: 50, clientY: 75, pointerId: 1 })
    await waitFor(() => expect(puts()).toHaveLength(1))
    expect(puts()[0]).toEqual({
      path: '/books/moon-rabbit/layout/panels/panel-1',
      body: { crop: { focus_x: 0.25, focus_y: 0.75, zoom: 1 } },
    })

    await userEvent.keyboard('{Control>}z{/Control}')
    await waitFor(() => expect(puts()).toHaveLength(2))
    expect(puts()[1]).toEqual({
      path: '/books/moon-rabbit/layout/panels/panel-1',
      body: { crop: { focus_x: 0.5, focus_y: 0.5, zoom: 1 } },
    })

    await userEvent.keyboard('{Control>}{Shift>}z{/Shift}{/Control}')
    await waitFor(() => expect(puts()).toHaveLength(3))
    expect(puts()[2].body).toEqual({ crop: { focus_x: 0.25, focus_y: 0.75, zoom: 1 } })
  })

  it('the wheel zooms, within 1 to 4, and the pointer stays inside the picture', async () => {
    sizeFrames()
    vi.mocked(api.put).mockResolvedValue(view())
    show()
    const area = await screen.findByRole('group', { name: /^Crop of the picture on page 1/ })
    await fireEvent.wheel(area, { deltaY: -100 })
    await waitFor(() => expect(puts()).toHaveLength(1), { timeout: 3000 })
    const zoom = (puts()[0].body as { crop: { zoom: number } }).crop.zoom
    expect(zoom).toBeGreaterThan(1)
    expect(zoom).toBeLessThanOrEqual(4)
    await fireEvent.pointerDown(area, { clientX: -40, clientY: 900, pointerId: 1 })
    await fireEvent.pointerUp(area, { clientX: -40, clientY: 900, pointerId: 1 })
    await waitFor(() => expect(puts()).toHaveLength(2))
    expect((puts()[1].body as { crop: { focus_x: number; focus_y: number } }).crop).toMatchObject({ focus_x: 0, focus_y: 1 })
  }, 8000)

  it('Ctrl+Z inside a text field is left to the field and sends nothing', async () => {
    show()
    const narration = await screen.findByRole('textbox', { name: 'Narration' })
    await userEvent.click(narration)
    await userEvent.keyboard('{Control>}z{/Control}')
    expect(api.put).not.toHaveBeenCalled()
  })

  it('a text edit goes to the text route of the panel, one field set per beat, and says what happens to the story', async () => {
    const answer = view({
      story_approval: { status: 'changes_not_approved', label: 'Changes not approved', revision: 's1' },
    })
    vi.mocked(api.put).mockResolvedValue(answer)
    const onbook = show()
    await userEvent.click(await screen.findByRole('button', { name: /Page 2/ }))
    const fields = await screen.findAllByRole('textbox', { name: 'Narration' })
    expect(fields.map((f) => (f as HTMLTextAreaElement).value)).toEqual(['Druga', 'Trzecia'])
    expect(screen.getByText('Beat 1 of 2')).toBeInTheDocument()

    await userEvent.clear(fields[1])
    await userEvent.type(fields[1], 'Żółć')
    await userEvent.tab() // leaving the field saves
    await waitFor(() => expect(puts()).toHaveLength(1))
    expect(puts()[0]).toEqual({
      path: '/books/moon-rabbit/layout/panels/panel-2/text',
      body: {
        beats: [
          { id: 'b2', narration: 'Druga', lines: [] },
          { id: 'b2b', narration: 'Żółć', lines: [] },
        ],
      },
    })
    expect(await screen.findByRole('note', { name: 'Story text changed' })).toHaveTextContent(/Story.*not approved/i)
    expect(onbook).toHaveBeenCalled()

    // undo goes through the same route, with the text from before
    await userEvent.click(document.body)
    await userEvent.keyboard('{Control>}z{/Control}')
    await waitFor(() => expect(puts()).toHaveLength(2))
    expect(puts()[1].path).toBe('/books/moon-rabbit/layout/panels/panel-2/text')
    expect((puts()[1].body as { beats: { narration: string }[] }).beats.map((b) => b.narration)).toEqual(['Druga', 'Trzecia'])
  })

  it('edits dialogue lines of a beat: speaker, text, add and remove', async () => {
    vi.mocked(api.put).mockResolvedValue(view())
    show()
    const said = await screen.findByRole('textbox', { name: 'Line 1 text' })
    expect(said).toHaveValue('Cześć!')
    expect(screen.getByRole('combobox', { name: 'Line 1 speaker' })).toHaveValue('max')
    await userEvent.click(screen.getByRole('button', { name: 'Add a line' }))
    await userEvent.type(screen.getByRole('textbox', { name: 'Line 2 text' }), 'Hej')
    await userEvent.tab()
    await waitFor(() => expect(puts()).toHaveLength(1))
    expect((puts()[0].body as { beats: { lines: unknown[] }[] }).beats[0].lines).toEqual([
      { speaker: 'max', text: 'Cześć!' },
      { speaker: 'max', text: 'Hej' },
    ])
    await userEvent.click(screen.getByRole('button', { name: 'Remove line 1' }))
    await userEvent.tab()
    await waitFor(() => expect(puts()).toHaveLength(2))
    expect((puts()[1].body as { beats: { lines: unknown[] }[] }).beats[0].lines).toEqual([{ speaker: 'max', text: 'Hej' }])
  })

  it('warns before a template change that makes pictures out of date, and applies it only when asked', async () => {
    const asked = { ...view(), stales: ['ill-1'], dry_run: true }
    const applied = { ...view(), stales: ['ill-1'], dry_run: false }
    vi.mocked(api.put).mockImplementation(async (_path, body) => ((body as { dry_run?: boolean }).dry_run ? asked : applied))
    show()
    await userEvent.selectOptions(await screen.findByRole('combobox', { name: 'Template, page 1' }), 'full_page_caption')
    const dialog = await screen.findByRole('dialog')
    expect(dialog).toHaveTextContent(/Page 1/)
    expect(dialog).toHaveTextContent(/out of date/i)
    expect(puts()).toEqual([
      { path: '/books/moon-rabbit/layout/pages/page-1/template', body: { template: 'full_page_caption', dry_run: true } },
    ])
    await userEvent.click(within(dialog).getByRole('button', { name: /Change the template/ }))
    await waitFor(() => expect(puts()).toHaveLength(2))
    expect(puts()[1]).toEqual({
      path: '/books/moon-rabbit/layout/pages/page-1/template',
      body: { template: 'full_page_caption', dry_run: false },
    })
  })

  it('cancelling the warning changes nothing and puts the template back', async () => {
    vi.mocked(api.put).mockResolvedValue({ ...view(), stales: ['ill-1'], dry_run: true })
    show()
    const select = await screen.findByRole('combobox', { name: 'Template, page 1' })
    await userEvent.selectOptions(select, 'full_page_caption')
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Keep the template' }))
    expect(puts()).toHaveLength(1) // only the question
    expect(select).toHaveValue('image_above_text')
  })

  it('applies a template change that stales nothing at once, and Ctrl+Z asks again for the old one', async () => {
    // the server keeps the template it was given
    let template = 'image_above_text'
    vi.mocked(api.put).mockImplementation(async (_path, body) => {
      const sent = body as { template: string; dry_run: boolean }
      if (!sent.dry_run) template = sent.template
      const answer = view()
      answer.plan!.pages[1].template = template
      return { ...answer, stales: [], dry_run: sent.dry_run }
    })
    show()
    await userEvent.click(await screen.findByRole('button', { name: /Page 2/ }))
    await userEvent.selectOptions(await screen.findByRole('combobox', { name: 'Template, page 2' }), 'image_beside_text')
    await waitFor(() => expect(puts().length).toBeGreaterThanOrEqual(2))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(puts().map((p) => (p.body as { dry_run: boolean }).dry_run)).toEqual([true, false])

    await userEvent.click(document.body)
    await userEvent.keyboard('{Control>}z{/Control}')
    await waitFor(() => expect(puts()).toHaveLength(4))
    expect(puts()[3]).toEqual({
      path: '/books/moon-rabbit/layout/pages/page-2/template',
      body: { template: 'image_above_text', dry_run: false },
    })
  })

  it('shows a refused template with the server reason and keeps the old one', async () => {
    vi.mocked(api.put).mockRejectedValue(new ApiError(422, 'Some values are not valid.', { detail: [{ loc: [], msg: 'page page-1: template spread needs a neighbour', page_id: 'page-1' }] }))
    show()
    const select = await screen.findByRole('combobox', { name: 'Template, page 1' })
    await userEvent.selectOptions(select, 'spread')
    expect(await screen.findByRole('alert')).toHaveTextContent('template spread needs a neighbour')
    expect(select).toHaveValue('image_above_text')
  })

  it('a page without a picture says so, and the crop waits for one', async () => {
    show()
    await userEvent.click(await screen.findByRole('button', { name: /Page 3/ }))
    expect(await screen.findByText('No picture yet')).toBeInTheDocument()
    expect(screen.queryByRole('group', { name: /^Crop of the picture on page 3/ })).not.toBeInTheDocument()
  })

  it('an out of date picture is flagged on the crop', async () => {
    const stale = view()
    stale.pictures['ill-1'] = { path: 'images/illustration-ill-1/c1.png', status: 'stale' }
    show({ view: stale })
    expect(await screen.findByText(/The picture was made for something that has changed/)).toBeInTheDocument()
    expect(screen.getAllByText('Out of date').length).toBeGreaterThan(0)
  })

  it('a read-only book shows the preview but every control is disabled and nothing is sent', async () => {
    sizeFrames()
    show({ readOnly: true })
    const area = await screen.findByRole('group', { name: /^Crop of the picture on page 1/ })
    expect(screen.getByRole('textbox', { name: 'Narration' })).toBeDisabled()
    expect(screen.getByRole('combobox', { name: 'Template, page 1' })).toBeDisabled()
    await fireEvent.pointerDown(area, { clientX: 50, clientY: 75, pointerId: 1 })
    await fireEvent.pointerUp(area, { clientX: 50, clientY: 75, pointerId: 1 })
    await userEvent.keyboard('{Control>}z{/Control}')
    expect(api.put).not.toHaveBeenCalled()
    expect(api.text).toHaveBeenCalled()
  })

  it('text and templates wait while the story or the plan is being written', async () => {
    const run: JobRun = { run_id: 'r1', label: 'Story', state: 'running', done: 0, total: 1, current: null, error: null, target: 'story' }
    show({ runs: [run] })
    expect(await screen.findByRole('textbox', { name: 'Narration' })).toBeDisabled()
    expect(screen.getByRole('status', { name: 'Text is being written' })).toBeInTheDocument()
  })

  it('a refused text save (a story job started meanwhile) shows the reason and keeps the text', async () => {
    vi.mocked(api.put).mockRejectedValue(new ApiError(409, 'The text for this step is being generated right now.', { code: 'job_running' }))
    show()
    const field = await screen.findByRole('textbox', { name: 'Narration' })
    await userEvent.type(field, '!')
    await userEvent.tab()
    expect(await screen.findByText(/being generated right now/)).toBeInTheDocument()
    expect(field).toHaveValue('Zażółć gęślą jaźń!')
  })

  it('a crop undo the server refuses (409) leaves the screen as the server has it, with the reason', async () => {
    vi.mocked(api.put).mockResolvedValueOnce(view())
    show()
    const zoom = await screen.findByRole('slider', { name: 'Zoom, page 1' })
    await fireEvent.input(zoom, { target: { value: '2' } })
    await waitFor(() => expect(puts()).toHaveLength(1), { timeout: 3000 })
    expect(screen.getByText('2.00×')).toBeInTheDocument()

    vi.mocked(api.put).mockRejectedValueOnce(new ApiError(409, 'The text for this step is being generated right now.', { code: 'job_running' }))
    await userEvent.keyboard('{Control>}z{/Control}')
    expect(await screen.findByRole('alert')).toHaveTextContent('being generated right now')
    expect(screen.getByText('2.00×')).toBeInTheDocument() // what the server has: the undo did not happen
    expect(zoom).toHaveValue('2')
    await new Promise((r) => setTimeout(r, 900)) // no autosave is left over to send the undone value
    expect(puts()).toHaveLength(2)
    // and the undo can be tried again
    vi.mocked(api.put).mockResolvedValueOnce(view())
    await userEvent.keyboard('{Control>}z{/Control}')
    await waitFor(() => expect(screen.getByText('1.00×')).toBeInTheDocument())
    expect(puts()).toHaveLength(3)
  }, 10000)

  it('a text undo the server refuses (422) leaves the text as the server has it, with the reason', async () => {
    vi.mocked(api.put).mockResolvedValueOnce(view())
    show()
    const field = await screen.findByRole('textbox', { name: 'Narration' })
    await userEvent.type(field, '!')
    await userEvent.tab()
    await waitFor(() => expect(puts()).toHaveLength(1))

    vi.mocked(api.put).mockRejectedValueOnce(
      new ApiError(422, 'Some values are not valid.', { detail: [{ loc: [], msg: 'Beat b1: ghost is not a character of this book', page_id: null }] }),
    )
    await userEvent.click(document.body)
    await userEvent.keyboard('{Control>}z{/Control}')
    expect(await screen.findByRole('alert')).toHaveTextContent('ghost is not a character')
    expect(screen.getByRole('textbox', { name: 'Narration' })).toHaveValue('Zażółć gęślą jaźń!')
    await new Promise((r) => setTimeout(r, 1000))
    expect(puts()).toHaveLength(2)
  })

  it('a panel whose beats are gone from the story gets a message, not an empty editor', async () => {
    const gone = view()
    gone.beats['panel-2'] = []
    gone.out_of_date_pages = ['page-2']
    show({ view: gone })
    await userEvent.click(await screen.findByRole('button', { name: /Page 2/ }))
    expect(await screen.findByText(/no longer matches the story/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Plan the pages again/ })).toHaveAttribute('href', '#/book/moon-rabbit/pages')
    expect(screen.queryByRole('textbox', { name: 'Narration' })).not.toBeInTheDocument()
  })

  it('says what to do when there are no pages yet', async () => {
    show({ view: view({ plan: null, pages: [], beats: {}, pictures: {} }) })
    expect(await screen.findByText(/Plan the pages first/)).toBeInTheDocument()
  })

  it('a focus target selects that page', async () => {
    vi.mocked(api.get).mockResolvedValue(view())
    vi.mocked(api.text).mockResolvedValue(HTML)
    render(Layout, { bookId: 'moon-rabbit', book: book(), runs: [], onbook: vi.fn(), focus: 'page/page-2' })
    await waitFor(() => expect(api.text).toHaveBeenCalledWith('/books/moon-rabbit/preview?page=4'))
    expect(screen.getByRole('button', { name: /Page 2/ })).toHaveAttribute('aria-current', 'true')
  })
})
